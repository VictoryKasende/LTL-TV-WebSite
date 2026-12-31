"""Tâches de diffusion, déplacement / échange de diffusions, séries répétées, sessions de live."""

import uuid

from apps.planning.models import DeviceToken
from rest_framework.test import APIClient

from .models import Broadcast, BroadcastTask, Event, Notification, Program
from .tests import User, _SignedIn


def _program():
    return Program.objects.get_or_create(code="rafraichissement", defaults={"name": "Rafraîchissement"})[0].code


class BroadcastTaskTests(_SignedIn):
    def setUp(self):
        super().setUp()
        self.bob = User.objects.create_user("bob@ltltv.com", "bob@ltltv.com", "motdepasse-3", first_name="Bob")
        self.bob_client = APIClient()
        self.bob_client.credentials(HTTP_AUTHORIZATION=f"Bearer {DeviceToken.issue(self.bob)}")
        self.bid = str(uuid.uuid4())
        self.tid = str(uuid.uuid4())
        self.body = {
            "program": _program(), "air_date": "2026-12-07", "theme": "La grâce",
            "tasks": [{"id": self.tid, "title": "Visuels", "assignee_id": self.bob.pk, "due_date": "2026-12-03"}],
        }

    def test_tasks_saved_and_assignee_notified(self):
        r = self.client.put(f"/v1/broadcasts/{self.bid}", self.body, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["tasks"][0]["title"], "Visuels")
        self.assertFalse(r.json()["tasks"][0]["done"])
        n = Notification.objects.get(user=self.bob)
        self.assertEqual(str(n.broadcast_id), self.bid)
        # Renvoyer la même chose ne prévient pas une deuxième fois.
        self.client.put(f"/v1/broadcasts/{self.bid}", self.body, format="json")
        self.assertEqual(Notification.objects.filter(user=self.bob).count(), 1)

    def test_old_app_without_tasks_keeps_them(self):
        self.client.put(f"/v1/broadcasts/{self.bid}", self.body, format="json")
        body = {k: v for k, v in self.body.items() if k != "tasks"}
        self.client.put(f"/v1/broadcasts/{self.bid}", {**body, "theme": "Autre"}, format="json")
        self.assertEqual(BroadcastTask.objects.count(), 1)

    def test_assignee_ticks_own_task_only(self):
        self.client.put(f"/v1/broadcasts/{self.bid}", self.body, format="json")
        r = self.bob_client.put(
            f"/v1/broadcasts/{self.bid}",
            {**self.body, "theme": "Piraté", "tasks": [{"id": self.tid, "title": "Visuels", "done": True}]},
            format="json",
        )
        self.assertEqual(r.status_code, 200, r.content)
        b = Broadcast.objects.get(pk=self.bid)
        self.assertEqual(b.theme, "La grâce")
        task = b.tasks.get()
        self.assertTrue(task.done)
        self.assertEqual(task.done_by, self.bob)

    def test_assignee_sends_tasks_that_are_not_a_list(self):
        self.client.put(f"/v1/broadcasts/{self.bid}", self.body, format="json")
        for bad in (5, "x", ["x"], {"id": self.tid, "done": True}):
            r = self.bob_client.put(f"/v1/broadcasts/{self.bid}", {**self.body, "tasks": bad}, format="json")
            self.assertEqual(r.status_code, 400, (bad, r.content))
        self.assertFalse(BroadcastTask.objects.get().done)

    def test_member_without_task_cannot_edit(self):
        self.client.put(f"/v1/broadcasts/{self.bid}", {**self.body, "tasks": []}, format="json")
        r = self.bob_client.put(f"/v1/broadcasts/{self.bid}", self.body, format="json")
        self.assertEqual(r.status_code, 403)


class BroadcastMoveTests(_SignedIn):
    def _put(self, day, theme):
        bid = str(uuid.uuid4())
        r = self.client.put(f"/v1/broadcasts/{bid}", {
            "program": _program(), "air_date": day, "theme": theme,
            "tasks": [{"title": f"Tâche {theme}"}],
        }, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        return bid

    def test_swap_keeps_content_and_tasks(self):
        a, b = self._put("2026-12-07", "Semaine 1"), self._put("2026-12-21", "Semaine 3")
        r = self.client.post(f"/v1/broadcasts/{a}/move", {"air_date": "2026-12-21"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["swapped"]["id"], b)
        A, B = Broadcast.objects.get(pk=a), Broadcast.objects.get(pk=b)
        self.assertEqual(str(A.air_date), "2026-12-21")
        self.assertEqual(str(B.air_date), "2026-12-07")
        self.assertEqual(A.tasks.get().title, "Tâche Semaine 1")
        self.assertEqual(Broadcast.all_objects.filter(deleted_at__isnull=False).count(), 0)

    def test_move_to_free_slot_other_month(self):
        a = self._put("2026-12-07", "Semaine 1")
        r = self.client.post(f"/v1/broadcasts/{a}/move", {"air_date": "2027-01-04"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertIsNone(r.json()["swapped"])
        self.assertEqual(str(Broadcast.objects.get(pk=a).air_date), "2027-01-04")

    def test_move_to_impossible_date_is_refused(self):
        a = self._put("2026-12-07", "Semaine 1")
        for bad in ("2027-02-30", "demain"):
            r = self.client.post(f"/v1/broadcasts/{a}/move", {"air_date": bad}, format="json")
            self.assertEqual(r.status_code, 400, (bad, r.content))
        self.assertEqual(self.client.get("/v1/broadcasts?from=2027-02-30").status_code, 400)

    def test_move_needs_program_right(self):
        a = self._put("2026-12-07", "Semaine 1")
        bob = User.objects.create_user("bob@ltltv.com", "bob@ltltv.com", "motdepasse-3")
        c = APIClient()
        c.credentials(HTTP_AUTHORIZATION=f"Bearer {DeviceToken.issue(bob)}")
        self.assertEqual(c.post(f"/v1/broadcasts/{a}/move", {"air_date": "2026-12-14"}, format="json").status_code, 403)


class SeriesAndSessionTests(_SignedIn):
    def setUp(self):
        super().setUp()
        self.bob = User.objects.create_user("bob@ltltv.com", "bob@ltltv.com", "motdepasse-3", first_name="Bob")

    def test_series_notifies_once(self):
        series = str(uuid.uuid4())
        rule = {"freq": "weekly", "interval": 1, "weekdays": [2], "count": 3}
        for day in ("2026-12-01", "2026-12-08", "2026-12-15"):
            eid = str(uuid.uuid4())
            r = self.client.put(f"/v1/events/{eid}", {
                "title": "Réunion technique", "kind": "meeting", "start_date": day,
                "user_ids": [self.bob.pk], "series_id": series, "recurrence": rule,
            }, format="json")
            self.assertEqual(r.status_code, 200, r.content)
            self.assertEqual(r.json()["series_id"], series)
            self.assertEqual(r.json()["recurrence"], rule)
        self.assertEqual(Event.objects.filter(series_id=series).count(), 3)
        self.assertEqual(Notification.objects.filter(user=self.bob).count(), 1)

    def test_live_sessions_and_moderators(self):
        eid, sid = str(uuid.uuid4()), str(uuid.uuid4())
        body = {
            "title": "Live de Noël", "kind": "live", "start_date": "2026-12-24", "all_day": False,
            "start_time": "18:00", "end_time": "20:00", "moderator_ids": [self.bob.pk],
            "sessions": [
                {"id": sid, "title": "Louange", "start_time": "18:00", "end_time": "18:30",
                 "moderator_ids": [self.bob.pk]},
                {"title": "Enseignement", "start_time": "18:30"},
            ],
        }
        r = self.client.put(f"/v1/events/{eid}", body, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        data = r.json()
        self.assertEqual(data["moderator_ids"], [self.bob.pk])
        self.assertEqual([s["title"] for s in data["sessions"]], ["Louange", "Enseignement"])
        self.assertEqual(data["sessions"][0]["start_time"], "18:00")
        self.assertEqual(Notification.objects.filter(user=self.bob).count(), 1)
        # Retirer une session ; une réunion n'a ni sessions ni modérateurs.
        body["sessions"] = body["sessions"][:1]
        self.assertEqual(len(self.client.put(f"/v1/events/{eid}", body, format="json").json()["sessions"]), 1)
        r = self.client.put(f"/v1/events/{eid}", {**body, "kind": "meeting"}, format="json")
        self.assertEqual(r.json()["sessions"], [])
        self.assertEqual(r.json()["moderator_ids"], [])
