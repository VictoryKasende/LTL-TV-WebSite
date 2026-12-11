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
