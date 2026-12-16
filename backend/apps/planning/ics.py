"""Fichiers d'agenda (.ics) : un événement, ou l'agenda d'un membre (abonnement)."""

from datetime import date, datetime, timedelta, timezone as dt_timezone
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone


def _escape(text):
    return (text or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line):
    """Les lignes .ics font au plus 75 octets : les suivantes commencent par une espace."""
    out, raw = [], line.encode("utf-8")
    while len(raw) > 75:
        cut = 75
        while (raw[cut] & 0xC0) == 0x80:  # ne pas couper un caractère accentué
            cut -= 1
        out.append(raw[:cut].decode("utf-8"))
        raw = b" " + raw[cut:]
    out.append(raw.decode("utf-8"))
    return "\r\n".join(out)


def _utc(d, t):
    tz = ZoneInfo(settings.TIME_ZONE)
    return datetime.combine(d, t, tzinfo=tz).astimezone(dt_timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def vevent(event, method_request=False):
    lines = ["BEGIN:VEVENT", f"UID:{event.id}@ltlplan", f"DTSTAMP:{timezone.now().strftime('%Y%m%dT%H%M%SZ')}"]
    if event.all_day or not event.start_time:
        lines.append(f"DTSTART;VALUE=DATE:{event.start_date:%Y%m%d}")
        lines.append(f"DTEND;VALUE=DATE:{(event.end_date + timedelta(days=1)):%Y%m%d}")
    else:
        end_time = event.end_time or (datetime.combine(date.min, event.start_time) + timedelta(hours=1)).time()
        end_day = event.end_date
        if end_day == event.start_date and end_time <= event.start_time:
            end_day = end_day + timedelta(days=1)
        lines.append(f"DTSTART:{_utc(event.start_date, event.start_time)}")
        lines.append(f"DTEND:{_utc(end_day, end_time)}")
    lines.append(f"SUMMARY:{_escape(event.title)}")
    description = event.notes or ""
    goals = event.objective_list
    if goals:
        description = ("Objectifs :\n" + "\n".join(f"- {g}" for g in goals) + "\n\n" + description).strip()
    if event.link:
        description = f"{description}\n\nLien : {event.link}".strip()
        lines.append(f"URL:{event.link}")
    if description:
        lines.append(f"DESCRIPTION:{_escape(description)}")
    location = event.location or event.link
    if location:
        lines.append(f"LOCATION:{_escape(location)}")
    lines.append("STATUS:" + ("CANCELLED" if event.status == "cancelled" else "CONFIRMED" if event.status in ("confirmed", "done") else "TENTATIVE"))
    lines.append("END:VEVENT")
    return lines


def calendar(events, name="LTL Plan", method=None):
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//LTL TV//LTL Plan//FR", "CALSCALE:GREGORIAN",
             f"X-WR-CALNAME:{_escape(name)}", "X-PUBLISHED-TTL:PT1H"]
    if method:
        lines.append(f"METHOD:{method}")
    for e in events:
        lines += vevent(e)
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"
