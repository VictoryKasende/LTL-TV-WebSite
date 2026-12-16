"""Rappels par e-mail : automatiques (règles de l'admin) ou envoyés à la main depuis l'app.

Le texte vient d'un modèle modifiable dans l'admin ({prénom}, {date}…). Sous le texte,
l'e-mail montre une carte avec les détails (même style que les autres e-mails de LTL Plan).
"""

import os
import re
from datetime import datetime, timedelta
from html import escape
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.auth import get_user_model

from . import emails
from .history import label as item_label
from .models import (
    Activity,
    Broadcast,
    EmailTemplate,
    Event,
    EventStatus,
    EventTask,
    Program,
    ReminderRule,
    ReminderSettings,
    SentReminder,
    Speaker,
    TaskStatus,
)

User = get_user_model()
WINDHOEK = ZoneInfo("Africa/Windhoek")

# Les variables de chaque modèle (affichées dans l'admin).
VARIABLES = {
    "speaker": ["prénom", "orateur", "émission", "date", "quand", "thème"],
    "event": ["prénom", "titre", "type", "date", "heure", "quand", "lieu", "lien"],
    "task": ["prénom", "tâche", "événement", "échéance", "quand"],
}
# Une variable tapée sans accent marche aussi ({prenom}, {theme}…).
_ALIASES = {"prenom": "prénom", "emission": "émission", "theme": "thème", "tache": "tâche",
            "evenement": "événement", "echeance": "échéance"}


def local_today():
    return datetime.now(WINDHOEK).date()


def _relative(target, today):
    n = (target - today).days
    if n == 0:
        return "aujourd'hui"
    if n == 1:
        return "demain"
    if n > 1:
        return f"dans {n} jours"
    if n == -1:
        return "depuis hier"
    return f"depuis {-n} jours"


def _program(code):
    return Program.objects.filter(code=code).first()


# --- Variables d'un élément ---


def variables(kind, obj, today=None):
    """Les valeurs des variables pour un élément (sans {prénom}, propre à chaque personne)."""
    today = today or local_today()
    if kind == "broadcast":
        program = _program(obj.program)
        return {
            "orateur": obj.speaker.name if obj.speaker else "",
            "émission": program.name if program else obj.program,
            "date": emails._day(obj.air_date),
            "quand": _relative(obj.air_date, today),
            "thème": obj.theme or "à définir",
        }
    if kind == "event":
        article = emails.KINDS.get(obj.kind, emails.KINDS["other"])[0]
        return {
            "titre": obj.title,
            "type": article,
            "date": emails._day(obj.start_date),
            "heure": f"à {emails._hour(obj.start_time)}" if not obj.all_day and obj.start_time else "",
            "quand": _relative(obj.start_date, today),
            "lieu": obj.location,
            "lien": obj.link,
        }
    if kind == "task":
        due = obj.due_date or obj.event.start_date
        return {
            "tâche": obj.title,
            "événement": f"« {obj.event.title} »",
            "échéance": emails._day(due),
            "quand": _relative(due, today),
        }
    return {}


def fill(text, values, keep_first_name=False):
    """Remplace les {variables}. Une variable inconnue reste telle quelle (visible, donc corrigeable)."""

    def repl(m):
        name = _ALIASES.get(m.group(1).lower(), m.group(1).lower())
        if keep_first_name and name == "prénom":
            return "{prénom}"
        return str(values[name]) if name in values else m.group(0)

    out = re.sub(r"\{\s*([^{}\s]+)\s*\}", repl, text)
    # Une variable vide ne laisse pas d'espace en trop : « 2026 . » → « 2026. »
    out = re.sub(r"[ \t]+([.,])", r"\1", out)
    return re.sub(r"[ \t]{2,}", " ", out)


# --- Destinataires ---


def recipients(kind, obj):
    """[{email, name, greet}] : l'orateur, les personnes concernées, ou la personne responsable."""
    if kind == "broadcast":
        s = obj.speaker
        return [{"email": s.email, "name": s.name, "greet": s.name}] if s and s.email else []
    if kind == "event":
        return emails.recipients(obj)
    if kind == "task":
        u = obj.assignee
        if u and u.is_active and u.email:
            return [{"email": u.email, "name": u.get_full_name() or u.email, "greet": u.first_name or u.get_full_name()}]
    return []


def people_without_email(kind, obj):
    """Ceux qu'on aimerait prévenir mais qui n'ont pas d'adresse (pour le dire clairement dans l'app)."""
    if kind == "broadcast":
        return [obj.speaker.name] if obj.speaker_id and not obj.speaker.email else []
    if kind == "event":
        missing = [s.name for s in obj.speakers.all() if not s.email] if obj.kind != "meeting" else []
        missing += [g.name for g in obj.guests.all() if not g.email]
        return missing
    if kind == "task":
        return [obj.assignee.get_full_name() or obj.assignee.username] if obj.assignee_id and not obj.assignee.email else []
    return []


# --- L'e-mail (même design que les autres e-mails de LTL Plan) ---


def _card(kind, obj):
    """(couleur, étiquette, titre, lignes, bouton) de la carte de détails."""
    if kind == "broadcast":
        program = _program(obj.program)
        rows = [("Date", emails._day(obj.air_date).capitalize())]
        if obj.speaker:
            rows.append(("Orateur", obj.speaker.name))
        if obj.theme:
            rows.append(("Thème", obj.theme))
        return (program.color if program else "#3D53EA", program.name if program else "Diffusion",
                obj.theme or "Diffusion", rows, None)
    if kind == "event":
        _, label, _, color = emails.KINDS.get(obj.kind, emails.KINDS["other"])
        rows = [("Date", emails.when_text(obj).split(" à ")[0].removeprefix("le ").capitalize()),
                ("Heure", emails._time_range(obj))]
        if obj.location:
            rows.append(("Lieu", obj.location))
        if obj.kind == "meeting" and obj.host:
            rows.append(("Animée par", obj.host.get_full_name() or obj.host.email))
        button = None
        if obj.link:
            button = ("Rejoindre la réunion" if obj.kind == "meeting" else "Ouvrir le lien", obj.link)
        return color, label, obj.title, rows, button
    if kind == "task":
        e = obj.event
        _, label, _, color = emails.KINDS.get(e.kind, emails.KINDS["other"])
        due = obj.due_date or e.start_date
        rows = [("Pour", f"{e.title} · {emails._day(e.start_date)}"), ("À faire avant", emails._day(due))]
        return color, "Tâche", obj.title, rows, None
    return "#3D53EA", "", "", [], None


def html(kind, obj, body_text):
    color, label, title, rows, button = _card(kind, obj)
    icon = f"{settings.PUBLIC_URL.rstrip('/')}/static/ltl/email-icon.png"
    paragraphs = "".join(
        f'<tr><td style="font-size:15px;color:#334155;line-height:1.6;padding-bottom:14px">'
        f"{escape(p.strip()).replace(chr(10), '<br>')}</td></tr>"
        for p in re.split(r"\n\s*\n", body_text.strip()) if p.strip()
    )
    detail_rows = "".join(
        f'<tr><td style="padding:7px 0;color:#64748B;width:120px;vertical-align:top;font-size:14px">{escape(k)}</td>'
        f'<td style="padding:7px 0;color:#0F172A;font-size:14px;font-weight:500">{escape(v)}</td></tr>'
        for k, v in rows
    )
    button_html = ""
    if button:
        button_html = (f'<tr><td style="padding:18px 0 0"><a href="{escape(button[1])}" style="background:{color};'
                       f'color:#ffffff;text-decoration:none;padding:12px 22px;border-radius:10px;font-weight:600;'
                       f'font-size:14px;display:inline-block">{escape(button[0])}</a></td></tr>')
    return f"""<!doctype html>
<html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:0;background:#F1F5F9;font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#F1F5F9;padding:32px 12px">
<tr><td align="center">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px">
  <tr><td style="padding:0 4px 16px">
    <table role="presentation" cellpadding="0" cellspacing="0"><tr>
      <td><img src="{icon}" width="40" height="40" alt="LTL Plan" style="display:block;border:0;border-radius:10px"></td>
      <td style="padding-left:12px;font-size:17px;font-weight:700;color:#0F172A">LTL Plan
        <div style="font-size:12px;font-weight:400;color:#64748B">Planning de LTL TV</div></td>
    </tr></table>
  </td></tr>
  <tr><td style="background:#ffffff;border:1px solid #E2E8F0;border-radius:16px;overflow:hidden">
    <div style="height:5px;background:{color};line-height:5px;font-size:0">&nbsp;</div>
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="padding:28px 28px 30px">
      {paragraphs}
      <tr><td style="padding:10px 0 0">
        <div style="border:1px solid #EEF2F6;border-radius:12px;padding:14px 16px">
          <span style="display:inline-block;background:{color}1F;color:{color};font-size:12px;font-weight:700;
            padding:4px 10px;border-radius:999px;letter-spacing:.3px;text-transform:uppercase">{escape(label)}</span>
          <div style="font-size:18px;font-weight:700;color:#0F172A;padding:10px 0 6px">{escape(title)}</div>
          <table role="presentation" cellpadding="0" cellspacing="0" width="100%">{detail_rows}</table>
        </div>
      </td></tr>
      {button_html}
    </table>
  </td></tr>
  <tr><td style="padding:16px 8px 0;font-size:12px;color:#94A3B8;text-align:center;line-height:1.5">
    Rappel envoyé par LTL Plan, le planning de LTL TV.</td></tr>
</table>
</td></tr></table>
</body></html>"""


def build(kind, obj, person, subject_tpl, body_tpl, today=None):
    """Le message prêt à partir pour une personne."""
    values = {**variables(kind, obj, today), "prénom": (person.get("greet") or "").strip()}
    subject = fill(subject_tpl, values).strip()
    body = fill(body_tpl, values)
    # « Bonjour , » quand on ne connaît pas le prénom : on garde « Bonjour, ».
    body = re.sub(r"Bonjour\s*,", "Bonjour,", body)
    return {
        "sender": {"name": "LTL Plan", "email": os.environ.get("EMAIL_FROM", "").strip()},
        "to": [{"email": person["email"], "name": person["name"]}],
        "subject": subject,
        "htmlContent": html(kind, obj, body),
        "textContent": body,
    }


def template(key):
    tpl = EmailTemplate.objects.filter(key=key).first()
    if tpl is None:  # au cas où les modèles auraient été supprimés
        tpl = EmailTemplate(key=key, subject="Rappel", body="Bonjour {prénom},\n\nPetit rappel.\n\nL'équipe LTL TV")
    return tpl


TEMPLATE_FOR = {"broadcast": "speaker", "event": "event", "task": "task"}


def _sent_key(kind, obj):
    """(identifiant, étiquette) d'un envoi. Une tâche se range sous son événement."""
    if kind == "task":
        return str(obj.event_id), f"Tâche « {obj.title} » · {obj.event.title}"[:300]
    return str(obj.pk), item_label(obj)[:300]


def _record(kind, obj, people, sent_by, results, rule=None, target_date=None):
    object_id, label = _sent_key(kind, obj)
    for p, ok in zip(people, results):
        SentReminder.objects.create(
            rule=rule, kind=kind, object_id=object_id, label=label,
            email=p["email"], name=p["name"][:150], target_date=target_date, sent_by=sent_by, ok=ok,
        )
    names = ", ".join(p["name"] for p, ok in zip(people, results) if ok)
    if names:
        owner = obj.event if kind == "task" else obj
        Activity.objects.create(
            user=sent_by,
            user_name=(sent_by.get_full_name() or sent_by.email) if sent_by else "Rappel automatique",
            action=Activity.Action.REMINDED,
            kind="event" if kind == "task" else kind,
            object_id=str(owner.pk),
            label=item_label(owner)[:300],
            changes=[{"field": "Envoyé à", "old": "", "new": names}]
            + ([{"field": "Tâche", "old": "", "new": obj.title}] if kind == "task" else []),
            meeting=isinstance(owner, Event) and owner.kind == "meeting",
        )


# --- Rappels automatiques ---


def _items_for(rule, target):
    if rule.target == ReminderRule.Target.BROADCAST:
        return list(Broadcast.objects.filter(air_date=target, speaker__isnull=False).select_related("speaker"))
    if rule.target == ReminderRule.Target.EVENT:
        return list(Event.objects.filter(start_date=target).exclude(status=EventStatus.CANCELLED))
    tasks = EventTask.objects.filter(event__deleted_at__isnull=True, assignee__isnull=False) \
        .exclude(status=TaskStatus.DONE).exclude(event__status=EventStatus.CANCELLED).select_related("event", "assignee")
    return [t for t in tasks if (t.due_date or t.event.start_date) == target]


def run_due(now=None, force=False):
    """Envoie les rappels du jour (une seule fois chacun). Renvoie le nombre d'e-mails partis.

    Appelée chaque heure : rien ne part avant l'heure choisie dans l'admin, et un rappel
    déjà envoyé ne repart pas (un appel manqué est rattrapé au suivant).
    """
    now = now or datetime.now(WINDHOEK)
    conf = ReminderSettings.get()
    if not emails.is_enabled() or not conf.enabled:
        return {"sent": 0, "skipped": "disabled"}
    if not force and now.hour < conf.send_hour:
        return {"sent": 0, "skipped": "too_early"}
    today = now.date()
    sent = 0
    for rule in ReminderRule.objects.filter(active=True):
        target = today + timedelta(days=rule.days_before)
        tpl = template(rule.template_key)
        for obj in _items_for(rule, target):
            kind = rule.target
            object_id, label = _sent_key(kind, obj)
            # Déjà parti (avec succès) pour cette règle et cette date : on ne renvoie pas.
            already = {e.lower() for e in SentReminder.objects.filter(
                rule=rule, target_date=target, object_id=object_id, label=label, ok=True,
            ).values_list("email", flat=True)}
            people = [p for p in recipients(kind, obj) if p["email"].lower() not in already]
            if not people:
                continue
            results = [emails._send(build(kind, obj, p, tpl.subject, tpl.body, today)) for p in people]
            _record(kind, obj, people, None, results, rule=rule, target_date=target)
            sent += sum(1 for ok in results if ok)
    return {"sent": sent}


# --- Rappel à la main (depuis l'app) ---


def draft(kind, obj):
    """Le texte proposé, déjà rempli (sauf {prénom}, propre à chaque personne), et les destinataires."""
    tpl = template(TEMPLATE_FOR[kind])
    values = variables(kind, obj)
    return {
        "subject": fill(tpl.subject, values, keep_first_name=True).strip(),
        "body": fill(tpl.body, values, keep_first_name=True),
        "recipients": [{"email": p["email"], "name": p["name"]} for p in recipients(kind, obj)],
        "without_email": people_without_email(kind, obj),
        "emails_enabled": emails.is_enabled(),
        "last_sent": [
            {"name": r.name, "at": r.sent_at.isoformat(), "automatic": r.automatic}
            for r in SentReminder.objects.filter(kind=kind, object_id=str(obj.pk), ok=True)[:5]
        ],
    }


def send_manual(user, kind, obj, subject, body, chosen):
    """Envoie le texte (modifié ou non) aux personnes cochées. Renvoie le nombre d'e-mails partis."""
    people = [p for p in recipients(kind, obj) if p["email"].lower() in {e.lower() for e in chosen}]
    results = [emails._send(build(kind, obj, p, subject, body)) for p in people]
    _record(kind, obj, people, user, results)
    return sum(1 for ok in results if ok), len(people)


def example_html(key):
    """Aperçu d'un modèle dans l'admin, avec un exemple réaliste (sans rien envoyer)."""
    tpl = template(key)
    today = local_today()
    if key == "speaker":
        program = Program.objects.filter(active=True).first()
        obj = Broadcast(program=program.code if program else "prends_courage", air_date=today + timedelta(days=7),
                        theme="La grâce qui relève", speaker=Speaker(name="Past. Kalala"))
        kind, person = "broadcast", {"greet": "Past. Kalala", "email": "", "name": ""}
    elif key == "event":
        obj = Event(title="Réunion de rentrée", kind="meeting", start_date=today + timedelta(days=1),
                    end_date=today + timedelta(days=1), all_day=False,
                    start_time=datetime.strptime("18:00", "%H:%M").time(),
                    end_time=datetime.strptime("19:30", "%H:%M").time(), location="Studio LTL",
                    link="https://zoom.us/j/123")
        kind, person = "event", {"greet": "Rachel", "email": "", "name": ""}
    else:
        event = Event(title="Live de Noël", kind="live", start_date=today + timedelta(days=10),
                      end_date=today + timedelta(days=10))
        obj = EventTask(title="Préparer l'affiche", due_date=today + timedelta(days=2))
        obj.event = event
        kind, person = "task", {"greet": "David", "email": "", "name": ""}
    values = {**variables(kind, obj, today), "prénom": person["greet"]}
    body = re.sub(r"Bonjour\s*,", "Bonjour,", fill(tpl.body, values))
    return fill(tpl.subject, values).strip(), html(kind, obj, body)

