"""Compteurs de changements : chaque modification fait monter le compteur de sa liste."""

import uuid

from django.test import TestCase

from .tests import _SignedIn
from .test_new_features import _program


class SyncVersionTests(_SignedIn):
    def _versions(self):
        # Les compteurs montent à l'enregistrement de la transaction : on les exécute ici.
        r = self.client.get("/v1/sync")
        self.assertEqual(r.status_code, 200)
        return r.json()["versions"]

    def _changed(self, action):
        with self.captureOnCommitCallbacks(execute=True):
            before = self._versions()
        with self.captureOnCommitCallbacks(execute=True):
            action()
        after = self._versions()
        return {k for k in after if after[k] != before[k]}

    def test_broadcast_change_moves_only_broadcasts(self):
        bid = str(uuid.uuid4())
        changed = self._changed(lambda: self.client.put(
            f"/v1/broadcasts/{bid}", {"program": _program(), "air_date": "2026-12-07", "theme": "A"}, format="json"))
        # (Les notifications peuvent bouger aussi : un épisode prévu prévient des gens.)
        self.assertIn("broadcasts", changed)
        self.assertFalse(changed & {"events", "speakers", "programs", "themes", "team"})

    def test_event_change_moves_events(self):
        eid = str(uuid.uuid4())
        body = {"title": "Réunion", "kind": "meeting", "start_date": "2026-12-14", "end_date": "2026-12-14",
                "everyone": True}
        changed = self._changed(lambda: self.client.put(f"/v1/events/{eid}", body, format="json"))
        self.assertIn("events", changed)
        self.assertNotIn("broadcasts", changed)

    def test_nothing_changes_nothing(self):
        self.assertEqual(self._changed(lambda: self.client.get("/v1/broadcasts")), set())

    def test_reading_notifications_moves_notifications(self):
        changed = self._changed(lambda: self.client.post("/v1/notifications/read"))
        self.assertEqual(changed, {"notifications"})
