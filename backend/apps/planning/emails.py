"""E-mails, envoyés par le serveur d'envoi du site ltltv.com (SMTP Hostinger, réglé dans
config/settings.py). Désactivés tant que l'expéditeur n'est pas configuré : rien ne plante sans lui.

Variables d'environnement du serveur :
  EMAIL_FROM    = l'adresse d'expéditeur, celle du compte SMTP (info@ltltv.com)
  EMAIL_ENABLED = true   (mettre false pour couper les e-mails sans rien retirer)

Un e-mail par personne, avec son prénom : quand un événement est ajouté, puis quand il est confirmé.
Ces e-mails passent par la file Celery (tasks.py), qui retente un envoi échoué. Les rappels
partent directement, depuis la tâche horaire du serveur (reminders.py).
"""

import base64
import logging
import mimetypes
import os
from email.utils import formataddr
from html import escape

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import EmailMultiAlternatives
from django.utils.html import strip_tags

from .ics import calendar

log = logging.getLogger(__name__)
User = get_user_model()

# L'image Docker n'a pas de table des types : sans ça, l'invitation partirait en pièce jointe
# inconnue au lieu d'une invitation d'agenda.
mimetypes.add_type("text/calendar", ".ics")

JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre",
        "octobre", "novembre", "décembre"]

# Type : (« le live », nom affiché, féminin ?, couleur de l'app)
KINDS = {
    "live": ("le live", "Live", False, "#DC2626"),
    "meeting": ("la réunion", "Réunion", True, "#0D9488"),
    "vacation": ("la période Mes vacances", "Mes vacances", True, "#D97706"),
    "other": ("l'événement", "Événement", False, "#475569"),
}


def is_enabled():
    if os.environ.get("EMAIL_ENABLED", "true").strip().lower() in ("0", "false", "no", "off"):
        return False
    smtp_ready = not settings.EMAIL_BACKEND.endswith("smtp.EmailBackend") or bool(settings.EMAIL_HOST_PASSWORD)
    return bool(os.environ.get("EMAIL_FROM", "").strip()) and smtp_ready


def _day(d):
    return f"{JOURS[d.weekday()]} {'1er' if d.day == 1 else d.day} {MOIS[d.month - 1]} {d.year}"


def _hour(t):
    return f"{t:%H}h{t:%M}" if t.minute else f"{t:%H}h"


def when_text(event):
    """« le samedi 21 novembre 2026 à 18h30 » ou « du lundi 21 … au mercredi 23 … »."""
    if event.end_date and event.end_date != event.start_date:
        return f"du {_day(event.start_date)} au {_day(event.end_date)}"
    text = f"le {_day(event.start_date)}"
    if not event.all_day and event.start_time:
        text += f" à {_hour(event.start_time)}"
    return text


def _time_range(event):
    if event.all_day or not event.start_time:
        return "Toute la journée"
    return f"{_hour(event.start_time)} – {_hour(event.end_time)}" if event.end_time else _hour(event.start_time)


def recipients(event, exclude_email=None):
    """Qui prévenir, sans doublon : [{email, name, greet}].

    Réunion : toute l'équipe / départements / membres choisis, invités sans compte, et qui l'anime.
    Autre : les personnes concernées, les orateurs et les responsables de tâches.
    Live et Mes vacances : les orateurs et les responsables de tâches.
    """
    people = {}
    skip = (exclude_email or "").strip().lower()

    def add(email, name, greet):
        email = (email or "").strip()
        if email and email.lower() != skip:
            people.setdefault(email.lower(), {"email": email, "name": name or email, "greet": greet or name or ""})

    with_people = event.kind in ("meeting", "other")
    users = User.objects.none()
    if with_people:
        users = User.objects.filter(is_active=True) if event.everyone else User.objects.none()
        users = users | User.objects.filter(is_active=True, departments__in=event.departments.all())
        users = users | event.users.filter(is_active=True)
    if event.kind == "meeting" and event.host_id:
        users = users | User.objects.filter(pk=event.host_id)
    if event.kind != "meeting":
        users = users | User.objects.filter(is_active=True, pk__in=event.tasks.exclude(assignee=None).values("assignee"))
    for u in users.distinct():
        add(u.email, u.get_full_name(), u.first_name or u.get_full_name())
    if with_people:
        for g in event.guests.all():
            add(g.email, g.name, g.name)
    if event.kind != "meeting":
        for s in event.speakers.all():
            add(s.email, s.name, s.name)
    return list(people.values())


def _wording(event, reason):
    article, label, fem, _ = KINDS.get(event.kind, KINDS["other"])
    e = "e" if fem else ""
    when = when_text(event)
    title = event.title.strip()
    if reason == "confirmed":
        sentence = f"{article[0].upper()}{article[1:]} « {title} » est confirmé{e} : rendez-vous {when}."
        subject = f"{label} confirmé{e} · {title}"
    else:
        sentence = f"un nouvel événement a été ajouté au planning : {article} « {title} » est prévu{e} {when}."
        subject = f"Nouveau · {label} : {title}"
    return sentence, subject


def _html(event, person, sentence, reason):
    _, label, fem, color = KINDS.get(event.kind, KINDS["other"])
    icon = f"{settings.PUBLIC_URL.rstrip('/')}/static/ltl/email-icon.png"
    status = ("Confirmé" + ("e" if fem else "")) if reason == "confirmed" else "Prévu" + ("e" if fem else "")
    rows = [("Date", escape(when_text(event).split(" à ")[0].removeprefix("le ").capitalize())),
            ("Heure", escape(_time_range(event)))]
    if event.location:
        rows.append(("Lieu", escape(event.location)))
    if event.kind == "meeting" and event.host:
        rows.append(("Animée par", escape(event.host.get_full_name() or event.host.email)))
    detail_rows = "".join(
        f'<tr><td style="padding:7px 0;color:#64748B;width:110px;vertical-align:top;font-size:14px">{k}</td>'
        f'<td style="padding:7px 0;color:#0F172A;font-size:14px;font-weight:500">{v}</td></tr>'
        for k, v in rows
    )
    goals = ""
    if event.objective_list:
        items = "".join(f'<li style="margin:0 0 6px">{escape(g)}</li>' for g in event.objective_list)
        goals = (f'<tr><td style="padding:20px 0 0"><div style="font-size:13px;font-weight:700;color:#0F172A;'
                 f'padding-bottom:8px">Objectifs</div><ul style="margin:0;padding-left:20px;color:#334155;'
                 f'font-size:14px;line-height:1.55">{items}</ul></td></tr>')
    button = ""
    if event.link:
        text = "Rejoindre la réunion" if event.kind == "meeting" else "Ouvrir le lien"
        button = (f'<tr><td style="padding:22px 0 0"><a href="{escape(event.link)}" style="background:{color};'
                  f'color:#ffffff;text-decoration:none;padding:12px 22px;border-radius:10px;font-weight:600;'
                  f'font-size:14px;display:inline-block">{text}</a></td></tr>')
    notes = ""
    if event.notes:
        notes = (f'<tr><td style="padding:18px 0 0;color:#334155;font-size:14px;line-height:1.6">'
                 f'{escape(event.notes).replace(chr(10), "<br>")}</td></tr>')
    greet = escape(person["greet"].strip()) if person["greet"].strip() else ""
    hello = f"Bonjour {greet}," if greet else "Bonjour,"
    first = sentence[0].upper() + sentence[1:]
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
      <tr><td style="font-size:15px;color:#0F172A;line-height:1.6;padding-bottom:6px">{hello}</td></tr>
      <tr><td style="font-size:15px;color:#334155;line-height:1.6;padding-bottom:22px">{escape(first)}</td></tr>
      <tr><td style="padding-bottom:4px">
        <span style="display:inline-block;background:{color}1F;color:{color};font-size:12px;font-weight:700;
          padding:4px 10px;border-radius:999px;letter-spacing:.3px;text-transform:uppercase">{label}</span>
        <span style="display:inline-block;color:#64748B;font-size:12px;padding-left:6px">{status}</span>
      </td></tr>
      <tr><td style="font-size:21px;font-weight:700;color:#0F172A;padding:8px 0 12px">{escape(event.title)}</td></tr>
      <tr><td><table role="presentation" cellpadding="0" cellspacing="0" width="100%"
        style="border-top:1px solid #EEF2F6">{detail_rows}</table></td></tr>
      {goals}{button}{notes}
      <tr><td style="padding:24px 0 0;font-size:13px;color:#64748B;line-height:1.5">
        L'invitation est jointe à ce message : ouvrez-la pour ajouter l'événement à votre agenda.</td></tr>
      <tr><td style="padding:22px 0 0;font-size:15px;color:#0F172A;line-height:1.6">
        À bientôt,<br><strong>L'équipe LTL TV</strong></td></tr>
    </table>
  </td></tr>
  <tr><td style="padding:16px 8px 0;font-size:12px;color:#94A3B8;text-align:center;line-height:1.5">
    Vous recevez ce message car vous êtes concerné(e) par cet événement dans LTL Plan.</td></tr>
</table>
</td></tr></table>
</body></html>"""


def _text(event, person, sentence):
    hello = f"Bonjour {person['greet'].strip()}," if person["greet"].strip() else "Bonjour,"
    lines = [hello, "", sentence[0].upper() + sentence[1:], ""]
    lines.append(f"Heure : {_time_range(event)}")
    if event.location:
        lines.append(f"Lieu : {event.location}")
    if event.kind == "meeting" and event.host:
        lines.append(f"Animée par : {event.host.get_full_name() or event.host.email}")
    if event.objective_list:
        lines += ["", "Objectifs :"] + [f"- {g}" for g in event.objective_list]
    if event.link:
        lines.append(f"Lien : {event.link}")
    if event.notes:
        lines += ["", event.notes]
    lines += ["", "L'invitation d'agenda est jointe.", "", "À bientôt,", "L'équipe LTL TV"]
    return "\n".join(lines)


def _address(person):
    return formataddr((person.get("name") or "", person["email"]))


def message(payload):
    """L'e-mail Django d'un « payload » : {sender, to, subject, htmlContent, textContent, attachment}."""
    html = payload.get("htmlContent") or ""
    msg = EmailMultiAlternatives(
        subject=payload["subject"],
        body=payload.get("textContent") or strip_tags(html),
        from_email=_address(payload["sender"]),
        to=[_address(p) for p in payload["to"]],
    )
    if html:
        msg.attach_alternative(html, "text/html")
    for a in payload.get("attachment", []):
        kind = mimetypes.guess_type(a["name"])[0] or "application/octet-stream"
        msg.attach(a["name"], base64.b64decode(a["content"]), kind)
    return msg


def _send(payload):
    """Envoie un e-mail. Renvoie False en cas d'échec, sans jamais lever d'erreur."""
    try:
        message(payload).send()
        return True
    except Exception as e:  # jamais d'erreur visible pour l'utilisateur
        log.warning("Envoi d'e-mail impossible : %s", e)
        return False


def build_payloads(event, reason, exclude_email=None):
    people = recipients(event, exclude_email)
    if not people:
        return []
    sentence, subject = _wording(event, reason)
    ics = base64.b64encode(calendar([event], name=event.title, method="PUBLISH").encode()).decode()
    sender = os.environ.get("EMAIL_FROM", "").strip()
    return [
        {
            "sender": {"name": "LTL Plan", "email": sender},
            "to": [{"email": p["email"], "name": p["name"]}],
            "subject": subject,
            "htmlContent": _html(event, p, sentence, reason),
            "textContent": _text(event, p, sentence),
            "attachment": [{"name": "invitation.ics", "content": ics}],
        }
        for p in people
    ]


def send_event_email(event, reason, exclude_email=None):
    """reason : « created » (nouvel événement) ou « confirmed ». Envoi en arrière-plan, jamais d'erreur."""
    if not is_enabled() or event.status == "cancelled":
        return 0
    try:
        payloads = build_payloads(event, reason, exclude_email)
    except Exception as e:
        log.warning("Préparation de l'e-mail impossible : %s", e)
        return 0
    if payloads:
        from .tasks import send_event_emails

        try:
            send_event_emails.apply_async(args=(payloads,))
        except Exception as e:  # file Celery injoignable : l'enregistrement de l'événement passe quand même
            log.warning("Mise en file des e-mails impossible : %s", e)
            return 0
    return len(payloads)


def send_test(to_email):
    """Petit e-mail de test (commande : python manage.py send_test_email adresse)."""
    if not is_enabled():
        return False
    return _send({
        "sender": {"name": "LTL Plan", "email": os.environ["EMAIL_FROM"].strip()},
        "to": [{"email": to_email}],
        "subject": "LTL Plan : les e-mails fonctionnent",
        "htmlContent": "<p>Bonjour,</p><p>Ceci est un e-mail de test envoyé par LTL Plan.</p><p>L'équipe LTL TV</p>",
    })
