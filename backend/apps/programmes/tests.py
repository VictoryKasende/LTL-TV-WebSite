from datetime import date, datetime, time, timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.common.permissions import GROUP_EDITOR
from apps.emissions.models import Episode, Show

from .models import ProgramType, WeeklyProgram

User = get_user_model()


class WeeklyProgramQuerysetTests(TestCase):
    def setUp(self):
        today = timezone.localdate()
        self.past = WeeklyProgram.objects.create(
            title='Past event',
            date=today - timedelta(days=2),
            start_time=time(10, 0),
            status=WeeklyProgram.Status.PUBLISHED,
        )
        self.future = WeeklyProgram.objects.create(
            title='Future event',
            date=today + timedelta(days=3),
            start_time=time(10, 0),
            status=WeeklyProgram.Status.PUBLISHED,
        )
        self.draft = WeeklyProgram.objects.create(
            title='Draft future',
            date=today + timedelta(days=5),
            start_time=time(10, 0),
        )

    def test_published_filters_drafts(self):
        titles = set(WeeklyProgram.objects.published().values_list('title', flat=True))
        self.assertEqual(titles, {'Past event', 'Future event'})

    def test_upcoming_excludes_past(self):
        titles = set(WeeklyProgram.objects.upcoming().values_list('title', flat=True))
        self.assertIn('Future event', titles)
        self.assertIn('Draft future', titles)
        self.assertNotIn('Past event', titles)

    def test_upcoming_and_published_chain(self):
        titles = set(
            WeeklyProgram.objects.published().upcoming().values_list('title', flat=True)
        )
        self.assertEqual(titles, {'Future event'})

    def test_is_upcoming_property(self):
        self.assertTrue(self.future.is_upcoming)
        self.assertFalse(self.past.is_upcoming)


class WeeklyProgramApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        # Types are pre-seeded by migration 0003
        self.culte = ProgramType.objects.get(slug='culte')
        today = timezone.localdate()
        self.wp = WeeklyProgram.objects.create(
            title='Culte du dimanche',
            date=today + timedelta(days=1),
            start_time=time(10, 0),
            end_time=time(12, 30),
            program_type=self.culte,
            mode=WeeklyProgram.Mode.HYBRID,
            location='Kinshasa — Bandal',
            meeting_url='https://zoom.us/j/123',
            status=WeeklyProgram.Status.PUBLISHED,
        )

    def test_upcoming_endpoint_public(self):
        r = self.client.get('/api/v1/programmes/upcoming/')
        self.assertEqual(r.status_code, 200)
        slugs = [w['slug'] for w in r.json()]
        self.assertIn(self.wp.slug, slugs)

    def test_detail_serializer(self):
        r = self.client.get(f'/api/v1/programmes/{self.wp.slug}/')
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data['title'], 'Culte du dimanche')
        self.assertEqual(data['program_type']['slug'], 'culte')
        self.assertTrue(data['is_online_accessible'])

    def test_anon_cannot_create(self):
        r = self.client.post('/api/v1/programmes/', {
            'title': 'X', 'date': '2026-08-01', 'start_time': '10:00',
        }, format='json')
        self.assertIn(r.status_code, (401, 403))

    def test_editor_can_create(self):
        editor = User.objects.create_user(
            username='ed', email='ed@x.com', password='StrongPass123', is_staff=True,
        )
        editor.groups.add(Group.objects.create(name=GROUP_EDITOR))
        self.client.force_authenticate(editor)
        r = self.client.post('/api/v1/programmes/', {
            'title': 'Nouveau', 'date': '2026-08-01', 'start_time': '10:00',
            'mode': 'in_person',
        }, format='json')
        self.assertEqual(r.status_code, 201, r.content)

    def test_filter_by_program_type(self):
        r = self.client.get('/api/v1/programmes/?program_type=culte')
        self.assertEqual(r.status_code, 200)
        slugs = [w['slug'] for w in r.json()['results']]
        self.assertIn(self.wp.slug, slugs)

    def test_filter_by_date_range(self):
        today = timezone.localdate()
        r = self.client.get(
            f'/api/v1/programmes/?date_from={today.isoformat()}'
            f'&date_to={(today + timedelta(days=7)).isoformat()}'
        )
        self.assertEqual(r.status_code, 200)


class WeeklyProgramEpisodeLinkTests(TestCase):
    YT_ID = 'dQw4w9WgXcQ'

    def setUp(self):
        self.client = APIClient()
        self.show = Show.objects.create(title='Émission test', status=Show.Status.PUBLISHED)
        self.episode = Episode.objects.create(
            show=self.show, title='Épisode diffusé',
            youtube_url=f'https://youtu.be/{self.YT_ID}',
            status=Episode.Status.PUBLISHED,
        )

    def _program(self, **kwargs):
        return WeeklyProgram.objects.create(
            title='Diffusion', date=timezone.localdate(), start_time=time(20, 0),
            status=WeeklyProgram.Status.PUBLISHED, **kwargs,
        )

    def test_auto_links_episode_by_youtube_id(self):
        wp = self._program(youtube_url=f'https://www.youtube.com/watch?v={self.YT_ID}')
        self.assertEqual(wp.episode, self.episode)

    def test_api_exposes_episode_link(self):
        wp = self._program(episode=self.episode)
        r = self.client.get(f'/api/v1/programmes/{wp.slug}/')
        data = r.json()
        self.assertEqual(data['episode_slug'], self.episode.slug)
        self.assertEqual(data['episode_show_slug'], self.show.slug)

    def test_draft_episode_not_linked(self):
        self.episode.status = Episode.Status.DRAFT
        self.episode.save()
        wp = self._program(episode=self.episode)
        r = self.client.get(f'/api/v1/programmes/{wp.slug}/')
        self.assertIsNone(r.json()['episode_slug'])
        self.assertIsNone(r.json()['episode_show_slug'])


class ProgramTypeApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_seed_types_present(self):
        """Migration 0003 seeds 6 default types."""
        slugs = set(ProgramType.objects.values_list('slug', flat=True))
        self.assertGreaterEqual(len(slugs), 6)
        for expected in ('culte', 'formation', 'retraite', 'jeunesse',
                         'conference', 'rencontre'):
            self.assertIn(expected, slugs)

    def test_public_list(self):
        r = self.client.get('/api/v1/programmes/types/')
        self.assertEqual(r.status_code, 200)
        self.assertGreaterEqual(len(r.json()['results']), 6)


class ProgrammeFromEpisodeTests(TestCase):
    """Adding an episode puts it in the programme grid automatically."""

    def setUp(self):
        self.show = Show.objects.create(title='Émission grille', status=Show.Status.PUBLISHED)
        self.aired = timezone.make_aware(datetime(2026, 12, 20, 19, 30))

    def _episode(self, **kwargs):
        defaults = dict(
            show=self.show, title='Nouvel épisode', speaker='Apôtre',
            youtube_url='https://youtu.be/abcdefghijk', status=Episode.Status.PUBLISHED,
            aired_at=self.aired, duration_seconds=3600,
        )
        defaults.update(kwargs)
        return Episode.objects.create(**defaults)

    def test_published_episode_creates_linked_programme(self):
        ep = self._episode()
        wp = WeeklyProgram.objects.get(episode=ep)
        self.assertTrue(wp.auto_created)
        self.assertEqual(wp.title, 'Nouvel épisode')
        self.assertEqual(wp.responsable, 'Apôtre')
        self.assertEqual((wp.date, wp.start_time, wp.end_time),
                         (date(2026, 12, 20), time(19, 30), time(20, 30)))
        self.assertEqual(wp.status, WeeklyProgram.Status.PUBLISHED)
        self.assertEqual(wp.program_type.name, 'Émission')
        self.assertEqual(wp.mode, WeeklyProgram.Mode.ONLINE)

    def test_draft_episode_creates_nothing_until_published(self):
        ep = self._episode(status=Episode.Status.DRAFT)
        self.assertFalse(WeeklyProgram.objects.filter(episode=ep).exists())
        ep.status = Episode.Status.PUBLISHED
        ep.save()
        self.assertEqual(WeeklyProgram.objects.filter(episode=ep).count(), 1)

    def test_programme_follows_episode_changes(self):
        ep = self._episode()
        ep.title = 'Titre corrigé'
        ep.aired_at = self.aired + timedelta(days=1)
        ep.save()
        ep.status = Episode.Status.DRAFT
        ep.save()
        wp = WeeklyProgram.objects.get(episode=ep)
        self.assertEqual(wp.title, 'Titre corrigé')
        self.assertEqual(wp.date, date(2026, 12, 21))
        self.assertEqual(wp.status, WeeklyProgram.Status.DRAFT)
        self.assertEqual(WeeklyProgram.objects.count(), 1)

    def test_hand_edited_programme_no_longer_follows(self):
        ep = self._episode()
        WeeklyProgram.objects.filter(episode=ep).update(auto_created=False, title='Édité')
        ep.title = 'Autre titre'
        ep.save()
        self.assertEqual(WeeklyProgram.objects.get(episode=ep).title, 'Édité')
        self.assertEqual(WeeklyProgram.objects.count(), 1)

    def test_existing_programme_for_same_video_is_linked_not_duplicated(self):
        wp = WeeklyProgram.objects.create(
            title='Prévu', date=date(2026, 12, 20), start_time=time(20, 0),
            youtube_url='https://www.youtube.com/watch?v=abcdefghijk',
            status=WeeklyProgram.Status.PUBLISHED,
        )
        ep = self._episode()
        wp.refresh_from_db()
        self.assertEqual(wp.episode, ep)
        self.assertEqual(WeeklyProgram.objects.count(), 1)

    def test_deleting_episode_removes_its_auto_programme(self):
        ep = self._episode()
        ep.delete()
        self.assertFalse(WeeklyProgram.objects.exists())


class ProgrammeFromArticleTests(TestCase):
    """Publishing an article puts it in the programme grid automatically."""

    def setUp(self):
        from apps.articles.models import Article
        self.Article = Article
        self.client = APIClient()
        self.at = timezone.make_aware(datetime(2026, 12, 10, 9, 15))

    def _article(self, **kwargs):
        defaults = dict(
            title='Nouvel article', author_name='Maman Tanya', content_md='<p>Texte</p>',
            status=self.Article.Status.PUBLISHED, published_at=self.at,
        )
        defaults.update(kwargs)
        return self.Article.objects.create(**defaults)

    def test_published_article_creates_linked_programme(self):
        article = self._article()
        wp = WeeklyProgram.objects.get(article=article)
        self.assertTrue(wp.auto_created)
        self.assertEqual((wp.title, wp.responsable), ('Nouvel article', 'Maman Tanya'))
        self.assertEqual((wp.date, wp.start_time), (date(2026, 12, 10), time(9, 15)))
        self.assertEqual(wp.program_type.name, 'Article')
        self.assertEqual(wp.description, 'Texte')
        r = self.client.get(f'/api/v1/programmes/{wp.slug}/')
        self.assertEqual(r.json()['article_slug'], article.slug)

    def test_draft_article_creates_nothing_until_published(self):
        article = self._article(status=self.Article.Status.DRAFT)
        self.assertFalse(WeeklyProgram.objects.exists())
        article.status = self.Article.Status.PUBLISHED
        article.save()
        self.assertEqual(WeeklyProgram.objects.filter(article=article).count(), 1)

    def test_scheduled_article_programme_appears_with_it(self):
        later = timezone.now() + timedelta(days=3)
        article = self._article(published_at=later)
        wp = WeeklyProgram.objects.get(article=article)
        self.assertEqual(wp.published_at, later)
        self.assertFalse(WeeklyProgram.objects.published().filter(pk=wp.pk).exists())

    def test_programme_follows_article_and_goes_with_it(self):
        article = self._article()
        article.title = 'Titre corrigé'
        article.save()
        self.assertEqual(WeeklyProgram.objects.get(article=article).title, 'Titre corrigé')
        self.assertEqual(WeeklyProgram.objects.count(), 1)
        article.delete()
        self.assertFalse(WeeklyProgram.objects.exists())
