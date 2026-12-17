"""Envoi par le SMTP du site (Hostinger) et file Celery : ajouts propres à ltltv.com."""

import base64
import os
from unittest import mock

from django.core import mail
from django.test import TestCase, override_settings

from . import emails, tasks

ENV = {"EMAIL_FROM": "info@ltltv.com", "EMAIL_ENABLED": "true"}
ICS = "BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n"


def payload(email="bob@ltltv.com", name="Bob Mbuyi"):
    return {
        "sender": {"name": "LTL Plan", "email": "info@ltltv.com"},
        "to": [{"email": email, "name": name}],
        "subject": "Nouvel événement : Réunion de rentrée",
        "htmlContent": "<p>Bonjour Bob,</p>",
        "textContent": "Bonjour Bob,",
        "attachment": [{"name": "invitation.ics", "content": base64.b64encode(ICS.encode()).decode()}],
    }


class SmtpSendingTests(TestCase):
    def test_payload_becomes_a_complete_email(self):
        self.assertTrue(emails._send(payload()))
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertEqual(msg.from_email, "LTL Plan <info@ltltv.com>")
        self.assertEqual(msg.to, ["Bob Mbuyi <bob@ltltv.com>"])
        self.assertEqual(msg.subject, "Nouvel événement : Réunion de rentrée")
        self.assertEqual(msg.body, "Bonjour Bob,")
        self.assertEqual(msg.alternatives, [("<p>Bonjour Bob,</p>", "text/html")])
        name, content, kind = msg.attachments[0]
        self.assertEqual((name, kind), ("invitation.ics", "text/calendar"))
        self.assertIn("BEGIN:VCALENDAR", content)

    def test_html_only_email_gets_a_text_version(self):
        p = payload()
        del p["textContent"], p["attachment"]
        self.assertTrue(emails._send(p))
        self.assertEqual(mail.outbox[0].body, "Bonjour Bob,")

    def test_failure_returns_false_without_error(self):
        with mock.patch("django.core.mail.EmailMultiAlternatives.send", side_effect=OSError("SMTP injoignable")):
            self.assertFalse(emails._send(payload()))

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend", EMAIL_HOST_PASSWORD="")
    def test_disabled_without_smtp_password(self):
        with mock.patch.dict(os.environ, ENV):
            self.assertFalse(emails.is_enabled())
            self.assertFalse(emails.send_test("x@ltltv.com"))

    def test_enabled_with_sender_and_off_switch(self):
        with mock.patch.dict(os.environ, ENV):
            self.assertTrue(emails.is_enabled())
        with mock.patch.dict(os.environ, {**ENV, "EMAIL_ENABLED": "false"}):
            self.assertFalse(emails.is_enabled())


class QueueTests(TestCase):
    def test_only_the_failed_email_is_retried(self):
        ok, ko = payload(), payload("cleo@ltltv.com", "Cléo")
        sent = {"bob@ltltv.com": True, "cleo@ltltv.com": False}
        with mock.patch.object(emails, "_send", side_effect=lambda p: sent[p["to"][0]["email"]]), \
                mock.patch.object(tasks.send_email, "apply_async") as retry:
            tasks.send_event_emails([ok, ko])
        retry.assert_called_once_with(args=(ko,), countdown=tasks.RETRY_DELAYS[0])

    def test_retry_gives_up_after_the_last_delay(self):
        with mock.patch.object(emails, "_send", return_value=False) as send:
            # Exécution directe, comme au dernier essai : pas d'erreur, l'échec est seulement journalisé.
            tasks.send_email.apply(args=(payload(),), retries=len(tasks.RETRY_DELAYS) - 1).get()
        send.assert_called_once()

    def test_unreachable_queue_does_not_block_the_event(self):
        event = mock.Mock(status="planned")
        with mock.patch.dict(os.environ, ENV), \
                mock.patch.object(emails, "build_payloads", return_value=[payload()]), \
                mock.patch.object(tasks.send_event_emails, "apply_async", side_effect=ConnectionError):
            self.assertEqual(emails.send_event_email(event, "created"), 0)
