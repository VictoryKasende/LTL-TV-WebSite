"""Connecteur Claude LTL TV (MCP) : connexion OAuth, protocole et outils de lecture."""
import base64
import hashlib
import json
from unittest import mock
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import Client, TestCase, override_settings
from django.utils import timezone
from oauth2_provider.models import get_access_token_model, get_application_model

from .models import McpCall
from .tools import TOOLS

User = get_user_model()
AccessToken = get_access_token_model()
Application = get_application_model()

CLAUDE_CALLBACK = 'https://claude.ai/api/mcp/auth_callback'


def rpc(method, params=None, msg_id=1):
    body = {'jsonrpc': '2.0', 'method': method, 'id': msg_id}
    if params is not None:
        body['params'] = params
    return json.dumps(body)


class McpTestCase(TestCase):
    def setUp(self):
        self.client = Client()
        self.root = User.objects.create_superuser(username='root', email='root@ltltv.com', password='x',
                                                  first_name='Victory')
        self.app = Application.objects.create(
            name='Claude', client_type=Application.CLIENT_PUBLIC,
            authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
            redirect_uris=CLAUDE_CALLBACK, algorithm='')

    def token_for(self, user, scope='ltltv.read'):
        import uuid
        return AccessToken.objects.create(
            user=user, application=self.app, token=f'tok-{uuid.uuid4().hex}', scope=scope,
            expires=timezone.now() + timedelta(hours=1)).token

    def post(self, body, token):
        return self.client.post('/mcp', data=body, content_type='application/json',
                                HTTP_AUTHORIZATION=f'Bearer {token}')

    def call(self, name, arguments=None, user=None):
        token = self.token_for(user or self.root)
        r = self.post(rpc('tools/call', {'name': name, 'arguments': arguments or {}}), token)
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()['result']


class DiscoveryAndAuthTests(McpTestCase):
    def test_metadata_documents(self):
        prm = self.client.get('/.well-known/oauth-protected-resource/mcp').json()
        self.assertEqual(prm['resource'], 'http://testserver/mcp')
        self.assertEqual(prm['authorization_servers'], ['http://testserver'])
        asm = self.client.get('/.well-known/oauth-authorization-server').json()
        self.assertEqual(asm['authorization_endpoint'], 'http://testserver/o/authorize/')
        self.assertEqual(asm['code_challenge_methods_supported'], ['S256'])
        self.assertIn('registration_endpoint', asm)

    def test_mcp_without_token_asks_to_sign_in(self):
        r = self.client.post('/mcp', data=rpc('initialize'), content_type='application/json')
        self.assertEqual(r.status_code, 401)
        self.assertIn('resource_metadata="http://testserver/.well-known/oauth-protected-resource/mcp"',
                      r['WWW-Authenticate'])

    def test_invalid_or_expired_token_is_refused(self):
        self.assertEqual(self.post(rpc('initialize'), 'faux').status_code, 401)
        tok = AccessToken.objects.create(user=self.root, application=self.app, token='vieux', scope='ltltv.read',
                                         expires=timezone.now() - timedelta(minutes=1))
        self.assertEqual(self.post(rpc('initialize'), tok.token).status_code, 401)

    def test_token_of_someone_outside_the_team_is_refused(self):
        visitor = User.objects.create_user(username='v', email='v@x.com', password='x', is_staff=False)
        self.assertEqual(self.post(rpc('initialize'), self.token_for(visitor)).status_code, 401)

    def test_registration_accepts_only_claude_callbacks(self):
        ok = self.client.post('/o/register/', data=json.dumps({'client_name': 'Claude', 'redirect_uris': [CLAUDE_CALLBACK]}),
                              content_type='application/json')
        self.assertEqual(ok.status_code, 201)
        self.assertTrue(Application.objects.filter(client_id=ok.json()['client_id']).exists())
        local = self.client.post('/o/register/', data=json.dumps({'redirect_uris': ['http://localhost:53682/callback']}),
                                 content_type='application/json')
        self.assertEqual(local.status_code, 201)
        for bad in (['https://evil.example/cb'], ['http://evil.example/cb'], [], 'x'):
            r = self.client.post('/o/register/', data=json.dumps({'redirect_uris': bad}), content_type='application/json')
            self.assertEqual(r.status_code, 400, bad)

    def test_full_sign_in_flow_with_pkce(self):
        verifier = 'v' * 64
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
        params = {'response_type': 'code', 'client_id': self.app.client_id, 'redirect_uri': CLAUDE_CALLBACK,
                  'scope': 'ltltv.read', 'state': 'abc', 'code_challenge': challenge,
                  'code_challenge_method': 'S256'}
        # Pas connecté : direction la connexion de l'administration.
        r = self.client.get('/o/authorize/', params)
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r['Location'].startswith('/admin/login/'))
        # Connecté : la page « Autoriser Claude ».
        self.client.force_login(self.root)
        page = self.client.get('/o/authorize/', params)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Autoriser Claude')
        form = {k: v for k, v in page.context['form'].initial.items() if v is not None}
        r = self.client.post('/o/authorize/', {**form, 'allow': 'Authorize'})
        self.assertEqual(r.status_code, 302)
        query = parse_qs(urlparse(r['Location']).query)
        self.assertEqual(query['state'], ['abc'])
        token = self.client.post('/o/token/', {
            'grant_type': 'authorization_code', 'code': query['code'][0], 'redirect_uri': CLAUDE_CALLBACK,
            'client_id': self.app.client_id, 'code_verifier': verifier}).json()
        self.assertIn('access_token', token)
        self.assertIn('refresh_token', token)
        init = self.post(rpc('initialize', {'protocolVersion': '2025-06-18'}), token['access_token']).json()
        self.assertEqual(init['result']['serverInfo']['name'], 'ltltv')

    def test_people_outside_the_team_cannot_authorize(self):
        visitor = User.objects.create_user(username='v', email='v@x.com', password='x', is_staff=False)
        self.client.force_login(visitor)
        r = self.client.get('/o/authorize/', {'response_type': 'code', 'client_id': self.app.client_id})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r['Location'].startswith('/admin/login/'))


class ProtocolTests(McpTestCase):
    def test_initialize_ping_and_notifications(self):
        token = self.token_for(self.root)
        init = self.post(rpc('initialize', {'protocolVersion': '2025-03-26'}), token).json()['result']
        self.assertEqual(init['protocolVersion'], '2025-03-26')
        self.assertIn('tools', init['capabilities'])
        note = self.post(json.dumps({'jsonrpc': '2.0', 'method': 'notifications/initialized'}), token)
        self.assertEqual(note.status_code, 202)
        self.assertEqual(self.post(rpc('ping'), token).json()['result'], {})
        self.assertEqual(self.post(rpc('nimporte/quoi'), token).json()['error']['code'], -32601)
        self.assertEqual(self.client.get('/mcp', HTTP_AUTHORIZATION=f'Bearer {token}').status_code, 405)

    def test_all_18_tools_are_listed_read_only_for_an_admin(self):
        tools = self.post(rpc('tools/list'), self.token_for(self.root)).json()['result']['tools']
        self.assertEqual(len(tools), 18)
        self.assertTrue(all(t['annotations']['readOnlyHint'] for t in tools))
        self.assertEqual(len(TOOLS), 33)  # 18 de lecture + 5 de brouillons + 10 de publication (étape 3)

    def test_tools_follow_the_account_rights(self):
        redac = User.objects.create_user(username='r', email='r@x.com', password='x', is_staff=True)
        redac.user_permissions.add(Permission.objects.get(codename='view_article'))
        names = {t['name'] for t in self.post(rpc('tools/list'), self.token_for(redac)).json()['result']['tools']}
        self.assertEqual(names, {'qui_suis_je', 'tableau_de_bord', 'rechercher', 'lister_articles', 'voir_article'})
        refused = self.call('lister_messages', user=redac)
        self.assertTrue(refused['isError'])

    def test_unknown_tool_is_an_error(self):
        r = self.post(rpc('tools/call', {'name': 'supprimer_tout'}), self.token_for(self.root)).json()
        self.assertEqual(r['error']['code'], -32602)

    def test_each_call_is_logged(self):
        self.call('qui_suis_je')
        log = McpCall.objects.get()
        self.assertEqual((log.tool, log.ok, log.user), ('qui_suis_je', True, self.root))

    @override_settings(CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
    def test_rate_limit(self):
        from . import server
        old = server.RATE_PER_MINUTE
        server.RATE_PER_MINUTE = 2
        try:
            self.call('qui_suis_je')
            self.call('qui_suis_je')
            self.assertTrue(self.call('qui_suis_je')['isError'])
        finally:
            server.RATE_PER_MINUTE = old


class ToolsTests(McpTestCase):
    def setUp(self):
        super().setUp()
        from apps.articles.models import Article
        from apps.contacts.models import ContactMessage
        from apps.emissions.models import Episode, Series, Show
        from apps.notifications.models import PushCampaign
        from apps.temoignages.models import Testimonial
        self.show = Show.objects.create(title='Dans Les Profondeurs', host='Bernis Mutosh', status='published')
        self.series = Series.objects.create(show=self.show, title='Le Bon Berger')
        self.episode = Episode.objects.create(
            show=self.show, series=self.series, title='Sous les pas du Bon Berger', status='published',
            published_at=timezone.now() + timedelta(hours=8), description='Une longue méditation.')
        PushCampaign.objects.create(title='Sous les pas du Bon Berger', body='x', url='/',
                                    trigger_type='episode', trigger_ref=f'episode:{self.episode.pk}',
                                    status='scheduled', scheduled_at=self.episode.published_at)
        self.article = Article.objects.create(title='Le pardon', content_md='Pardonner libère.', status='published',
                                              published_at=timezone.now() - timedelta(days=1), view_count=12)
        self.message = ContactMessage.objects.create(name='Alice', email='alice@x.com', phone='+243 000',
                                                     subject='Prière', message='Merci pour Prends Courage')
        Testimonial.objects.create(author_name='Bob', story='Dieu a fait…')

    def data(self, name, args=None):
        result = self.call(name, args)
        self.assertFalse(result['isError'], result['content'][0]['text'])
        return json.loads(result['content'][0]['text'])

    def test_every_tool_runs(self):
        for name in [n for n, t in TOOLS.items() if t.read_only]:
            args = {'texte': 'pardon'} if name == 'rechercher' else {}
            if name == 'voir_episode':
                args = {'id': self.episode.pk}
            if name == 'voir_article':
                args = {'id': self.article.pk}
            if name == 'voir_message':
                args = {'id': self.message.pk}
            self.data(name, args)

    def test_scheduled_episode_and_its_notification(self):
        listed = self.data('lister_episodes', {'statut': 'programmé'})
        self.assertEqual([e['titre'] for e in listed['episodes']], ['Sous les pas du Bon Berger'])
        detail = self.data('voir_episode', {
            'lien': f'https://ltltv.com/emissions/{self.show.slug}?episode={self.episode.slug}'})
        self.assertEqual(detail['statut'], 'programmé')
        self.assertFalse(detail['visible_sur_le_site'])
        self.assertEqual(detail['notification']['statut'], 'Programmée')

    def test_search_finds_articles_and_messages(self):
        found = self.data('rechercher', {'texte': 'Prends Courage'})
        self.assertEqual(found['resultats']['messages'][0]['nom'], 'Alice')

    def test_lists_never_show_contact_details_but_the_message_does(self):
        listed = json.dumps(self.data('lister_messages'))
        self.assertNotIn('alice@x.com', listed)
        detail = self.data('voir_message', {'id': self.message.pk})
        self.assertEqual(detail['email'], 'alice@x.com')

    def test_reading_changes_nothing(self):
        self.data('voir_message', {'id': self.message.pk})
        self.message.refresh_from_db()
        self.assertEqual(self.message.status, 'new')

    def test_bad_parameters_are_explained(self):
        result = self.call('lister_episodes', {'depuis': 'hier'})
        self.assertTrue(result['isError'])
        self.assertIn('AAAA-MM-JJ', result['content'][0]['text'])
        self.assertTrue(self.call('voir_episode', {'id': 999999})['isError'])


class DraftToolsTests(McpTestCase):
    """Étape 2 : brouillons d'épisodes, d'articles et diffusions LTL Plan, sans rien publier."""

    DRAFTS = 'ltltv.read ltltv.drafts'

    def setUp(self):
        super().setUp()
        from apps.emissions.models import Show
        self.show = Show.objects.create(title='Émission de test Claude', status='published')

    def run_tool(self, name, arguments, scope=None, user=None):
        token = self.token_for(user or self.root, scope=scope or self.DRAFTS)
        r = self.post(rpc('tools/call', {'name': name, 'arguments': arguments}), token)
        return r.json()['result']

    def ok(self, name, arguments):
        result = self.run_tool(name, arguments)
        self.assertFalse(result['isError'], result['content'][0]['text'])
        return json.loads(result['content'][0]['text'])

    def test_draft_tools_need_the_drafts_authorisation(self):
        read_only = {t['name'] for t in self.post(rpc('tools/list'), self.token_for(self.root)).json()['result']['tools']}
        self.assertNotIn('creer_episode', read_only)
        with_drafts = self.post(rpc('tools/list'), self.token_for(self.root, scope=self.DRAFTS)).json()['result']['tools']
        drafts = {t['name']: t for t in with_drafts}
        self.assertEqual(len(drafts), 23)
        self.assertFalse(drafts['creer_episode']['annotations']['readOnlyHint'])
        refused = self.run_tool('creer_episode', {'emission': 'Émission de test Claude', 'titre': 'X'}, scope='ltltv.read')
        self.assertTrue(refused['isError'])

    def test_create_episode_as_draft_from_youtube(self):
        from django.contrib.admin.models import LogEntry
        from apps.emissions.models import Episode
        from apps.notifications.models import PushCampaign
        from apps.programmes.models import WeeklyProgram
        data = self.ok('creer_episode', {
            'emission': 'Émission de test Claude', 'titre': 'Le Bon Berger', 'lien_youtube': 'https://youtu.be/dQw4w9WgXcQ',
            'resume': 'Une méditation.', 'intervenant': 'Bernis Mutosh', 'diffuse_le': '2026-12-28',
            'invites': [{'nom': 'Israel Kazadi', 'role': 'Animateur'}]})
        episode = Episode.objects.get(pk=data['id'])
        self.assertEqual(episode.status, 'draft')
        self.assertEqual(episode.youtube_id, 'dQw4w9WgXcQ')
        self.assertEqual(episode.guests, [{'name': 'Israel Kazadi', 'role': 'Animateur'}])
        self.assertFalse(PushCampaign.objects.exists())        # aucune notification
        self.assertFalse(WeeklyProgram.objects.exists())       # rien dans la grille
        self.assertIn('par Claude', LogEntry.objects.get(object_id=str(episode.pk)).change_message)

    def test_episode_title_comes_from_youtube_when_missing(self):
        from unittest import mock
        with mock.patch('apps.mcp_server.tools_drafts._youtube_title', return_value='Titre YouTube'):
            data = self.ok('creer_episode', {'emission': 'Émission de test Claude', 'lien_youtube': 'https://youtu.be/dQw4w9WgXcQ'})
        self.assertEqual(data['titre'], 'Titre YouTube')
        with mock.patch('apps.mcp_server.tools_drafts._youtube_title', return_value=None):
            self.assertTrue(self.run_tool('creer_episode', {'emission': 'Émission de test Claude', 'lien_youtube': 'https://youtu.be/dQw4w9WgXcQ'})['isError'])

    def test_bad_inputs_are_explained(self):
        for args, words in ((
                {'emission': 'Inconnue', 'titre': 'X'}, 'Aucune émission'),
                ({'emission': 'Émission de test Claude', 'titre': 'X', 'lien_youtube': 'https://vimeo.com/1'}, 'YouTube'),
                ({'emission': 'Émission de test Claude', 'titre': 'X', 'categories': ['Nope']}, 'Catégories inconnues')):
            result = self.run_tool('creer_episode', args)
            self.assertTrue(result['isError'])
            self.assertIn(words, result['content'][0]['text'])

    def test_modify_only_drafts(self):
        from apps.emissions.models import Episode
        draft = Episode.objects.create(show=self.show, title='Brouillon')
        self.ok('modifier_episode', {'id': draft.pk, 'titre': 'Nouveau titre', 'resume': 'Court.'})
        draft.refresh_from_db()
        self.assertEqual((draft.title, draft.excerpt, draft.status), ('Nouveau titre', 'Court.', 'draft'))
        live = Episode.objects.create(show=self.show, title='En ligne', status='published', published_at=timezone.now())
        refused = self.run_tool('modifier_episode', {'id': live.pk, 'titre': 'Piraté'})
        self.assertTrue(refused['isError'])
        live.refresh_from_db()
        self.assertEqual(live.title, 'En ligne')

    def test_article_draft_from_plain_text(self):
        from apps.articles.models import Article
        data = self.ok('creer_article', {'titre': 'Le pardon', 'texte': 'Premier paragraphe.\n\n## Pourquoi\n\n- un\n- deux'})
        article = Article.objects.get(pk=data['id'])
        self.assertEqual(article.status, 'draft')
        self.assertEqual(article.author, self.root)
        self.assertIn('<h2>Pourquoi</h2>', article.content_html)
        self.assertIn('<li>un</li>', article.content_html)
        self.ok('modifier_article', {'id': article.pk, 'sous_titre': 'Ce que dit la Bible'})
        article.refresh_from_db()
        self.assertEqual(article.subtitle, 'Ce que dit la Bible')
        article.publish()
        self.assertTrue(self.run_tool('modifier_article', {'id': article.pk, 'titre': 'X'})['isError'])

    def test_article_html_is_cleaned(self):
        from apps.articles.models import Article
        data = self.ok('creer_article', {'titre': 'Test', 'texte': '<p>Bonjour</p><script>alert(1)</script>'})
        self.assertNotIn('<script', Article.objects.get(pk=data['id']).content_html)

    def test_create_broadcast_in_ltl_plan(self):
        from apps.planning.models import Activity, Broadcast, Program, Speaker
        Program.objects.create(code='raf', name='Rafraîchissement')
        Speaker.objects.create(name='Grâce Ilunga')
        data = self.ok('creer_diffusion', {'emission': 'raf', 'date': '2027-01-04', 'theme': 'La grâce',
                                           'orateur': 'grâce'})
        b = Broadcast.objects.get(program='raf')
        self.assertEqual((b.status, b.speaker.name, b.updated_by), ('idea', 'Grâce Ilunga', self.root))
        self.assertEqual(data['statut'], 'Idée')
        self.assertTrue(Activity.objects.filter(object_id=str(b.pk), action='created').exists())
        again = self.run_tool('creer_diffusion', {'emission': 'raf', 'date': '2027-01-04'})
        self.assertIn('existe déjà', again['content'][0]['text'])

    def test_rights_still_apply(self):
        viewer = User.objects.create_user(username='v', email='v@x.com', password='x', is_staff=True)
        viewer.user_permissions.add(Permission.objects.get(codename='view_episode'))
        tools = {t['name'] for t in self.post(rpc('tools/list'), self.token_for(viewer, scope=self.DRAFTS)).json()['result']['tools']}
        self.assertNotIn('creer_episode', tools)
        self.assertTrue(self.run_tool('creer_episode', {'emission': 'x', 'titre': 'x'}, user=viewer)['isError'])


@mock.patch('apps.notifications.tasks.send_campaign.apply_async')
class PublishToolsTests(McpTestCase):
    """Étape 3 : publier, notifier, répondre, modérer, avec récapitulatif et code de confirmation."""

    PUB = 'ltltv.read ltltv.drafts ltltv.publish'

    def setUp(self):
        super().setUp()
        from apps.emissions.models import Episode, Show
        from apps.notifications.models import PushSubscription
        self.show = Show.objects.create(title='Émission de test Claude', status='published')
        self.episode = Episode.objects.create(show=self.show, title='Le Bon Berger',
                                              youtube_url='https://youtu.be/dQw4w9WgXcQ')
        for i in range(3):
            PushSubscription.objects.create(endpoint=f'https://push.example/{i}', p256dh_key='k', auth_key='a')

    def run_tool(self, name, arguments, user=None, scope=None):
        token = self.token_for(user or self.root, scope=scope or self.PUB)
        return self.post(rpc('tools/call', {'name': name, 'arguments': arguments}), token).json()['result']

    def ok(self, name, arguments, **kw):
        result = self.run_tool(name, arguments, **kw)
        self.assertFalse(result['isError'], result['content'][0]['text'])
        return json.loads(result['content'][0]['text'])

    def error(self, name, arguments, **kw):
        result = self.run_tool(name, arguments, **kw)
        self.assertTrue(result['isError'], result['content'][0]['text'])
        return result['content'][0]['text']

    def confirmed(self, name, arguments, **kw):
        """Premier appel (récapitulatif), puis second appel avec le code."""
        preview = self.ok(name, arguments, **kw)
        self.assertTrue(preview['a_confirmer'])
        return preview, self.ok(name, {**arguments, 'code_confirmation': preview['code_confirmation']}, **kw)

    def names(self, user, scope):
        return {t['name'] for t in self.post(rpc('tools/list'), self.token_for(user, scope=scope)).json()['result']['tools']}

    def test_only_admins_with_the_publish_authorisation_see_the_tools(self, _send):
        from django.contrib.auth.models import Group
        self.assertEqual(len(self.names(self.root, self.PUB)), 33)
        self.assertNotIn('publier_episode', self.names(self.root, 'ltltv.read ltltv.drafts'))
        perms = Permission.objects.filter(codename__in=['change_episode', 'view_episode'])
        editor = User.objects.create_user(username='ed', email='ed@x.com', password='x', is_staff=True)
        editor.user_permissions.add(*perms)
        self.assertNotIn('publier_episode', self.names(editor, self.PUB))
        self.assertIn('Admin', self.error('publier_episode', {'id': self.episode.pk}, user=editor)
                      .replace("n'a pas accès", 'Admin'))
        admin = User.objects.create_user(username='ad', email='ad@x.com', password='x', is_staff=True)
        admin.groups.add(Group.objects.get_or_create(name='Admin')[0])
        admin.user_permissions.add(*perms)
        self.assertIn('publier_episode', self.names(admin, self.PUB))
        self.assertNotIn('envoyer_notification', self.names(admin, self.PUB))  # pas le droit des notifications

    def test_first_call_does_nothing(self, send):
        from apps.notifications.models import PushCampaign
        preview = self.ok('publier_episode', {'id': self.episode.pk, 'mettre_en_avant': True})
        self.assertEqual(len(preview['code_confirmation']), 6)
        self.assertIn('3 abonnés', preview['recapitulatif']['notification'])
        self.episode.refresh_from_db()
        self.assertEqual(self.episode.status, 'draft')
        self.assertFalse(PushCampaign.objects.exists())
        send.assert_not_called()

    def test_publish_with_the_code_like_the_admin_does(self, send):
        from django.contrib.admin.models import LogEntry
        from apps.notifications.models import PushCampaign
        from apps.programmes.models import WeeklyProgram
        preview, done = self.confirmed('publier_episode', {'id': self.episode.pk, 'mettre_en_avant': True})
        self.episode.refresh_from_db()
        self.assertEqual((self.episode.status, self.episode.is_featured), ('published', True))
        self.assertEqual(done['statut'], 'publié')
        self.assertTrue(PushCampaign.objects.filter(trigger_ref=f'episode:{self.episode.pk}').exists())
        send.assert_called_once()
        self.assertTrue(WeeklyProgram.objects.filter(episode=self.episode).exists())
        self.assertIn('Publié (par Claude', LogEntry.objects.filter(object_id=str(self.episode.pk)).first().change_message)
        # Le code ne sert qu'une fois, et un épisode en ligne n'est pas republié.
        again = self.error('publier_episode', {'id': self.episode.pk, 'mettre_en_avant': True,
                                               'code_confirmation': preview['code_confirmation']})
        self.assertIn('déjà en ligne', again)

    def test_the_code_is_bound_to_the_parameters_and_the_item(self, _send):
        preview = self.ok('publier_episode', {'id': self.episode.pk})
        changed = self.error('publier_episode', {'id': self.episode.pk, 'mettre_en_avant': True,
                                                 'code_confirmation': preview['code_confirmation']})
        self.assertIn('ont changé', changed)
        preview = self.ok('publier_episode', {'id': self.episode.pk})
        self.episode.title = 'Modifié entre-temps'
        self.episode.save()
        self.assertIn('ont changé', self.error('publier_episode', {'id': self.episode.pk,
                                                                   'code_confirmation': preview['code_confirmation']}))
        self.assertIn('inconnu', self.error('publier_episode', {'id': self.episode.pk, 'code_confirmation': 'ZZZZZZ'}))
        other = User.objects.create_superuser(username='other', email='o@x.com', password='x')
        preview = self.ok('publier_episode', {'id': self.episode.pk})
        self.assertIn('inconnu', self.error('publier_episode', {'id': self.episode.pk,
                                                                'code_confirmation': preview['code_confirmation']},
                                            user=other))
        self.episode.refresh_from_db()
        self.assertEqual(self.episode.status, 'draft')

    def test_schedule_then_withdraw_cancels_the_pending_push(self, send):
        from apps.notifications.models import PushCampaign
        from apps.programmes.models import WeeklyProgram
        later = (timezone.localtime() + timedelta(days=2)).strftime('%Y-%m-%dT20:30')
        preview, done = self.confirmed('publier_episode', {'id': self.episode.pk, 'quand': later, 'mettre_en_avant': True})
        self.assertEqual(preview['recapitulatif']['statut_apres'], 'programmé')
        self.assertEqual(done['statut'], 'programmé')
        campaign = PushCampaign.objects.get(trigger_ref=f'episode:{self.episode.pk}')
        self.assertEqual(campaign.status, 'scheduled')
        send.assert_not_called()
        preview, done = self.confirmed('retirer_du_site', {'type': 'episode', 'id': self.episode.pk})
        self.assertIn('annulée', preview['recapitulatif']['notification'])
        self.episode.refresh_from_db()
        self.assertEqual(self.episode.status, 'draft')
        self.assertFalse(PushCampaign.objects.exists())
        self.assertEqual(WeeklyProgram.objects.get(episode=self.episode).status, 'draft')
        self.assertIn('pas sur le site', self.error('retirer_du_site', {'type': 'episode', 'id': self.episode.pk}))

    def test_correct_what_is_online(self, _send):
        self.episode.publish()
        preview, done = self.confirmed('modifier_episode_publie', {'id': self.episode.pk, 'titre': 'Le Bon Berger (2)',
                                                                   'resume': 'Une méditation.'})
        changes = {c['champ']: c for c in preview['recapitulatif']['changements']}
        self.assertEqual(changes['titre']['avant'], 'Le Bon Berger')
        self.assertEqual(changes['titre']['apres'], 'Le Bon Berger (2)')
        self.episode.refresh_from_db()
        self.assertEqual((self.episode.title, self.episode.excerpt), ('Le Bon Berger (2)', 'Une méditation.'))
        self.assertIn('rien à changer', self.error('modifier_episode_publie', {'id': self.episode.pk, 'titre': 'Le Bon Berger (2)'}))
        draft = self.episode.__class__.objects.create(show=self.show, title='Brouillon')
        self.assertIn('modifier_episode', self.error('modifier_episode_publie', {'id': draft.pk, 'titre': 'X'}))

    def test_reply_by_email(self, _send):
        from django.core import mail
        from apps.contacts.models import ContactMessage
        message = ContactMessage.objects.create(name='Alice', email='alice@x.com', subject='Prière',
                                                message='Merci de prier pour ma famille.')
        preview = self.ok('repondre_message', {'id': message.pk, 'texte': 'Bonjour Alice,\n\nNous prions pour vous.'})
        self.assertEqual(preview['recapitulatif']['a'], 'Alice <alice@x.com>')
        self.assertEqual(preview['recapitulatif']['objet'], 'Re : Prière')
        self.assertEqual(len(mail.outbox), 0)
        self.ok('repondre_message', {'id': message.pk, 'texte': 'Bonjour Alice,\n\nNous prions pour vous.',
                                     'code_confirmation': preview['code_confirmation']})
        self.assertEqual(len(mail.outbox), 1)
        sent = mail.outbox[0]
        self.assertEqual(sent.to, ['alice@x.com'])
        self.assertIn('Nous prions pour vous.', sent.body)
        self.assertIn('> Merci de prier pour ma famille.', sent.body)
        message.refresh_from_db()
        self.assertEqual(message.status, 'handled')
        reply = message.replies.get()
        self.assertTrue(reply.is_sent)
        self.assertEqual(reply.author, self.root)

    def test_a_failed_email_is_kept_as_not_sent(self, _send):
        from apps.contacts.models import ContactMessage
        message = ContactMessage.objects.create(name='Alice', email='alice@x.com', message='Bonjour')
        preview = self.ok('repondre_message', {'id': message.pk, 'texte': 'Merci.'})
        with mock.patch('django.core.mail.EmailMultiAlternatives.send', side_effect=OSError('SMTP')):
            self.assertIn("n'a pas pu partir", self.error('repondre_message', {
                'id': message.pk, 'texte': 'Merci.', 'code_confirmation': preview['code_confirmation']}))
        message.refresh_from_db()
        self.assertEqual(message.status, 'new')
        self.assertFalse(message.replies.get().is_sent)

    def test_handle_a_message_at_once(self, _send):
        from apps.contacts.models import ContactMessage
        message = ContactMessage.objects.create(name='Alice', email='alice@x.com', message='Bonjour')
        data = self.ok('traiter_message', {'id': message.pk, 'statut': 'en traitement', 'attribuer_a': 'root@ltltv.com',
                                           'note': 'Rappeler lundi.'})
        self.assertNotIn('a_confirmer', data)
        message.refresh_from_db()
        self.assertEqual((message.status, message.assigned_to), ('in_progress', self.root))
        self.assertIn('via Claude] Rappeler lundi.', message.internal_notes)

    def test_moderate_several_at_once(self, _send):
        from apps.emissions.models import EpisodeComment
        from apps.temoignages.models import Testimonial
        t1 = Testimonial.objects.create(author_name='Bob', story='Dieu a fait…')
        t2 = Testimonial.objects.create(author_name='Eve', story='Guérie.')
        preview, _ = self.confirmed('moderer_temoignage', {'ids': [t1.pk, t2.pk], 'decision': 'approuver',
                                                           'mettre_en_avant': True})
        self.assertEqual(len(preview['recapitulatif']['temoignages']), 2)
        self.assertEqual(set(Testimonial.objects.values_list('status', 'is_featured')), {('approved', True)})
        c = EpisodeComment.objects.create(episode=self.episode, author_name='Zoé', body='Amen')
        self.confirmed('moderer_commentaire', {'id': c.pk, 'decision': 'rejeter', 'note': 'Hors sujet'})
        c.refresh_from_db()
        self.assertEqual((c.status, c.moderation_note), ('rejected', 'Hors sujet'))
        self.assertIn('introuvable', self.error('moderer_commentaire', {'ids': [999999], 'decision': 'approuver'}))

    def test_manual_notification(self, send):
        from apps.notifications.models import PushCampaign
        args = {'titre': 'Culte spécial', 'texte': 'Ce soir à 20h30 en direct.', 'lien': 'http://testserver/emissions'}
        preview, done = self.confirmed('envoyer_notification', args)
        self.assertEqual(preview['recapitulatif']['abonnes_vises'], 3)
        campaign = PushCampaign.objects.get()
        self.assertEqual((campaign.url, campaign.trigger_type, campaign.created_by), ('/emissions', 'manual', self.root))
        send.assert_called_once()
        self.assertIn('page du site', self.error('envoyer_notification', {**args, 'lien': 'https://evil.example/'}))
        self.assertIn('Trop long', self.error('envoyer_notification', {**args, 'titre': 'x' * 101}))
