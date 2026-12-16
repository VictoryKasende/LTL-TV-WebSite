"""Vide la corbeille de ce qui y est depuis plus de 30 jours (lancé à chaque déploiement)."""

from django.core.management.base import BaseCommand

from apps.planning.history import purge


class Command(BaseCommand):
    help = "Supprime définitivement les éléments mis dans la corbeille il y a plus de 30 jours."

    def handle(self, *args, **options):
        purge()
        self.stdout.write("Corbeille vidée des éléments de plus de 30 jours.")
