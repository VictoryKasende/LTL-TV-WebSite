"""Modèle de préparation d'un live (modifiable dans l'admin : Modèles de tâches)."""

from django.db import migrations

LIVE = [
    ("Préparer l'affiche", -14, 1),
    ("Annoncer sur les réseaux", -7, 2),
    ("Test technique (son, image, connexion)", -3, 3),
    ("Répétition", -1, 4),
    ("Publier le replay", 1, 5),
]


def seed(apps, schema_editor):
    TaskTemplate = apps.get_model("planning", "TaskTemplate")
    if TaskTemplate.objects.exists():
        return
    TaskTemplate.objects.bulk_create(
        [TaskTemplate(kind="live", title=t, days_offset=d, order=o) for t, d, o in LIVE]
    )


class Migration(migrations.Migration):
    dependencies = [("planning", "0006_event_people_tasks_calendar")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
