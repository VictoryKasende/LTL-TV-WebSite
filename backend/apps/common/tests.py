"""Smoke tests for base building blocks. Kept minimal — each domain
app will add its own coverage."""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from apps.common.permissions import _has_group, GROUP_ADMIN, GROUP_EDITOR

User = get_user_model()


class RoleHelperTests(TestCase):
    def setUp(self):
        self.admin_group = Group.objects.create(name=GROUP_ADMIN)
        self.editor_group = Group.objects.create(name=GROUP_EDITOR)

    def test_superuser_always_passes(self):
        u = User.objects.create_superuser(username='root', email='root@ltltv.com', password='x')
        self.assertTrue(_has_group(u, (GROUP_ADMIN,)))
        self.assertTrue(_has_group(u, (GROUP_EDITOR,)))

    def test_anonymous_never_passes(self):
        from django.contrib.auth.models import AnonymousUser
        self.assertFalse(_has_group(AnonymousUser(), (GROUP_ADMIN,)))

    def test_group_membership(self):
        u = User.objects.create_user(username='e', email='e@x.com', password='x')
        u.groups.add(self.editor_group)
        self.assertFalse(_has_group(u, (GROUP_ADMIN,)))
        self.assertTrue(_has_group(u, (GROUP_ADMIN, GROUP_EDITOR)))


class SpoofedForwardedForTests(TestCase):
    """Rate limits must key on the IP nginx saw, not on what the client
    claims in X-Forwarded-For."""

    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def test_rotating_forged_xff_does_not_bypass_throttle(self):
        statuses = []
        for i in range(6):  # `contact` scope allows 5/hour
            r = self.client.post(
                '/api/v1/contacts/',
                {'name': 'N', 'email': 'n@x.com', 'message': 'hi'},
                format='json',
                HTTP_X_FORWARDED_FOR=f'10.0.0.{i}, 203.0.113.7',
            )
            statuses.append(r.status_code)
        self.assertEqual(statuses, [201] * 5 + [429])


class InternalUrlChoicesTests(TestCase):
    """The banner / announcement link picker suggests episodes as a deep
    link that opens and plays the episode, not the show page."""

    def test_episodes_of_any_show_are_suggested_as_playing_deep_links(self):
        from apps.common.admin_widgets import internal_url_choices
        from apps.emissions.models import Episode, Show

        show = Show.objects.create(title='Émission lien', status=Show.Status.PUBLISHED)
        episode = Episode.objects.create(
            show=show, title='Épisode lien', youtube_url='https://youtu.be/dQw4w9WgXcQ',
            status=Episode.Status.PUBLISHED,
        )
        Episode.objects.create(
            show=show, title='Brouillon caché', youtube_url='https://youtu.be/dQw4w9WgXcQ',
            status=Episode.Status.DRAFT,
        )

        urls = dict(internal_url_choices())
        deep_link = f'/emissions/{show.slug}?episode={episode.slug}&play=1'
        self.assertIn(deep_link, urls)
        self.assertEqual(urls[deep_link], 'Épisode — Émission lien — Épisode lien')
        self.assertFalse(any('Brouillon' in label for label in urls.values()))


class AdminNavigationTests(TestCase):
    """Le menu de gauche (apps/common/admin_nav.py) et ses onglets."""

    def setUp(self):
        from django.test import RequestFactory
        self.factory = RequestFactory()

    def _request(self, user, path='/admin/'):
        request = self.factory.get(path)
        request.user = user
        return request

    def test_every_tab_points_to_a_registered_admin_list(self):
        from django.contrib import admin
        from django.apps import apps as django_apps
        from apps.common.admin_nav import NAVIGATION, QUICK_CREATE
        models = [t['model'] for s in NAVIGATION for p in s['pages'] for t in p['tabs']]
        models += [m for _, _, m in QUICK_CREATE]
        for label in models:
            model = django_apps.get_model(label)
            self.assertIn(model, admin.site._registry, label)

    def test_every_admin_list_is_in_the_menu(self):
        """Aucune table de l'admin ne doit disparaître du menu."""
        from django.contrib import admin
        from apps.common.admin_nav import NAVIGATION
        in_menu = {t['model'] for s in NAVIGATION for p in s['pages'] for t in p['tabs']}
        # Déjà absentes de l'ancien menu : rôles (gérés dans « Comptes et
        # rôles »), mots-clés, commentaires et images de bannière (en ligne).
        ignored = {'auth.group', 'taggit.tag', 'emissions.episodecomment', 'banners.bannerimage'}
        for model in admin.site._registry:
            label = model._meta.label_lower
            if label in ignored or model._meta.proxy and label not in in_menu:
                continue
            self.assertIn(label, in_menu, f'{label} manque dans le menu')

    def test_superuser_sees_the_six_spaces(self):
        from apps.common.admin_nav import build_navigation
        root = User.objects.create_superuser(username='root', email='root@ltltv.com', password='x')
        spaces = build_navigation(self._request(root))
        self.assertEqual([s['key'] for s in spaces],
                         ['accueil', 'publier', 'planning', 'audience', 'equipe', 'reglages'])

    def test_a_scoped_user_only_sees_what_their_permissions_allow(self):
        from django.contrib.auth.models import Permission
        from apps.common.admin_nav import build_navigation
        u = User.objects.create_user(username='redac', email='r@x.com', password='x', is_staff=True)
        u.user_permissions.add(Permission.objects.get(codename='view_article'))
        spaces = build_navigation(self._request(u))
        self.assertEqual([s['key'] for s in spaces], ['accueil', 'publier'])
        self.assertEqual([p['title'] for p in spaces[1]['pages']], ['Articles'])

    def test_a_merged_page_links_to_the_first_tab_the_user_may_open(self):
        from django.contrib.auth.models import Permission
        from apps.common.admin_nav import build_navigation
        u = User.objects.create_user(username='cat', email='c@x.com', password='x', is_staff=True)
        u.user_permissions.add(Permission.objects.get(codename='view_category', content_type__app_label='articles'))
        reglages = [s for s in build_navigation(self._request(u)) if s['key'] == 'reglages'][0]
        self.assertEqual(reglages['pages'][0]['link'], '/admin/articles/category/')

    def test_page_is_active_on_any_of_its_tabs(self):
        from apps.common.admin_nav import build_navigation
        root = User.objects.create_superuser(username='root', email='root@ltltv.com', password='x')
        spaces = build_navigation(self._request(root, '/admin/planning/sentreminder/'))
        reglages = [s for s in spaces if s['key'] == 'reglages'][0]
        self.assertTrue(reglages['active'])
        active = [p['title'] for p in reglages['pages'] if p['active']]
        self.assertEqual(active, ['Rappels et e-mails'])

    def test_audience_badge_counts_new_messages_and_pending_testimonials(self):
        from apps.common.admin_nav import badge_audience
        from apps.contacts.models import ContactMessage
        root = User.objects.create_superuser(username='root', email='root@ltltv.com', password='x')
        before = badge_audience(self._request(root))
        ContactMessage.objects.create(name='A', email='a@x.com', subject='s', message='m', status='new')
        self.assertEqual(badge_audience(self._request(root)), before + 1)

    def test_admin_pages_render_the_new_menu(self):
        from django.test import Client
        root = User.objects.create_superuser(username='root', email='root@ltltv.com', password='x')
        client = Client()
        client.force_login(root)
        for url in ('/admin/', '/admin/planning/reminderrule/', '/admin/contacts/contactmessage/'):
            response = client.get(url)
            self.assertEqual(response.status_code, 200, url)
            html = response.content.decode()
            self.assertIn('ltl-nav', html, url)
            self.assertIn('Rappels et e-mails', html, url)
        # Les onglets de la page fusionnée apparaissent sur la liste.
        html = client.get('/admin/planning/sentreminder/').content.decode()
        self.assertIn('Rappels automatiques', html)
        self.assertIn('Rappels envoyés', html)


class QuickActionsTests(TestCase):
    """Actions sur les lignes des listes, sans recharger (apps/common/admin_quick.py)."""

    def setUp(self):
        from django.test import Client
        self.root = User.objects.create_superuser(username='root', email='root@ltltv.com', password='x')
        self.client = Client()
        self.client.force_login(self.root)

    def test_article_publish_and_unpublish_from_the_list(self):
        from apps.articles.models import Article
        a = Article.objects.create(title='Noël', content_md='x')
        html = self.client.get('/admin/articles/article/').content.decode()
        self.assertIn(f'/admin/articles/article/{a.pk}/rapide/publish/', html)
        # Publier envoie une notification : la fenêtre de confirmation de l'admin s'ouvre
        # (pas celle du navigateur : aucun hx-confirm).
        self.assertIn('data-ltl-confirm=', html)
        self.assertNotIn('hx-confirm=', html)

        r = self.client.post(f'/admin/articles/article/{a.pk}/rapide/publish/')
        self.assertEqual(r.status_code, 200)
        a.refresh_from_db()
        self.assertEqual(a.status, Article.Status.PUBLISHED)
        html = r.content.decode()
        self.assertIn(f'id="ltl-quick-article-{a.pk}"', html)
        self.assertIn('Publié', html)
        self.assertIn('Article : publication faite.', html)  # message de confirmation
        self.assertIn('id="ltl-badge-audience"', html)  # pastilles du menu à jour

        self.client.post(f'/admin/articles/article/{a.pk}/rapide/unpublish/')
        a.refresh_from_db()
        self.assertEqual(a.status, Article.Status.DRAFT)

    def test_contact_message_read_then_handled_updates_the_badge(self):
        from apps.contacts.models import ContactMessage
        m = ContactMessage.objects.create(name='A', email='a@x.com', message='m')
        r = self.client.post(f'/admin/contacts/contactmessage/{m.pk}/rapide/read/')
        m.refresh_from_db()
        self.assertEqual(m.status, ContactMessage.Status.READ)
        self.assertIn('id="ltl-badge-contacts" class="ltl-nav-badge" hx-swap-oob="true" hidden', r.content.decode())
        self.client.post(f'/admin/contacts/contactmessage/{m.pk}/rapide/handled/')
        m.refresh_from_db()
        self.assertEqual(m.status, ContactMessage.Status.HANDLED)
        self.assertEqual(m.handled_by, self.root)

    def test_testimonial_approve_and_feature(self):
        from apps.temoignages.models import Testimonial
        t = Testimonial.objects.create(author_name='B', story='x')
        self.client.post(f'/admin/temoignages/testimonial/{t.pk}/rapide/approve/')
        self.client.post(f'/admin/temoignages/testimonial/{t.pk}/rapide/feature/')
        t.refresh_from_db()
        self.assertEqual(t.status, Testimonial.Status.APPROVED)
        self.assertTrue(t.is_featured)
        r = self.client.post(f'/admin/temoignages/testimonial/{t.pk}/rapide/unfeature/')
        self.assertIn('aria-checked="false"', r.content.decode())

    def test_action_is_written_to_the_admin_history(self):
        from django.contrib.admin.models import LogEntry
        from apps.contacts.models import ContactMessage
        m = ContactMessage.objects.create(name='A', email='a@x.com', message='m')
        self.client.post(f'/admin/contacts/contactmessage/{m.pk}/rapide/handled/')
        self.assertTrue(LogEntry.objects.filter(object_id=str(m.pk), change_message='Message traité.').exists())

    def test_unavailable_action_get_and_missing_rights_are_refused(self):
        from django.contrib.auth.models import Permission
        from django.test import Client
        from apps.contacts.models import ContactMessage
        m = ContactMessage.objects.create(name='A', email='a@x.com', message='m', status='handled')
        url = f'/admin/contacts/contactmessage/{m.pk}/rapide/'
        self.assertEqual(self.client.post(url + 'read/').status_code, 400)   # déjà traité
        self.assertEqual(self.client.get(url + 'handled/').status_code, 405)  # POST seulement

        viewer = User.objects.create_user(username='v', email='v@x.com', password='x', is_staff=True)
        viewer.user_permissions.add(Permission.objects.get(codename='view_contactmessage'))
        other = Client()
        other.force_login(viewer)
        m.status = 'new'
        m.save(update_fields=['status'])
        self.assertEqual(other.post(url + 'read/').status_code, 403)
        m.refresh_from_db()
        self.assertEqual(m.status, 'new')

    def test_csrf_token_is_required(self):
        from django.test import Client
        from apps.contacts.models import ContactMessage
        m = ContactMessage.objects.create(name='A', email='a@x.com', message='m')
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.root)
        self.assertEqual(strict.post(f'/admin/contacts/contactmessage/{m.pk}/rapide/read/').status_code, 403)
        html = strict.get('/admin/contacts/contactmessage/').content.decode()
        self.assertIn('id="ltl-csrf"', html)


class AdminLoginPageTests(TestCase):
    """La page de connexion de l'admin, en français et claire en cas d'erreur."""

    def test_login_page_is_in_french(self):
        from django.test import Client
        html = Client().get('/admin/login/').content.decode()
        for text in ('Connexion', 'Adresse e-mail', 'Mot de passe', 'Se connecter', 'Retour au site'):
            self.assertIn(text, html)
        self.assertNotIn('Welcome back', html)

    def test_wrong_credentials_show_a_simple_message_and_keep_the_email(self):
        from django.test import Client
        User.objects.create_user(username='staff', email='staff@ltltv.com', password='bon-mot-de-passe', is_staff=True)
        r = Client().post('/admin/login/', {'username': 'staff@ltltv.com', 'password': 'faux'})
        html = r.content.decode().replace('&#x27;', "'")
        self.assertIn('Adresse e-mail ou mot de passe incorrect', html)
        self.assertIn('value="staff@ltltv.com"', html)

    def test_right_credentials_open_the_admin(self):
        from django.test import Client
        User.objects.create_user(username='staff2', email='staff2@ltltv.com', password='bon-mot-de-passe', is_staff=True)
        r = Client().post('/admin/login/?next=/admin/', {'username': 'staff2@ltltv.com', 'password': 'bon-mot-de-passe'})
        self.assertEqual(r.status_code, 302)

    def test_login_without_next_in_url_lands_on_the_admin(self):
        """Ouvrir /admin/login/ directement puis se connecter mène à l'admin, pas à /accounts/profile/."""
        from django.test import Client
        User.objects.create_user(username='staff3', email='staff3@ltltv.com', password='bon-mot-de-passe', is_staff=True)
        c = Client()
        html = c.get('/admin/login/').content.decode()
        self.assertIn('name="next" value="/admin/"', html)
        r = c.post('/admin/login/', {'username': 'staff3@ltltv.com', 'password': 'bon-mot-de-passe', 'next': '/admin/'})
        self.assertEqual(r['Location'], '/admin/')
        r = Client().post('/admin/login/', {'username': 'staff3@ltltv.com', 'password': 'bon-mot-de-passe'})
        self.assertEqual(r['Location'], '/admin/')

    def test_login_keeps_the_requested_page(self):
        """Le lien vers une page précise (ou l'autorisation de Claude) y ramène après connexion."""
        from django.test import Client
        User.objects.create_user(username='staff4', email='staff4@ltltv.com', password='bon-mot-de-passe', is_staff=True)
        c = Client()
        html = c.get('/admin/login/?next=/admin/emissions/episode/').content.decode()
        self.assertIn('name="next" value="/admin/emissions/episode/"', html)
        r = c.post('/admin/login/', {'username': 'staff4@ltltv.com', 'password': 'bon-mot-de-passe', 'next': '/admin/emissions/episode/'})
        self.assertEqual(r['Location'], '/admin/emissions/episode/')


class StaticVersionTests(TestCase):
    """Les fichiers de l'admin portent un numéro de version (cache des navigateurs)."""

    def test_admin_pages_link_versioned_files(self):
        import re
        from django.test import Client
        html = Client().get('/admin/login/').content.decode()
        self.assertRegex(html, r'/static/admin/ltl-admin\.css\?v=[0-9a-f]{10}')
        self.assertRegex(html, r'/static/admin/ltl-admin\.js\?v=[0-9a-f]{10}')
        self.assertTrue(re.search(r'ltl-admin\.css\?v=(?!0")', html))


class AdminLogoutPageTests(TestCase):
    """La page affichée après la déconnexion a le style de la page de connexion."""

    def test_logout_page_is_styled_and_in_french(self):
        from django.test import Client
        root = User.objects.create_superuser(username='root', email='root@ltltv.com', password='x')
        client = Client()
        client.force_login(root)
        r = client.post('/admin/logout/')
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        for text in ('À bientôt', 'Se reconnecter', 'ltl-login-brand', 'Tout LTL TV au même endroit'):
            self.assertIn(text, html)
        self.assertNotIn('successfully logged out', html)
        self.assertRegex(html, r'/static/admin/ltl-admin\.css\?v=')
        # Toujours une vraie déconnexion.
        self.assertEqual(client.get('/admin/').status_code, 302)


class AdminListPageTests(TestCase):
    """Listes de l'admin : recherche, filtres en listes déroulantes, actions groupées, en français."""

    def setUp(self):
        from django.test import Client
        self.root = User.objects.create_superuser(username='root', email='root@ltltv.com', password='x')
        self.client = Client()
        self.client.force_login(self.root)

    def test_list_page_is_french_and_has_the_list_wrapper(self):
        from apps.articles.models import Article
        Article.objects.create(title='Un article', content_md='x')
        html = self.client.get('/admin/articles/article/').content.decode()
        for text in ('id="ltl-list"', 'name="q"', 'Rechercher dans les articles', 'data-ltl-filter',
                     'id="ltl-bulkbar"', 'Choisir une action', 'Appliquer'):
            self.assertIn(text, html)
        for english in ('Type to search', 'Select action', '>Filters<', '>Run<'):
            self.assertNotIn(english, html)

    def test_search_filters_the_list(self):
        from apps.articles.models import Article
        Article.objects.create(title='Noël à Kinshasa', content_md='x')
        Article.objects.create(title='Pâques', content_md='x')
        html = self.client.get('/admin/articles/article/', {'q': 'Noël'}).content.decode()
        self.assertIn('Noël à Kinshasa', html)
        self.assertNotIn('Pâques', html)
        self.assertIn('Tout effacer', html)

    def test_empty_search_shows_a_friendly_message(self):
        html = self.client.get('/admin/articles/article/', {'q': 'introuvable'}).content.decode()
        self.assertIn('Aucun résultat', html)

    def test_bulk_action_redirects_back_to_the_list_with_a_message(self):
        from apps.articles.models import Article
        a = Article.objects.create(title='Brouillon', content_md='x')
        r = self.client.post('/admin/articles/article/', {
            'action': 'archive_selected', '_selected_action': [a.pk], 'index': 0,
        }, follow=True)
        html = r.content.decode()
        self.assertIn('id="ltl-list"', html)
        self.assertIn('data-ltl-flashes', html)  # le message part en bas à droite
        a.refresh_from_db()
        self.assertEqual(a.status, Article.Status.ARCHIVED)


class AdminChangeFormTests(TestCase):
    """Fiches de modification : en-tête, sections en cartes, barre d'enregistrement en français."""

    def setUp(self):
        from django.test import Client
        self.root = User.objects.create_superuser(username='root', email='root@ltltv.com', password='x')
        self.client = Client()
        self.client.force_login(self.root)

    def test_change_form_layout(self):
        from apps.articles.models import Article
        a = Article.objects.create(title='Noël à LTL', content_md='x')
        r = self.client.get(f'/admin/articles/article/{a.pk}/change/')
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        for text in ('ltl-form-head', 'Noël à LTL', 'Brouillon', 'Historique', 'ltl-form-sections',
                     'class="module ltl-section', 'data-ltl-form', 'Enregistrer et rester', 'Supprimer',
                     'Modifications non enregistrées'):
            self.assertIn(text, html)
        self.assertNotIn('Save and continue editing', html)

    def test_add_form_and_errors_are_explained(self):
        r = self.client.post('/admin/articles/article/add/', {'title': ''})
        self.assertEqual(r.status_code, 200)
        html = r.content.decode().replace('&#x27;', "'")
        self.assertIn('Nouveau : article', html)
        self.assertIn('La fiche n’a pas été enregistrée', html)

    def test_save_still_works(self):
        from apps.contacts.models import ContactMessage
        m = ContactMessage.objects.create(name='A', email='a@x.com', message='m')
        url = f'/admin/contacts/contactmessage/{m.pk}/change/'
        html = self.client.get(url).content.decode()
        self.assertIn('ltl-savebar', html)


class QuickTogglesTests(TestCase):
    """« Actif » et autres oui/non en interrupteurs instantanés dans les listes."""

    def setUp(self):
        from django.test import Client
        self.root = User.objects.create_superuser(username='root', email='root@ltltv.com', password='x')
        self.client = Client()
        self.client.force_login(self.root)

    def test_banner_active_switch_and_on_air_chip(self):
        from apps.banners.models import Banner
        b = Banner.objects.create(title='Noël', is_active=True)
        html = self.client.get('/admin/banners/banner/').content.decode()
        self.assertIn(f'/admin/banners/banner/{b.pk}/rapide/toggle-is_active/', html)
        self.assertIn('role="switch"', html)
        self.assertIn('ltl-chip', html)  # « Diffusion actuelle » : pastille, pas icône
        r = self.client.post(f'/admin/banners/banner/{b.pk}/rapide/toggle-is_active/')
        self.assertEqual(r.status_code, 200)
        b.refresh_from_db()
        self.assertFalse(b.is_active)
        self.assertIn('aria-checked="false"', r.content.decode())

    def test_unknown_field_cannot_be_toggled(self):
        from apps.banners.models import Banner
        b = Banner.objects.create(title='Noël')
        r = self.client.post(f'/admin/banners/banner/{b.pk}/rapide/toggle-order/')
        self.assertEqual(r.status_code, 400)

    def test_account_switch_asks_first_and_never_disables_yourself(self):
        other = User.objects.create_user(username='o', email='o@x.com', password='x')
        html = self.client.get('/admin/accounts/user/').content.decode()
        self.assertIn('data-ltl-confirm="Ce compte ne pourra plus se connecter', html)
        r = self.client.post(f'/admin/accounts/user/{self.root.pk}/rapide/toggle-is_active/')
        self.assertEqual(r.status_code, 400)
        self.root.refresh_from_db()
        self.assertTrue(self.root.is_active)
        self.client.post(f'/admin/accounts/user/{other.pk}/rapide/toggle-is_active/')
        other.refresh_from_db()
        self.assertFalse(other.is_active)

    def test_reminder_rule_active_switch(self):
        from apps.planning.models import ReminderRule
        rule = ReminderRule.objects.first() or ReminderRule.objects.create(target='speaker', days_before=7)
        before = rule.active
        self.client.post(f'/admin/planning/reminderrule/{rule.pk}/rapide/toggle-active/')
        rule.refresh_from_db()
        self.assertEqual(rule.active, not before)


class AdminFormSectionsTests(TestCase):
    def setUp(self):
        from django.test import Client
        self.root = User.objects.create_superuser(username='root', email='root@ltltv.com', password='x')
        self.client = Client()
        self.client.force_login(self.root)

    def test_seo_section_is_folded_and_favicon_is_ltl(self):
        from apps.articles.models import Article
        a = Article.objects.create(title='Noël', content_md='x')
        html = self.client.get(f'/admin/articles/article/{a.pk}/change/').content.decode()
        self.assertIn('<details class="module ltl-section ltl-section-collapsible', html)
        self.assertIn('Facultatif · cliquez pour ouvrir', html)
        self.assertIn('/static/admin/favicon.svg', html)
