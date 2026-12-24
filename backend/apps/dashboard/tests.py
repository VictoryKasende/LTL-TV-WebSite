from datetime import timedelta
from io import StringIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.articles.models import Article
from apps.common.permissions import GROUP_ADMIN, GROUP_EDITOR
from apps.contacts.models import ContactMessage
from apps.temoignages.models import Testimonial

from . import stats

User = get_user_model()


class StatsUnitTests(TestCase):
    def setUp(self):
        past = timezone.now() - timedelta(days=1)
        Article.objects.create(title='Published', content_md='x',
                               status=Article.Status.PUBLISHED, published_at=past)
        Article.objects.create(title='Draft', content_md='x')
        Testimonial.objects.create(author_name='Pending', story='x',
                                    status=Testimonial.Status.PENDING)
        ContactMessage.objects.create(name='Alice', email='a@x.com', message='hi')

    def test_content_kpis_shape(self):
        kpis = stats.content_kpis()
        self.assertIsInstance(kpis, list)
        self.assertGreater(len(kpis), 0)
        for k in kpis:
            self.assertIn('label', k)
            self.assertIn('value', k)
            self.assertIn('icon', k)

    def test_alerts_include_pending_testimonials(self):
        alerts = stats.moderation_alerts()
        self.assertTrue(any('témoignage' in a['label'].lower() for a in alerts))

    def test_alerts_include_new_contact(self):
        alerts = stats.moderation_alerts()
        self.assertTrue(any('contact' in a['label'].lower() for a in alerts))

    def test_recent_content_returns_publications(self):
        recent = stats.recent_content(limit=10)
        titles = [r['title'] for r in recent]
        self.assertIn('Published', titles)
        # Drafts should NOT appear
        self.assertNotIn('Draft', titles)

    def test_publications_chart_shape(self):
        chart = stats.publications_chart(days=30)
        self.assertIn('labels', chart)
        self.assertIn('series', chart)
        self.assertEqual(len(chart['labels']), 30)
        self.assertEqual(len(chart['series']), 3)
        for series in chart['series']:
            self.assertEqual(len(series['data']), 30)

    def test_full_snapshot_shape(self):
        snap = stats.full_snapshot()
        for key in ('generated_at', 'kpi', 'alerts', 'recent', 'publications_chart'):
            self.assertIn(key, snap)


class DashboardApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.editor = User.objects.create_user(
            username='ed', email='ed@x.com', password='StrongPass123', is_staff=True,
        )
        self.editor.groups.add(Group.objects.get_or_create(name=GROUP_EDITOR)[0])
        Article.objects.create(title='X', content_md='x',
                               status=Article.Status.PUBLISHED,
                               published_at=timezone.now() - timedelta(days=1))

    def test_anon_forbidden(self):
        r = self.client.get('/api/v1/dashboard/stats/')
        self.assertIn(r.status_code, (401, 403))

    def test_editor_can_read(self):
        self.client.force_authenticate(self.editor)
        r = self.client.get('/api/v1/dashboard/stats/')
        self.assertEqual(r.status_code, 200)
        self.assertIn('kpi', r.json())

    def test_kpi_endpoint_lightweight(self):
        self.client.force_authenticate(self.editor)
        r = self.client.get('/api/v1/dashboard/kpi/')
        self.assertEqual(r.status_code, 200)
        self.assertIn('kpi', r.json())
        self.assertNotIn('recent', r.json())

    def test_alerts_endpoint(self):
        Testimonial.objects.create(author_name='Pending', story='x')
        self.client.force_authenticate(self.editor)
        r = self.client.get('/api/v1/dashboard/alerts/')
        self.assertEqual(r.status_code, 200)
        self.assertGreater(len(r.json()['alerts']), 0)


class PromoteUserCommandTests(TestCase):
    def test_promote_editor(self):
        user = User.objects.create_user(username='u', email='u@x.com', password='x')
        out = StringIO()
        call_command('promote_user', 'u@x.com', 'editor', stdout=out)
        user.refresh_from_db()
        self.assertTrue(user.is_staff)
        self.assertTrue(user.groups.filter(name=GROUP_EDITOR).exists())

    def test_promote_admin_sets_staff(self):
        user = User.objects.create_user(username='u2', email='u2@x.com', password='x')
        call_command('promote_user', 'u2@x.com', 'admin', stdout=StringIO())
        user.refresh_from_db()
        self.assertTrue(user.is_staff)
        self.assertTrue(user.groups.filter(name=GROUP_ADMIN).exists())

    def test_remove_flag(self):
        user = User.objects.create_user(username='u3', email='u3@x.com', password='x')
        user.groups.add(Group.objects.get_or_create(name=GROUP_EDITOR)[0])
        call_command('promote_user', 'u3@x.com', 'editor', '--remove', stdout=StringIO())
        user.refresh_from_db()
        self.assertFalse(user.groups.filter(name=GROUP_EDITOR).exists())

    def test_unknown_email_raises(self):
        from django.core.management.base import CommandError
        with self.assertRaises(CommandError):
            call_command('promote_user', 'nobody@x.com', 'admin', stdout=StringIO())


class AdminHomeTests(TestCase):
    """Tableau de bord de l'admin (apps.dashboard.home) et sa mise à jour automatique."""

    def setUp(self):
        from django.core.cache import cache
        from django.test import Client
        cache.clear()
        self.root = User.objects.create_superuser(username='root', email='root@ltltv.com', password='x',
                                                  first_name='Victory')
        self.client = Client()

    def _redac(self):
        from django.contrib.auth.models import Permission
        u = User.objects.create_user(username='redac', email='r@x.com', password='x', is_staff=True)
        u.user_permissions.add(*Permission.objects.filter(codename__in=['view_article', 'view_episode']))
        return u

    def test_home_page_shows_every_block_to_an_admin(self):
        Article.objects.create(title='Brouillon', content_md='x')
        ContactMessage.objects.create(name='Alice', email='a@x.com', message='hi')
        self.client.force_login(self.root)
        html = self.client.get('/admin/').content.decode()
        for text in ('Bonjour Victory', 'À traiter maintenant', 'Article(s) en brouillon',
                     'Message(s) de contact sans réponse', "Aujourd'hui à l'antenne",
                     'Le site en chiffres', 'Épisodes publiés', 'Publications des 12 dernières semaines',
                     'Dernières notifications envoyées', 'Activité récente',
                     'hx-get="/admin/tableau-de-bord/blocs/"'):
            self.assertIn(text, html.replace('&#x27;', "'"))
        # Au premier chargement, les pastilles ne sont pas dupliquées.
        self.assertNotIn('hx-swap-oob', html)

    def test_blocks_endpoint_refreshes_blocks_and_menu_badges(self):
        ContactMessage.objects.create(name='Alice', email='a@x.com', message='hi')
        self.client.force_login(self.root)
        response = self.client.get('/admin/tableau-de-bord/blocs/')
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('À traiter maintenant', html)
        self.assertIn('id="ltl-badge-audience"', html)
        self.assertIn('hx-swap-oob="true"', html)
        self.assertNotIn('<nav', html)  # seulement les blocs, pas la page entière

    def test_blocks_endpoint_is_for_staff_only(self):
        response = self.client.get('/admin/tableau-de-bord/blocs/')
        self.assertEqual(response.status_code, 302)

    def test_editor_sees_only_their_blocks(self):
        from django.test import RequestFactory
        from . import home
        request = RequestFactory().get('/admin/')
        request.user = self._redac()
        Article.objects.create(title='Brouillon', content_md='x')
        ContactMessage.objects.create(name='Alice', email='a@x.com', message='hi')
        ctx = home.dashboard_context(request)
        self.assertNotIn('ltl_health', ctx)
        self.assertEqual([c['label'] for c in ctx['ltl_figures']],
                         ['Épisodes publiés', 'Articles publiés', 'Vues au total'])
        self.assertIsNone(ctx['ltl_on_air'])
        self.assertIsNone(ctx['ltl_pushes'])
        self.assertEqual([t['space'] for t in ctx['ltl_todos']], ['Publier'])

    def test_today_on_air_lists_broadcasts_and_unassigned_tasks(self):
        from django.test import RequestFactory
        from apps.planning.models import Broadcast, BroadcastTask, Program
        from . import home
        Program.objects.create(code='raf', name='Rafraîchissement')
        b = Broadcast.objects.create(program='raf', air_date=timezone.localdate(), theme='La grâce')
        BroadcastTask.objects.create(broadcast=b, title='Monter la vidéo')
        request = RequestFactory().get('/admin/')
        request.user = self.root
        air = home.on_air_today(request)
        self.assertEqual(air['rows'][0]['title'], 'Rafraîchissement')
        self.assertEqual(air['rows'][0]['state'], '1 tâche(s) ouverte(s)')
        planning = [t for t in home.todos(request) if t['space'] == 'Planning']
        self.assertEqual(planning[0]['n'], 1)


class DashboardFiguresTests(TestCase):
    """Chiffres, graphique et palmarès du tableau de bord."""

    def setUp(self):
        from django.test import RequestFactory
        self.request = RequestFactory().get('/admin/')
        self.request.user = User.objects.create_superuser(username='root', email='root@ltltv.com', password='x')

    def test_figures_count_published_content_and_this_month(self):
        from . import home
        past = timezone.now() - timedelta(days=60)
        Article.objects.create(title='Ancien', content_md='x', status=Article.Status.PUBLISHED, published_at=past)
        Article.objects.create(title='Récent', content_md='x', status=Article.Status.PUBLISHED,
                               published_at=timezone.now(), view_count=40)
        Article.objects.create(title='Brouillon', content_md='x')
        figures = {c['label']: c for c in home.key_figures(self.request)}
        self.assertEqual(figures['Articles publiés']['value'], 2)
        self.assertEqual(figures['Articles publiés']['delta'], 1)
        self.assertEqual(figures['Vues au total']['value'], 40)

    def test_chart_buckets_this_week(self):
        from . import home
        Article.objects.create(title='Cette semaine', content_md='x', status=Article.Status.PUBLISHED,
                               published_at=timezone.now())
        chart = home.publications_by_week(self.request)
        self.assertEqual(len(chart['bars']), 12)
        self.assertTrue(chart['bars'][-1]['is_current'])
        self.assertEqual(chart['bars'][-1]['articles'], 1)
        self.assertEqual(chart['articles'], 1)

    def test_most_viewed_orders_by_views(self):
        from . import home
        Article.objects.create(title='Peu lu', content_md='x', status='published', published_at=timezone.now(), view_count=3)
        Article.objects.create(title='Très lu', content_md='x', status='published', published_at=timezone.now(), view_count=90)
        top = home.most_viewed(self.request)
        self.assertEqual([a['title'] for a in top['articles']], ['Très lu', 'Peu lu'])
        self.assertEqual(top['articles'][0]['pct'], 100)
