"""Crée le compte administrateur au déploiement (l'offre gratuite de Render n'a pas de console).

Lit ADMIN_EMAIL et ADMIN_PASSWORD. Ne fait rien si le compte existe déjà :
changer ADMIN_PASSWORD plus tard ne modifie pas le mot de passe.
"""

import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Crée le compte administrateur à partir de ADMIN_EMAIL / ADMIN_PASSWORD."

    def handle(self, *args, **options):
        email = os.environ.get("ADMIN_EMAIL", "").strip()
        password = os.environ.get("ADMIN_PASSWORD", "")
        if not email or not password:
            self.stdout.write("ADMIN_EMAIL ou ADMIN_PASSWORD absent : aucun administrateur créé.")
            return
        User = get_user_model()
        if User.objects.filter(email__iexact=email).exists():
            self.stdout.write(f"L'administrateur {email} existe déjà.")
            return
        User.objects.create_superuser(username=email, email=email, password=password)
        self.stdout.write(self.style.SUCCESS(f"Administrateur {email} créé."))
