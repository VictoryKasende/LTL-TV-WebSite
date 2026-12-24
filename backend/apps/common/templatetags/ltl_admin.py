"""Balises de gabarit de l'administration LTL TV."""
from __future__ import annotations

from django import template

from apps.common.admin_nav import build_navigation, build_quick_create, can_see_guide

register = template.Library()


def _role_label(user) -> str:
    if user.is_superuser:
        return 'Administrateur'
    names = list(user.groups.values_list('name', flat=True)[:2])
    if 'Admin' in names:
        return 'Administrateur'
    return ', '.join(names) or 'Équipe'


def _initials(user) -> str:
    full = (user.get_full_name() or user.get_username() or '?').split()
    return ''.join(part[0] for part in full[:2]).upper()


@register.simple_tag(takes_context=True)
def ltl_navigation(context) -> dict:
    """Tout ce dont le menu de gauche a besoin pour la personne connectée."""
    request = context.get('request')
    if request is None or not request.user.is_authenticated:
        return {'spaces': [], 'quick_create': [], 'show_guide': False}
    user = request.user
    return {
        'spaces': build_navigation(request),
        'quick_create': build_quick_create(request),
        'show_guide': can_see_guide(user),
        'user_name': user.get_full_name() or user.get_username(),
        'user_initials': _initials(user),
        'user_role': _role_label(user),
    }


@register.filter
def ltl_number(value) -> str:
    """1250 → « 1 250 » (espace fine insécable, comme en français)."""
    try:
        return f'{int(value):,}'.replace(',', '\u202f')
    except (TypeError, ValueError):
        return value


@register.simple_tag
def ltl_object_status(model_admin, obj):
    """Pastille de statut d'une fiche (même libellé et couleur que dans la liste)."""
    if obj is None or not hasattr(model_admin, 'quick_status'):
        return None
    from apps.common.admin_quick import TONES
    try:
        label, tone = model_admin.quick_status(obj)
    except Exception:  # un statut ne doit jamais empêcher d'ouvrir une fiche
        return None
    bg, ink = TONES.get(tone, TONES['neutral'])
    return {'label': label, 'bg': bg, 'ink': ink}
