"""Actions sur les lignes des listes de l'admin, sans recharger la page.

Une liste qui utilise ``QuickActionsMixin`` affiche, à la place de son
ancienne colonne de statut, une colonne « Statut » avec une pastille et des
boutons (Publier, Marquer lu, Approuver…). Un clic envoie la demande en
arrière-plan (htmx, fourni par Unfold) ; le serveur fait l'action et renvoie
la cellule mise à jour, un message de confirmation et les pastilles du menu.

Une action avec ``confirm`` ouvre d'abord la fenêtre de confirmation de
l'admin (static/admin/ltl-admin.js), jamais celle du navigateur.

Chaque admin décrit ses actions :

    def get_quick_actions(self, obj):   # boutons proposés pour cette ligne
        return [QuickAction('publish', 'Publier', confirm='…')]

    def run_quick_action(self, request, obj, key):   # fait l'action
        ...
        return 'Épisode publié.'                     # message affiché

    def quick_status(self, obj):        # (label, ton) de la pastille
        return 'Brouillon', 'neutral'

La mise en avant (``is_featured``) a son propre interrupteur instantané :
ajouter ``quick_featured`` dans ``list_display``.
"""
from __future__ import annotations

from dataclasses import dataclass

from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse, HttpResponseNotAllowed
from django.template.loader import render_to_string
from django.urls import path, reverse

TONES = {
    'neutral': ('#F1F1F3', '#52525B'),
    'info': ('#EEF0FF', '#2D40D0'),
    'ok': ('#E6F6F3', '#14675E'),
    'warn': ('#FDEDE5', '#A8430F'),
    'danger': ('#FDE7E7', '#A12020'),
}

FEATURE_ON, FEATURE_OFF = 'feature', 'unfeature'


@dataclass
class QuickAction:
    key: str
    label: str
    icon: str = ''
    primary: bool = False
    confirm: str = ''


class QuickActionsMixin:
    quick_status_label = 'Statut'

    # --- À définir dans chaque admin ----------------------------------
    def get_quick_actions(self, obj) -> list[QuickAction]:
        return []

    def run_quick_action(self, request, obj, key: str) -> str:
        raise NotImplementedError

    def quick_status(self, obj) -> tuple[str, str]:
        return obj.get_status_display(), 'neutral'

    # --- URL de l'action ----------------------------------------------
    def get_urls(self):
        opts = self.model._meta
        name = f'{opts.app_label}_{opts.model_name}_quick'
        return [
            path('<path:object_id>/rapide/<str:key>/',
                 self.admin_site.admin_view(self.quick_action_view), name=name),
        ] + super().get_urls()

    def _quick_url(self, obj, key: str) -> str:
        opts = self.model._meta
        return reverse(f'admin:{opts.app_label}_{opts.model_name}_quick', args=[obj.pk, key])

    def quick_action_view(self, request, object_id, key):
        if request.method != 'POST':
            return HttpResponseNotAllowed(['POST'])
        obj = self.get_object(request, object_id)
        if obj is None:
            raise Http404
        if not self.has_change_permission(request, obj):
            raise PermissionDenied

        if key in (FEATURE_ON, FEATURE_OFF) and hasattr(obj, 'is_featured'):
            obj.is_featured = key == FEATURE_ON
            obj.save(update_fields=['is_featured'])
            message = 'Mis en avant.' if obj.is_featured else 'Retiré de la mise en avant.'
            cell = self.quick_featured(obj)
        else:
            if key not in {a.key for a in self.get_quick_actions(obj)}:
                return HttpResponse('Action non disponible pour cet élément.', status=400)
            message = self.run_quick_action(request, obj, key)
            obj.refresh_from_db()
            cell = self.quick_status_cell(obj)

        self.log_change(request, obj, message)

        from apps.common.admin_nav import live_badges
        html = cell + render_to_string('admin/quick/oob.html', {
            'message': message,
            'badges': live_badges(request),
        })
        return HttpResponse(html)

    # --- Colonnes -----------------------------------------------------
    def quick_status_cell(self, obj) -> str:
        label, tone = self.quick_status(obj)
        bg, ink = TONES.get(tone, TONES['neutral'])
        opts = self.model._meta
        return render_to_string('admin/quick/status.html', {
            'cell_id': f'ltl-quick-{opts.model_name}-{obj.pk}',
            'label': label, 'bg': bg, 'ink': ink,
            'actions': [
                {'label': a.label, 'icon': a.icon, 'primary': a.primary,
                 'confirm': a.confirm, 'url': self._quick_url(obj, a.key)}
                for a in self.get_quick_actions(obj)
            ],
        })

    def quick_status_column(self, obj):
        from django.utils.safestring import mark_safe
        return mark_safe(self.quick_status_cell(obj))

    quick_status_column.short_description = 'Statut'

    def quick_featured(self, obj) -> str:
        from django.utils.safestring import mark_safe
        opts = self.model._meta
        on = bool(obj.is_featured)
        return mark_safe(render_to_string('admin/quick/featured.html', {
            'cell_id': f'ltl-feat-{opts.model_name}-{obj.pk}',
            'on': on,
            'url': self._quick_url(obj, FEATURE_OFF if on else FEATURE_ON),
        }))

    quick_featured.short_description = 'Mis en avant'


# ---------------------------------------------------------------------------
# Contenus publiables (épisodes, articles)
# ---------------------------------------------------------------------------
class PublishQuickActionsMixin(QuickActionsMixin):
    """Publier / dépublier en un clic. Publier envoie la notification aux
    abonnés, comme depuis la fiche : on le dit dans la confirmation."""

    publish_noun = 'Élément'
    publish_confirm = ('Publier maintenant ? Il apparaîtra sur le site '
                       'et une notification partira aux abonnés.')

    def get_quick_actions(self, obj):
        status = obj.Status
        if obj.status == status.PUBLISHED:
            return [QuickAction('unpublish', 'Dépublier', icon='visibility_off',
                                confirm='Retirer du site ? Il repassera en brouillon.')]
        return [QuickAction('publish', 'Publier', icon='publish', primary=True,
                            confirm=self.publish_confirm)]

    def run_quick_action(self, request, obj, key):
        if key == 'publish':
            obj.publish()
            return f'{self.publish_noun} : publication faite.'
        obj.status = obj.Status.DRAFT
        obj.save(update_fields=['status'])
        return f'{self.publish_noun} : repassé en brouillon.'

    def quick_status(self, obj):
        from django.utils import timezone
        status = obj.Status
        if obj.status == status.PUBLISHED:
            if obj.published_at and obj.published_at > timezone.now():
                return 'Programmé', 'info'
            return 'Publié', 'ok'
        if obj.status == status.ARCHIVED:
            return 'Archivé', 'neutral'
        return 'Brouillon', 'warn'
