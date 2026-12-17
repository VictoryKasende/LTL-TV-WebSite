from django.core.management.base import BaseCommand

from apps.planning.emails import is_enabled, send_test


class Command(BaseCommand):
    help = "Envoie un e-mail de test (vérifie la configuration Brevo)."

    def add_arguments(self, parser):
        parser.add_argument("to")

    def handle(self, *args, to, **options):
        if not is_enabled():
            self.stdout.write("E-mails désactivés : EMAIL_FROM ou le mot de passe SMTP (EMAIL_HOST_PASSWORD) manque, ou EMAIL_ENABLED=false.")
            return
        if not send_test(to):
            self.stderr.write(f"Échec de l'envoi à {to} : voir les journaux du serveur.")
            return
        self.stdout.write(self.style.SUCCESS(f"E-mail de test envoyé à {to}."))
