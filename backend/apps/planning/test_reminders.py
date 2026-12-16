import os
import uuid
from datetime import datetime, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from apps.planning.models import DeviceToken
from rest_framework.test import APIClient

from .models import Activity, Broadcast, EmailTemplate, Event, EventTask, MemberRights, ReminderSettings, Speaker
from .reminders import WINDHOEK, run_due

User = get_user_model()
ENV = {"BREVO_API_KEY": "k", "EMAIL_FROM": "fkazadi44@gmail.com", "REMINDERS_SECRET": "s3cret"}


class ReminderTests(TestCase):
    def setUp(self):
        cache.clear()
        self.now = datetime(2026, 12, 1, 9, 0, tzinfo=WINDHOEK)
        self.today = self.now.date()
        self.speaker = Speaker.objects.create(name="Past. Kalala", email="kalala@example.com")
        self.planner = User.objects.create_user("paul@ltltv.com", "paul@ltltv.com", "motdepasse-9", first_name="Paul")
        MemberRights.objects.create(user=self.planner, programs_access="all", events=True, speakers=True)
        self.member = User.objects.create_user("mia@ltltv.com", "mia@ltltv.com", "motdepasse-9", first_name="Mia")
        # L'automatique est éteint par défaut (prochaine version) : on l'allume pour le tester.
        ReminderSettings.objects.update_or_create(pk=1, defaults={"enabled": True})

    def _client(self, user):
        c = APIClient()
        c.credentials(HTTP_AUTHORIZATION=f"Bearer {DeviceToken.issue(user)}")
        return c

    def _broadcast(self, days, **extra):
        return Broadcast.objects.create(program="prends_courage", air_date=self.today + timedelta(days=days),
                                        speaker=self.speaker, theme="La grâce", **extra)

    def test_speaker_reminded_7_days_before_and_only_once(self):
        self._broadcast(7)
        with mock.patch.dict(os.environ, ENV), mock.patch("apps.planning.emails._send", return_value=True) as send:
            self.assertEqual(run_due(self.now), {"sent": 1})
            payload = send.call_args.args[0]
            self.assertEqual(payload["to"][0]["email"], "kalala@example.com")
            self.assertEqual(payload["subject"], "Rappel · Prends Courage dans 7 jours")
            self.assertIn("Bonjour Past. Kalala,", payload["textContent"])
            self.assertIn("Thème : « La grâce »", payload["textContent"])
            self.assertIn("/static/ltl/email-icon.png", payload["htmlContent"])
            # Appelé à nouveau dans la journée : rien ne repart.
            self.assertEqual(run_due(self.now), {"sent": 0})
        row = Activity.objects.get(action="reminded")
        self.assertEqual(row.user_name, "Rappel automatique")
        self.assertEqual(row.changes[0]["new"], "Past. Kalala")

    def test_nothing_before_the_chosen_hour_and_hour_is_editable(self):
        self._broadcast(1)
        early = self.now.replace(hour=7)
        with mock.patch.dict(os.environ, ENV), mock.patch("apps.planning.emails._send", return_value=True):
            self.assertEqual(run_due(early)["skipped"], "too_early")
            settings = ReminderSettings.get()
            settings.send_hour = 6
            settings.save()
            self.assertEqual(run_due(early), {"sent": 1})

    def test_admin_template_is_used(self):
        self._broadcast(1)
        EmailTemplate.objects.filter(key="speaker").update(subject="Rappel {émission}",
                                                           body="Cher {prenom}, on compte sur vous {quand}.")
        with mock.patch.dict(os.environ, ENV), mock.patch("apps.planning.emails._send", return_value=True) as send:
            run_due(self.now)
            payload = send.call_args.args[0]
            self.assertEqual(payload["subject"], "Rappel Prends Courage")
            self.assertEqual(payload["textContent"], "Cher Past. Kalala, on compte sur vous demain.")

    def test_late_task_and_event_reminders(self):
        event = Event.objects.create(title="Live de Noël", kind="live", start_date=self.today + timedelta(days=1),
                                     end_date=self.today + timedelta(days=1))
        event.speakers.add(self.speaker)
        EventTask.objects.create(event=event, title="Affiche", assignee=self.member,
                                 due_date=self.today - timedelta(days=1))
        EventTask.objects.create(event=event, title="Déjà faite", assignee=self.member, status="done",
                                 due_date=self.today - timedelta(days=1))
        with mock.patch.dict(os.environ, ENV), mock.patch("apps.planning.emails._send", return_value=True) as send:
            run_due(self.now)
            sent = {(p.args[0]["to"][0]["email"], p.args[0]["subject"]) for p in send.call_args_list}
        self.assertIn(("kalala@example.com", "Rappel · Live de Noël demain"), sent)
        self.assertIn(("mia@ltltv.com", "Tâche à faire · Affiche"), sent)
        self.assertNotIn(("mia@ltltv.com", "Tâche à faire · Déjà faite"), sent)

    def test_cron_endpoint_needs_the_secret(self):
        c = APIClient()
        with mock.patch.dict(os.environ, ENV), mock.patch("apps.planning.emails._send", return_value=True):
            self.assertEqual(c.post("/v1/cron/reminders").status_code, 403)
            r = c.post("/v1/cron/reminders", HTTP_X_CRON_SECRET="s3cret")
            self.assertEqual(r.status_code, 200, r.content)
            self.assertIn("sent", r.json())

    def test_manual_reminder_draft_and_send(self):
        from .reminders import local_today

        self.today = local_today()
        b = self._broadcast(3)
        url = f"/v1/reminders/draft?kind=broadcast&id={b.pk}"
        self.assertEqual(self._client(self.member).get(url).status_code, 403)
        with mock.patch.dict(os.environ, ENV), mock.patch("apps.planning.emails._send", return_value=True) as send:
            d = self._client(self.planner).get(url).json()
            self.assertEqual(d["subject"], "Rappel · Prends Courage dans 3 jours")
            self.assertTrue(d["body"].startswith("Bonjour {prénom},"))
            self.assertEqual(d["recipients"], [{"email": "kalala@example.com", "name": "Past. Kalala"}])
            r = self._client(self.planner).post("/v1/reminders/send", {
                "kind": "broadcast", "id": str(b.pk), "subject": "Petit mot",
                "body": "Bonjour {prénom},\n\nMerci d'avance !", "recipients": ["kalala@example.com"],
            }, format="json")
            self.assertEqual(r.json(), {"sent": 1, "total": 1})
            self.assertEqual(send.call_args.args[0]["textContent"], "Bonjour Past. Kalala,\n\nMerci d'avance !")
        rows = self._client(self.planner).get(f"/v1/activity?kind=broadcast&id={b.pk}").json()["data"]
        self.assertEqual(rows[0]["action"], "reminded")
        self.assertEqual(rows[0]["user"], "Paul")

    def test_admin_pages_open_with_preview(self):
        boss = User.objects.create_superuser("boss@ltltv.com", "boss@ltltv.com", "motdepasse-2")
        self.client.force_login(boss)
        tpl = EmailTemplate.objects.get(key="speaker")
        html = self.client.get(f"/admin/planning/emailtemplate/{tpl.pk}/change/").content.decode()
        self.assertIn("Aperçu", html)
        self.assertIn("Past. Kalala", html)
        for url in ("/admin/planning/reminderrule/", "/admin/planning/sentreminder/",
                    "/admin/planning/emailtemplate/", "/admin/planning/remindersettings/"):
            self.assertIn(self.client.get(url, follow=True).status_code, (200,), url)
