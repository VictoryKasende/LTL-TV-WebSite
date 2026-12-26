"""Point d'accès MCP du connecteur Claude LTL TV : https://ltltv.com/mcp

Protocole MCP en « Streamable HTTP », sans état : Claude envoie une requête
JSON-RPC en POST, le serveur répond en JSON. Pas de flux SSE (GET → 405).

Connexion : jeton OAuth (django-oauth-toolkit) obtenu par la page de connexion
de l'administration, voir oauth.py. Sans jeton valide : 401 avec l'adresse des
métadonnées, comme le demande la spécification MCP.
"""
from __future__ import annotations

import json
import logging
import time

from django.core.cache import cache
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt

from .tools import DRAFTS_SCOPE, PUBLISH_SCOPE, READ_SCOPE, TOOLS, Ctx, ToolError, visible_tools

logger = logging.getLogger(__name__)

PROTOCOL_VERSIONS = ('2025-06-18', '2025-03-26', '2024-11-05')
SCOPE = READ_SCOPE
ALL_SCOPES = f'{READ_SCOPE} {DRAFTS_SCOPE} {PUBLISH_SCOPE}'
RATE_PER_MINUTE = 60

INSTRUCTIONS = (
    "Connecteur de LTL TV, chaîne chrétienne (ltltv.com). Les outils consultent le site et son "
    "administration ; ceux de brouillons (creer_episode, modifier_episode, creer_article, modifier_article, "
    "creer_diffusion) préparent du contenu EN BROUILLON, invisible sur le site. Avant de créer ou de "
    "modifier, montrez à la personne ce qui va être fait. Pour les administrateurs, des outils publient, "
    "corrigent ce qui est en ligne, retirent du site, envoient une notification, répondent par e-mail ou "
    "modèrent : leur premier appel ne fait rien et renvoie un récapitulatif avec un code_confirmation. "
    "Montrez ce récapitulatif tel quel, attendez un « oui » explicite de la personne dans la conversation, "
    "puis seulement rappelez l'outil avec les mêmes paramètres et le code. Ne confirmez jamais de vous-même. "
    "Commencez par qui_suis_je pour savoir ce que le compte peut voir, et tableau_de_bord pour un point "
    "général. Répondez en français. Un épisode « programmé » est publié avec une date de publication à "
    "venir : il apparaîtra sur le site, et sa notification partira, à cette date. Les coordonnées des "
    "personnes (e-mail, téléphone) ne se trouvent que dans voir_message : ne les recopiez que si on vous "
    "le demande. Donnez les liens « lien » pour que la personne ouvre la fiche dans l'administration."
)


def base_url(request) -> str:
    return f'{request.scheme}://{request.get_host()}'


def _unauthorized(request, description='Connexion requise.'):
    metadata = f'{base_url(request)}/.well-known/oauth-protected-resource/mcp'
    response = JsonResponse({'error': 'invalid_token', 'error_description': description}, status=401)
    response['WWW-Authenticate'] = (
        f'Bearer realm="LTL TV", resource_metadata="{metadata}", scope="{ALL_SCOPES}"'
    )
    return response


def _authenticate(request):
    """(compte de l'équipe, autorisations du jeton), ou (None, None)."""
    from oauth2_provider.oauth2_backends import get_oauthlib_core

    if not request.headers.get('Authorization', '').startswith('Bearer '):
        return None, None
    valid, oauth_request = get_oauthlib_core().verify_request(request, scopes=[SCOPE])
    if not valid:
        return None, None
    user = oauth_request.user
    if not (user and user.is_active and user.is_staff):
        return None, None
    return user, frozenset((oauth_request.access_token.scope or '').split())


def _rpc_result(msg_id, result):
    return {'jsonrpc': '2.0', 'id': msg_id, 'result': result}


def _rpc_error(msg_id, code, message):
    return {'jsonrpc': '2.0', 'id': msg_id, 'error': {'code': code, 'message': message}}


def _rate_limited(user) -> bool:
    key = f'mcp:rl:{user.pk}:{int(time.time() // 60)}'
    try:
        count = cache.incr(key)
    except ValueError:
        cache.set(key, 1, 120)
        count = 1
    return count > RATE_PER_MINUTE


def _call_tool(ctx: Ctx, params: dict):
    from .models import McpCall

    name = params.get('name')
    args = params.get('arguments') or {}
    tool = TOOLS.get(name)
    if tool is None or not isinstance(args, dict):
        return None  # erreur JSON-RPC « paramètres invalides »

    started = time.monotonic()
    ok, error = True, ''
    if not tool.allowed(ctx.user, ctx.scopes):
        ok, error = False, "Ce compte n'a pas accès à cet outil."
        result = None
    elif _rate_limited(ctx.user):
        ok, error = False, 'Trop de demandes en une minute : réessayez dans un instant.'
        result = None
    else:
        try:
            result = tool.handler(ctx, args)
        except ToolError as exc:
            ok, error, result = False, str(exc), None
        except Exception:  # noqa: BLE001 — l'erreur est notée, Claude reçoit un message simple
            logger.exception('Outil MCP %s en échec', name)
            ok, error, result = False, "Erreur inattendue du site : l'équipe technique est prévenue.", None

    McpCall.objects.create(
        user=ctx.user, tool=name, arguments=_loggable(args), ok=ok, error=error[:300],
        duration_ms=int((time.monotonic() - started) * 1000),
    )
    if not ok:
        return {'content': [{'type': 'text', 'text': error}], 'isError': True}
    text = json.dumps(result, ensure_ascii=False, indent=1, default=str)
    payload = {'content': [{'type': 'text', 'text': text}], 'isError': False}
    if isinstance(result, dict):
        payload['structuredContent'] = result
    return payload


def _loggable(args: dict) -> dict:
    """Les paramètres pour le journal, raccourcis."""
    out = {}
    for key, value in list(args.items())[:12]:
        text = value if isinstance(value, (int, float, bool)) or value is None else str(value)[:200]
        out[str(key)[:40]] = text
    return out


def _handle(message: dict, ctx: Ctx):
    """Une requête JSON-RPC → une réponse (None pour une notification)."""
    if not isinstance(message, dict) or message.get('jsonrpc') != '2.0' or 'method' not in message:
        return _rpc_error(message.get('id') if isinstance(message, dict) else None, -32600, 'Requête invalide.')
    method = message['method']
    msg_id = message.get('id')
    params = message.get('params') or {}
    if msg_id is None:
        return None  # notification (notifications/initialized…) : rien à répondre

    if method == 'initialize':
        asked = params.get('protocolVersion')
        return _rpc_result(msg_id, {
            'protocolVersion': asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
            'capabilities': {'tools': {'listChanged': False}},
            'serverInfo': {'name': 'ltltv', 'title': 'LTL TV', 'version': '1.2.0'},
            'instructions': INSTRUCTIONS,
        })
    if method == 'ping':
        return _rpc_result(msg_id, {})
    if method == 'tools/list':
        return _rpc_result(msg_id, {'tools': [t.schema() for t in visible_tools(ctx.user, ctx.scopes)]})
    if method == 'tools/call':
        result = _call_tool(ctx, params if isinstance(params, dict) else {})
        if result is None:
            return _rpc_error(msg_id, -32602, f"Outil inconnu ou paramètres invalides : {params.get('name')!r}.")
        return _rpc_result(msg_id, result)
    if method in ('resources/list', 'prompts/list'):
        key = 'resources' if method.startswith('resources') else 'prompts'
        return _rpc_result(msg_id, {key: []})
    return _rpc_error(msg_id, -32601, f'Méthode inconnue : {method}.')


@csrf_exempt
def mcp_endpoint(request):
    user, scopes = _authenticate(request)
    if user is None:
        return _unauthorized(request)
    if request.method != 'POST':
        response = HttpResponse(status=405)
        response['Allow'] = 'POST'
        return response
    try:
        body = json.loads(request.body or b'null')
    except (ValueError, UnicodeDecodeError):
        return JsonResponse(_rpc_error(None, -32700, 'JSON illisible.'), status=400)

    ctx = Ctx(user=user, base_url=base_url(request), scopes=scopes)
    if isinstance(body, list):  # lots de requêtes (anciennes versions du protocole)
        replies = [r for r in (_handle(m, ctx) for m in body) if r is not None]
        return JsonResponse(replies, safe=False) if replies else HttpResponse(status=202)
    reply = _handle(body, ctx)
    if reply is None:
        return HttpResponse(status=202)
    response = JsonResponse(reply, json_dumps_params={'ensure_ascii': False})
    response['Cache-Control'] = 'no-store'
    return response

