"""Historique (qui a fait quoi) et corbeille (30 jours pour restaurer)."""

from datetime import timedelta

from django.utils import timezone

from .models import TRASH_DAYS, Activity, Broadcast, Event, MonthlyTheme, Production, Program, Speaker, Task

MONTHS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]
MONTHS_LONG = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
               "novembre", "décembre"]
DAYS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]


def user_name(user):
    if user is None:
        return ""
    return user.get_full_name() or user.email or user.username


def _day(d):
    return f"{DAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]} {d.year}" if d else ""


def _program_name(code):
    p = Program.objects.filter(code=code).first()
    return p.name if p else code


def _short(text, n=140):
    text = (text or "").strip().replace("\n", " ")
    return text if len(text) <= n else text[: n - 1] + "…"


# --- Ce qu'on montre de chaque élément ---


def label(obj):
    if isinstance(obj, Broadcast):
        return f"{_program_name(obj.program)} · {_day(obj.air_date)}"
    if isinstance(obj, Event):
        return f"{obj.get_kind_display()} « {obj.title} » · {_day(obj.start_date)}"
    if isinstance(obj, MonthlyTheme):
        return f"Thème de {_program_name(obj.program)} · {MONTHS_LONG[obj.month - 1]} {obj.year}"
    if isinstance(obj, Speaker):
        return f"Orateur {obj.name}"
    if isinstance(obj, Production):
        return f"{obj.get_format_display()} « {obj.title} » · {_day(obj.release_date)}"
    return str(obj)


def kind_of(obj):
    return {Broadcast: "broadcast", Event: "event", MonthlyTheme: "theme", Speaker: "speaker",
            Production: "production"}[type(obj)]


def snapshot(obj):
    """Les champs lisibles d'un élément, pour comparer avant et après."""
    if obj is None:
        return {}
    if isinstance(obj, Broadcast):
        return {
            "Émission": _program_name(obj.program),
            "Date": _day(obj.air_date),
            "Orateur": obj.speaker.name if obj.speaker_id else "",
            "Thème": obj.theme,
            "Synopsis": _short(obj.synopsis),
            "Statut": obj.get_status_display(),
            "Tâches": " · ".join(
                f"{t.title} ({'fait' if t.done else 'à faire'}" + (f", {user_name(t.assignee)}" if t.assignee_id else "")
                + ")" for t in obj.tasks.all()
            ),
        }
    if isinstance(obj, MonthlyTheme):
        return {"Thème": obj.title, "Description": _short(obj.description)}
    if isinstance(obj, Production):
        return production_snapshot(obj)
    if isinstance(obj, Speaker):
        return {"Nom": obj.name, "Spécialité": obj.specialty, "E-mail": obj.email}
    if isinstance(obj, Event):
        when = _day(obj.start_date)
        if obj.end_date and obj.end_date != obj.start_date:
            when = f"du {_day(obj.start_date)} au {_day(obj.end_date)}"
        hours = ""
        if not obj.all_day and obj.start_time:
            hours = f"{obj.start_time:%H:%M}" + (f" – {obj.end_time:%H:%M}" if obj.end_time else "")
        people = []
        if obj.everyone:
            people.append("toute l'équipe")
        people += [d.name for d in obj.departments.all()]
        people += [user_name(u) for u in obj.users.all()]
        people += [g.name for g in obj.guests.all()]
        tasks = {
            t.title: f"{t.title} ({t.get_status_display().lower()}"
            + (f", {user_name(t.assignee)}" if t.assignee_id else "") + ")"
            for t in obj.tasks.all()
        }
        return {
            "Titre": obj.title,
            "Type": obj.get_kind_display(),
            "Date": when,
            "Heure": hours,
            "Lieu": obj.location,
            "Lien": obj.link,
            "Statut": obj.get_status_display(),
            "Orateurs": ", ".join(s.name for s in obj.speakers.all()),
            "Animée par": user_name(obj.host),
            "Objectifs": _short(obj.objectives.replace("\n", " · ")),
            "Personnes concernées": ", ".join(people),
            "Fait partie de": obj.parent.title if obj.parent_id and obj.parent else "",
            "Tâches": " · ".join(tasks[k] for k in sorted(tasks)),
            "Modérateurs": ", ".join(user_name(u) for u in obj.moderators.all()),
            "Sessions": " · ".join(
                (f"{x.start_time:%H:%M} " if x.start_time else "") + x.title for x in obj.sessions.all()
            ),
            "Répétition": "oui" if obj.series_id else "",
            "Notes": _short(obj.notes),
        }
    return {}


PLATFORM_NAMES = {"instagram": "Instagram", "tiktok": "TikTok", "youtube": "YouTube",
                  "youtubePost": "YouTube Post", "whatsapp": "chaîne WhatsApp"}


def production_snapshot(obj):
    sessions = obj.sessions if isinstance(obj.sessions, list) else []
    return {
        "Titre": obj.title,
        "Émission": _program_name(obj.program) if obj.program else "Autres contenus",
        "Format": obj.get_format_display(),
        "Orateur": obj.speaker,
        "Statut": obj.get_status_display(),
        "Publication": _day(obj.release_date),
        "Tournage": _day(obj.filming_date),
        "Montage": _day(obj.editing_date),
        "Heure": f"{obj.time:%H:%M}" if obj.time else "",
        "Plateformes": ", ".join(PLATFORM_NAMES.get(c, c) for c in obj.channels or []),
        "Invités": ", ".join(obj.guests or []),
        "Modérateurs": obj.moderators,
        "Séances": " · ".join(
            f"{s.get('date', '')} {s.get('time') or ''} {s.get('title', '')}".replace("  ", " ").strip()
            for s in sessions if isinstance(s, dict)
        ),
        "Description": _short(obj.synopsis),
        "Notes": _short(obj.notes),
        "Lien vidéo": obj.video_url,
        "Lien du dossier": obj.folder_url,
        "Répétition": "oui" if obj.series_id else "",
        "Tâches": " · ".join(
            f"{t.title} ({'fait' if t.done else 'à faire'}" + (f", {user_name(t.assignee)}" if t.assignee_id else "")
            + ")" for t in obj.tasks.all()
        ),
    }


def diff(before, after):
    return [
        {"field": k, "old": before.get(k, ""), "new": after.get(k, "")}
        for k in after
        if (before.get(k) or "") != (after.get(k) or "")
    ]


def log(user, action, obj, before=None, after=None):
    """Enregistre une action. Une modification sans changement visible n'est pas notée."""
    changes = []
    if action == Activity.Action.UPDATED:
        changes = diff(before or {}, after if after is not None else snapshot(obj))
        if not changes:
            return None
    return Activity.objects.create(
        user=user if user and user.is_authenticated else None,
        user_name=user_name(user) if user and user.is_authenticated else "",
        action=action,
        kind=kind_of(obj),
        object_id=str(obj.pk),
        label=label(obj)[:300],
        changes=changes,
        meeting=isinstance(obj, Event) and obj.kind == "meeting",
    )


def as_dict(activity):
    return {
        "id": activity.pk,
        "at": activity.created_at.isoformat(),
        "user": activity.user_name,
        "user_id": activity.user_id,
        "action": activity.action,
        "kind": activity.kind,
        "object_id": activity.object_id,
        "label": activity.label,
        "changes": activity.changes,
    }


# --- Corbeille ---


def trash(obj, user):
    """Met l'élément dans la corbeille (il disparaît du planning, on peut le restaurer)."""
    obj.deleted_at = timezone.now()
    obj.deleted_by = user if user and user.is_authenticated else None
    fields = ["deleted_at", "deleted_by"]
    if isinstance(obj, Speaker):
        obj.archived = True
        fields.append("archived")
    obj.save(update_fields=fields + ["updated_at"])
    log(user, Activity.Action.DELETED, obj)


def purge():
    """Vide la corbeille de ce qui y est depuis plus de 30 jours, et l'historique de plus d'un an."""
    limit = timezone.now() - timedelta(days=TRASH_DAYS)
    for model in (Broadcast, Event, MonthlyTheme, Task, Production):
        model.all_objects.filter(deleted_at__lt=limit).delete()
    # Un orateur reste archivé (ses anciennes diffusions gardent son nom) : il sort seulement de la corbeille.
    if Speaker.objects.filter(deleted_at__lt=limit).update(deleted_at=None, deleted_by=None):
        from . import sync
        sync.bump("speakers")
    Activity.objects.filter(created_at__lt=timezone.now() - timedelta(days=365)).delete()


def purge_date(obj):
    return obj.deleted_at + timedelta(days=TRASH_DAYS)
