"""Les outils du connecteur Claude LTL TV.

Étape 1 (ce fichier) : lecture seule. Étape 2 (tools_drafts.py) : brouillons.
Étape 3 (tools_publish.py) : publier, notifier, répondre, modérer (administrateurs,
avec récapitulatif et code de confirmation).

Chaque outil :
- déclare le droit « voir » qu'il exige (``perms`` : au moins un suffit) ;
- reçoit le contexte (compte connecté, adresse publique du site) et ses paramètres ;
- renvoie des données simples (dict/list/str/int), sans jamais modifier la base.

Les listes ne donnent jamais d'adresse e-mail ni de téléphone : seul
``voir_message`` les donne, pour un message précis.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from django.db.models import Count, Q
from django.utils import timezone

MAX_LIMIT = 100


class ToolError(Exception):
    """Erreur expliquée à Claude (paramètre invalide, élément introuvable…)."""


READ_SCOPE = 'ltltv.read'
DRAFTS_SCOPE = 'ltltv.drafts'
PUBLISH_SCOPE = 'ltltv.publish'


def is_admin(user) -> bool:
    """Administrateur du site : super-administrateur ou groupe « Administrateur »."""
    return getattr(user, 'role', None) == 'admin'


@dataclass
class Ctx:
    user: Any
    base_url: str  # https://ltltv.com
    scopes: frozenset = frozenset({READ_SCOPE})

    def admin(self, path: str) -> str:
        return f'{self.base_url}{path}'

    def site(self, path: str) -> str:
        return f'{self.base_url}{path}'

    def request(self):
        """Une « requête » minimale pour réutiliser le code du tableau de bord."""
        return SimpleNamespace(user=self.user, path='/admin/')


@dataclass
class Tool:
    name: str
    title: str
    description: str
    perms: tuple[str, ...]
    handler: Callable[[Ctx, dict], Any]
    properties: dict = field(default_factory=dict)
    required: tuple[str, ...] = ()
    scope: str = READ_SCOPE  # autorisation que le jeton doit porter
    read_only: bool = True
    admin_only: bool = False  # réservé aux administrateurs du site
    destructive: bool = False

    def allowed(self, user, scopes=frozenset({READ_SCOPE})) -> bool:
        if self.scope not in scopes:
            return False
        if self.admin_only and not is_admin(user):
            return False
        if not self.perms:
            return True
        return any(user.has_perm(p) for p in self.perms)

    def schema(self) -> dict:
        return {
            'name': self.name,
            'title': self.title,
            'description': self.description,
            'inputSchema': {
                'type': 'object',
                'properties': self.properties,
                'required': list(self.required),
                'additionalProperties': False,
            },
            'annotations': {
                'title': self.title,
                'readOnlyHint': self.read_only,
                'destructiveHint': self.destructive,
                'idempotentHint': self.read_only,
                'openWorldHint': False,
            },
        }


TOOLS: dict[str, Tool] = {}


def tool(name, title, description, perms=(), properties=None, required=(), scope=READ_SCOPE, read_only=True,
         admin_only=False, destructive=False):
    def register(fn):
        TOOLS[name] = Tool(name, title, description, tuple(perms), fn, properties or {}, tuple(required),
                           scope, read_only, admin_only, destructive)
        return fn
    return register


# ---------------------------------------------------------------------------
# Aides
# ---------------------------------------------------------------------------
def iso(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return timezone.localtime(value).isoformat(timespec='minutes')
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def limit_of(args: dict, default: int = 20) -> int:
    try:
        n = int(args.get('limite') or default)
    except (TypeError, ValueError):
        raise ToolError('« limite » doit être un nombre.')
    return max(1, min(n, MAX_LIMIT))


def page_of(args: dict) -> int:
    try:
        return max(1, int(args.get('page') or 1))
    except (TypeError, ValueError):
        raise ToolError('« page » doit être un nombre.')


def date_arg(args: dict, key: str) -> date | None:
    raw = args.get(key)
    if not raw:
        return None
    try:
        return date.fromisoformat(str(raw)[:10])
    except ValueError:
        raise ToolError(f'« {key} » doit être une date au format AAAA-MM-JJ.')


def paginate(qs, args, default=20):
    n = limit_of(args, default)
    page = page_of(args)
    total = qs.count()
    rows = list(qs[(page - 1) * n: page * n])
    return rows, {'total': total, 'page': page, 'par_page': n, 'pages': max(1, -(-total // n))}


def short(text: str | None, n: int = 240) -> str:
    text = (text or '').strip()
    return text if len(text) <= n else text[: n - 1].rstrip() + '…'


def publish_state(obj) -> str:
    """publié, programmé, brouillon ou archivé (contenus publiables)."""
    if obj.status == 'published':
        if obj.published_at and obj.published_at > timezone.now():
            return 'programmé'
        return 'publié'
    return {'draft': 'brouillon', 'archived': 'archivé'}.get(obj.status, obj.status)


PUBLISH_FILTERS = {
    'publié': lambda qs: qs.filter(status='published').filter(Q(published_at__isnull=True) | Q(published_at__lte=timezone.now())),
    'programmé': lambda qs: qs.filter(status='published', published_at__gt=timezone.now()),
    'brouillon': lambda qs: qs.filter(status='draft'),
    'archivé': lambda qs: qs.filter(status='archived'),
}
STATUT_PUBLICATION = {'type': 'string', 'enum': list(PUBLISH_FILTERS),
                      'description': 'publié, programmé (date de publication à venir), brouillon ou archivé.'}
LIMITE = {'type': 'integer', 'minimum': 1, 'maximum': MAX_LIMIT, 'description': 'Nombre de résultats (100 au plus).'}
PAGE = {'type': 'integer', 'minimum': 1, 'description': 'Page de résultats, à partir de 1.'}


def campaign_for(trigger_ref: str):
    from apps.notifications.models import PushCampaign
    c = PushCampaign.objects.filter(trigger_ref=trigger_ref).order_by('-created_at').first()
    if not c:
        return None
    return {
        'statut': c.get_status_display(),
        'prevue_le': iso(c.scheduled_at),
        'envoyee_le': iso(c.sent_at),
        'abonnes_vises': c.target_count,
        'recues': c.delivered_count,
        'echecs': c.failed_count,
        'clics': c.click_count,
    }


# ---------------------------------------------------------------------------
# Vue d'ensemble
# ---------------------------------------------------------------------------
@tool('qui_suis_je', 'Compte connecté',
      "Donne le compte LTL TV connecté, ses rôles, les espaces de l'administration qu'il voit et les "
      "outils qu'il peut utiliser. À appeler au début d'une conversation.")
def qui_suis_je(ctx: Ctx, args: dict):
    from apps.common.admin_nav import build_navigation
    user = ctx.user
    spaces = build_navigation(ctx.request())
    return {
        'nom': user.get_full_name() or user.get_username(),
        'email': user.email,
        'super_administrateur': user.is_superuser,
        'roles': list(user.groups.values_list('name', flat=True)),
        'espaces': [{'espace': s['title'], 'pages': [p['title'] for p in s['pages']]} for s in spaces],
        'outils': [t.name for t in TOOLS.values() if t.allowed(user, ctx.scopes)],
        'peut_preparer_des_brouillons': DRAFTS_SCOPE in ctx.scopes,
        'peut_publier_et_envoyer': PUBLISH_SCOPE in ctx.scopes and is_admin(user),
    }


@tool('tableau_de_bord', 'Tableau de bord',
      "Les chiffres du site (épisodes, séries, articles, émissions, vues, abonnés, témoignages, messages) "
      "avec ce qui a bougé en 30 jours, ce qui attend une action, l'antenne du jour dans LTL Plan, les "
      "dernières notifications, les contenus les plus vus et les dernières publications. Comme l'accueil "
      "de l'administration, selon les droits du compte.")
def tableau_de_bord(ctx: Ctx, args: dict):
    from apps.dashboard import home
    req = ctx.request()
    on_air = home.on_air_today(req)
    pushes = home.last_pushes(req)
    chart = home.publications_by_week(req)
    top = home.most_viewed(req)
    return {
        'date': iso(timezone.localdate()),
        'chiffres': [{'libelle': f['label'], 'valeur': f['value'],
                      'variation_30_jours': f['delta'], 'detail': f['delta_label'],
                      'lien': ctx.admin(f['link'])} for f in home.key_figures(req)],
        'a_traiter': [{'espace': t['space'], 'nombre': t['n'], 'quoi': t['label'],
                       'lien': ctx.admin(t['link'])} for t in home.todos(req)],
        'antenne_du_jour': None if on_air is None else [
            {'quand': r['when'], 'titre': r['title'], 'detail': r['subtitle'], 'orateur': r['who'],
             'etat': r['state'], 'lien': ctx.admin(r['link'])} for r in on_air['rows']],
        'dernieres_notifications': None if pushes is None else [
            {'titre': p['title'], 'envoyee_le': iso(p['sent']), 'recues': p['delivered'],
             'visees': p['target'], 'echec': p['failed']} for p in pushes],
        'publications_par_semaine': None if chart is None else [
            {'semaine_du': b['label'], 'episodes': b['episodes'], 'articles': b['articles']} for b in chart['bars']],
        'episodes_les_plus_vus': None if top['episodes'] is None else [
            {'titre': r['title'], 'emission': r['subtitle'], 'vues': r['views'], 'likes': r['likes']} for r in top['episodes']],
        'articles_les_plus_lus': None if top['articles'] is None else [
            {'titre': r['title'], 'vues': r['views'], 'likes': r['likes']} for r in top['articles']],
        'dernieres_publications': [{'type': i['kind'], 'titre': i['title'], 'le': i['when']}
                                   for i in home.latest_publications(req)],
    }


SEARCH_TYPES = ['episodes', 'articles', 'emissions', 'series', 'messages', 'temoignages', 'commentaires']


@tool('rechercher', 'Rechercher',
      "Cherche un mot ou une expression dans les épisodes, articles, émissions, séries, messages de "
      "contact, témoignages et commentaires (seulement ceux que le compte peut voir). Renvoie le type, le "
      "titre, le statut, la date et le lien de chaque résultat.",
      perms=(),
      properties={
          'texte': {'type': 'string', 'minLength': 2, 'description': 'Le mot ou l’expression à chercher.'},
          'types': {'type': 'array', 'items': {'type': 'string', 'enum': SEARCH_TYPES},
                    'description': 'Limiter à certains types (tous par défaut).'},
          'limite': {**LIMITE, 'description': 'Résultats par type (10 par défaut).'},
      },
      required=('texte',))
def rechercher(ctx: Ctx, args: dict):
    from apps.articles.models import Article
    from apps.contacts.models import ContactMessage
    from apps.emissions.models import Episode, EpisodeComment, Series, Show
    from apps.temoignages.models import Testimonial

    text = (args.get('texte') or '').strip()
    if len(text) < 2:
        raise ToolError('« texte » doit faire au moins 2 caractères.')
    wanted = set(args.get('types') or SEARCH_TYPES) & set(SEARCH_TYPES)
    n = limit_of(args, 10)
    user = ctx.user
    out = {}

    def add(key, perm, rows):
        if key in wanted and user.has_perm(perm):
            out[key] = rows

    if 'episodes' in wanted and user.has_perm('emissions.view_episode'):
        qs = Episode.objects.select_related('show').filter(
            Q(title__icontains=text) | Q(subtitle__icontains=text) | Q(excerpt__icontains=text)
            | Q(description__icontains=text) | Q(speaker__icontains=text)).order_by('-published_at', '-created_at')[:n]
        add('episodes', 'emissions.view_episode', [
            {'id': e.pk, 'titre': e.title, 'emission': e.show.title if e.show_id else None,
             'statut': publish_state(e), 'publie_le': iso(e.published_at),
             'lien': ctx.admin(f'/admin/emissions/episode/{e.pk}/change/')} for e in qs])
    if 'articles' in wanted and user.has_perm('articles.view_article'):
        qs = Article.objects.filter(Q(title__icontains=text) | Q(subtitle__icontains=text)
                                    | Q(excerpt__icontains=text) | Q(content_md__icontains=text)
                                    ).order_by('-published_at', '-created_at')[:n]
        add('articles', 'articles.view_article', [
            {'id': a.pk, 'titre': a.title, 'statut': publish_state(a), 'publie_le': iso(a.published_at),
             'lien': ctx.admin(f'/admin/articles/article/{a.pk}/change/')} for a in qs])
    if 'emissions' in wanted and user.has_perm('emissions.view_show'):
        qs = Show.objects.filter(Q(title__icontains=text) | Q(host__icontains=text) | Q(tagline__icontains=text))[:n]
        add('emissions', 'emissions.view_show', [
            {'id': s.pk, 'titre': s.title, 'animateur': s.host, 'statut': publish_state(s),
             'lien': ctx.admin(f'/admin/emissions/show/{s.pk}/change/')} for s in qs])
    if 'series' in wanted and user.has_perm('emissions.view_series'):
        qs = Series.objects.select_related('show').filter(Q(title__icontains=text) | Q(theme__icontains=text))[:n]
        add('series', 'emissions.view_series', [
            {'id': s.pk, 'titre': s.title, 'emission': s.show.title if s.show_id else None,
             'statut': publish_state(s), 'lien': ctx.admin(f'/admin/emissions/series/{s.pk}/change/')} for s in qs])
    if 'messages' in wanted and user.has_perm('contacts.view_contactmessage'):
        qs = ContactMessage.objects.filter(Q(name__icontains=text) | Q(subject__icontains=text)
                                           | Q(message__icontains=text)).order_by('-created_at')[:n]
        add('messages', 'contacts.view_contactmessage', [
            {'id': m.pk, 'nom': m.name, 'sujet': m.subject or '(sans sujet)', 'statut': m.get_status_display(),
             'recu_le': iso(m.created_at), 'lien': ctx.admin(f'/admin/contacts/contactmessage/{m.pk}/change/')} for m in qs])
    if 'temoignages' in wanted and user.has_perm('temoignages.view_testimonial'):
        qs = Testimonial.objects.filter(Q(author_name__icontains=text) | Q(title__icontains=text)
                                        | Q(story__icontains=text)).order_by('-created_at')[:n]
        add('temoignages', 'temoignages.view_testimonial', [
            {'id': t.pk, 'nom': t.author_name, 'titre': t.title, 'statut': t.get_status_display(),
             'lien': ctx.admin(f'/admin/temoignages/testimonial/{t.pk}/change/')} for t in qs])
    if 'commentaires' in wanted and user.has_perm('emissions.view_episodecomment'):
        qs = EpisodeComment.objects.select_related('episode').filter(
            Q(author_name__icontains=text) | Q(body__icontains=text)).order_by('-created_at')[:n]
        add('commentaires', 'emissions.view_episodecomment', [
            {'id': c.pk, 'nom': c.author_name, 'episode': c.episode.title, 'extrait': short(c.body, 160),
             'statut': c.get_status_display()} for c in qs])
    return {'texte': text, 'resultats': out,
            'nombre': sum(len(v) for v in out.values())}


# ---------------------------------------------------------------------------
# Contenus
# ---------------------------------------------------------------------------
@tool('lister_emissions', 'Lister les émissions',
      "Les émissions de LTL TV avec leur animateur, leur statut, leur ordre d'affichage et leur nombre "
      "d'épisodes publiés.",
      perms=('emissions.view_show',),
      properties={'statut': STATUT_PUBLICATION})
def lister_emissions(ctx: Ctx, args: dict):
    from apps.emissions.models import Show
    qs = Show.objects.annotate(nb=Count('episodes', filter=Q(episodes__status='published'))).order_by('order', 'title')
    if args.get('statut'):
        qs = PUBLISH_FILTERS[args['statut']](qs)
    return [{'id': s.pk, 'titre': s.title, 'animateur': s.host, 'statut': publish_state(s),
             'mise_en_avant': s.is_featured, 'ordre': s.order, 'episodes_publies': s.nb,
             'sur_le_site': ctx.site(f'/emissions/{s.slug}'),
             'lien': ctx.admin(f'/admin/emissions/show/{s.pk}/change/')} for s in qs]


@tool('lister_series', 'Lister les séries',
      "Les séries d'enseignement, avec leur émission, leurs dates, leur statut et leur nombre d'épisodes.",
      perms=('emissions.view_series',),
      properties={'emission': {'type': 'string', 'description': "Titre (ou une partie) ou identifiant de l'émission."},
                  'statut': STATUT_PUBLICATION})
def lister_series(ctx: Ctx, args: dict):
    from apps.emissions.models import Series
    qs = Series.objects.select_related('show').annotate(nb=Count('episodes')).order_by('-starts_on', 'order')
    qs = _filter_show(qs, args.get('emission'), 'show')
    if args.get('statut'):
        qs = PUBLISH_FILTERS[args['statut']](qs)
    return [{'id': s.pk, 'titre': s.title, 'emission': s.show.title if s.show_id else None, 'theme': s.theme,
             'du': iso(s.starts_on), 'au': iso(s.ends_on), 'statut': publish_state(s), 'episodes': s.nb,
             'lien': ctx.admin(f'/admin/emissions/series/{s.pk}/change/')} for s in qs[:MAX_LIMIT]]


def _filter_show(qs, value, prefix):
    if not value:
        return qs
    value = str(value).strip()
    if value.isdigit():
        return qs.filter(**{f'{prefix}_id': int(value)})
    return qs.filter(Q(**{f'{prefix}__title__icontains': value}) | Q(**{f'{prefix}__slug': value}))


def _episode_row(ctx, e):
    return {
        'id': e.pk, 'titre': e.title, 'emission': e.show.title if e.show_id else None,
        'serie': e.series.title if e.series_id else None, 'episode_numero': e.episode_number,
        'intervenant': e.speaker, 'diffuse_le': iso(e.aired_at), 'statut': publish_state(e),
        'publie_le': iso(e.published_at), 'vues': e.view_count, 'likes': e.like_count,
        'lien': ctx.admin(f'/admin/emissions/episode/{e.pk}/change/'),
    }


@tool('lister_episodes', 'Lister les épisodes',
      "Les épisodes, filtrés par émission, série, statut (publié, programmé, brouillon, archivé) ou "
      "période de publication, triés par date ou par nombre de vues. « Programmé » = publié avec une date "
      "de publication à venir : l'épisode et sa notification partiront à cette date.",
      perms=('emissions.view_episode',),
      properties={
          'emission': {'type': 'string', 'description': "Titre (ou une partie) ou identifiant de l'émission."},
          'serie': {'type': 'string', 'description': 'Titre (ou une partie) ou identifiant de la série.'},
          'statut': STATUT_PUBLICATION,
          'depuis': {'type': 'string', 'format': 'date', 'description': 'Publiés à partir de cette date (AAAA-MM-JJ).'},
          'jusqua': {'type': 'string', 'format': 'date', 'description': "Publiés jusqu'à cette date (AAAA-MM-JJ)."},
          'tri': {'type': 'string', 'enum': ['recents', 'plus_vus'], 'description': 'recents (défaut) ou plus_vus.'},
          'limite': LIMITE, 'page': PAGE,
      })
def lister_episodes(ctx: Ctx, args: dict):
    from apps.emissions.models import Episode
    qs = Episode.objects.select_related('show', 'series')
    qs = _filter_show(qs, args.get('emission'), 'show')
    if args.get('serie'):
        v = str(args['serie']).strip()
        qs = qs.filter(series_id=int(v)) if v.isdigit() else qs.filter(series__title__icontains=v)
    if args.get('statut'):
        qs = PUBLISH_FILTERS[args['statut']](qs)
    if (d := date_arg(args, 'depuis')):
        qs = qs.filter(published_at__date__gte=d)
    if (d := date_arg(args, 'jusqua')):
        qs = qs.filter(published_at__date__lte=d)
    qs = qs.order_by('-view_count', '-published_at') if args.get('tri') == 'plus_vus' else qs.order_by('-published_at', '-created_at')
    rows, pagination = paginate(qs, args)
    return {'episodes': [_episode_row(ctx, e) for e in rows], **pagination}


def _id_from_link(value, admin_model: str, site_param: str | None, model):
    """Un identifiant, ou un lien vers la fiche (administration ou site)."""
    raw = str(value or '').strip()
    if not raw:
        raise ToolError('Donnez « id » ou « lien ».')
    if raw.isdigit():
        return model.objects.filter(pk=int(raw)).first()
    m = re.search(rf'/admin/{admin_model}/(\d+)/', raw)
    if m:
        return model.objects.filter(pk=int(m.group(1))).first()
    parsed = urlparse(raw)
    if site_param:
        slug = (parse_qs(parsed.query).get(site_param) or [None])[0]
        if slug:
            return model.objects.filter(slug=slug).first()
    slug = parsed.path.rstrip('/').rsplit('/', 1)[-1]
    return model.objects.filter(slug=slug).first() if slug else None


@tool('voir_episode', 'Voir un épisode',
      "Toute la fiche d'un épisode (textes, intervenants, YouTube, durée, catégories, série, dates, statut, "
      "vues, likes, commentaires) et la notification liée (programmée, envoyée ou en échec). Accepte un "
      "identifiant ou un lien du site (…/emissions/…?episode=…) ou de l'administration.",
      perms=('emissions.view_episode',),
      properties={'id': {'type': 'integer', 'description': "Identifiant de l'épisode."},
                  'lien': {'type': 'string', 'description': "Lien de l'épisode sur le site ou dans l'administration."}})
def voir_episode(ctx: Ctx, args: dict):
    from apps.emissions.models import Episode
    e = _id_from_link(args.get('id') or args.get('lien'), 'emissions/episode', 'episode', Episode)
    if not e:
        raise ToolError('Épisode introuvable.')
    guests = e.guests or []
    return {
        **_episode_row(ctx, e),
        'sous_titre': e.subtitle, 'resume': e.excerpt, 'description': e.description,
        'invites': [g.get('name') if isinstance(g, dict) else str(g) for g in guests],
        'youtube': e.youtube_url, 'duree_minutes': round(e.duration_seconds / 60) if e.duration_seconds else None,
        'categories': list(e.categories.values_list('name', flat=True)),
        'mis_en_avant': e.is_featured, 'cree_le': iso(e.created_at), 'modifie_le': iso(e.updated_at),
        'commentaires': e.comments.count(),
        'visible_sur_le_site': publish_state(e) == 'publié',
        'sur_le_site': ctx.site(f'/emissions/{e.show.slug}?episode={e.slug}') if e.show_id else None,
        'notification': campaign_for(f'episode:{e.pk}'),
    }


def _article_row(ctx, a):
    return {
        'id': a.pk, 'titre': a.title, 'categorie': a.category.name if a.category_id else None,
        'auteur': a.author_name or (a.author.get_full_name() if a.author_id else None),
        'statut': publish_state(a), 'publie_le': iso(a.published_at), 'vues': a.view_count,
        'likes': a.like_count, 'lien': ctx.admin(f'/admin/articles/article/{a.pk}/change/'),
    }


@tool('lister_articles', 'Lister les articles',
      "Les articles, filtrés par statut, catégorie ou période de publication, triés par date ou par vues.",
      perms=('articles.view_article',),
      properties={
          'categorie': {'type': 'string', 'description': 'Nom (ou une partie) de la catégorie.'},
          'statut': STATUT_PUBLICATION,
          'depuis': {'type': 'string', 'format': 'date', 'description': 'Publiés à partir de cette date (AAAA-MM-JJ).'},
          'jusqua': {'type': 'string', 'format': 'date', 'description': "Publiés jusqu'à cette date (AAAA-MM-JJ)."},
          'tri': {'type': 'string', 'enum': ['recents', 'plus_vus']},
          'limite': LIMITE, 'page': PAGE,
      })
def lister_articles(ctx: Ctx, args: dict):
    from apps.articles.models import Article
    qs = Article.objects.select_related('category', 'author')
    if args.get('categorie'):
        qs = qs.filter(category__name__icontains=args['categorie'])
    if args.get('statut'):
        qs = PUBLISH_FILTERS[args['statut']](qs)
    if (d := date_arg(args, 'depuis')):
        qs = qs.filter(published_at__date__gte=d)
    if (d := date_arg(args, 'jusqua')):
        qs = qs.filter(published_at__date__lte=d)
    qs = qs.order_by('-view_count', '-published_at') if args.get('tri') == 'plus_vus' else qs.order_by('-published_at', '-created_at')
    rows, pagination = paginate(qs, args)
    return {'articles': [_article_row(ctx, a) for a in rows], **pagination}


@tool('voir_article', 'Voir un article',
      "Toute la fiche d'un article : textes (le texte est en HTML), auteur, catégorie, temps de lecture, statut, "
      "vues, likes et la notification liée. Accepte un identifiant ou un lien.",
      perms=('articles.view_article',),
      properties={'id': {'type': 'integer'}, 'lien': {'type': 'string', 'description': "Lien de l'article sur le site ou dans l'administration."}})
def voir_article(ctx: Ctx, args: dict):
    from apps.articles.models import Article
    a = _id_from_link(args.get('id') or args.get('lien'), 'articles/article', None, Article)
    if not a:
        raise ToolError('Article introuvable.')
    return {
        **_article_row(ctx, a), 'sous_titre': a.subtitle, 'resume': a.excerpt, 'texte': a.content_md,
        'temps_de_lecture_minutes': a.reading_time_minutes, 'mis_en_avant': a.is_featured,
        'cree_le': iso(a.created_at), 'modifie_le': iso(a.updated_at),
        'sur_le_site': ctx.site(f'/articles/{a.slug}'),
        'notification': campaign_for(f'article:{a.pk}'),
    }


# ---------------------------------------------------------------------------
# Audience
# ---------------------------------------------------------------------------
@tool('lister_messages', 'Lister les messages de contact',
      "Les messages reçus par le formulaire de contact, par statut, priorité ou catégorie (sans e-mail ni "
      "téléphone : voir_message les donne pour un message précis).",
      perms=('contacts.view_contactmessage',),
      properties={
          'statut': {'type': 'string', 'enum': ['new', 'read', 'in_progress', 'handled', 'archived', 'spam'],
                     'description': 'new (nouveau), read (lu), in_progress, handled (traité), archived, spam.'},
          'priorite': {'type': 'string', 'enum': ['low', 'normal', 'high', 'urgent']},
          'categorie': {'type': 'string', 'enum': ['testimony', 'prayer_request', 'content_proposal', 'offer',
                                                   'offering', 'biblical_question', 'feedback', 'other']},
          'depuis': {'type': 'string', 'format': 'date'},
          'limite': LIMITE, 'page': PAGE,
      })
def lister_messages(ctx: Ctx, args: dict):
    from apps.contacts.models import ContactMessage
    qs = ContactMessage.objects.select_related('assigned_to').order_by('-created_at')
    for key, field_name in (('statut', 'status'), ('priorite', 'priority'), ('categorie', 'category')):
        if args.get(key):
            qs = qs.filter(**{field_name: args[key]})
    if (d := date_arg(args, 'depuis')):
        qs = qs.filter(created_at__date__gte=d)
    rows, pagination = paginate(qs, args)
    return {'messages': [{
        'id': m.pk, 'nom': m.name, 'sujet': m.subject or '(sans sujet)', 'categorie': m.get_category_display(),
        'priorite': m.get_priority_display(), 'statut': m.get_status_display(), 'recu_le': iso(m.created_at),
        'assigne_a': m.assigned_to.get_full_name() if m.assigned_to_id else None,
        'extrait': short(m.message, 160),
        'lien': ctx.admin(f'/admin/contacts/contactmessage/{m.pk}/change/')} for m in rows], **pagination}


@tool('voir_message', 'Voir un message de contact',
      "Un message de contact complet, avec les coordonnées de l'expéditeur, les notes internes et les "
      "réponses déjà envoyées. Le lire ici ne le marque pas comme lu.",
      perms=('contacts.view_contactmessage',),
      properties={'id': {'type': 'integer'}}, required=('id',))
def voir_message(ctx: Ctx, args: dict):
    from apps.contacts.models import ContactMessage
    m = ContactMessage.objects.select_related('assigned_to', 'handled_by').filter(pk=args.get('id')).first()
    if not m:
        raise ToolError('Message introuvable.')
    return {
        'id': m.pk, 'nom': m.name, 'email': m.email, 'telephone': m.phone, 'pays': m.country,
        'sujet': m.subject or '(sans sujet)', 'message': m.message, 'categorie': m.get_category_display(),
        'priorite': m.get_priority_display(), 'statut': m.get_status_display(), 'recu_le': iso(m.created_at),
        'lu_le': iso(m.read_at), 'traite_le': iso(m.handled_at),
        'assigne_a': m.assigned_to.get_full_name() if m.assigned_to_id else None,
        'notes_internes': m.internal_notes,
        'reponses': [{'texte': r.body, 'envoyee': r.is_sent, 'envoyee_le': iso(r.sent_at),
                      'par': r.author.get_full_name() if r.author_id else None}
                     for r in m.replies.select_related('author').order_by('created_at')],
        'lien': ctx.admin(f'/admin/contacts/contactmessage/{m.pk}/change/'),
    }


@tool('lister_temoignages', 'Lister les témoignages',
      "Les témoignages envoyés par le site, par statut (pending = en attente de modération).",
      perms=('temoignages.view_testimonial',),
      properties={'statut': {'type': 'string', 'enum': ['pending', 'approved', 'rejected', 'archived']},
                  'limite': LIMITE, 'page': PAGE})
def lister_temoignages(ctx: Ctx, args: dict):
    from apps.temoignages.models import Testimonial
    qs = Testimonial.objects.order_by('-created_at')
    if args.get('statut'):
        qs = qs.filter(status=args['statut'])
    rows, pagination = paginate(qs, args)
    return {'temoignages': [{
        'id': t.pk, 'nom': t.author_name, 'ville': t.city, 'pays': t.country, 'titre': t.title,
        'extrait': short(t.story_short or t.story, 240), 'statut': t.get_status_display(),
        'mis_en_avant': t.is_featured, 'recu_le': iso(t.created_at),
        'lien': ctx.admin(f'/admin/temoignages/testimonial/{t.pk}/change/')} for t in rows], **pagination}


@tool('lister_commentaires', 'Lister les commentaires',
      "Les commentaires laissés sous les épisodes ; par défaut ceux qui attendent une modération.",
      perms=('emissions.view_episodecomment',),
      properties={'statut': {'type': 'string', 'enum': ['pending', 'approved', 'rejected'],
                             'description': 'pending par défaut.'},
                  'episode': {'type': 'integer', 'description': "Identifiant d'un épisode."},
                  'limite': LIMITE, 'page': PAGE})
def lister_commentaires(ctx: Ctx, args: dict):
    from apps.emissions.models import EpisodeComment
    qs = EpisodeComment.objects.select_related('episode').filter(status=args.get('statut') or 'pending').order_by('-created_at')
    if args.get('episode'):
        qs = qs.filter(episode_id=args['episode'])
    rows, pagination = paginate(qs, args)
    return {'commentaires': [{
        'id': c.pk, 'nom': c.author_name, 'episode': c.episode.title, 'texte': c.body,
        'statut': c.get_status_display(), 'le': iso(c.created_at),
        'lien': ctx.admin(f'/admin/emissions/episodecomment/{c.pk}/change/')} for c in rows], **pagination}


@tool('lister_notifications', 'Lister les notifications',
      "Les notifications du site (brouillon, programmée, envoyée, échec) : origine, date prévue ou "
      "d'envoi, abonnés visés, reçues, échecs, clics. Donne aussi le nombre d'abonnés actifs.",
      perms=('notifications.view_pushcampaign',),
      properties={'statut': {'type': 'string', 'enum': ['draft', 'scheduled', 'sending', 'sent', 'failed']},
                  'depuis': {'type': 'string', 'format': 'date'}, 'limite': LIMITE, 'page': PAGE})
def lister_notifications(ctx: Ctx, args: dict):
    from apps.notifications.models import PushCampaign, PushSubscription
    from apps.planning_push.models import PlanPushSubscription
    qs = PushCampaign.objects.order_by('-created_at')
    if args.get('statut'):
        qs = qs.filter(status=args['statut'])
    if (d := date_arg(args, 'depuis')):
        qs = qs.filter(created_at__date__gte=d)
    rows, pagination = paginate(qs, args)
    return {
        'abonnes_actifs_site': PushSubscription.objects.filter(is_active=True).count(),
        'appareils_actifs_ltl_plan': PlanPushSubscription.objects.filter(is_active=True).count(),
        'notifications': [{
            'id': c.pk, 'titre': c.title, 'texte': c.body, 'origine': c.get_trigger_type_display(),
            'statut': c.get_status_display(), 'prevue_le': iso(c.scheduled_at), 'envoyee_le': iso(c.sent_at),
            'abonnes_vises': c.target_count, 'recues': c.delivered_count, 'echecs': c.failed_count,
            'clics': c.click_count, 'lien': ctx.admin(f'/admin/notifications/pushcampaign/{c.pk}/change/')}
            for c in rows],
        **pagination,
    }


# ---------------------------------------------------------------------------
# Site en ligne, grille, événements, planning
# ---------------------------------------------------------------------------
@tool('en_ligne_maintenant', 'Ce qui est en ligne maintenant',
      "Ce qu'un visiteur voit aujourd'hui sur ltltv.com : bannières du carrousel en diffusion, bande "
      "d'annonce, événements publics ouverts. Signale aussi ce qui est actif mais hors de ses dates.",
      perms=('banners.view_banner', 'announcements.view_announcement', 'events.view_event'))
def en_ligne_maintenant(ctx: Ctx, args: dict):
    from apps.announcements.models import Announcement
    from apps.banners.models import Banner
    from apps.events.models import Event
    user = ctx.user
    out = {}
    if user.has_perm('banners.view_banner'):
        active = list(Banner.objects.filter(is_active=True).order_by('order', '-created_at'))
        out['bannieres_en_diffusion'] = [
            {'id': b.pk, 'titre': b.title or '(sans titre)', 'type': b.get_kind_display(), 'clic_vers': b.link_url,
             'lien': ctx.admin(f'/admin/banners/banner/{b.pk}/change/')} for b in active if b.is_active_now]
        out['bannieres_actives_hors_dates'] = [
            {'id': b.pk, 'titre': b.title or '(sans titre)', 'du': iso(b.starts_at), 'au': iso(b.ends_at)}
            for b in active if not b.is_active_now]
    if user.has_perm('announcements.view_announcement'):
        on = [a for a in Announcement.objects.filter(is_active=True) if a.is_active_now]
        out['bande_d_annonce'] = [{'message': a.message, 'bouton': a.cta_label, 'lien_bouton': a.cta_url,
                                   'jusqu_au': iso(a.ends_at)} for a in on]
    if user.has_perm('events.view_event'):
        today = timezone.localdate()
        out['evenements_ouverts'] = [
            {'id': e.pk, 'titre': e.title, 'du': iso(e.start_date), 'au': iso(e.end_date),
             'inscriptions_ouvertes': e.is_registration_open, 'sur_le_site': ctx.site(f'/evenements/{e.slug}')}
            for e in Event.objects.filter(is_active=True, end_date__gte=today).order_by('start_date')]
    return out


@tool('programme_semaine', 'Grille TV de la semaine',
      "La grille TV publique d'une semaine (cette semaine par défaut) : jour, heure, titre, type, lieu.",
      perms=('programmes.view_weeklyprogram',),
      properties={'semaine': {'type': 'string', 'format': 'date',
                              'description': "N'importe quel jour de la semaine voulue (AAAA-MM-JJ)."}})
def programme_semaine(ctx: Ctx, args: dict):
    from apps.programmes.models import WeeklyProgram
    day = date_arg(args, 'semaine') or timezone.localdate()
    monday = day - timedelta(days=day.weekday())
    sunday = monday + timedelta(days=6)
    qs = (WeeklyProgram.objects.published().filter(date__gte=monday, date__lte=sunday)
          .select_related('program_type').order_by('date', 'start_time'))
    return {'du': iso(monday), 'au': iso(sunday), 'programmes': [{
        'jour': iso(p.date), 'debut': p.start_time.strftime('%H:%M') if p.start_time else None,
        'fin': p.end_time.strftime('%H:%M') if p.end_time else None, 'titre': p.title,
        'type': p.program_type.name if p.program_type_id else None, 'mode': p.get_mode_display(),
        'lieu': p.location, 'responsable': p.responsable,
        'lien': ctx.admin(f'/admin/programmes/weeklyprogram/{p.pk}/change/')} for p in qs]}


@tool('lister_evenements', 'Lister les événements publics',
      "Les événements publics du site (comme Mes Vacances avec LTL TV) : dates, horaire, actif, "
      "inscriptions ouvertes et nombre d'inscrits (jamais leurs noms ni leurs coordonnées).",
      perms=('events.view_event',),
      properties={'a_venir': {'type': 'boolean', 'description': 'Seulement ceux pas encore terminés (oui par défaut).'},
                  'limite': LIMITE})
def lister_evenements(ctx: Ctx, args: dict):
    from apps.events.models import Event
    qs = Event.objects.annotate(inscrits=Count('registrations')).order_by('-start_date')
    if args.get('a_venir', True):
        qs = qs.filter(end_date__gte=timezone.localdate()).order_by('start_date')
    return [{'id': e.pk, 'titre': e.title, 'du': iso(e.start_date), 'au': iso(e.end_date),
             'horaire': e.daily_time.strftime('%H:%M') if e.daily_time else None, 'actif': e.is_active,
             'inscriptions_ouvertes': e.is_registration_open, 'inscrits': e.inscrits,
             'lien': ctx.admin(f'/admin/events/event/{e.pk}/change/')} for e in qs[:limit_of(args, 20)]]


@tool('voir_planning', 'Voir le planning LTL Plan',
      "Le planning de l'équipe (LTL Plan) sur une période (aujourd'hui et les 7 jours suivants par "
      "défaut) : diffusions avec thème, orateur, statut et tâches ouvertes ; événements internes (live, "
      "réunion, vacances) ; tâches à faire avec leur responsable.",
      perms=('planning.view_broadcast', 'planning.view_event'),
      properties={'depuis': {'type': 'string', 'format': 'date'}, 'jusqua': {'type': 'string', 'format': 'date'},
                  'emission': {'type': 'string', 'description': "Code ou nom d'une émission du planning."}})
def voir_planning(ctx: Ctx, args: dict):
    from apps.planning.models import Broadcast, Event, EventStatus, Program
    start = date_arg(args, 'depuis') or timezone.localdate()
    end = date_arg(args, 'jusqua') or start + timedelta(days=7)
    if end < start:
        raise ToolError('« jusqua » doit être après « depuis ».')
    if (end - start).days > 62:
        raise ToolError('La période ne peut pas dépasser 2 mois.')
    user = ctx.user
    programs = {p.code: p.name for p in Program.objects.all()}
    out = {'du': iso(start), 'au': iso(end)}

    def who(u):
        return (u.get_full_name() or u.get_username()) if u else None

    if user.has_perm('planning.view_broadcast'):
        qs = Broadcast.objects.filter(air_date__gte=start, air_date__lte=end).select_related('speaker') \
            .prefetch_related('tasks__assignee').order_by('air_date', 'program')
        wanted = (args.get('emission') or '').strip().lower()
        rows = []
        for b in qs:
            name = programs.get(b.program, b.program)
            if wanted and wanted not in b.program.lower() and wanted not in name.lower():
                continue
            open_tasks = [t for t in b.tasks.all() if not t.done]
            rows.append({'date': iso(b.air_date), 'emission': name, 'theme': b.theme,
                         'orateur': b.speaker.name if b.speaker_id else None, 'statut': b.get_status_display(),
                         'taches_ouvertes': [{'tache': t.title, 'responsable': who(t.assignee),
                                              'avant_le': iso(t.due_date)} for t in open_tasks],
                         'lien': ctx.admin(f'/admin/planning/broadcast/{b.pk}/change/')})
        out['diffusions'] = rows
    if user.has_perm('planning.view_event'):
        qs = Event.objects.filter(start_date__lte=end, end_date__gte=start).exclude(status=EventStatus.CANCELLED) \
            .prefetch_related('speakers', 'tasks__assignee').order_by('start_date', 'start_time')
        out['evenements'] = [{
            'titre': e.title, 'type': e.get_kind_display(), 'du': iso(e.start_date), 'au': iso(e.end_date),
            'horaire': None if e.all_day or not e.start_time else e.start_time.strftime('%H:%M'),
            'lieu': e.location, 'statut': e.get_status_display(),
            'orateurs': [s.name for s in e.speakers.all()],
            'taches_ouvertes': [{'tache': t.title, 'responsable': who(t.assignee), 'avant_le': iso(t.due_date)}
                                for t in e.tasks.all() if t.status != 'done'],
            'lien': ctx.admin(f'/admin/planning/event/{e.pk}/change/')} for e in qs]
    return out


def visible_tools(user, scopes=frozenset({READ_SCOPE})) -> list[Tool]:
    return [t for t in TOOLS.values() if t.allowed(user, scopes)]


# Étape 2 : les outils de brouillons s'inscrivent dans TOOLS.
from . import tools_drafts  # noqa: E402,F401
# Étape 3 : publier, notifier, répondre, modérer.
from . import tools_publish  # noqa: E402,F401
