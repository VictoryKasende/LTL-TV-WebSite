"""Unfold dashboard callback.

Feeds ``admin/index.html`` (the admin home page). Every block is computed for
the signed-in person and only shows what their permissions cover — see
``apps.dashboard.home``.
"""
from __future__ import annotations

from .home import dashboard_context


def dashboard_callback(request, context: dict) -> dict:
    context.update(dashboard_context(request))
    return context
