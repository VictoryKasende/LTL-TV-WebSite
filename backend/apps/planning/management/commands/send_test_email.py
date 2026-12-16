from django.core.management.base import BaseCommand

from apps.planning.emails import is_enabled, send_test


class Command(BaseCommand):
    help = "Envoie un e-mail de test (vérifie la configuration Brevo)."

    def add_arguments(self, parser):
        parser.add_argument("to")

    def handle(self, *args, to, **options):
        if not is_enabled():
            self.stdout.write("E-mails désactivés : BREVO_API_KEY et EMAIL_FROM ne sont pas configurés.")
            return
        send_test(to)
        self.stdout.write(self.style.SUCCESS(f"E-mail de test envoyé à {to}."))
