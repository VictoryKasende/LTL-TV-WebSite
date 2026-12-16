"""DRF settings of the LTL Plan API, kept apart from the website's.

The website's ``REST_FRAMEWORK`` settings (JWT auth, pagination, filters,
anon/user throttles, its own error format) don't suit the app: it signs in
with one key per device, polls ``/v1/sync`` every 20 s and expects
``{"error": {"code", "message"}}``. Rather than changing the website's
global settings, every planning view gets the reference server's settings
through this ``api_view`` — a drop-in for DRF's own decorator.
"""
from __future__ import annotations

from django.conf import settings
from rest_framework import decorators
from rest_framework.settings import DEFAULTS, IMPORT_STRINGS, APISettings

PLANNING_REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': ['apps.planning.auth.BearerTokenAuthentication'],
    'DEFAULT_PERMISSION_CLASSES': ['rest_framework.permissions.IsAuthenticated'],
    'DEFAULT_RENDERER_CLASSES': ['rest_framework.renderers.JSONRenderer'],
    'DEFAULT_THROTTLE_CLASSES': [],
    'EXCEPTION_HANDLER': 'apps.planning.exceptions.api_exception_handler',
}

api_settings = APISettings(
    {**getattr(settings, 'REST_FRAMEWORK', {}), **PLANNING_REST_FRAMEWORK},
    DEFAULTS, IMPORT_STRINGS,
)

# A view's own @authentication_classes / @permission_classes /
# @throttle_classes / @renderer_classes win over these defaults.
_VIEW_DEFAULTS = {
    'authentication_classes': 'DEFAULT_AUTHENTICATION_CLASSES',
    'permission_classes': 'DEFAULT_PERMISSION_CLASSES',
    'renderer_classes': 'DEFAULT_RENDERER_CLASSES',
    'throttle_classes': 'DEFAULT_THROTTLE_CLASSES',
}


def api_view(http_method_names=None):
    def decorator(func):
        view = decorators.api_view(http_method_names)(func)
        cls = view.cls
        cls.settings = api_settings  # read by get_exception_handler()
        for attr, key in _VIEW_DEFAULTS.items():
            if not hasattr(func, attr):
                setattr(cls, attr, getattr(api_settings, key))
        # Not part of the website's public API docs.
        cls.schema = None
        return view
    return decorator
