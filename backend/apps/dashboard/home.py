"""Blocs du tableau de bord de l'administration (page d'accueil).

Chaque fonction reçoit la requête et ne rend que ce que la personne a le droit
de voir. Le gabarit ``admin/index.html`` les affiche au premier chargement ;
la vue ``dashboard_blocks`` les renvoie toutes les 30 secondes pour que la page
se mette à jour sans être rechargée.
"""
from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from apps.common.permissions import is_full_site_admin

# Battement de cœur écrit par la tâche Celery qui passe chaque minute
# (apps.notifications.tasks.dispatch_due_campaigns).
HEARTBEAT_KEY = 'ltl:heartbeat:beat'
HEARTBEAT_LATE = timedelta(minutes=3)

TONES = {
    'warn': ('#FDEDE5', '#A8430F'),
    'danger': ('#FDE7E7', '#A12020'),
    'neutral': ('#F1F1F3', '#52525B'),
    'ok': ('#E6F6F3', '#14675E'),
    'info': ('#EEF0FF', '#2D40D0'),
}


def _tone(name: str) -> dict:
    bg, ink = TONES[name]
    return {'bg': bg, 'ink': ink}


def _ago(moment) -> str:
    if not moment:
        return ''
    seconds = int((timezone.now() - moment).total_seconds())
    if seconds < 60:
        return f'il y a {max(seconds, 1)} s'
    if seconds < 3600:
        return f'il y a {seconds // 60} min'
    if seconds < 86400:
        return f'il y a {seconds // 3600} h'
    days = seconds // 86400
    if days == 1:
        return 'hier'
    if days < 7:
        return f'il y a {days} jours'
    from django.utils.formats import date_format
    return 'le ' + date_format(timezone.localtime(moment), 'j N Y' if days > 300 else 'j N')


# ---------------------------------------------------------------------------
# À traiter maintenant
# ---------------------------------------------------------------------------
def todos(request) -> list[dict]:
    """Ce qui attend une action, une carte par sujet ; rien quand tout est à jour."""
    user = request.user
    cards = []

    if user.has_perm('planning.view_broadcast') or user.has_perm('planning.view_event'):
        n = _unassigned_tasks_count()
        if n:
            cards.append({
                'space': 'Planning', 'tag': 'Sans responsable', **_tone('danger'), 'n': n,
                'label': 'Tâche(s) des 7 prochains jours à attribuer', 'cta': 'Ouvrir le planning',
                'link': '/admin/planning/broadcast/',
            })

    if user.has_perm('emissions.view_episode'):
        from apps.emissions.models import Episode
        n = Episode.objects.filter(status=Episode.Status.DRAFT).count()
        if n:
            cards.append({
                'space': 'Publier', 'tag': 'Brouillons', **_tone('neutral'), 'n': n,
                'label': 'Épisode(s) en brouillon', 'cta': 'Relire',
                'link': '/admin/emissions/episode/?status__exact=draft',
            })

    if user.has_perm('articles.view_article'):
        from apps.articles.models import Article
        n = Article.objects.filter(status=Article.Status.DRAFT).count()
        if n:
            cards.append({
                'space': 'Publier', 'tag': 'Brouillons', **_tone('neutral'), 'n': n,
                'label': 'Article(s) en brouillon', 'cta': 'Relire',
                'link': '/admin/articles/article/?status__exact=draft',
            })

    if user.has_perm('contacts.view_contactmessage'):
        from apps.contacts.models import ContactMessage
        n = ContactMessage.objects.filter(status='new').count()
        if n:
            cards.append({
                'space': 'Audience', 'tag': 'À répondre', **_tone('warn'), 'n': n,
                'label': 'Message(s) de contact sans réponse', 'cta': 'Répondre',
                'link': '/admin/contacts/contactmessage/?status__exact=new',
            })

    if user.has_perm('temoignages.view_testimonial'):
        from apps.temoignages.models import Testimonial
        n = Testimonial.objects.filter(status='pending').count()
        if n:
            cards.append({
                'space': 'Audience', 'tag': 'À modérer', **_tone('warn'), 'n': n,
                'label': 'Témoignage(s) en attente', 'cta': 'Modérer',
                'link': '/admin/temoignages/testimonial/?status__exact=pending',
            })

    return cards


def _unassigned_tasks_count() -> int:
    from apps.planning.models import BroadcastTask, EventTask, EventStatus, TaskStatus
    today = timezone.localdate()
    soon = today + timedelta(days=7)
    broadcast_tasks = BroadcastTask.objects.filter(
        done=False, assignee__isnull=True,
        broadcast__deleted_at__isnull=True,
        broadcast__air_date__gte=today, broadcast__air_date__lte=soon,
    ).count()
    event_tasks = EventTask.objects.filter(
        assignee__isnull=True, event__deleted_at__isnull=True,
        event__start_date__lte=soon, event__end_date__gte=today,
    ).exclude(status=TaskStatus.DONE).exclude(event__status=EventStatus.CANCELLED).count()
    return broadcast_tasks + event_tasks


# ---------------------------------------------------------------------------
# Aujourd'hui à l'antenne (LTL Plan)
# ---------------------------------------------------------------------------
def on_air_today(request) -> dict | None:
    """Diffusions et événements du jour. None si la personne ne voit pas le planning."""
    user = request.user
    see_broadcasts = user.has_perm('planning.view_broadcast')
    see_events = user.has_perm('planning.view_event')
    if not (see_broadcasts or see_events):
        return None

    from django.db.models import Count, Q

    from apps.planning.models import Broadcast, Event, EventStatus, Program, Status

    today = timezone.localdate()
    rows = []

    if see_broadcasts:
        programs = {p.code: p for p in Program.objects.all()}
        status_tone = {
            Status.IDEA: ('Idée', 'neutral'), Status.CONFIRMED: ('Confirmé', 'info'),
            Status.RECORDED: ('Enregistré', 'ok'), Status.PUBLISHED: ('Publié', 'ok'),
        }
        broadcasts = (
            Broadcast.objects.filter(air_date=today)
            .select_related('speaker')
            .annotate(open_tasks=Count('tasks', filter=Q(tasks__done=False)))
            .order_by('program')
        )
        for b in broadcasts:
            program = programs.get(b.program)
            label, tone = status_tone.get(b.status, (b.get_status_display(), 'neutral'))
            if b.open_tasks:
                label, tone = f'{b.open_tasks} tâche(s) ouverte(s)', 'warn'
            rows.append({
                'when': 'Diffusion',
                'title': program.name if program else b.program,
                'color': program.color if program else '#3D53EA',
                'subtitle': b.theme or 'Thème à préciser',
                'who': b.speaker.name if b.speaker else 'Orateur à confirmer',
                'state': label, **_tone(tone),
                'link': f'/admin/planning/broadcast/{b.pk}/change/',
            })

    if see_events:
        events = (
            Event.objects.filter(start_date__lte=today, end_date__gte=today)
            .exclude(status=EventStatus.CANCELLED)
            .prefetch_related('speakers')
            .order_by('start_time', 'title')
        )
        for e in events:
            when = 'Toute la journée' if e.all_day or not e.start_time else f'{e.start_time:%H:%M}'
            speakers = ', '.join(s.name for s in e.speakers.all())
            done = e.status in (EventStatus.CONFIRMED, EventStatus.DONE)
            rows.append({
                'when': when,
                'title': e.title,
                'color': '#E85521',
                'subtitle': e.get_kind_display(),
                'who': speakers or '—',
                'state': e.get_status_display(), **_tone('ok' if done else 'info'),
                'link': f'/admin/planning/event/{e.pk}/change/',
            })

    return {'rows': rows, 'date': today}


# ---------------------------------------------------------------------------
# État du système (administrateurs)
# ---------------------------------------------------------------------------
def health(request) -> list[dict] | None:
    if not is_full_site_admin(request.user):
        return None

    from apps.notifications.models import PushSubscription
    from apps.planning import emails as plan_emails
    from apps.planning.models import ReminderSettings, SentReminder
    from apps.planning_push.models import PlanPushSubscription

    items = []

    beat = cache.get(HEARTBEAT_KEY)
    if beat is None:
        items.append(_health('File d\'envoi', 'warn', 'aucun passage enregistré'))
    elif timezone.now() - beat > HEARTBEAT_LATE:
        items.append(_health('File d\'envoi', 'danger', f'arrêtée, dernier passage {_ago(beat)}'))
    else:
        items.append(_health('File d\'envoi', 'ok', f'passage {_ago(beat)}'))

    if plan_emails.is_enabled():
        last = SentReminder.objects.filter(ok=True).order_by('-sent_at').values_list('sent_at', flat=True).first()
        detail = f'dernier rappel {_ago(last)}' if last else 'activés'
        items.append(_health('E-mails', 'ok', detail))
    else:
        items.append(_health('E-mails', 'warn', 'désactivés'))

    if settings.VAPID_PRIVATE_KEY and settings.VAPID_PUBLIC_KEY:
        n = PushSubscription.objects.filter(is_active=True).count()
        items.append(_health('Notifications du site', 'ok', f'{n} abonné(s)'))
    else:
        items.append(_health('Notifications du site', 'danger', 'clés manquantes'))

    n = PlanPushSubscription.objects.filter(is_active=True).count()
    items.append(_health('Notifications de l\'app', 'ok' if n else 'neutral',
                         f'{n} appareil(s)' if n else 'en attente de l\'app'))

    reminder = ReminderSettings.objects.filter(pk=1).first()
    if reminder and reminder.enabled:
        items.append(_health('Rappels automatiques', 'ok', f'chaque jour à {reminder.send_hour:02d}:00'))
    else:
        items.append(_health('Rappels automatiques', 'neutral', 'désactivés'))

    return items


def _health(label: str, state: str, detail: str) -> dict:
    dots = {'ok': '#1E8F82', 'warn': '#E2711D', 'danger': '#E23737', 'neutral': '#A1A1AA'}
    return {'label': label, 'state': state, 'detail': detail, 'dot': dots[state]}


def overall(items: list[dict] | None) -> dict | None:
    """La pastille en haut de page : le pire état du système."""
    if items is None:
        return None
    states = {i['state'] for i in items}
    if 'danger' in states:
        return {'label': 'Un problème à régler', **_tone('danger'), 'dot': '#E23737'}
    if 'warn' in states:
        return {'label': 'À vérifier', **_tone('warn'), 'dot': '#E2711D'}
    return {'label': 'Tout fonctionne', **_tone('ok'), 'dot': '#1E8F82'}


# ---------------------------------------------------------------------------
# Dernières notifications envoyées
# ---------------------------------------------------------------------------
def last_pushes(request, limit: int = 4) -> list[dict] | None:
    if not request.user.has_perm('notifications.view_pushcampaign'):
        return None
    from apps.notifications.models import PushCampaign

    campaigns = (
        PushCampaign.objects.filter(status__in=[PushCampaign.Status.SENT, PushCampaign.Status.FAILED])
        .exclude(sent_at__isnull=True)
        .order_by('-sent_at')[:limit]
    )
    rows = []
    for c in campaigns:
        pct = int(round(c.delivered_count * 100 / c.target_count)) if c.target_count else 0
        rows.append({
            'title': c.title,
            'sent': timezone.localtime(c.sent_at),
            'delivered': c.delivered_count,
            'target': c.target_count,
            'pct': pct,
            'failed': c.status == PushCampaign.Status.FAILED,
            'link': f'/admin/notifications/pushcampaign/{c.pk}/change/',
        })
    return rows


def _person(user) -> str:
    """Le nom d'une personne, sans jamais afficher son adresse e-mail."""
    name = user.get_full_name().strip()
    if name:
        return name
    return user.get_username().split('@')[0]


# ---------------------------------------------------------------------------
# Activité récente (admin du site + LTL Plan)
# ---------------------------------------------------------------------------
def recent_activity(request, limit: int = 6) -> list[dict]:
    from django.contrib.admin.models import ADDITION, CHANGE, DELETION, LogEntry

    user = request.user
    full = is_full_site_admin(user)
    verbs = {ADDITION: 'a ajouté', CHANGE: 'a modifié', DELETION: 'a supprimé'}
    items = []

    entries = LogEntry.objects.select_related('user', 'content_type').order_by('-action_time')[:40]
    for e in entries:
        ct = e.content_type
        if ct is None:
            continue
        if not full and not user.has_perm(f'{ct.app_label}.view_{ct.model}'):
            continue
        who = _person(e.user) if e.user_id else 'Quelqu\'un'
        items.append({
            'at': e.action_time, 'who': who,
            'text': f'{who} {verbs.get(e.action_flag, "a modifié")} {ct.name} « {e.object_repr} »',
        })

    if full or user.has_perm('planning.view_activity'):
        from apps.planning.models import Activity
        for a in Activity.objects.order_by('-created_at')[:20]:
            who = a.user_name or 'LTL Plan'
            items.append({
                'at': a.created_at, 'who': who,
                'text': f'{who} {a.get_action_display()} {a.get_kind_display().lower()} « {a.label} »',
            })

    items.sort(key=lambda i: i['at'], reverse=True)
    out = []
    for i in items[:limit]:
        initials = ''.join(part[0] for part in i['who'].split()[:2]).upper() or '?'
        out.append({'initials': initials, 'text': i['text'], 'when': _ago(i['at'])})
    return out


# ---------------------------------------------------------------------------
# Tout le contexte de la page
# ---------------------------------------------------------------------------
def dashboard_context(request) -> dict:
    from apps.common.admin_nav import live_badges

    system = health(request)
    user = request.user
    return {
        'ltl_first_name': user.first_name or _person(user),
        'ltl_today': timezone.localdate(),
        'ltl_todos': todos(request),
        'ltl_on_air': on_air_today(request),
        'ltl_health': system,
        'ltl_overall': overall(system),
        'ltl_pushes': last_pushes(request),
        'ltl_activity': recent_activity(request),
        'ltl_badges': live_badges(request),
    }
