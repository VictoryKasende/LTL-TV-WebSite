"""Blocs du tableau de bord de l'administration (page d'accueil).

Chaque fonction reçoit la requête et ne rend que ce que la personne a le droit
de voir. Le gabarit ``admin/index.html`` les affiche au premier chargement ;
la vue ``dashboard_blocks`` les renvoie toutes les 30 secondes pour que la page
se mette à jour sans être rechargée.
"""
from __future__ import annotations

from datetime import timedelta

from django.utils import timezone

from apps.common.permissions import is_full_site_admin

PUBLISHED = 'published'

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
# Le site en chiffres
# ---------------------------------------------------------------------------
def key_figures(request) -> list[dict]:
    """Les chiffres clés du site, avec ce qui a bougé ces 30 derniers jours."""
    from django.db.models import Sum

    from apps.articles.models import Article
    from apps.contacts.models import ContactMessage
    from apps.emissions.models import Episode, Series, Show
    from apps.notifications.models import PushSubscription
    from apps.temoignages.models import Testimonial

    user = request.user
    month_ago = timezone.now() - timedelta(days=30)
    cards = []

    def card(perm, label, value, delta, delta_label, icon, link):
        if user.has_perm(perm):
            cards.append({'label': label, 'value': value, 'delta': delta,
                          'delta_label': delta_label, 'icon': icon, 'link': link})

    if user.has_perm('emissions.view_episode'):
        episodes = Episode.objects.filter(status=PUBLISHED)
        card('emissions.view_episode', 'Épisodes publiés', episodes.count(),
             episodes.filter(published_at__gte=month_ago).count(), 'ces 30 jours',
             'video_library', '/admin/emissions/episode/?status__exact=published')
    if user.has_perm('emissions.view_series'):
        series = Series.objects.filter(status=PUBLISHED)
        card('emissions.view_series', 'Séries d’enseignement', series.count(),
             series.filter(published_at__gte=month_ago).count(), 'ces 30 jours',
             'video_stable', '/admin/emissions/series/')
    if user.has_perm('articles.view_article'):
        articles = Article.objects.filter(status=PUBLISHED)
        card('articles.view_article', 'Articles publiés', articles.count(),
             articles.filter(published_at__gte=month_ago).count(), 'ces 30 jours',
             'article', '/admin/articles/article/?status__exact=published')
    card('emissions.view_show', 'Émissions', Show.objects.filter(status=PUBLISHED).count(),
         None, 'à l’antenne', 'live_tv', '/admin/emissions/show/')

    if user.has_perm('emissions.view_episode') or user.has_perm('articles.view_article'):
        views = 0
        if user.has_perm('emissions.view_episode'):
            views += Episode.objects.aggregate(n=Sum('view_count'))['n'] or 0
        if user.has_perm('articles.view_article'):
            views += Article.objects.aggregate(n=Sum('view_count'))['n'] or 0
        cards.append({'label': 'Vues au total', 'value': views, 'delta': None,
                      'delta_label': 'épisodes et articles', 'icon': 'visibility',
                      'link': '/admin/emissions/episode/?o=-10'})

    subscribers = PushSubscription.objects.filter(is_active=True)
    card('notifications.view_pushsubscription', 'Abonnés aux notifications', subscribers.count(),
         subscribers.filter(created_at__gte=month_ago).count(), 'ces 30 jours',
         'notifications_active', '/admin/notifications/pushsubscription/')
    approved = Testimonial.objects.filter(status='approved')
    card('temoignages.view_testimonial', 'Témoignages publiés', approved.count(),
         approved.filter(moderated_at__gte=month_ago).count(), 'ces 30 jours',
         'reviews', '/admin/temoignages/testimonial/?status__exact=approved')
    card('contacts.view_contactmessage', 'Messages reçus',
         ContactMessage.objects.filter(created_at__gte=month_ago).count(), None,
         'ces 30 jours', 'mail', '/admin/contacts/contactmessage/')
    return cards


def publications_by_week(request, weeks: int = 12) -> dict | None:
    """Épisodes et articles publiés par semaine, pour le graphique."""
    see_episodes = request.user.has_perm('emissions.view_episode')
    see_articles = request.user.has_perm('articles.view_article')
    if not (see_episodes or see_articles):
        return None

    from apps.articles.models import Article
    from apps.emissions.models import Episode

    today = timezone.localdate()
    monday = today - timedelta(days=today.weekday())
    starts = [monday - timedelta(weeks=i) for i in range(weeks - 1, -1, -1)]
    first = timezone.make_aware(timezone.datetime.combine(starts[0], timezone.datetime.min.time()))

    def counts(model):
        bucket = [0] * weeks
        dates = model.objects.filter(status=PUBLISHED, published_at__gte=first).values_list('published_at', flat=True)
        for moment in dates:
            day = timezone.localtime(moment).date()
            index = (day - starts[0]).days // 7
            if 0 <= index < weeks:
                bucket[index] += 1
        return bucket

    episodes = counts(Episode) if see_episodes else [0] * weeks
    articles = counts(Article) if see_articles else [0] * weeks
    top = max([e + a for e, a in zip(episodes, articles)] + [1])
    bars = []
    for start, e, a in zip(starts, episodes, articles):
        bars.append({
            'label': start.strftime('%d/%m'),
            'episodes': e, 'articles': a, 'total': e + a,
            'e_pct': round(e * 100 / top), 'a_pct': round(a * 100 / top),
            'is_current': start == monday,
        })
    return {
        'bars': bars,
        'episodes': sum(episodes) if see_episodes else None,
        'articles': sum(articles) if see_articles else None,
        'weeks': weeks,
    }


def most_viewed(request, limit: int = 5) -> dict:
    """Les épisodes les plus regardés et les articles les plus lus."""
    from apps.articles.models import Article
    from apps.emissions.models import Episode

    out = {'episodes': None, 'articles': None}
    if request.user.has_perm('emissions.view_episode'):
        rows = (Episode.objects.filter(status=PUBLISHED).select_related('show')
                .order_by('-view_count', '-published_at')[:limit])
        out['episodes'] = [{
            'title': e.title, 'subtitle': e.show.title if e.show_id else '',
            'views': e.view_count, 'likes': e.like_count,
            'link': f'/admin/emissions/episode/{e.pk}/change/',
        } for e in rows]
    if request.user.has_perm('articles.view_article'):
        rows = Article.objects.filter(status=PUBLISHED).order_by('-view_count', '-published_at')[:limit]
        out['articles'] = [{
            'title': a.title, 'subtitle': _when(a.published_at),
            'views': a.view_count, 'likes': a.like_count,
            'link': f'/admin/articles/article/{a.pk}/change/',
        } for a in rows]
    top_views = [r['views'] for key in ('episodes', 'articles') for r in (out[key] or [])]
    top = max(top_views + [1])
    for key in ('episodes', 'articles'):
        for r in out[key] or []:
            r['pct'] = round(r['views'] * 100 / top)
    return out


def latest_publications(request, limit: int = 6) -> list[dict]:
    """Ce qui est paru en dernier sur le site."""
    from apps.articles.models import Article
    from apps.emissions.models import Episode

    items = []
    if request.user.has_perm('emissions.view_episode'):
        for e in Episode.objects.filter(status=PUBLISHED).select_related('show').order_by('-published_at')[:limit]:
            items.append({'kind': 'Épisode', 'icon': 'video_library', 'title': e.title,
                          'subtitle': e.show.title if e.show_id else '', 'at': e.published_at,
                          'link': f'/admin/emissions/episode/{e.pk}/change/'})
    if request.user.has_perm('articles.view_article'):
        for a in Article.objects.filter(status=PUBLISHED).order_by('-published_at')[:limit]:
            items.append({'kind': 'Article', 'icon': 'article', 'title': a.title, 'subtitle': '',
                          'at': a.published_at, 'link': f'/admin/articles/article/{a.pk}/change/'})
    items = [i for i in items if i['at']]
    items.sort(key=lambda i: i['at'], reverse=True)
    for i in items:
        i['when'] = _when(i['at'])
    return items[:limit]


def _when(moment) -> str:
    if not moment:
        return ''
    from django.utils.formats import date_format
    return date_format(timezone.localtime(moment), 'j N Y')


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

    user = request.user
    return {
        'ltl_first_name': user.first_name or _person(user),
        'ltl_today': timezone.localdate(),
        'ltl_todos': todos(request),
        'ltl_on_air': on_air_today(request),
        'ltl_figures': key_figures(request),
        'ltl_chart': publications_by_week(request),
        'ltl_top': most_viewed(request),
        'ltl_latest': latest_publications(request),
        'ltl_pushes': last_pushes(request),
        'ltl_activity': recent_activity(request),
        'ltl_badges': live_badges(request),
    }
