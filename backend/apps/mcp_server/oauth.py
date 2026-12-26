"""Connexion de Claude au site : OAuth 2.1 (django-oauth-toolkit) + métadonnées MCP.

- /.well-known/oauth-protected-resource[/mcp] : la ressource /mcp et son serveur d'autorisation ;
- /.well-known/oauth-authorization-server : les adresses OAuth du site (RFC 8414) ;
- /o/register/ : Claude s'enregistre comme application (RFC 7591), seulement avec
  une adresse de retour de Claude (claude.ai, claude.com) ou de l'ordinateur (Claude Code) ;
- /o/authorize/ : page de l'administration où un membre de l'équipe connecté autorise Claude ;
- /o/token/ : échange du code contre un jeton (PKCE obligatoire).
"""
from __future__ import annotations

import json
import time
from urllib.parse import urlparse

from django.conf import settings
from django.core.cache import cache
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET
from oauth2_provider.views import AuthorizationView

from .server import base_url
from .tools import DRAFTS_SCOPE, PUBLISH_SCOPE, READ_SCOPE

LOOPBACK_HOSTS = {'localhost', '127.0.0.1', '[::1]', '::1'}
REGISTRATIONS_PER_HOUR = 30


def _allowed_redirect(uri: str) -> bool:
    try:
        parsed = urlparse(uri)
    except ValueError:
        return False
    host = (parsed.hostname or '').lower()
    if parsed.scheme == 'http':
        return host in LOOPBACK_HOSTS
    if parsed.scheme != 'https' or parsed.fragment:
        return False
    allowed = getattr(settings, 'MCP_ALLOWED_REDIRECT_HOSTS', ('claude.ai', 'claude.com'))
    return host in LOOPBACK_HOSTS or any(host == h or host.endswith('.' + h) for h in allowed)


@require_GET
def protected_resource_metadata(request):
    base = base_url(request)
    return JsonResponse({
        'resource': f'{base}/mcp',
        'resource_name': 'LTL TV',
        'authorization_servers': [base],
        'scopes_supported': [READ_SCOPE, DRAFTS_SCOPE, PUBLISH_SCOPE],
        'bearer_methods_supported': ['header'],
    })


@require_GET
def authorization_server_metadata(request):
    base = base_url(request)
    return JsonResponse({
        'issuer': base,
        'authorization_endpoint': f'{base}/o/authorize/',
        'token_endpoint': f'{base}/o/token/',
        'registration_endpoint': f'{base}/o/register/',
        'revocation_endpoint': f'{base}/o/revoke_token/',
        'scopes_supported': [READ_SCOPE, DRAFTS_SCOPE, PUBLISH_SCOPE],
        'response_types_supported': ['code'],
        'grant_types_supported': ['authorization_code', 'refresh_token'],
        'code_challenge_methods_supported': ['S256'],
        'token_endpoint_auth_methods_supported': ['none'],
        'service_documentation': f'{base}/admin/guide/',
    })


def _client_ip(request) -> str:
    return request.META.get('HTTP_X_REAL_IP') or request.META.get('REMOTE_ADDR') or 'inconnu'


@csrf_exempt
def register_client(request):
    """Enregistrement dynamique d'un client OAuth (Claude), public et avec PKCE."""
    from oauth2_provider.models import get_application_model

    if request.method != 'POST':
        return JsonResponse({'error': 'invalid_request'}, status=405)
    key = f'mcp:register:{_client_ip(request)}:{int(time.time() // 3600)}'
    try:
        count = cache.incr(key)
    except ValueError:
        cache.set(key, 1, 3700)
        count = 1
    if count > REGISTRATIONS_PER_HOUR:
        return JsonResponse({'error': 'slow_down', 'error_description': 'Trop de demandes.'}, status=429)

    try:
        data = json.loads(request.body or b'{}')
    except ValueError:
        return JsonResponse({'error': 'invalid_client_metadata'}, status=400)
    uris = data.get('redirect_uris') or []
    if not isinstance(uris, list) or not uris or len(uris) > 5:
        return JsonResponse({'error': 'invalid_redirect_uri',
                             'error_description': 'Donnez une à cinq adresses de retour.'}, status=400)
    if not all(isinstance(u, str) and _allowed_redirect(u) for u in uris):
        return JsonResponse({'error': 'invalid_redirect_uri',
                             'error_description': 'Seules les adresses de retour de Claude sont acceptées.'},
                            status=400)

    Application = get_application_model()
    name = str(data.get('client_name') or 'Claude')[:100]
    app = Application.objects.create(
        name=name,
        client_type=Application.CLIENT_PUBLIC,
        authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
        redirect_uris=' '.join(uris),
        skip_authorization=False,
        algorithm='',
    )
    return JsonResponse({
        'client_id': app.client_id,
        'client_id_issued_at': int(time.time()),
        'client_name': app.name,
        'redirect_uris': uris,
        'grant_types': ['authorization_code', 'refresh_token'],
        'response_types': ['code'],
        'token_endpoint_auth_method': 'none',
        'scope': f'{READ_SCOPE} {DRAFTS_SCOPE} {PUBLISH_SCOPE}',
    }, status=201)


class StaffAuthorizationView(AuthorizationView):
    """La page « Autoriser Claude » : seulement pour un membre de l'équipe (accès à l'admin)."""

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not (request.user.is_active and request.user.is_staff):
            from django.contrib.auth import logout
            from django.shortcuts import redirect
            logout(request)
            return redirect(f'{settings.LOGIN_URL}?next={request.get_full_path()}')
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        # Styles, police et icône de l'administration (le gabarit reprend sa page de connexion).
        from django.contrib import admin
        context = super().get_context_data(**kwargs)
        return {**admin.site.each_context(self.request), **context}
