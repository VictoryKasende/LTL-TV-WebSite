from django.urls import path
from oauth2_provider import views as oauth_views

from . import oauth
from .server import mcp_endpoint

urlpatterns = [
    path('mcp', mcp_endpoint, name='mcp'),
    path('mcp/', mcp_endpoint),
    path('.well-known/oauth-protected-resource', oauth.protected_resource_metadata),
    path('.well-known/oauth-protected-resource/mcp', oauth.protected_resource_metadata),
    path('.well-known/oauth-authorization-server', oauth.authorization_server_metadata),
    path('.well-known/oauth-authorization-server/mcp', oauth.authorization_server_metadata),
    path('o/register/', oauth.register_client, name='oauth-register'),
    path('o/authorize/', oauth.StaffAuthorizationView.as_view(), name='authorize'),
    path('o/token/', oauth_views.TokenView.as_view(), name='token'),
    path('o/revoke_token/', oauth_views.RevokeTokenView.as_view(), name='revoke-token'),
]
