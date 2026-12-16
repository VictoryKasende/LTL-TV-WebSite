"""Tâches indépendantes : privées, confiées, cochées, supprimées."""

import uuid
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient

from .models import Activity, BroadcastTask, DeviceToken, EventTask, Notification, Task
from .test_new_features import _program
from .tests import _SignedIn

User = get_user_model()


class OwnTaskTests(_SignedIn):
    def setUp(self):
        super().setUp()
        self.bob, self.bob_client = self._member("bob")
        self.eve, self.eve_client = self._member("eve")
        self.tid = str(uuid.uuid4())

    def _member(self, name):
        user = User.objects.create_user(f"{name}@ltltv.com", f"{name}@ltltv.com", "motdepasse-3",
                                        first_name=name.title())
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {DeviceToken.issue(user)}")
        return user, client

    def _put(self, client=None, **body):
        return (client or self.client).put(f"/v1/tasks/{self.tid}", {"title": "Réserver la salle", **body},
                                           format="json")

    def _ids(self, client):
        return [t["id"] for t in client.get("/v1/tasks").json()["data"]]

    def test_title_is_enough_and_the_task_is_mine(self):
        r = self._put()
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["assignee_id"], self.user.pk)
        self.assertEqual(r.json()["created_by_id"], self.user.pk)
        self.assertIsNone(r.json()["due_date"])
        self.assertEqual(Notification.objects.count(), 0)
        self.assertEqual(self._put(title="  ").status_code, 400)

    def test_member_without_rights_can_add_one(self):
        self.assertEqual(self._put(self.bob_client).status_code, 200)

    def test_only_creator_and_assignee_see_it(self):
        self._put(assignee_id=self.bob.pk)
        self.assertEqual(self._ids(self.client), [self.tid])
        self.assertEqual(self._ids(self.bob_client), [self.tid])
        self.assertEqual(self._ids(self.eve_client), [])
        self.assertEqual(self._put(self.eve_client, title="Piratée").status_code, 403)
        self.assertEqual(self.eve_client.delete(f"/v1/tasks/{self.tid}").status_code, 403)
        self.assertEqual(Task.objects.get().title, "Réserver la salle")
        # Ni dans l'historique, ni dans la corbeille.
        self.client.delete(f"/v1/tasks/{self.tid}")
        self.assertEqual(Activity.objects.count(), 0)
        self.assertEqual(self.eve_client.get("/v1/trash").json()["data"], [])

    def test_assignee_notified_once(self):
        self._put(assignee_id=self.bob.pk, due_date="2026-12-18")
        self._put(assignee_id=self.bob.pk, due_date="2026-12-18")
        n = Notification.objects.get()
        self.assertEqual(n.user, self.bob)
        self.assertIn("Réserver la salle (avant le 18/12)", n.text)
        self.assertEqual(self.bob_client.get("/v1/notifications").json()["data"][0]["task_id"], self.tid)

    def test_assignee_ticks_but_changes_nothing_else(self):
        self._put(assignee_id=self.bob.pk)
        r = self._put(self.bob_client, title="Autre", assignee_id=self.eve.pk, done=True)
        self.assertEqual(r.status_code, 200)
        task = Task.objects.get()
        self.assertEqual((task.title, task.assignee, task.done, task.done_by),
                         ("Réserver la salle", self.bob, True, self.bob))
        # La personne qui l'a créée voit qui l'a faite, et garde cette information en modifiant le titre.
        self.assertEqual(self.client.get("/v1/tasks").json()["data"][0]["done_by"], "Bob")
        self._put(title="Salle", assignee_id=self.bob.pk, done=True)
        self.assertEqual(Task.objects.get().done_by, self.bob)

    def test_delete_then_undo(self):
        self._put(assignee_id=self.bob.pk)
        self.assertEqual(self.client.delete(f"/v1/tasks/{self.tid}").status_code, 204)
        self.assertEqual(self._ids(self.bob_client), [])
        # Un appareil hors ligne ne la fait pas revenir en la cochant…
        self.assertEqual(self._put(self.bob_client, done=True).status_code, 409)
        # … mais « Annuler » si, sans prévenir une deuxième fois.
        self.assertEqual(self._put(assignee_id=self.bob.pk).status_code, 200)
        self.assertEqual(self._ids(self.bob_client), [self.tid])
        self.assertEqual(Notification.objects.count(), 1)

    def test_old_done_tasks_leave_the_list(self):
        self._put(done=True)
        self.assertEqual(self._ids(self.client), [self.tid])
        Task.objects.update(done_at=timezone.now() - timedelta(days=90))
        self.assertEqual(self._ids(self.client), [])

    def test_sync_counter(self):
        before = self.client.get("/v1/sync").json()["versions"]["tasks"]
        with self.captureOnCommitCallbacks(execute=True):
            self._put()
        self.assertGreater(self.client.get("/v1/sync").json()["versions"]["tasks"], before)


class AssignedByTests(_SignedIn):
    """Les tâches liées retiennent qui les a confiées (pour « Confiées par moi »)."""

    def setUp(self):
        super().setUp()
        self.bob = User.objects.create_user("bob@ltltv.com", "bob@ltltv.com", "motdepasse-3", first_name="Bob")

    def test_event_and_broadcast_tasks(self):
        eid, bid, t1, t2 = (str(uuid.uuid4()) for _ in range(4))
        event = {"title": "Live", "kind": "live", "start_date": "2026-12-19",
                 "tasks": [{"id": t1, "title": "Affiche", "assignee_id": self.bob.pk}]}
        r = self.client.put(f"/v1/events/{eid}", event, format="json")
        self.assertEqual(r.json()["tasks"][0]["assigned_by_id"], self.user.pk)
        broadcast = {"program": _program(), "air_date": "2026-12-07",
                     "tasks": [{"id": t2, "title": "Visuels", "assignee_id": self.bob.pk}]}
        r = self.client.put(f"/v1/broadcasts/{bid}", broadcast, format="json")
        self.assertEqual(r.json()["tasks"][0]["assigned_by_id"], self.user.pk)
        # Plus personne de responsable : plus « confiée » non plus. La valeur envoyée par l'app est ignorée.
        event["tasks"] = [{"id": t1, "title": "Affiche", "assignee_id": None, "assigned_by_id": self.bob.pk}]
        self.client.put(f"/v1/events/{eid}", event, format="json")
        self.assertIsNone(EventTask.objects.get().assigned_by_id)
        self.assertEqual(BroadcastTask.objects.get().assigned_by, self.user)
