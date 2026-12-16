"""Crée les trois émissions de départ (avec leurs logos), pour que rien ne change au déploiement."""

from pathlib import Path

from django.db import migrations

SEED = Path(__file__).resolve().parent.parent / "seed"

PROGRAMS = [
    {
        "code": "rafraichissement", "name": "Rafraîchissement", "short_name": "Rafraîchissement",
        "channel": "WhatsApp", "rhythm": "week", "weekday": 1, "color": "#3D53EA",
        "logo_file": "raf_white.png", "logo_scale": 1.9, "monthly_theme": False, "order": 1,
    },
    {
        "code": "prends_courage", "name": "Prends Courage", "short_name": "Prends Courage",
        "channel": "Vidéo", "rhythm": "day", "weekday": 1, "color": "#212870",
        "logo_file": "p_courage_white.png", "logo_scale": 1.15, "monthly_theme": True, "order": 2,
    },
    {
        "code": "dans_les_profondeurs", "name": "Dans les Profondeurs", "short_name": "Profondeurs",
        "channel": "Vidéo", "rhythm": "day", "weekday": 4, "color": "#E85521",
        "logo_file": "dans_les_profondeurs_white.png", "logo_scale": 0.8, "monthly_theme": True, "order": 3,
    },
]


def seed(apps, schema_editor):
    Program = apps.get_model("planning", "Program")
    for data in PROGRAMS:
        data = dict(data)
        logo_file = data.pop("logo_file")
        if Program.objects.filter(code=data["code"]).exists():
            continue
        path = SEED / logo_file
        logo = path.read_bytes() if path.exists() else None
        Program.objects.create(**data, logo=logo, logo_mime="image/png" if logo else "", logo_tint_white=True)


class Migration(migrations.Migration):
    dependencies = [("planning", "0003_programs_and_departments")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
