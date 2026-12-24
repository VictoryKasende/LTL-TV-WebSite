"""Admin for the red announcement bar."""
from __future__ import annotations

from django.contrib import admin

from apps.common.admin import HistoryAdmin
from apps.common.admin_quick import QuickActionsMixin

def _on_air_chip(on: bool):
    """« Diffusion actuelle » est calculé (actif + dates) : une pastille, pas un interrupteur."""
    from django.utils.html import format_html
    if on:
        return format_html('<span class="ltl-chip ltl-chip-sm" style="background:#E6F6F3;color:#14675E" '
                           'title="Visible sur le site en ce moment">En diffusion</span>')
    return format_html('<span class="ltl-chip ltl-chip-sm" style="background:#F1F1F3;color:#52525B" '
                       'title="Inactif, ou en dehors des dates de diffusion">Pas en ce moment</span>')

from .forms import AnnouncementAdminForm
from .models import Announcement


@admin.register(Announcement)
class AnnouncementAdmin(QuickActionsMixin, HistoryAdmin):
    quick_toggles = ('is_active',)
    form = AnnouncementAdminForm
    list_display = (
        'message', 'quick_toggle__is_active', 'is_active_now_display',
        'cta_label', 'starts_at', 'ends_at',
    )
    list_filter = ('is_active',)
    search_fields = ('message', 'cta_label')
    ordering = ('-created_at',)
    date_hierarchy = 'starts_at'
    fieldsets = (
        ('Message', {'fields': ('message',)}),
        ('Bouton (optionnel)', {'fields': ('cta_label', 'cta_url')}),
        ('Planification', {'fields': ('is_active', 'starts_at', 'ends_at')}),
    )

    @admin.display(description='Diffusion actuelle')
    def is_active_now_display(self, obj: Announcement):
        return _on_air_chip(obj.is_active_now)
