"""Envoie les rappels automatiques du jour (même chose que l'appel horaire de GitHub Actions)."""

from django.core.management.base import BaseCommand

from apps.planning.reminders import run_due


class Command(BaseCommand):
    help = "Envoie les rappels automatiques du jour. --force : sans attendre l'heure choisie."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true")

    def handle(self, *args, **options):
        self.stdout.write(str(run_due(force=options["force"])))
