import uuid

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from apps.planning.models import DeviceToken
from rest_framework.test import APIClient

from .models import Broadcast, Department, Event, MemberRights, Program, Speaker

User = get_user_model()


class _SignedIn(TestCase):
    """Un membre connecté (jeton créé directement, sans passer par la limite de tentatives)."""

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(username="ana@ltltv.com", email="ana@ltltv.com", password="motdepasse-1")
        # Ana planifie tout (le cas d'avant les droits).
        MemberRights.objects.create(user=self.user, programs_access="all", events=True, speakers=True)
        self.client = APIClient()
        self.token = DeviceToken.issue(self.user)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.token}")


class ApiTests(_SignedIn):
    def test_login_with_email_any_case(self):
        r = APIClient().post("/v1/auth/login", {"email": "ANA@ltltv.com", "password": "motdepasse-1"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["user"]["email"], "ana@ltltv.com")

    def test_login_errors_have_api_shape(self):
        c = APIClient()
        r = c.post("/v1/auth/login", {"email": "ana@ltltv.com", "password": "faux"}, format="json")
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.json()["error"]["code"], "invalid_credentials")
        r = c.get("/v1/speakers")
        self.assertEqual(r.status_code, 401)
        self.assertIn("message", r.json()["error"])

    def test_me_and_logout(self):
        self.assertEqual(self.client.get("/v1/auth/me").json()["email"], "ana@ltltv.com")
        self.assertEqual(self.client.post("/v1/auth/logout").status_code, 204)
        self.assertEqual(self.client.get("/v1/auth/me").status_code, 401)

    def test_speakers_crud_and_archive(self):
        sid = str(uuid.uuid4())
        body = {"id": sid, "name": " Past. Kalala ", "specialty": "", "color": "#3d53ea", "archived": False}
        r = self.client.post("/v1/speakers", body, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["id"], sid)
        self.assertEqual(r.json()["name"], "Past. Kalala")
        self.assertEqual(r.json()["color"], "#3D53EA")
        # Renvoyer la même création ne crée pas de doublon.
        self.assertEqual(self.client.post("/v1/speakers", body, format="json").status_code, 200)
        self.assertEqual(Speaker.objects.count(), 1)

        r = self.client.put(f"/v1/speakers/{sid}", {**body, "name": "Pasteur Kalala"}, format="json")
        self.assertEqual(r.json()["name"], "Pasteur Kalala")

        self.assertEqual(self.client.delete(f"/v1/speakers/{sid}").status_code, 204)
        self.assertEqual(len(self.client.get("/v1/speakers").json()["data"]), 0)
        data = self.client.get("/v1/speakers", {"include_archived": "true"}).json()["data"]
        self.assertTrue(data[0]["archived"])

    def test_speaker_validation(self):
        r = self.client.post("/v1/speakers", {"name": "", "color": "bleu"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["error"]["code"], "invalid")

    def test_broadcast_upsert_slot_and_filters(self):
        speaker = Speaker.objects.create(name="Sr. Ilunga")
        b1 = str(uuid.uuid4())
        body = {
            "id": b1,
            "program": "prends_courage",
            "air_date": "2026-11-23",
            "speaker_id": str(speaker.id),
            "theme": "Relever la tête",
            "synopsis": "",
            "status": "confirmed",
            "created_at": "2026-11-20T10:00:00Z",
        }
        r = self.client.put(f"/v1/broadcasts/{b1}", body, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["updated_by"], "ana@ltltv.com")

        # Une autre diffusion à la même place remplace la première.
        b2 = str(uuid.uuid4())
        r = self.client.put(f"/v1/broadcasts/{b2}", {**body, "id": b2, "theme": "Autre"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(Broadcast.objects.count(), 1)

        # Même émission, autre date : coexiste.
        b3 = str(uuid.uuid4())
        self.client.put(f"/v1/broadcasts/{b3}", {**body, "id": b3, "air_date": "2026-12-07"}, format="json")
        data = self.client.get("/v1/broadcasts", {"from": "2026-12-01", "to": "2026-12-31"}).json()["data"]
        self.assertEqual([d["id"] for d in data], [b3])
        self.assertEqual(len(self.client.get("/v1/broadcasts", {"program": "rafraichissement"}).json()["data"]), 0)

        # L'orateur archivé garde ses diffusions.
        self.client.delete(f"/v1/speakers/{speaker.id}")
        self.assertEqual(Broadcast.objects.filter(speaker=speaker).count(), 2)

        self.assertEqual(self.client.post("/v1/broadcasts/bulk-delete", {"ids": [b2, b3]}, format="json").status_code, 204)
        self.assertEqual(Broadcast.objects.count(), 0)

    def test_broadcast_bad_input(self):
        b = str(uuid.uuid4())
        r = self.client.put(f"/v1/broadcasts/{b}", {"program": "inconnu", "air_date": "2026-11-23"}, format="json")
        self.assertEqual(r.status_code, 400)
        r = self.client.put(
            f"/v1/broadcasts/{b}",
            {"program": "rafraichissement", "air_date": "2026-11-23", "speaker_id": str(uuid.uuid4())},
            format="json",
        )
        self.assertEqual(r.status_code, 400)
        self.assertIn("speaker_id", r.json()["error"]["message"])

    def test_change_password(self):
        r = self.client.post(
            "/v1/auth/change-password",
            {"current_password": "motdepasse-1", "new_password": "un-nouveau-mot-2"},
            format="json",
        )
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(self.client.get("/v1/auth/me").status_code, 401)  # ancien jeton révoqué
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {r.json()['token']}")
        self.assertEqual(self.client.get("/v1/auth/me").status_code, 200)


class EventTests(_SignedIn):
    def test_event_crud_overlap_and_authors(self):
        speaker = Speaker.objects.create(name="Past. Kalala")
        eid = str(uuid.uuid4())
        body = {
            "id": eid,
            "title": " Live de Noël ",
            "kind": "live",
            "start_date": "2026-12-24",
            "end_date": "2026-12-26",
            "all_day": False,
            "start_time": "18:30",
            "end_time": "20:00",
            "location": "Studio",
            "speaker_ids": [str(speaker.id)],
        }
        r = self.client.put(f"/v1/events/{eid}", body, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        data = r.json()
        self.assertEqual(data["title"], "Live de Noël")
        self.assertEqual(data["start_time"], "18:30")
        self.assertEqual(data["speaker_ids"], [str(speaker.id)])
        self.assertEqual(data["created_by"], "ana@ltltv.com")
        self.assertEqual(data["status"], "planned")

        # Touche la période du 26 au 31 : inclus. Fini avant le 25 : exclu.
        self.assertEqual(len(self.client.get("/v1/events", {"from": "2026-12-26", "to": "2026-12-31"}).json()["data"]), 1)
        self.assertEqual(len(self.client.get("/v1/events", {"from": "2026-12-27"}).json()["data"]), 0)

        # Toute la journée : les heures sont effacées. Pas de date de fin : même jour.
        r = self.client.put(
            f"/v1/events/{eid}",
            {"title": "Vacances", "kind": "vacation", "start_date": "2027-01-02", "all_day": True, "start_time": "09:00"},
            format="json",
        )
        self.assertEqual(r.status_code, 200, r.content)
        self.assertIsNone(r.json()["start_time"])
        self.assertEqual(r.json()["end_date"], "2027-01-02")
        self.assertEqual(r.json()["speaker_ids"], [])

        self.assertEqual(self.client.delete(f"/v1/events/{eid}").status_code, 204)
        self.assertEqual(self.client.delete(f"/v1/events/{eid}").status_code, 204)
        self.assertEqual(len(self.client.get("/v1/events").json()["data"]), 0)

    def test_event_validation(self):
        eid = str(uuid.uuid4())
        r = self.client.put(f"/v1/events/{eid}", {"title": "X", "start_date": "2026-12-10", "end_date": "2026-12-09"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("fin", r.json()["error"]["message"])
        r = self.client.put(f"/v1/events/{eid}", {"title": "", "start_date": "2026-12-10"}, format="json")
        self.assertEqual(r.status_code, 400)
        r = self.client.put(f"/v1/events/{eid}", {"title": "X", "kind": "concert", "start_date": "2026-12-10"}, format="json")
        self.assertEqual(r.status_code, 400)


class ProgramTests(_SignedIn):
    def test_seeded_programs_with_logos(self):
        data = self.client.get("/v1/programs").json()["data"]
        codes = [p["code"] for p in data]
        self.assertEqual(codes, ["rafraichissement", "prends_courage", "dans_les_profondeurs"])
        raf = data[0]
        self.assertEqual(raf["rhythm"], "week")
        self.assertFalse(raf["monthly_theme"])
        self.assertEqual(raf["logo_mime"], "image/png")
        self.assertTrue(len(raf["logo"]) > 1000)
        self.assertEqual(data[2]["weekday"], 4)

    def test_broadcast_needs_known_program(self):
        b = str(uuid.uuid4())
        r = self.client.put(f"/v1/broadcasts/{b}", {"program": "inconnue", "air_date": "2026-11-23"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_admin_pages_and_logo_upload(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import Client

        from .models import Program

        User.objects.create_superuser("boss@ltltv.com", "boss@ltltv.com", "motdepasse-2")
        c = Client()
        self.assertTrue(c.login(username="boss@ltltv.com", password="motdepasse-2"))
        for url in ["/admin/", "/admin/planning/program/", "/admin/planning/program/add/",
                    "/admin/planning/department/", "/admin/planning/teammember/", "/admin/planning/teammember/add/",
                    "/admin/planning/broadcast/", "/admin/planning/event/", "/admin/login/"]:
            self.assertEqual(c.get(url).status_code, 200 if url != "/admin/login/" else 302, url)
        p = Program.objects.get(code="prends_courage")
        self.assertEqual(c.get(f"/admin/planning/program/{p.pk}/change/").status_code, 200)

        svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="10" height="10"/></svg>'
        r = c.post("/admin/planning/program/add/", {
            "name": "Matin de grâce", "short_name": "Matin", "code": "matin_de_grace", "channel": "Radio",
            "active": "on", "order": "4", "rhythm": "day", "weekday": "6", "monthly_theme": "on",
            "color": "#0d9488", "logo_tint_white": "on", "logo_scale": "1",
            "logo_file": SimpleUploadedFile("logo.svg", svg, content_type="image/svg+xml"),
        })
        self.assertEqual(r.status_code, 302, r.content.decode()[:2000])
        new = Program.objects.get(code="matin_de_grace")
        self.assertEqual(new.logo_mime, "image/svg+xml")
        self.assertEqual(new.color, "#0D9488")

        bad = c.post("/admin/planning/program/add/", {
            "name": "X", "code": "x", "channel": "V", "order": "5", "rhythm": "day", "weekday": "1",
            "color": "#000000", "logo_scale": "1",
            "logo_file": SimpleUploadedFile("x.svg", b"<svg><script>alert(1)</script></svg>", content_type="image/svg+xml"),
        })
        self.assertEqual(bad.status_code, 200)
        self.assertFalse(Program.objects.filter(code="x").exists())


class ThemeTests(_SignedIn):
    def test_theme_upsert_one_per_month_and_filter(self):
        t1 = str(uuid.uuid4())
        body = {"id": t1, "program": "prends_courage", "year": 2026, "month": 12, "title": " La grâce ", "description": ""}
        r = self.client.put(f"/v1/themes/{t1}", body, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["title"], "La grâce")
        self.assertEqual(r.json()["updated_by"], "ana@ltltv.com")
        # Un autre thème pour le même mois et la même émission remplace le premier.
        t2 = str(uuid.uuid4())
        self.client.put(f"/v1/themes/{t2}", {**body, "id": t2, "title": "L'espérance"}, format="json")
        # Autre émission, même mois : coexiste.
        t3 = str(uuid.uuid4())
        self.client.put(f"/v1/themes/{t3}", {**body, "id": t3, "program": "dans_les_profondeurs", "title": "Ruth"}, format="json")
        data = self.client.get("/v1/themes", {"year": "2026"}).json()["data"]
        self.assertEqual(sorted(d["title"] for d in data), ["L'espérance", "Ruth"])
        self.assertEqual(len(self.client.get("/v1/themes", {"year": "2027"}).json()["data"]), 0)
        self.assertEqual(self.client.delete(f"/v1/themes/{t2}").status_code, 204)
        self.assertEqual(len(self.client.get("/v1/themes").json()["data"]), 1)

    def test_theme_validation(self):
        t = str(uuid.uuid4())
        bad = [
            {"program": "inconnue", "year": 2026, "month": 1, "title": "X"},
            {"program": "prends_courage", "year": 2026, "month": 13, "title": "X"},
            {"program": "prends_courage", "year": 2026, "month": 1, "title": "  "},
        ]
        for b in bad:
            self.assertEqual(self.client.put(f"/v1/themes/{t}", b, format="json").status_code, 400, b)
        self.assertEqual(self.client.get("/admin/planning/monthlytheme/").status_code, 302)  # pas staff


class EventPeopleTasksTests(_SignedIn):
    def setUp(self):
        super().setUp()
        from .models import Department

        self.bob = User.objects.create_user("bob@ltltv.com", "bob@ltltv.com", "motdepasse-3", first_name="Bob")
        self.cleo = User.objects.create_user("cleo@ltltv.com", "cleo@ltltv.com", "motdepasse-4")
        self.tech = Department.objects.create(name="Technique")
        self.tech.members.add(self.cleo)
        self.speaker = Speaker.objects.create(name="Past. Kalala", email="kalala@example.com")

    def _event(self, eid, **extra):
        body = {
            "id": eid, "title": "Réunion de rentrée", "kind": "meeting", "start_date": "2026-12-02",
            "all_day": False, "start_time": "18:00", "end_time": "19:00",
            "link": "https://zoom.us/j/123456789", "status": "planned",
            "everyone": False, "department_ids": [self.tech.pk], "user_ids": [self.bob.pk],
            "speaker_ids": [str(self.speaker.id)],
            "guests": [{"name": "Partenaire X", "email": "x@partner.org"}, {"name": "Candidat Y"}],
            "tasks": [
                {"id": str(uuid.uuid4()), "title": "Préparer l'ordre du jour", "assignee_id": self.bob.pk,
                 "due_date": "2026-11-30", "status": "todo"},
            ],
        }
        body.update(extra)
        return self.client.put(f"/v1/events/{eid}", body, format="json")

    def test_people_tasks_and_notifications(self):
        from .models import Notification

        eid = str(uuid.uuid4())
        r = self._event(eid)
        self.assertEqual(r.status_code, 200, r.content)
        d = r.json()
        self.assertEqual(d["link"], "https://zoom.us/j/123456789")
        self.assertEqual(d["department_ids"], [self.tech.pk])
        self.assertEqual(d["user_ids"], [self.bob.pk])
        self.assertEqual(len(d["guests"]), 2)
        self.assertEqual(d["tasks"][0]["assignee_id"], self.bob.pk)
        # Bob : invité + tâche. Cléo (département) : rien tant que ce n'est pas confirmé.
        self.assertEqual(Notification.objects.filter(user=self.bob).count(), 2)
        self.assertEqual(Notification.objects.filter(user=self.cleo).count(), 0)

        # Tâche cochée : on retient qui et quand. Confirmation : Bob et Cléo sont prévenus.
        task = dict(d["tasks"][0], status="done")
        r = self._event(eid, tasks=[task], status="confirmed")
        t = r.json()["tasks"][0]
        self.assertEqual(t["done_by"], "ana@ltltv.com")
        self.assertIsNotNone(t["done_at"])
        self.assertTrue(Notification.objects.filter(user=self.cleo, text__startswith="Confirmé").exists())
        self.assertFalse(Notification.objects.filter(user=self.user).exists())  # pas soi-même

        # Retirer les invités et les tâches.
        r = self._event(eid, guests=[], tasks=[], user_ids=[], department_ids=[])
        self.assertEqual(r.json()["guests"], [])
        self.assertEqual(r.json()["tasks"], [])

        # La cloche de Bob.
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {DeviceToken.issue(self.bob)}")
        notes = self.client.get("/v1/notifications").json()["data"]
        self.assertTrue(all(not n["read"] for n in notes))
        self.client.post("/v1/notifications/read")
        self.assertTrue(all(n["read"] for n in self.client.get("/v1/notifications").json()["data"]))

    def test_link_without_scheme_is_completed_bad_link_rejected(self):
        r = self._event(str(uuid.uuid4()), link=" zoom.us/j/987 ")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["link"], "https://zoom.us/j/987")
        r = self._event(str(uuid.uuid4()), link="pas un lien")
        self.assertEqual(r.status_code, 400)

    def test_team_templates_and_emails_off(self):
        data = self.client.get("/v1/team").json()
        self.assertIn(self.bob.pk, [u["id"] for u in data["users"]])
        self.assertEqual(data["departments"][0]["member_ids"], [self.cleo.pk])
        self.assertEqual(len([t for t in data["task_templates"] if t["kind"] == "live"]), 5)
        self.assertFalse(data["emails_enabled"])  # pas de clé : désactivés, sans erreur

    def test_calendar_feed_and_event_ics(self):
        eid = str(uuid.uuid4())
        self._event(eid)
        links = self.client.get("/v1/auth/calendar").json()
        self.assertTrue(links["webcal_url"].startswith("webcal://"))
        from django.test import Client

        anon = Client()
        token_path = links["feed_url"].split("testserver")[1]
        # Ana n'est concernée par aucun événement : agenda vide. Bob (invité) le voit.
        self.assertNotIn("BEGIN:VEVENT", anon.get(token_path).content.decode())
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {DeviceToken.issue(self.bob)}")
        bob_feed = self.client.get("/v1/auth/calendar").json()["feed_url"].split("testserver")[1]
        body = anon.get(bob_feed).content.decode()
        self.assertIn("SUMMARY:Réunion de rentrée", body)
        self.assertIn("DTSTART:20261202T160000Z", body)  # 18:00 à Windhoek = 16:00 UTC
        one = anon.get(links["event_url_template"].replace("{id}", eid).split("testserver")[1])
        self.assertEqual(one["Content-Type"], "text/calendar; charset=utf-8")
        self.assertIn("URL:https://zoom.us/j/123456789", one.content.decode())
        self.assertEqual(anon.get("/calendar/00000000-0000-0000-0000-000000000000.ics").status_code, 404)

    def test_emails_on_create_and_confirm_only_when_configured(self):
        import os
        from unittest import mock

        with mock.patch("apps.planning.tasks.send_event_emails.apply_async") as thread:
            self._event(str(uuid.uuid4()))
            thread.assert_not_called()  # pas de clé : rien, sans erreur
        env = {"BREVO_API_KEY": "k", "EMAIL_FROM": "fkazadi44@gmail.com"}
        with mock.patch.dict(os.environ, env), mock.patch("apps.planning.tasks.send_event_emails.apply_async") as thread:
            eid = str(uuid.uuid4())
            self._event(eid, host_id=self.user.pk, objectives="Bilan de l'année\n- Plan 2027\n")  # pas encore confirmée
            payloads = thread.call_args.kwargs["args"][0]
            # Une par personne ; les orateurs ne comptent pas pour une réunion ; pas l'auteur (Ana, qui anime).
            self.assertEqual(sorted(p["to"][0]["email"] for p in payloads),
                             ["bob@ltltv.com", "cleo@ltltv.com", "x@partner.org"])
            bob = next(p for p in payloads if p["to"][0]["email"] == "bob@ltltv.com")
            self.assertIn("Bonjour Bob,", bob["htmlContent"])
            self.assertIn("un nouvel événement a été ajouté", bob["htmlContent"].lower())
            self.assertIn("la réunion « Réunion de rentrée » est prévue le mercredi 2 décembre 2026 à 18h",
                          bob["textContent"])
            self.assertIn("/static/ltl/email-icon.png", bob["htmlContent"])
            self.assertEqual(bob["attachment"][0]["name"], "invitation.ics")
            self.assertIn("<li style=\"margin:0 0 6px\">Plan 2027</li>", bob["htmlContent"])
            self.assertIn("Objectifs :\n- Bilan de l'année\n- Plan 2027", bob["textContent"])

            thread.reset_mock()
            self._event(eid, host_id=self.user.pk, title="Réunion de rentrée")  # simple modification
            thread.assert_not_called()
            self._event(eid, host_id=self.user.pk, status="confirmed")
            payloads = thread.call_args.kwargs["args"][0]
            self.assertTrue(payloads[0]["subject"].startswith("Réunion confirmée"))
            self.assertIn("est confirmée", payloads[0]["textContent"])

            # Live : orateurs et responsables de tâches, pas l'équipe.
            thread.reset_mock()
            self._event(str(uuid.uuid4()), kind="live", title="Live de Noël", status="confirmed")
            payloads = thread.call_args.kwargs["args"][0]
            self.assertEqual(sorted(p["to"][0]["email"] for p in payloads), ["bob@ltltv.com", "kalala@example.com"])
            self.assertIn("Le live « Live de Noël » est confirmé", payloads[0]["textContent"])

            # Autre : les personnes concernées, en plus des orateurs.
            thread.reset_mock()
            self._event(str(uuid.uuid4()), kind="other", title="Sortie d'équipe")
            payloads = thread.call_args.kwargs["args"][0]
            self.assertEqual(sorted(p["to"][0]["email"] for p in payloads),
                             ["bob@ltltv.com", "cleo@ltltv.com", "kalala@example.com", "x@partner.org"])
        with mock.patch.dict(os.environ, {**env, "EMAIL_ENABLED": "false"}), \
                mock.patch("apps.planning.tasks.send_event_emails.apply_async") as thread:
            self._event(str(uuid.uuid4()), status="confirmed")
            thread.assert_not_called()


class RightsTests(TestCase):
    """Droits par personne, responsables de département, réunions visibles, tâches personnelles."""

    def setUp(self):
        cache.clear()
        self.member = self._user("mia@ltltv.com")
        self.planner = self._user("paul@ltltv.com")
        MemberRights.objects.create(user=self.planner, programs_access="all", events=True, speakers=True)
        self.raf_only = self._user("rita@ltltv.com")
        rights = MemberRights.objects.create(user=self.raf_only, programs_access="some")
        rights.programs.add(Program.objects.get(code="rafraichissement"))
        self.head = self._user("hugo@ltltv.com")
        self.tech = Department.objects.create(name="Technique")
        self.com = Department.objects.create(name="Communication")
        self.tech.heads.add(self.head)
        self.tech.members.add(self.head, self.member)

    def _user(self, email):
        return User.objects.create_user(email, email, "motdepasse-9", first_name=email.split("@")[0].title())

    def _as(self, user):
        c = APIClient()
        c.credentials(HTTP_AUTHORIZATION=f"Bearer {DeviceToken.issue(user)}")
        return c

    def _meeting(self, client, **extra):
        eid = str(uuid.uuid4())
        body = {"title": "Point technique", "kind": "meeting", "start_date": "2026-12-02", **extra}
        return eid, client.put(f"/v1/events/{eid}", body, format="json")

    def test_me_returns_rights(self):
        r = self._as(self.raf_only).get("/v1/auth/me").json()["rights"]
        self.assertEqual(r["programs"], ["rafraichissement"])
        self.assertFalse(r["events"])
        self.assertTrue(r["planner"])
        r = self._as(self.member).get("/v1/auth/me").json()["rights"]
        self.assertEqual((r["programs"], r["events"], r["planner"]), ([], False, False))
        self.assertEqual(self._as(self.head).get("/v1/auth/me").json()["rights"]["head_of"], [self.tech.pk])

    def test_member_reads_but_cannot_change(self):
        c = self._as(self.member)
        self.assertEqual(c.get("/v1/broadcasts").status_code, 200)
        r = c.put(f"/v1/broadcasts/{uuid.uuid4()}", {"program": "prends_courage", "air_date": "2026-12-07"}, format="json")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["error"]["code"], "forbidden")
        self.assertEqual(c.post("/v1/speakers", {"name": "X", "color": "#112233"}, format="json").status_code, 403)
        self.assertEqual(self._meeting(c)[1].status_code, 403)

    def test_program_scope(self):
        c = self._as(self.raf_only)
        ok = c.put(f"/v1/broadcasts/{uuid.uuid4()}", {"program": "rafraichissement", "air_date": "2026-12-03"},
                   format="json")
        self.assertEqual(ok.status_code, 200, ok.content)
        no = c.put(f"/v1/broadcasts/{uuid.uuid4()}", {"program": "prends_courage", "air_date": "2026-12-07"},
                   format="json")
        self.assertEqual(no.status_code, 403)
        self.assertIn("Prends Courage", no.json()["error"]["message"])
        theme = {"program": "prends_courage", "year": 2026, "month": 12, "title": "La grâce"}
        self.assertEqual(c.put(f"/v1/themes/{uuid.uuid4()}", theme, format="json").status_code, 403)

    def test_head_creates_meetings_for_own_department_only(self):
        c = self._as(self.head)
        eid, r = self._meeting(c, department_ids=[self.tech.pk])
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(self._meeting(c, department_ids=[self.com.pk])[1].status_code, 403)
        self.assertEqual(self._meeting(c, everyone=True)[1].status_code, 403)
        self.assertEqual(self._meeting(c, kind="live")[1].status_code, 403)
        # Il modifie la réunion qu'il a créée, pas celles des autres.
        body = {"title": "Point technique (déplacé)", "kind": "meeting", "start_date": "2026-12-03",
                "department_ids": [self.tech.pk]}
        self.assertEqual(c.put(f"/v1/events/{eid}", body, format="json").status_code, 200)
        other, _ = self._meeting(self._as(self.planner), department_ids=[self.tech.pk])
        self.assertEqual(c.put(f"/v1/events/{other}", body, format="json").status_code, 403)

    def test_meetings_visible_to_concerned_people_and_planners(self):
        p = self._as(self.planner)
        tech_meeting, _ = self._meeting(p, title="Technique", department_ids=[self.tech.pk])
        com_meeting, _ = self._meeting(p, title="Communication", department_ids=[self.com.pk])
        live = str(uuid.uuid4())
        p.put(f"/v1/events/{live}", {"title": "Live", "kind": "live", "start_date": "2026-12-05"}, format="json")

        seen = {e["id"] for e in self._as(self.member).get("/v1/events").json()["data"]}
        self.assertEqual(seen, {tech_meeting, live})
        seen = {e["id"] for e in self._as(self.raf_only).get("/v1/events").json()["data"]}
        self.assertEqual(seen, {tech_meeting, com_meeting, live})
        # Une réunion invisible ne se modifie pas non plus.
        r = self._as(self.member).delete(f"/v1/events/{com_meeting}")
        self.assertEqual(r.status_code, 404)

    def test_member_ticks_own_task_only(self):
        p = self._as(self.planner)
        eid = str(uuid.uuid4())
        task_id = str(uuid.uuid4())
        body = {"title": "Live de Noël", "kind": "live", "start_date": "2026-12-24",
                "tasks": [{"id": task_id, "title": "Affiche", "assignee_id": self.member.pk}]}
        self.assertEqual(p.put(f"/v1/events/{eid}", body, format="json").status_code, 200)
        # Mia coche sa tâche ; ses autres changements (titre) sont ignorés.
        mine = {**body, "title": "Changé", "tasks": [{"id": task_id, "title": "Affiche", "status": "done",
                                                      "assignee_id": self.member.pk}]}
        r = self._as(self.member).put(f"/v1/events/{eid}", mine, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["title"], "Live de Noël")
        self.assertEqual(r.json()["tasks"][0]["status"], "done")
        self.assertEqual(r.json()["tasks"][0]["done_by"], "Mia")
        # Sans tâche à lui, Rita (droits sur une émission seulement) ne modifie pas l'événement.
        self.assertEqual(self._as(self.raf_only).put(f"/v1/events/{eid}", mine, format="json").status_code, 403)
        # Des tâches mal formées : 400, pas 500.
        for bad in (5, "x", ["x"]):
            r = self._as(self.member).put(f"/v1/events/{eid}", {**body, "tasks": bad}, format="json")
            self.assertEqual(r.status_code, 400, (bad, r.content))


class TrashHistoryTests(_SignedIn):
    def _broadcast(self, bid, **extra):
        body = {"program": "prends_courage", "air_date": "2026-12-07", "theme": "La grâce", **extra}
        return self.client.put(f"/v1/broadcasts/{bid}", body, format="json")

    def test_delete_goes_to_trash_and_restores(self):
        bid = str(uuid.uuid4())
        self._broadcast(bid)
        self.assertEqual(self.client.delete(f"/v1/broadcasts/{bid}").status_code, 204)
        self.assertEqual(self.client.get("/v1/broadcasts").json()["data"], [])
        trash = self.client.get("/v1/trash").json()["data"]
        self.assertEqual([t["id"] for t in trash], [bid])
        self.assertEqual(trash[0]["deleted_by"], "ana@ltltv.com")
        # Le créneau est libre : une autre diffusion peut le prendre…
        other = str(uuid.uuid4())
        self.assertEqual(self._broadcast(other, theme="Autre").status_code, 200)
        r = self.client.post(f"/v1/trash/broadcast/{bid}/restore")
        self.assertEqual(r.status_code, 409)
        # … et une fois libéré, on restaure.
        self.client.delete(f"/v1/broadcasts/{other}")
        r = self.client.post(f"/v1/trash/broadcast/{bid}/restore")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual([b["id"] for b in self.client.get("/v1/broadcasts").json()["data"]], [bid])

    def test_trash_is_emptied_after_30_days(self):
        from datetime import timedelta

        from django.utils import timezone

        bid = str(uuid.uuid4())
        self._broadcast(bid)
        self.client.delete(f"/v1/broadcasts/{bid}")
        Broadcast.all_objects.filter(pk=bid).update(deleted_at=timezone.now() - timedelta(days=31))
        self.assertEqual(self.client.get("/v1/trash").json()["data"], [])
        self.assertFalse(Broadcast.all_objects.filter(pk=bid).exists())

    def test_history_records_who_changed_what(self):
        bid = str(uuid.uuid4())
        self._broadcast(bid)
        self._broadcast(bid, theme="La paix", status="confirmed")
        self._broadcast(bid, theme="La paix", status="confirmed")  # rien de nouveau : pas de ligne
        rows = self.client.get(f"/v1/activity?kind=broadcast&id={bid}").json()["data"]
        self.assertEqual([r["action"] for r in rows], ["updated", "created"])
        changes = {c["field"]: (c["old"], c["new"]) for c in rows[0]["changes"]}
        self.assertEqual(changes["Thème"], ("La grâce", "La paix"))
        self.assertEqual(changes["Statut"], ("Idée", "Confirmé"))
        self.assertEqual(rows[0]["user"], "ana@ltltv.com")

    def test_live_attached_to_mes_vacances(self):
        vac, live = str(uuid.uuid4()), str(uuid.uuid4())
        self.client.put(f"/v1/events/{vac}", {"title": "Été", "kind": "vacation", "start_date": "2026-12-14",
                                              "end_date": "2027-01-08"}, format="json")
        r = self.client.put(f"/v1/events/{live}", {"title": "Live 1", "kind": "live", "start_date": "2026-12-18",
                                                   "parent_id": vac}, format="json")
        self.assertEqual(r.json()["parent_id"], vac)
        # Facultatif : on peut le détacher, et seul un live se rattache.
        r = self.client.put(f"/v1/events/{live}", {"title": "Live 1", "kind": "meeting", "start_date": "2026-12-18",
                                                   "parent_id": vac}, format="json")
        self.assertIsNone(r.json()["parent_id"])

    def test_mes_vacances_emails_its_speakers(self):
        import os
        from unittest import mock

        Speaker.objects.create(name="Past. Kalala", email="kalala@example.com")
        speaker_id = str(Speaker.objects.get(name="Past. Kalala").pk)
        env = {"BREVO_API_KEY": "k", "EMAIL_FROM": "fkazadi44@gmail.com"}
        with mock.patch.dict(os.environ, env), mock.patch("apps.planning.tasks.send_event_emails.apply_async") as thread:
            self.client.put(f"/v1/events/{uuid.uuid4()}", {
                "title": "Été", "kind": "vacation", "start_date": "2026-12-14", "end_date": "2027-01-08",
                "speaker_ids": [speaker_id]}, format="json")
            payloads = thread.call_args.kwargs["args"][0]
            self.assertEqual([p["to"][0]["email"] for p in payloads], ["kalala@example.com"])
            self.assertIn("la période Mes vacances « Été » est prévue du", payloads[0]["textContent"])


class BroadcastNameTests(TestCase):
    """Une diffusion s'affiche avec le nom de son émission (admin, historique)."""

    def test_str_uses_the_program_name_or_its_code(self):
        import datetime
        Program.objects.create(code="raf", name="Rafraîchissement")
        day = datetime.date(2026, 12, 23)
        self.assertEqual(str(Broadcast.objects.create(program="raf", air_date=day)), "Rafraîchissement · 23/12/2026")
        self.assertEqual(str(Broadcast.objects.create(program="ancienne", air_date=day)), "ancienne · 23/12/2026")

    def test_admin_can_open_save_and_delete_a_broadcast(self):
        import datetime
        from django.test import Client
        Program.objects.create(code="raf", name="Rafraîchissement")
        b = Broadcast.objects.create(program="raf", air_date=datetime.date(2026, 12, 23))
        root = User.objects.create_superuser(username="root", email="root@ltltv.com", password="x")
        client = Client()
        client.force_login(root)
        url = f"/admin/planning/broadcast/{b.pk}/"
        self.assertEqual(client.get(url + "change/").status_code, 200)
        self.assertEqual(client.get(url + "delete/").status_code, 200)
        response = client.post(url + "delete/", {"post": "yes"})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Broadcast.objects.filter(pk=b.pk).exists())
