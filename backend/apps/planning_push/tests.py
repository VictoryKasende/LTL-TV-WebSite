"""Notifications push de LTL Plan : /v1/push/… et la tâche qui relève la cloche."""

from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from pywebpush import WebPushException
from rest_framework.test import APIClient

from apps.planning.models import DeviceToken, Notification

from . import tasks
from .models import PlanPushSubscription, PushCursor

User = get_user_model()
VAPID = dict(VAPID_PUBLIC_KEY="pub", VAPID_PRIVATE_KEY="priv", VAPID_EMAIL="info@ltltv.com")
SUB = {"endpoint": "https://fcm.googleapis.com/fcm/send/abc", "keys": {"p256dh": "p", "auth": "a"}}


def member(email):
    user = User.objects.create_user(username=email, email=email, password="x" * 12)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {DeviceToken.issue(user)}")
    return user, client


@override_settings(**VAPID)
class PushApiTests(TestCase):
    def setUp(self):
        self.ana, self.client = member("ana@ltltv.com")

    def test_key_and_subscribe_need_a_session(self):
        r = APIClient().get("/v1/push/key")
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.json()["error"]["code"], "not_authenticated")
        self.assertEqual(self.client.get("/v1/push/key").json(), {"public_key": "pub"})

    def test_subscribe_is_idempotent_and_follows_the_member(self):
        self.assertEqual(self.client.post("/v1/push/subscribe", SUB, format="json").status_code, 201)
        bob, bob_client = member("bob@ltltv.com")
        self.assertEqual(bob_client.post("/v1/push/subscribe", SUB, format="json").status_code, 200)
        sub = PlanPushSubscription.objects.get()
        self.assertEqual(sub.user, bob)  # même navigateur, autre membre connecté
        self.assertTrue(sub.is_active)

    def test_invalid_subscription_is_refused(self):
        r = self.client.post("/v1/push/subscribe", {"endpoint": "http://x", "keys": {}}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["error"]["code"], "invalid_subscription")

    def test_unsubscribe_only_touches_own_subscription(self):
        self.client.post("/v1/push/subscribe", SUB, format="json")
        _, bob_client = member("bob@ltltv.com")
        bob_client.post("/v1/push/unsubscribe", {"endpoint": SUB["endpoint"]}, format="json")
        self.assertTrue(PlanPushSubscription.objects.get().is_active)
        self.assertEqual(self.client.post("/v1/push/unsubscribe", {"endpoint": SUB["endpoint"]},
                                          format="json").status_code, 204)
        self.assertFalse(PlanPushSubscription.objects.get().is_active)

    @override_settings(VAPID_PUBLIC_KEY="", VAPID_PRIVATE_KEY="")
    def test_disabled_without_keys(self):
        r = self.client.get("/v1/push/key")
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json()["error"]["code"], "push_disabled")

    def test_test_push_goes_to_my_devices(self):
        self.client.post("/v1/push/subscribe", SUB, format="json")
        with patch.object(tasks.send_plan_push, "delay") as delay:
            self.assertEqual(self.client.post("/v1/push/test").json(), {"devices": 1})
        self.assertEqual(delay.call_args.args[1]["body"], "Les notifications fonctionnent sur cet appareil.")


@override_settings(**VAPID)
class PushNewNotificationsTests(TestCase):
    def setUp(self):
        self.ana, _ = member("ana@ltltv.com")
        self.bob, _ = member("bob@ltltv.com")
        self.ana_sub = PlanPushSubscription.objects.create(user=self.ana, endpoint="https://p/ana",
                                                           p256dh_key="p", auth_key="a")
        PlanPushSubscription.objects.create(user=self.bob, endpoint="https://p/bob-off", p256dh_key="p",
                                            auth_key="a", is_active=False)

    def _run(self):
        with patch.object(tasks.send_plan_push, "delay") as delay:
            result = tasks.push_new_notifications()
        return result, [(c.args[0], c.args[1]) for c in delay.call_args_list]

    def test_first_run_does_not_push_the_backlog(self):
        Notification.objects.create(user=self.ana, text="Ancienne")
        self.assertEqual(self._run(), ("start", []))
        self.assertEqual(self._run(), ("none", []))

    def test_new_notifications_go_to_their_member_only(self):
        self._run()
        n = Notification.objects.create(user=self.ana, text="Vous êtes invité : Réunion · lun. 4 janv.")
        Notification.objects.create(user=self.bob, text="Pour Bob")  # appareil coupé
        Notification.objects.create(user=self.ana, text="Déjà lue", read=True)
        result, sent = self._run()
        self.assertEqual(result, "queued:1")
        self.assertEqual(sent, [(self.ana_sub.pk, tasks.notification_payload(n))])
        self.assertEqual(sent[0][1]["body"], "Vous êtes invité : Réunion · lun. 4 janv.")
        self.assertEqual(self._run(), ("none", []))  # jamais deux fois

    def test_old_notifications_stay_in_the_bell(self):
        self._run()
        n = Notification.objects.create(user=self.ana, text="Vieille")
        Notification.objects.filter(pk=n.pk).update(created_at=timezone.now() - timedelta(hours=2))
        self.assertEqual(self._run(), ("queued:0", []))
        self.assertGreaterEqual(PushCursor.objects.get().last_notification_id, n.pk)


@override_settings(**VAPID)
class SendPlanPushTests(TestCase):
    def setUp(self):
        self.ana, _ = member("ana@ltltv.com")
        self.sub = PlanPushSubscription.objects.create(user=self.ana, endpoint="https://p/ana",
                                                       p256dh_key="p", auth_key="a")
        self.note = Notification.objects.create(user=self.ana, text="Confirmé : Live")
        self.payload = tasks.notification_payload(self.note)

    @patch("apps.planning_push.tasks.webpush")
    def test_delivered(self, webpush):
        self.assertEqual(tasks.send_plan_push(self.sub.pk, self.payload), "delivered")
        self.assertIn("Confirmé : Live", webpush.call_args.kwargs["data"])
        self.sub.refresh_from_db()
        self.assertIsNotNone(self.sub.last_success_at)

    @patch("apps.planning_push.tasks.webpush")
    def test_read_meanwhile_is_skipped(self, webpush):
        Notification.objects.filter(pk=self.note.pk).update(read=True)
        self.assertEqual(tasks.send_plan_push(self.sub.pk, self.payload), "skipped:read")
        webpush.assert_not_called()

    @patch("apps.planning_push.tasks.webpush")
    def test_gone_subscription_is_switched_off(self, webpush):
        webpush.side_effect = WebPushException("gone", response=MagicMock(status_code=410))
        self.assertEqual(tasks.send_plan_push(self.sub.pk, self.payload), "dead:410")
        self.sub.refresh_from_db()
        self.assertFalse(self.sub.is_active)
