"""Compteurs de changements pour la synchronisation des apps.

Chaque enregistrement ou suppression d'une donnée affichée dans l'app augmente le
compteur de sa liste. Les apps ne retéléchargent que les listes dont le compteur a changé.
Les écritures groupées (bulk_create, update) ne passent pas par les signaux : elles
appellent `bump(...)` elles-mêmes.
"""

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import F
from django.db.models.signals import m2m_changed, post_delete, post_save

from . import models as m

COLLECTIONS = ("speakers", "broadcasts", "events", "programs", "themes", "team", "notifications", "tasks", "productions")

# Ce qui change → les listes à retélécharger. Les droits et départements changent
# aussi les réunions visibles : ils touchent « events ».
WATCHED = {
    m.Speaker: ("speakers", "broadcasts", "events"),
    m.Broadcast: ("broadcasts",),
    m.BroadcastTask: ("broadcasts",),
    m.Event: ("events",),
    m.EventTask: ("events",),
    m.EventGuest: ("events",),
    m.LiveSession: ("events",),
    m.MonthlyTheme: ("themes",),
    m.Program: ("programs",),
    m.Department: ("team", "events"),
    m.MemberRights: ("team", "events"),
    m.Notification: ("notifications",),
    m.Task: ("tasks",),
    m.Production: ("productions",),
    m.ProductionTask: ("productions",),
}


def bump(*names):
    """Augmente les compteurs, une fois la transaction enregistrée."""
    def run():
        for name in names:
            if not m.SyncVersion.objects.filter(name=name).update(version=F("version") + 1):
                m.SyncVersion.objects.get_or_create(name=name, defaults={"version": 1})
    transaction.on_commit(run)


def versions():
    found = dict(m.SyncVersion.objects.values_list("name", "version"))
    return {name: found.get(name, 0) for name in COLLECTIONS}


def _handler(names):
    def handle(sender, **kwargs):
        if kwargs.get("raw"):  # chargement de données (fixtures)
            return
        bump(*names)
    return handle


def connect():
    for model, names in WATCHED.items():
        h = _handler(names)
        post_save.connect(h, sender=model, weak=False, dispatch_uid=f"sync-save-{model.__name__}")
        post_delete.connect(h, sender=model, weak=False, dispatch_uid=f"sync-del-{model.__name__}")
        for field in model._meta.many_to_many:
            m2m_changed.connect(h, sender=field.remote_field.through, weak=False,
                                dispatch_uid=f"sync-m2m-{model.__name__}-{field.name}")
    # Les membres (noms, e-mails, comptes désactivés) : l'équipe et ce qui affiche des noms.
    h = _handler(("team", "events", "broadcasts", "productions"))
    User = get_user_model()
    post_save.connect(h, sender=User, weak=False, dispatch_uid="sync-save-user")
    post_delete.connect(h, sender=User, weak=False, dispatch_uid="sync-del-user")
