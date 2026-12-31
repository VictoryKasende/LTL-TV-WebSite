"""Productions (équipe production) : formulaire, plateformes, répétition, versions, droits, tâches."""

import uuid

from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from .models import Activity, DeviceToken, MemberRights, Notification, Production, ProductionTask
from .test_new_features import _program
from .tests import _SignedIn

User = get_user_model()


def _client(user):
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f"Bearer {DeviceToken.issue(user)}")
    return c


class ProductionTests(_SignedIn):
    def setUp(self):
        super().setUp()
        # Ana (du _SignedIn) fait partie de l'équipe production.
        MemberRights.objects.filter(user=self.user).update(productions=True)
        self.bob = User.objects.create_user("bob@ltltv.com", "bob@ltltv.com", "motdepasse-3", first_name="Bob")
        self.bob_client = _client(self.bob)  # membre sans droit
        self.boss = User.objects.create_superuser("boss@ltltv.com", "boss@ltltv.com", "motdepasse-4")
        self.boss_client = _client(self.boss)
        self.pid = str(uuid.uuid4())

    def _put(self, client=None, pid=None, **body):
        data = {"title": "Rafraîchissement du lundi", "format": "short", "release_date": "2027-01-11", **body}
        return (client or self.client).put(f"/v1/productions/{pid or self.pid}", data, format="json")

    # --- Formulaire ---

    def test_required_fields_are_enough(self):
        r = self._put()
        self.assertEqual(r.status_code, 201, r.content)
        body = r.json()
        self.assertEqual(body["status"], "idea")
        self.assertEqual(body["program"], "")
        self.assertEqual(body["channels"], [])
        self.assertEqual(body["version"], 1)
        self.assertIsNone(body["filming_date"])
        self.assertEqual(body["created_by_id"], self.user.pk)
        self.assertEqual(Production.objects.count(), 1)
        self.assertEqual(Activity.objects.filter(kind="production", action="created").count(), 1)
        # Renvoyer le même PUT ne crée pas de doublon.
        self.assertEqual(self._put().status_code, 200)
        self.assertEqual(Production.objects.count(), 1)

    def test_bad_input_is_refused_without_writing(self):
        for body in ({"title": "   "}, {"title": "x" * 121}, {"release_date": "2027-02-29"},
                     {"release_date": "1899-12-31"}, {"format": "radio"}, {"program": "inconnue"},
                     {"synopsis": "x" * 2001}, {"notes": "x" * 4001}, {"time": "24:00", "format": "live"}):
            r = self._put(**body)
            self.assertEqual(r.status_code, 400, body)
            self.assertIn("message", r.json()["error"])
        self.assertEqual(Production.objects.count(), 0)

    def test_title_and_texts_are_trimmed_and_empty_dates_accepted(self):
        r = self._put(title="  Titre  ", speaker="  Orateur  ", filming_date="", editing_date="",
                      program=_program())
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["title"], "Titre")
        self.assertEqual(r.json()["speaker"], "Orateur")
        self.assertEqual(r.json()["program"], "rafraichissement")

    def test_channels_follow_the_format(self):
        r = self._put(channels=["tiktok", "instagram", "instagram"])
        self.assertEqual(r.json()["channels"], ["tiktok", "instagram"])
        # Un Post n'a pas TikTok, et YouTube Post est distinct de YouTube.
        self.assertEqual(self._put(format="post", channels=["tiktok", "instagram"]).status_code, 400)
        self.assertEqual(self._put(format="post", channels=["youtube"]).status_code, 400)
        r = self._put(format="post", channels=["instagram", "whatsapp", "youtubePost"])
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["channels"], ["instagram", "whatsapp", "youtubePost"])
        self.assertEqual(self._put(format="short", channels=["youtubePost"]).status_code, 400)

    def test_onedrive_links_only(self):
        r = self._put(video_url="https://1drv.ms/v/s!AbCdEf", folder_url="https://OneDrive.live.com/?id=1")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["folder_url"], "https://onedrive.live.com/?id=1")
        for url in ("http://1drv.ms/v/x", "https://evil.com/1drv.ms", "https://1drv.ms.evil.com/x",
                    "https://user:pw@1drv.ms/x", "https://1drv.ms:8443/x", "https://x.sharepoint.com/x",
                    "https://1drv.ms/" + "a" * 2040):
            self.assertEqual(self._put(video_url=url).status_code, 400, url)

    def test_guests_are_cleaned(self):
        names = ["  Invité A ", "", "Invité A", "B" * 130] + [f"G{i}" for i in range(50)]
        guests = self._put(guests=names).json()["guests"]
        self.assertEqual(guests[0], "Invité A")
        self.assertEqual(guests[1], "B" * 120)
        self.assertLessEqual(len(guests), 40)

    def test_live_fields_disappear_for_other_formats(self):
        live = {"format": "live", "time": "19:00", "moderators": "Modératrice A",
                "sessions": [{"title": "Prière", "date": "2027-01-15", "time": "19:15", "moderators": "A"}]}
        r = self._put(**live)
        self.assertEqual(r.json()["time"], "19:00")
        self.assertEqual(len(r.json()["sessions"]), 1)
        r = self._put(**{**live, "format": "event"})
        self.assertEqual(r.json()["time"], "19:00")
        self.assertEqual(r.json()["sessions"], [])
        r = self._put(**{**live, "format": "podcast"})
        self.assertIsNone(r.json()["time"])
        self.assertEqual(r.json()["moderators"], "")

    def test_session_rules(self):
        s = {"title": "Prière", "date": "2027-01-15"}
        self.assertEqual(self._put(format="live", sessions=[s] * 21).status_code, 400)
        self.assertEqual(self._put(format="live", sessions=[{"title": "", "date": "2027-01-15"}]).status_code, 400)
        self.assertEqual(self._put(format="live", sessions=[{"title": "P", "date": "2027-02-30"}]).status_code, 400)
        self.assertEqual(self._put(format="live", sessions=[{**s, "time": "7h"}]).status_code, 400)
        self.assertEqual(self._put(format="live", sessions=[s] * 20).status_code, 201)

    # --- Répétition ---

    def test_weekly_live_from_the_document(self):
        body = {
            "title": "Temps de prière du vendredi", "format": "live", "status": "confirmed",
            "release_date": "2027-01-15", "channels": ["instagram", "youtube"], "guests": ["Invité A"],
            "time": "19:00", "moderators": "Modératrice A",
            "sessions": [{"title": "Prière", "date": "2027-01-15", "time": "19:15", "moderators": "Modératrice A"}],
            "repeat": {"interval": "weekly", "count": 3},
        }
        r = self._put(**body)
        self.assertEqual(r.status_code, 201, r.content)
        items = self.client.get("/v1/productions").json()["data"]
        self.assertEqual([p["release_date"] for p in items], ["2027-01-15", "2027-01-22", "2027-01-29"])
        self.assertEqual([p["sessions"][0]["date"] for p in items], ["2027-01-15", "2027-01-22", "2027-01-29"])
        self.assertEqual(len({p["id"] for p in items}), 3)
        self.assertEqual(len({p["series_id"] for p in items}), 1)
        # Modifier la deuxième date ne touche qu'elle.
        second = items[1]
        r = self._put(pid=second["id"], **{**body, "release_date": "2027-01-22", "title": "Changée", "repeat": None})
        self.assertEqual(r.status_code, 200, r.content)
        titles = [p["title"] for p in self.client.get("/v1/productions").json()["data"]]
        self.assertEqual(titles, ["Temps de prière du vendredi", "Changée", "Temps de prière du vendredi"])

    def test_monthly_keeps_the_end_of_month(self):
        self._put(format="event", release_date="2027-01-31", filming_date="2027-01-29",
                  repeat={"interval": "monthly", "count": 3})
        items = self.client.get("/v1/productions").json()["data"]
        self.assertEqual([p["release_date"] for p in items], ["2027-01-31", "2027-02-28", "2027-03-31"])
        self.assertEqual(items[1]["filming_date"], "2027-02-26")

    def test_repeat_rules(self):
        for repeat in ({"interval": "daily", "count": 3}, {"interval": "weekly", "count": 1},
                       {"interval": "weekly", "count": 53}, {"interval": "weekly", "count": "3"}):
            self.assertEqual(self._put(format="live", repeat=repeat).status_code, 400, repeat)
        self.assertEqual(self._put(format="short", repeat={"interval": "weekly", "count": 2}).status_code, 400)
        self.assertEqual(Production.objects.count(), 0)

    # --- Versions ---

    def test_second_stale_write_gets_409(self):
        self._put()
        r1 = self._put(title="Première", version=1)
        self.assertEqual(r1.status_code, 200, r1.content)
        self.assertEqual(r1.json()["version"], 2)
        r2 = self._put(title="Seconde", version=1)
        self.assertEqual(r2.status_code, 409)
        self.assertEqual(r2.json()["error"]["code"], "version_conflict")
        self.assertEqual(Production.objects.get().title, "Première")

    def test_patch_changes_only_the_status(self):
        self._put(format="podcast", program=_program(), channels=["youtube"], video_url="https://1drv.ms/v/x",
                  tasks=[{"title": "Monter", "assignee_id": self.bob.pk}])
        r = self.client.patch(f"/v1/productions/{self.pid}", {"status": "published", "version": 1}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        body = r.json()
        self.assertEqual(body["status"], "published")
        self.assertEqual(body["channels"], ["youtube"])
        self.assertEqual(body["video_url"], "https://1drv.ms/v/x")
        self.assertEqual(len(body["tasks"]), 1)
        self.assertEqual(body["version"], 2)
        r = self.client.patch(f"/v1/productions/{self.pid}", {"status": "recorded", "version": 1}, format="json")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.client.patch(f"/v1/productions/{self.pid}", {"status": "x"}, format="json")
                         .status_code, 400)

    # --- Droits ---

    def test_rights(self):
        self._put(tasks=[{"title": "Tourner", "assignee_id": self.bob.pk}])
        # Un membre consulte, ne modifie pas.
        self.assertEqual(self.bob_client.get("/v1/productions").status_code, 200)
        self.assertEqual(self.bob_client.get(f"/v1/productions/{self.pid}").status_code, 200)
        self.assertEqual(self._put(self.bob_client, pid=str(uuid.uuid4())).status_code, 403)
        self.assertEqual(self.bob_client.patch(f"/v1/productions/{self.pid}", {"status": "published"},
                                               format="json").status_code, 403)
        # L'équipe production ne supprime pas ; l'administrateur oui (corbeille).
        self.assertEqual(self.client.delete(f"/v1/productions/{self.pid}").status_code, 403)
        self.assertEqual(self.boss_client.delete(f"/v1/productions/{self.pid}").status_code, 204)
        self.assertEqual(Production.objects.count(), 0)
        self.assertEqual(ProductionTask.objects.count(), 1)  # les tâches attendent dans la corbeille
        self.assertEqual(self._put().status_code, 409)  # dans la corbeille
        trash = self.boss_client.get("/v1/trash").json()["data"]
        self.assertEqual([t["kind"] for t in trash], ["production"])
        self.assertEqual(self.client.get("/v1/trash").json()["data"], [])
        r = self.boss_client.post(f"/v1/trash/production/{self.pid}/restore")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(len(self.client.get(f"/v1/productions/{self.pid}").json()["tasks"]), 1)

    def test_revoked_account_has_no_access(self):
        self.bob.is_active = False
        self.bob.save()
        self.assertEqual(self.bob_client.get("/v1/productions").status_code, 401)

    def test_rights_are_sent_to_the_app(self):
        self.assertTrue(self.client.get("/v1/auth/me").json()["rights"]["productions"])
        self.assertFalse(self.bob_client.get("/v1/auth/me").json()["rights"]["productions"])
        self.assertTrue(self.boss_client.get("/v1/auth/me").json()["rights"]["productions"])

    # --- Tâches ---

    def test_assigned_task_rings_once_and_member_checks_own_task(self):
        r = self._put(tasks=[{"title": "Monter la vidéo", "assignee_id": self.bob.pk, "due_date": "2027-01-08"},
                             {"title": "Miniature", "assignee_id": self.user.pk}])
        tasks = r.json()["tasks"]
        self.assertEqual(tasks[0]["assigned_by_id"], self.user.pk)
        self.assertIsNotNone(tasks[0]["assigned_at"])
        note = Notification.objects.get()
        self.assertEqual(note.user, self.bob)
        self.assertEqual(note.production_id, uuid.UUID(self.pid))
        self.assertIn("Monter la vidéo (avant le 08/01)", note.text)
        self.assertEqual(self.bob_client.get("/v1/notifications").json()["data"][0]["production_id"], self.pid)
        # Réenregistrer sans changer la personne ne sonne pas une seconde fois.
        self._put(tasks=tasks)
        self.assertEqual(Notification.objects.count(), 1)
        # Bob coche sa tâche, pas celle d'Ana, et ne change rien d'autre.
        r = self._put(self.bob_client, title="Piratée",
                      tasks=[{"id": tasks[0]["id"], "done": True}, {"id": tasks[1]["id"], "done": True}])
        self.assertEqual(r.status_code, 200, r.content)
        done = {t["title"]: t["done"] for t in r.json()["tasks"]}
        self.assertEqual(done, {"Monter la vidéo": True, "Miniature": False})
        self.assertEqual(r.json()["title"], "Rafraîchissement du lundi")
        self.assertEqual(ProductionTask.objects.get(title="Monter la vidéo").done_by, self.bob)
        # Sa coche change la version : une fiche ouverte avant devra être rechargée.
        self.assertEqual(self._put(version=2, title="X").status_code, 409)

    def test_member_sends_tasks_that_are_not_a_list(self):
        tasks = self._put(tasks=[{"title": "Monter", "assignee_id": self.bob.pk}]).json()["tasks"]
        for bad in (5, True, "x", ["x"], [5], {"id": tasks[0]["id"], "done": True}):
            r = self._put(self.bob_client, tasks=bad)
            self.assertEqual(r.status_code, 400, (bad, r.content))
            self.assertEqual(r.json()["error"]["code"], "invalid")
        self.assertFalse(ProductionTask.objects.get().done)
        # Sans « tasks » : rien ne change, pas d'erreur.
        self.assertEqual(self.bob_client.put(f"/v1/productions/{self.pid}", {}, format="json").status_code, 200)

    def test_tasks_kept_when_not_sent(self):
        self._put(tasks=[{"title": "Tourner"}])
        self._put(title="Nouveau titre")
        self.assertEqual(ProductionTask.objects.count(), 1)
        self._put(tasks=[])
        self.assertEqual(ProductionTask.objects.count(), 0)

    # --- Liste ---

    def test_list_sorted_and_filtered(self):
        self._put(pid=str(uuid.uuid4()), title="B", release_date="2027-01-10")
        self._put(pid=str(uuid.uuid4()), title="A", release_date="2027-01-10", format="post")
        self._put(pid=str(uuid.uuid4()), title="C", release_date="2027-01-01", program=_program())
        titles = [p["title"] for p in self.client.get("/v1/productions").json()["data"]]
        self.assertEqual(titles, ["C", "A", "B"])
        r = self.client.get("/v1/productions?from=2027-01-05&type=short").json()["data"]
        self.assertEqual([p["title"] for p in r], ["B"])
        r = self.client.get("/v1/productions?program=other").json()["data"]
        self.assertEqual([p["title"] for p in r], ["A", "B"])
        self.assertEqual(self.client.get("/v1/productions?from=hier").status_code, 400)
        # Bon format mais date impossible : 400, pas 500.
        r = self.client.get("/v1/productions?from=2027-02-30")
        self.assertEqual(r.status_code, 400, r.content)
        self.assertEqual(r.json()["error"]["code"], "invalid_date")
        self.assertEqual(self.client.get("/v1/productions?to=2027-13-01").status_code, 400)

    def test_sync_counter_moves(self):
        before = self.client.get("/v1/sync").json()["versions"]["productions"]
        with self.captureOnCommitCallbacks(execute=True):
            self._put()
        self.assertGreater(self.client.get("/v1/sync").json()["versions"]["productions"], before)

    def test_history_shows_changes(self):
        self._put()
        self._put(status="confirmed", channels=["youtube"])
        update = Activity.objects.filter(kind="production", action="updated").get()
        fields = {c["field"] for c in update.changes}
        self.assertEqual(fields, {"Statut", "Plateformes"})
        self.assertIn("Short / Reel « Rafraîchissement du lundi »", update.label)

    # --- Les neuf statuts (version 13 du document) ---

    def test_nine_statuses_and_planned_alias(self):
        for code in ("idea", "confirmed", "recorded", "filming", "editing", "review", "approved", "scheduled",
                     "published"):
            r = self._put(status=code)
            self.assertEqual(r.json()["status"], code, r.content)
        self.assertEqual(self._put(status="planned").json()["status"], "idea")
        self.assertEqual(self._put(status="tourné").status_code, 400)
        version = Production.objects.get().version
        r = self.client.patch(f"/v1/productions/{self.pid}", {"status": "review", "version": version}, format="json")
        self.assertEqual(r.json()["status"], "review")
        r = self.client.patch(f"/v1/productions/{self.pid}", {"status": "planned"}, format="json")
        self.assertEqual(r.json()["status"], "idea")
        update = Activity.objects.filter(kind="production", action="updated").first()
        self.assertTrue(any(c["field"] == "Statut" for c in update.changes))

    def test_status_filter(self):
        self._put(pid=str(uuid.uuid4()), title="A", status="review")
        self._put(pid=str(uuid.uuid4()), title="B", status="idea")
        r = self.client.get("/v1/productions?status=review").json()["data"]
        self.assertEqual([p["title"] for p in r], ["A"])
        r = self.client.get("/v1/productions?status=planned").json()["data"]
        self.assertEqual([p["title"] for p in r], ["B"])
        self.assertEqual(self.client.get("/v1/productions?status=x").status_code, 400)
