"""Menu de l'administration : les 6 espaces, leurs pages et leurs onglets.

Une seule source pour :
- le menu de gauche (gabarit ``unfold/helpers/navigation.html`` et la balise
  ``ltl_navigation``) ;
- les onglets en haut des listes (``UNFOLD["TABS"]``, voir ``unfold_tabs``).

Une page qui regroupe plusieurs tables les montre en onglets ; son lien dans
le menu mène au premier onglet que la personne a le droit de voir.

Ce module est importé par ``config/settings.py`` : il ne doit importer aucun
modèle au chargement.
"""
from __future__ import annotations

from django.urls import NoReverseMatch, reverse, reverse_lazy


def _tab(title: str, model: str) -> dict:
    """Un onglet = la liste d'une table. ``model`` = « app_label.modelname »."""
    app_label, model_name = model.split('.')
    return {
        'title': title,
        'model': model,
        'url_name': f'admin:{app_label}_{model_name}_changelist',
        'perm': f'{app_label}.view_{model_name}',
    }


def _page(title: str, icon: str, *tabs: dict, badge: str | None = None) -> dict:
    return {'title': title, 'icon': icon, 'tabs': list(tabs), 'badge': badge}


NAVIGATION = [
    {
        'key': 'accueil', 'title': 'Accueil', 'icon': 'home',
        'pages': [],  # lien direct vers le tableau de bord
    },
    {
        'key': 'publier', 'title': 'Publier', 'icon': 'smart_display',
        'pages': [
            _page('Émissions', 'live_tv', _tab('Émissions', 'emissions.show')),
            _page('Épisodes', 'video_library', _tab('Épisodes', 'emissions.episode')),
            _page('Séries d\'enseignement', 'video_stable', _tab('Séries', 'emissions.series')),
            _page('Articles', 'article', _tab('Articles', 'articles.article')),
            _page('Bannières de l\'accueil', 'view_carousel', _tab('Bannières', 'banners.banner')),
            _page('Programme de la semaine', 'calendar_view_week',
                  _tab('Programmes', 'programmes.weeklyprogram')),
        ],
    },
    {
        'key': 'planning', 'title': 'Planning', 'icon': 'calendar_month',
        'pages': [
            _page('Calendrier des diffusions', 'event_note',
                  _tab('Diffusions', 'planning.broadcast'),
                  _tab('Émissions du planning', 'planning.program')),
            _page('Productions', 'movie', _tab('Productions', 'planning.production')),
            _page('Événements internes', 'event', _tab('Événements internes', 'planning.event')),
            _page('Modèles de tâches', 'checklist', _tab('Modèles de tâches', 'planning.tasktemplate')),
            _page('Orateurs', 'record_voice_over', _tab('Orateurs', 'planning.speaker')),
            _page('Thèmes du mois', 'label', _tab('Thèmes du mois', 'planning.monthlytheme')),
        ],
    },
    {
        'key': 'audience', 'title': 'Audience', 'icon': 'campaign',
        'badge': 'apps.common.admin_nav.badge_audience',
        'pages': [
            _page('Notifications', 'notifications_active',
                  _tab('Campagnes du site', 'notifications.pushcampaign'),
                  _tab('Abonnés du site', 'notifications.pushsubscription'),
                  _tab('Appareils de l\'app', 'planning_push.planpushsubscription')),
            _page('Messages de contact', 'mail',
                  _tab('Messages', 'contacts.contactmessage'),
                  _tab('Réponses envoyées', 'contacts.contactreply'),
                  badge='apps.common.admin_nav.badge_contacts'),
            _page('Témoignages', 'reviews', _tab('Témoignages', 'temoignages.testimonial'),
                  badge='apps.common.admin_nav.badge_testimonials'),
            _page('Événements et inscriptions', 'how_to_reg',
                  _tab('Événements publics', 'events.event'),
                  _tab('Inscriptions', 'events.eventregistration')),
            _page('Bande d\'annonce', 'campaign', _tab('Bande d\'annonce', 'announcements.announcement')),
        ],
    },
    {
        'key': 'equipe', 'title': 'Équipe et accès', 'icon': 'group',
        'pages': [
            _page('Comptes et rôles', 'manage_accounts', _tab('Comptes', 'accounts.user')),
            _page('Membres du planning', 'badge', _tab('Membres et droits', 'planning.teammember')),
            _page('Départements', 'workspaces', _tab('Départements', 'planning.department')),
            _page('Appareils connectés', 'devices', _tab('Connexions à l\'app', 'planning.devicetoken')),
            _page('Connexions à Claude', 'smart_toy',
                  _tab('Journal des appels', 'mcp_server.mcpcall'),
                  _tab('Accès autorisés', 'oauth2_provider.accesstoken'),
                  _tab('Applications', 'oauth2_provider.application')),
        ],
    },
    {
        'key': 'reglages', 'title': 'Réglages', 'icon': 'tune',
        'pages': [
            _page('Catégories et types', 'category',
                  _tab('Catégories des émissions', 'emissions.category'),
                  _tab('Catégories des articles', 'articles.category'),
                  _tab('Types de programme', 'programmes.programtype')),
            _page('Rappels et e-mails', 'alarm',
                  _tab('Réglages', 'planning.remindersettings'),
                  _tab('Rappels automatiques', 'planning.reminderrule'),
                  _tab('Modèles d\'e-mail', 'planning.emailtemplate'),
                  _tab('Rappels envoyés', 'planning.sentreminder')),
            _page('Page « À propos »', 'info',
                  _tab('Page', 'about.aboutpage'),
                  _tab('Valeurs', 'about.corevalue'),
                  _tab('Équipe', 'about.teammember')),
            _page('Journal d\'activité', 'history', _tab('Historique du planning', 'planning.activity')),
        ],
    },
]

# Le bouton « + Créer » du menu : (libellé, icône, app_label.modelname).
QUICK_CREATE = [
    ('Épisode', 'video_library', 'emissions.episode'),
    ('Article', 'article', 'articles.article'),
    ('Notification', 'notifications_active', 'notifications.pushcampaign'),
    ('Diffusion du planning', 'event_note', 'planning.broadcast'),
    ('Événement public', 'event', 'events.event'),
]

# ---------------------------------------------------------------------------
# Onglets (UNFOLD["TABS"])
# ---------------------------------------------------------------------------
def _perm_check(perm: str):
    return lambda request: request.user.has_perm(perm)


def unfold_tabs() -> list[dict]:
    """Une entrée TABS par page à plusieurs onglets."""
    tabs = []
    for space in NAVIGATION:
        for page in space['pages']:
            if len(page['tabs']) < 2:
                continue
            tabs.append({
                'models': [t['model'] for t in page['tabs']],
                'items': [
                    {
                        'title': t['title'],
                        'link': reverse_lazy(t['url_name']),
                        'permission': _perm_check(t['perm']),
                    }
                    for t in page['tabs']
                ],
            })
    return tabs


# ---------------------------------------------------------------------------
# Menu de gauche, calculé pour la personne connectée
# ---------------------------------------------------------------------------
def _url(name: str) -> str | None:
    try:
        return reverse(name)
    except NoReverseMatch:
        return None


def badge_id(path: str | None) -> str | None:
    """Identifiant HTML fixe d'une pastille, pour la mettre à jour sans recharger."""
    if not path:
        return None
    return 'ltl-badge-' + path.rsplit('.', 1)[1].removeprefix('badge_')


def live_badges(request) -> list[dict]:
    """Toutes les pastilles du menu et leur nombre, pour la mise à jour automatique."""
    paths = []
    for space in NAVIGATION:
        paths.append(space.get('badge'))
        paths.extend(page.get('badge') for page in space['pages'])
    return [{'id': badge_id(p), 'n': _call_badge(p, request)} for p in paths if p]


def _call_badge(path: str | None, request) -> int:
    if not path:
        return 0
    from django.utils.module_loading import import_string
    try:
        return int(import_string(path)(request) or 0)
    except Exception:  # un compteur ne doit jamais casser le menu
        return 0


def build_navigation(request) -> list[dict]:
    """Les espaces visibles par la personne, avec liens, état actif et pastilles."""
    user = request.user
    path = request.path
    index_url = reverse('admin:index')
    spaces = []

    for space in NAVIGATION:
        if space['key'] == 'accueil':
            spaces.append({
                'key': 'accueil', 'title': space['title'], 'icon': space['icon'],
                'link': index_url, 'active': path == index_url, 'pages': [], 'badge': 0,
            })
            continue

        pages = []
        for page in space['pages']:
            allowed = [t for t in page['tabs'] if user.has_perm(t['perm'])]
            if not allowed:
                continue
            urls = [u for u in (_url(t['url_name']) for t in page['tabs']) if u]
            link = _url(allowed[0]['url_name'])
            if not link:
                continue
            pages.append({
                'title': page['title'],
                'icon': page['icon'],
                'link': link,
                'active': any(path.startswith(u) for u in urls),
                'badge': _call_badge(page.get('badge'), request),
                'badge_id': badge_id(page.get('badge')),
            })
        if not pages:
            continue
        spaces.append({
            'key': space['key'], 'title': space['title'], 'icon': space['icon'],
            'link': None, 'pages': pages,
            'active': any(p['active'] for p in pages),
            'badge': _call_badge(space.get('badge'), request),
            'badge_id': badge_id(space.get('badge')),
        })
    return spaces


def build_quick_create(request) -> list[dict]:
    items = []
    for title, icon, model in QUICK_CREATE:
        app_label, model_name = model.split('.')
        if not request.user.has_perm(f'{app_label}.add_{model_name}'):
            continue
        url = _url(f'admin:{app_label}_{model_name}_add')
        if url:
            items.append({'title': title, 'icon': icon, 'link': url})
    return items


def can_see_guide(user) -> bool:
    from apps.dashboard.views import _can_view_guide
    return _can_view_guide(user)


# ---------------------------------------------------------------------------
# Pastilles (nombre d'éléments qui attendent une action)
# ---------------------------------------------------------------------------
def badge_contacts(request) -> int:
    if not request.user.has_perm('contacts.view_contactmessage'):
        return 0
    from apps.contacts.models import ContactMessage
    return ContactMessage.objects.filter(status='new').count()


def badge_testimonials(request) -> int:
    if not request.user.has_perm('temoignages.view_testimonial'):
        return 0
    from apps.temoignages.models import Testimonial
    return Testimonial.objects.filter(status='pending').count()


def badge_audience(request) -> int:
    return badge_contacts(request) + badge_testimonials(request)
