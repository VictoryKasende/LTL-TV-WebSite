"""Étape 3 du connecteur Claude : ce qui se voit (publier, notifier, répondre, modérer).

Réservé aux administrateurs du site, avec l'autorisation « ltltv.publish » sur
le jeton et le droit Django de la table concernée.

Rien ne se fait au premier appel : l'outil renvoie un récapitulatif exact et un
code de confirmation valable 10 minutes (une seule fois). L'action n'a lieu qu'au
second appel avec ce code, et seulement si les paramètres et l'élément visé
n'ont pas changé entre-temps. C'est le serveur qui l'impose, pas seulement les
consignes données à Claude.

Exception : traiter_message (statut, attribution, note interne d'un message de
contact) agit tout de suite, car rien n'en est visible hors de l'administration.

La publication passe par le même chemin que l'admin : la grille TV et la
notification automatique suivent (voir apps/programmes/signals.py et
apps/notifications/signals.py).
"""
from __future__ import annotations

import hashlib
import json
import secrets
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.utils import timezone

from .tools import PUBLISH_SCOPE, Ctx, ToolError, iso, publish_state, short, tool
from .tools_drafts import (ARTICLE_FIELDS, EPISODE_FIELDS, TEXT, VIA, _apply_article, _apply_episode,
                           _categories, _datetime_arg)

CONFIRM_TTL = 600  # secondes
CODE_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'

CODE = {**TEXT, 'description': "Code donné par le récapitulatif, à ne passer qu'après l'accord explicite de la "
                               "personne. Sans code, l'outil ne fait rien et renvoie le récapitulatif."}
ID = {'type': 'integer', 'description': 'Identifiant.'}
IDS = {'type': 'array', 'items': {'type': 'integer'}, 'minItems': 1, 'maxItems': 50,
       'description': 'Identifiants (50 au plus), pour traiter plusieurs éléments en une fois.'}

A_FAIRE = ("Rien n'a été fait. Montrez ce récapitulatif à la personne et demandez-lui son accord explicite. "
           "Seulement si elle dit oui, rappelez cet outil avec exactement les mêmes paramètres et "
           "code_confirmation. Si elle veut changer quelque chose, rappelez-le sans code avec les nouveaux "
           "paramètres.")


# ---------------------------------------------------------------------------
# Confirmation
# ---------------------------------------------------------------------------
def _fingerprint(ctx: Ctx, name: str, args: dict, state) -> str:
    payload = json.dumps({'u': ctx.user.pk, 't': name, 's': state,
                          'a': {k: v for k, v in args.items() if k != 'code_confirmation'}},
                         sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def confirmation(ctx: Ctx, name: str, args: dict, state, recap: dict):
    """None si l'action est confirmée (elle peut avoir lieu), sinon la réponse « à confirmer ».

    ``state`` résume l'élément visé (statut, date de modification…) : s'il change
    entre le récapitulatif et la confirmation, le code ne vaut plus."""
    fingerprint = _fingerprint(ctx, name, args, state)
    code = str(args.get('code_confirmation') or '').strip().upper()
    if code:
        key = f'mcp:confirm:{ctx.user.pk}:{code}'
        stored = cache.get(key)
        if stored is None:
            raise ToolError('Code de confirmation inconnu, déjà utilisé ou expiré (10 minutes) : rappelez '
                            "l'outil sans code pour obtenir un nouveau récapitulatif.")
        if stored != fingerprint:
            raise ToolError("Ce code ne correspond pas à cette action : les paramètres ou l'élément ont changé "
                            "depuis le récapitulatif. Rappelez l'outil sans code et montrez le nouveau "
                            'récapitulatif à la personne.')
        if not cache.delete(key):  # deux appels simultanés avec le même code : un seul passe
            raise ToolError('Ce code vient déjà d’être utilisé.')
        return None
    code = ''.join(secrets.choice(CODE_ALPHABET) for _ in range(6))
    cache.set(f'mcp:confirm:{ctx.user.pk}:{code}', fingerprint, CONFIRM_TTL)
    return {
        'a_confirmer': True,
        'recapitulatif': recap,
        'code_confirmation': code,
        'valable_jusqu_a': iso(timezone.now() + timedelta(seconds=CONFIRM_TTL)),
        'a_faire': A_FAIRE,
    }


def _log(ctx: Ctx, obj, message: str):
    from django.contrib.admin.models import CHANGE, LogEntry
    from django.contrib.contenttypes.models import ContentType

    LogEntry.objects.log_action(
        user_id=ctx.user.pk, content_type_id=ContentType.objects.get_for_model(obj).pk,
        object_id=obj.pk, object_repr=str(obj)[:200], action_flag=CHANGE,
        change_message=(message + VIA)[:500],
    )


def _when(moment) -> str:
    return timezone.localtime(moment).strftime('%d/%m/%Y à %H:%M')


def _subscribers() -> int:
    from apps.notifications.models import PushSubscription
    return PushSubscription.objects.active().count()


# ---------------------------------------------------------------------------
# Épisodes et articles
# ---------------------------------------------------------------------------
KINDS = {
    'episode': ('emissions', 'Episode', "L'épisode", 'emissions.change_episode'),
    'article': ('articles', 'Article', "L'article", 'articles.change_article'),
}


def _content(kind: str, pk):
    from django.apps import apps
    if kind not in KINDS:
        raise ToolError('« type » doit être episode ou article.')
    app_label, model_name, label, perm = KINDS[kind]
    model = apps.get_model(app_label, model_name)
    obj = model.objects.filter(pk=pk).first() if str(pk or '').isdigit() else None
    if not obj:
        raise ToolError(f'{label} n° {pk} est introuvable.')
    return obj


def _public_url(ctx: Ctx, obj) -> str:
    from apps.notifications.signals import episode_url
    if obj._meta.model_name == 'episode':
        return ctx.site(episode_url(obj))
    return ctx.site(f'/articles/{obj.slug}')


def _admin_url(ctx: Ctx, obj) -> str:
    return ctx.admin(f'/admin/{obj._meta.app_label}/{obj._meta.model_name}/{obj.pk}/change/')


def _exact(moment):
    return moment.isoformat() if moment else None


def _state(obj):
    """Empreinte de l'élément : la moindre modification (à la microseconde) invalide le code."""
    return [obj.status, _exact(obj.published_at), obj.is_featured, _exact(getattr(obj, 'updated_at', None))]


def _campaign(obj):
    from apps.notifications.models import PushCampaign
    return PushCampaign.objects.filter(trigger_ref=f'{obj._meta.model_name}:{obj.pk}').order_by('-created_at').first()


def _push_forecast(obj, featured: bool, when) -> str:
    """Ce que la notification automatique fera à la publication (même règle que notifications/signals.py)."""
    if not featured:
        return "Aucune notification : le contenu n'est pas mis en avant (mettre_en_avant=true l'enverrait)."
    campaign = _campaign(obj)
    future = when > timezone.now()
    if campaign is None:
        moment = f'le {_when(when)}' if future else 'tout de suite'
        return f'Une notification partira {moment} vers les {_subscribers()} abonnés actifs.'
    if campaign.status == campaign.Status.SCHEDULED:
        moment = f'le {_when(when)}' if future else 'tout de suite'
        return f'La notification déjà prévue suivra : elle partira {moment}.'
    sent = f' le {_when(campaign.sent_at)}' if campaign.sent_at else ''
    return f'Pas de nouvelle notification : elle a déjà été envoyée{sent}.'


def _grid_forecast(obj) -> str:
    from apps.programmes.models import WeeklyProgram
    link = obj._meta.model_name
    if WeeklyProgram.objects.filter(**{link: obj}).exists():
        return 'La grille TV suit (la case existante est mise à jour).'
    return 'Une case est ajoutée à la grille TV.'


def _check_publishable(obj):
    try:
        obj.clean()
    except ValidationError as exc:
        raise ToolError('Publication impossible : ' + '; '.join(
            f'{k} : {" ".join(v)}' for k, v in exc.message_dict.items()))


def _publish(ctx: Ctx, args: dict, kind: str, tool_name: str):
    obj = _content(kind, args.get('id'))
    label = KINDS[kind][2]
    now = timezone.now()
    if obj.status == 'published' and (obj.published_at is None or obj.published_at <= now):
        raise ToolError(f'{label} est déjà en ligne depuis le {_when(obj.published_at or obj.created_at)}. '
                        'Pour le retirer : retirer_du_site.')
    when = _datetime_arg(args, 'quand') or now
    featured = bool(args['mettre_en_avant']) if 'mettre_en_avant' in args else obj.is_featured
    _check_publishable(obj)
    scheduled = when > now + timedelta(minutes=1)

    recap = {
        'action': f'{label} sera programmé pour le {_when(when)}.' if scheduled else f'{label} sera mis en ligne tout de suite.',
        'titre': obj.title,
        'statut_avant': publish_state(obj),
        'statut_apres': 'programmé' if scheduled else 'publié',
        'visible_sur_le_site': f'à partir du {_when(when)}' if scheduled else 'immédiatement',
        'mis_en_avant': featured,
        'notification': _push_forecast(obj, featured, when),
        'grille_tv': _grid_forecast(obj),
        'adresse_publique': _public_url(ctx, obj),
    }
    if kind == 'episode':
        recap['emission'] = obj.show.title
        if obj.show.status != 'published':
            recap['attention'] = f"L'émission « {obj.show.title} » n'est pas publiée : la page de l'épisode ne s'ouvrira pas."
        if scheduled:
            recap['a_savoir'] = 'Avant la date, le site montre l’épisode comme « Disponible le … », sans lecture possible.'
    pending = confirmation(ctx, tool_name, args, _state(obj), recap)
    if pending:
        return pending

    obj.status = obj.Status.PUBLISHED
    obj.published_at = when
    obj.is_featured = featured
    obj.save()
    _log(ctx, obj, f'Programmé pour le {_when(when)}' if scheduled else 'Publié')
    campaign = _campaign(obj)
    return {
        'resultat': f'{label} est programmé pour le {_when(when)}.' if scheduled else f'{label} est en ligne.',
        'id': obj.pk, 'titre': obj.title, 'statut': publish_state(obj),
        'adresse_publique': _public_url(ctx, obj),
        'notification': (f'{campaign.get_status_display()}' + (f' pour le {_when(campaign.scheduled_at)}'
                         if campaign.scheduled_at and campaign.scheduled_at > timezone.now() else ''))
        if campaign else 'aucune',
        'lien': _admin_url(ctx, obj),
    }


PUBLISH_PROPS = {
    'id': ID,
    'quand': {**TEXT, 'description': 'Date (AAAA-MM-JJ, à midi) ou date et heure (AAAA-MM-JJTHH:MM) de mise en '
                                     'ligne. Dans le futur : programmé. Absent : tout de suite.'},
    'mettre_en_avant': {'type': 'boolean', 'description': 'Mettre en avant sur le site, ce qui envoie AUSSI la '
                                                          'notification aux abonnés. Absent : inchangé.'},
    'code_confirmation': CODE,
}


@tool('publier_episode', 'Publier ou programmer un épisode',
      "Met un épisode en ligne tout de suite ou à une date (programmé). Comme dans l'administration : la "
      "grille TV suit, et un épisode mis en avant envoie la notification aux abonnés. Premier appel : "
      "récapitulatif et code, rien n'est fait. Second appel avec le code, après l'accord de la personne.",
      perms=('emissions.change_episode',), scope=PUBLISH_SCOPE, read_only=False, admin_only=True,
      properties=PUBLISH_PROPS, required=('id',))
def publier_episode(ctx: Ctx, args: dict):
    return _publish(ctx, args, 'episode', 'publier_episode')


@tool('publier_article', 'Publier ou programmer un article',
      "Met un article en ligne tout de suite ou à une date (programmé). Un article mis en avant envoie la "
      "notification aux abonnés. Premier appel : récapitulatif et code, rien n'est fait. Second appel avec "
      "le code, après l'accord de la personne.",
      perms=('articles.change_article',), scope=PUBLISH_SCOPE, read_only=False, admin_only=True,
      properties=PUBLISH_PROPS, required=('id',))
def publier_article(ctx: Ctx, args: dict):
    return _publish(ctx, args, 'article', 'publier_article')


TYPE = {'type': 'string', 'enum': list(KINDS), 'description': 'episode ou article.'}


@tool('retirer_du_site', 'Retirer du site',
      "Remet en brouillon un épisode ou un article publié ou programmé : il disparaît du site (et de la "
      "grille TV s'il y a été ajouté automatiquement), et sa notification programmée est annulée. Premier "
      "appel : récapitulatif et code. Second appel avec le code, après l'accord de la personne.",
      perms=('emissions.change_episode', 'articles.change_article'), scope=PUBLISH_SCOPE, read_only=False,
      admin_only=True, destructive=True,
      properties={'type': TYPE, 'id': ID, 'code_confirmation': CODE}, required=('type', 'id'))
def retirer_du_site(ctx: Ctx, args: dict):
    kind = args.get('type')
    obj = _content(kind, args.get('id'))
    if not ctx.user.has_perm(KINDS[kind][3]):
        raise ToolError("Ce compte n'a pas le droit de modifier ce type de contenu.")
    if obj.status != 'published':
        raise ToolError(f'{KINDS[kind][2]} est {publish_state(obj)} : il n’est pas sur le site.')
    campaign = _campaign(obj)
    pending_push = campaign and campaign.status in (campaign.Status.SCHEDULED, campaign.Status.DRAFT)
    if pending_push:
        push = 'La notification qui n’est pas encore partie est annulée.'
    elif campaign and campaign.status == campaign.Status.SENT:
        push = (f'La notification envoyée le {_when(campaign.sent_at)} ne peut pas être reprise : un clic mènera '
                'à une page introuvable.' if campaign.sent_at else 'La notification déjà envoyée ne peut pas être reprise.')
    else:
        push = 'Aucune notification en jeu.'
    recap = {
        'action': f'{KINDS[kind][2]} « {obj.title} » repasse en brouillon et disparaît du site.',
        'statut_avant': publish_state(obj), 'statut_apres': 'brouillon',
        'notification': push,
        'grille_tv': "La case ajoutée automatiquement disparaît ; une case faite à la main reste (à retirer dans l'admin).",
        'adresse_qui_ne_marchera_plus': _public_url(ctx, obj),
    }
    pending = confirmation(ctx, 'retirer_du_site', args, _state(obj), recap)
    if pending:
        return pending
    obj.status = obj.Status.DRAFT
    obj.save()
    if pending_push:
        campaign.delete()  # campagne automatique jamais partie ; elle sera recréée à la prochaine publication
    _log(ctx, obj, 'Retiré du site (remis en brouillon)')
    return {'resultat': f'{KINDS[kind][2]} est retiré du site (brouillon).', 'id': obj.pk, 'titre': obj.title,
            'lien': _admin_url(ctx, obj)}


# --- Corriger ce qui est en ligne --------------------------------------------
def _snapshot(obj, attrs):
    return {a: getattr(obj, a) for a in attrs}


EPISODE_ATTRS = {'show_id': 'émission', 'title': 'titre', 'youtube_url': 'lien YouTube', 'subtitle': 'sous-titre',
                 'excerpt': 'résumé', 'description': 'description', 'speaker': 'intervenant', 'guests': 'invités',
                 'series_id': 'série', 'episode_number': 'numéro', 'aired_at': 'date de diffusion'}
ARTICLE_ATTRS = {'title': 'titre', 'subtitle': 'sous-titre', 'excerpt': 'résumé', 'author_name': 'auteur',
                 'content_md': 'texte', 'category_id': 'catégorie'}


def _show_value(value):
    if hasattr(value, 'isoformat'):
        return iso(value)
    if isinstance(value, list):
        return ', '.join(g.get('name', '') if isinstance(g, dict) else str(g) for g in value)
    return short(str(value) if value is not None else '', 400)


def _modify_published(ctx: Ctx, args: dict, kind: str, tool_name: str):
    obj = _content(kind, args.get('id'))
    label = KINDS[kind][2]
    if obj.status != 'published':
        raise ToolError(f'{label} est {publish_state(obj)} : utilisez modifier_{kind} (brouillons).')
    changes = {k: v for k, v in args.items() if k not in ('id', 'code_confirmation')}
    if not changes:
        raise ToolError('Donnez au moins un champ à modifier.')
    attrs = EPISODE_ATTRS if kind == 'episode' else ARTICLE_ATTRS
    state = _state(obj)
    before = _snapshot(obj, attrs)
    if kind == 'episode':
        _apply_episode(obj, changes, creating=False)
        categories = _categories(changes['categories']) if 'categories' in changes else None
    else:
        _apply_article(obj, changes)
        categories = None
    _check_publishable(obj)
    after = _snapshot(obj, attrs)
    diff = [{'champ': attrs[a], 'avant': _show_value(before[a]), 'apres': _show_value(after[a])}
            for a in attrs if before[a] != after[a]]
    if categories is not None:
        old = sorted(obj.categories.values_list('name', flat=True))
        new = sorted(c.name for c in categories)
        if old != new:
            diff.append({'champ': 'catégories', 'avant': ', '.join(old), 'apres': ', '.join(new)})
    if not diff:
        raise ToolError('Ces valeurs sont déjà celles en ligne : rien à changer.')
    recap = {
        'action': f'{label} « {before["title"]} » est {publish_state(obj)} : la correction sera visible tout de suite.',
        'changements': diff, 'adresse_publique': _public_url(ctx, obj),
        'notification': 'Aucune nouvelle notification.',
    }
    pending = confirmation(ctx, tool_name, args, state, recap)
    if pending:
        return pending
    obj.save()
    if categories is not None:
        obj.categories.set(categories)
    _log(ctx, obj, 'Corrigé en ligne : ' + ', '.join(d['champ'] for d in diff))
    return {'resultat': f'{label} est corrigé.', 'id': obj.pk, 'titre': obj.title,
            'champs_modifies': [d['champ'] for d in diff], 'adresse_publique': _public_url(ctx, obj),
            'lien': _admin_url(ctx, obj)}


@tool('modifier_episode_publie', 'Corriger un épisode en ligne',
      "Corrige un épisode publié ou programmé (seuls les champs donnés changent). La correction est visible "
      "tout de suite. Premier appel : récapitulatif avant/après et code. Second appel avec le code, après "
      "l'accord de la personne. Pour un brouillon : modifier_episode.",
      perms=('emissions.change_episode',), scope=PUBLISH_SCOPE, read_only=False, admin_only=True,
      properties={'id': ID, **EPISODE_FIELDS, 'code_confirmation': CODE}, required=('id',))
def modifier_episode_publie(ctx: Ctx, args: dict):
    return _modify_published(ctx, args, 'episode', 'modifier_episode_publie')


@tool('modifier_article_publie', 'Corriger un article en ligne',
      "Corrige un article publié ou programmé (seuls les champs donnés changent ; « texte » remplace tout le "
      "texte). Visible tout de suite. Premier appel : récapitulatif avant/après et code. Second appel avec le "
      "code, après l'accord de la personne.",
      perms=('articles.change_article',), scope=PUBLISH_SCOPE, read_only=False, admin_only=True,
      properties={'id': ID, **ARTICLE_FIELDS, 'code_confirmation': CODE}, required=('id',))
def modifier_article_publie(ctx: Ctx, args: dict):
    return _modify_published(ctx, args, 'article', 'modifier_article_publie')


# ---------------------------------------------------------------------------
# Messages de contact
# ---------------------------------------------------------------------------
MESSAGE_STATUSES = {'lu': 'read', 'en traitement': 'in_progress', 'traité': 'handled', 'archivé': 'archived',
                    'spam': 'spam'}


def _message(pk):
    from apps.contacts.models import ContactMessage
    message = ContactMessage.objects.filter(pk=pk).first() if str(pk or '').isdigit() else None
    if not message:
        raise ToolError(f'Message n° {pk} introuvable (voir lister_messages).')
    return message


def _staff(value):
    from django.contrib.auth import get_user_model
    from django.db.models import Q
    value = str(value).strip()
    qs = get_user_model().objects.filter(is_staff=True, is_active=True)
    matches = list(qs.filter(email__iexact=value)[:1]) or list(
        qs.filter(Q(first_name__icontains=value) | Q(last_name__icontains=value) | Q(username__iexact=value))[:5])
    if len(matches) == 1:
        return matches[0]
    if matches:
        raise ToolError('Plusieurs membres correspondent : ' + ', '.join(u.get_full_name() or u.username for u in matches))
    raise ToolError(f'Aucun membre de l’équipe ne correspond à « {value} ».')


def _note_line(ctx: Ctx, text: str) -> str:
    who = ctx.user.get_full_name() or ctx.user.get_username()
    return f'[{timezone.localtime():%d/%m/%Y %H:%M} · {who} via Claude] {text.strip()}'


def _append_note(message, line: str):
    message.internal_notes = (message.internal_notes.rstrip() + '\n\n' + line) if message.internal_notes else line


@tool('traiter_message', 'Traiter un message de contact',
      "Change le statut d'un message de contact (lu, en traitement, traité, archivé, spam), l'attribue à un "
      "membre de l'équipe (« personne » pour retirer) et/ou ajoute une note interne. Agit tout de suite : rien "
      "n'est visible hors de l'administration et rien n'est envoyé à l'expéditeur.",
      perms=('contacts.change_contactmessage',), scope=PUBLISH_SCOPE, read_only=False, admin_only=True,
      properties={'id': ID,
                  'statut': {'type': 'string', 'enum': list(MESSAGE_STATUSES)},
                  'attribuer_a': {**TEXT, 'description': "E-mail ou nom d'un membre de l'équipe, ou « personne »."},
                  'note': {**TEXT, 'description': 'Note interne ajoutée (datée et signée).'}},
      required=('id',))
def traiter_message(ctx: Ctx, args: dict):
    message = _message(args.get('id'))
    done, fields = [], []
    if args.get('statut'):
        if args['statut'] not in MESSAGE_STATUSES:
            raise ToolError('« statut » : ' + ', '.join(MESSAGE_STATUSES) + '.')
        message.status = MESSAGE_STATUSES[args['statut']]
        fields.append('status')
        if message.status == 'read' and not message.read_at:
            message.read_at = timezone.now()
            fields.append('read_at')
        if message.status == 'handled':
            message.handled_at, message.handled_by = timezone.now(), ctx.user
            fields += ['handled_at', 'handled_by']
        done.append(f'statut : {message.get_status_display()}')
    if args.get('attribuer_a'):
        if str(args['attribuer_a']).strip().lower() in ('personne', 'aucun', 'none'):
            message.assigned_to = None
            done.append('plus attribué')
        else:
            message.assigned_to = _staff(args['attribuer_a'])
            done.append(f'attribué à {message.assigned_to.get_full_name() or message.assigned_to.username}')
        fields.append('assigned_to')
    if str(args.get('note') or '').strip():
        _append_note(message, _note_line(ctx, args['note']))
        fields.append('internal_notes')
        done.append('note ajoutée')
    if not fields:
        raise ToolError('Donnez « statut », « attribuer_a » ou « note ».')
    message.save(update_fields=list(dict.fromkeys(fields + ['updated_at'])))
    _log(ctx, message, 'Message traité : ' + ', '.join(done))
    return {'resultat': 'Message mis à jour.', 'id': message.pk, 'fait': done,
            'statut': message.get_status_display(),
            'lien': ctx.admin(f'/admin/contacts/contactmessage/{message.pk}/change/')}


def _reply_subject(message, subject: str | None) -> str:
    if subject and str(subject).strip():
        return str(subject).strip()[:200]
    return f'Re : {message.subject}'[:200] if message.subject else 'Réponse de LTL·TV à votre message'


@tool('repondre_message', 'Répondre par e-mail à un message de contact',
      "Envoie une réponse par e-mail, depuis l'adresse de LTL TV, à la personne qui a écrit par le formulaire "
      "de contact. Son message d'origine est cité sous la réponse. La réponse est enregistrée dans la fiche du "
      "message, qui passe à « Traité ». Premier appel : l'e-mail exact et un code, rien n'est envoyé. Second "
      "appel avec le code, après l'accord de la personne.",
      perms=('contacts.add_contactreply',), scope=PUBLISH_SCOPE, read_only=False, admin_only=True,
      properties={'id': ID,
                  'texte': {**TEXT, 'description': 'Le texte de la réponse, salutation et signature comprises.'},
                  'objet': {**TEXT, 'maxLength': 200, 'description': "Objet de l'e-mail (sinon « Re : » + le sujet)."},
                  'code_confirmation': CODE},
      required=('id', 'texte'))
def repondre_message(ctx: Ctx, args: dict):
    from django.core.mail import EmailMultiAlternatives
    from django.template.loader import render_to_string

    from apps.contacts.models import ContactReply

    message = _message(args.get('id'))
    body = str(args.get('texte') or '').strip()
    if len(body) < 2:
        raise ToolError('Donnez « texte », la réponse à envoyer.')
    if message.status == message.Status.SPAM:
        raise ToolError('Ce message est marqué comme spam : aucune réponse ne lui est envoyée.')
    if settings.EMAIL_BACKEND.endswith('smtp.EmailBackend') and not settings.EMAIL_HOST_PASSWORD:
        raise ToolError("L'envoi d'e-mails n'est pas configuré sur le serveur.")
    subject = _reply_subject(message, args.get('objet'))
    already = message.replies.filter(is_sent=True).count()
    recap = {
        'action': 'Un e-mail va être envoyé.',
        'de': settings.DEFAULT_FROM_EMAIL,
        'a': f'{message.name} <{message.email}>',
        'objet': subject,
        'texte': body,
        'sous_la_reponse': f'Le message d’origine du {timezone.localtime(message.created_at):%d/%m/%Y} est cité.',
        'ensuite': 'La réponse est enregistrée dans la fiche du message, qui passe à « Traité ».',
    }
    if already:
        recap['attention'] = f'{already} réponse(s) déjà envoyée(s) à ce message.'
    pending = confirmation(ctx, 'repondre_message', args, [message.status, already, _exact(message.updated_at)], recap)
    if pending:
        return pending

    reply = ContactReply.objects.create(message=message, author=ctx.user, body=body)
    context = {'subject': subject, 'body': body, 'original': message.message,
               'quoted': '\n'.join('> ' + line for line in message.message.splitlines()),
               'sent_on': f'{timezone.localtime(message.created_at):%d/%m/%Y}',
               'site_url': settings.FRONTEND_URL}
    email = EmailMultiAlternatives(subject=subject, body=render_to_string('emails/contact_reply.txt', context),
                                   from_email=settings.DEFAULT_FROM_EMAIL, to=[message.email])
    email.attach_alternative(render_to_string('emails/contact_reply.html', context), 'text/html')
    try:
        email.send(fail_silently=False)
    except Exception as exc:  # noqa: BLE001 — la réponse reste enregistrée comme « non envoyée »
        _log(ctx, message, f'Réponse par e-mail en échec ({type(exc).__name__})')
        raise ToolError("L'e-mail n'a pas pu partir (serveur d'envoi injoignable). La réponse est enregistrée "
                        "dans la fiche du message comme non envoyée ; réessayez plus tard.")
    reply.is_sent, reply.sent_at = True, timezone.now()
    reply.save(update_fields=['is_sent', 'sent_at', 'updated_at'])
    message.mark_handled(by=ctx.user)
    _log(ctx, message, f'Réponse envoyée par e-mail à {message.email}')
    return {'resultat': f'Réponse envoyée à {message.name}.', 'id': message.pk, 'objet': subject,
            'statut': message.get_status_display(),
            'lien': ctx.admin(f'/admin/contacts/contactmessage/{message.pk}/change/')}


# ---------------------------------------------------------------------------
# Modération
# ---------------------------------------------------------------------------
def _ids(args: dict) -> list[int]:
    ids = args.get('ids') or ([args['id']] if args.get('id') else [])
    try:
        ids = list(dict.fromkeys(int(i) for i in ids))
    except (TypeError, ValueError):
        raise ToolError('« ids » doit être une liste de nombres.')
    if not ids:
        raise ToolError('Donnez « id » ou « ids ».')
    if len(ids) > 50:
        raise ToolError('50 éléments au plus à la fois.')
    return ids


def _fetch(queryset, ids, label):
    rows = {o.pk: o for o in queryset.filter(pk__in=ids)}
    missing = [str(i) for i in ids if i not in rows]
    if missing:
        raise ToolError(f'{label} introuvable(s) : {", ".join(missing)}.')
    return [rows[i] for i in ids]


TESTIMONIAL_DECISIONS = {'approuver': 'approved', 'rejeter': 'rejected', 'archiver': 'archived'}


@tool('moderer_temoignage', 'Modérer des témoignages',
      "Approuve (publié sur le site), rejette ou archive un ou plusieurs témoignages, et peut les mettre en "
      "avant. Premier appel : récapitulatif et code. Second appel avec le code, après l'accord de la personne.",
      perms=('temoignages.change_testimonial',), scope=PUBLISH_SCOPE, read_only=False, admin_only=True,
      properties={'id': ID, 'ids': IDS,
                  'decision': {'type': 'string', 'enum': list(TESTIMONIAL_DECISIONS)},
                  'mettre_en_avant': {'type': 'boolean', 'description': 'Mettre en avant sur le site (approuvés).'},
                  'note': {**TEXT, 'description': 'Note interne de modération (motif d’un rejet…).'},
                  'code_confirmation': CODE},
      required=('decision',))
def moderer_temoignage(ctx: Ctx, args: dict):
    from apps.temoignages.models import Testimonial
    decision = args.get('decision')
    if decision not in TESTIMONIAL_DECISIONS:
        raise ToolError('« decision » : approuver, rejeter ou archiver.')
    items = _fetch(Testimonial.objects.all(), _ids(args), 'Témoignage(s)')
    target = TESTIMONIAL_DECISIONS[decision]
    featured = args.get('mettre_en_avant')
    recap = {
        'action': {'approved': 'Approuvés : visibles sur le site.', 'rejected': 'Rejetés : jamais publiés.',
                   'archived': 'Archivés : retirés du site.'}[target],
        'temoignages': [{'id': t.pk, 'auteur': t.author_name, 'extrait': short(t.story_short or t.story, 160),
                         'statut_avant': t.get_status_display()} for t in items],
    }
    if featured is not None:
        recap['mis_en_avant'] = bool(featured)
    pending = confirmation(ctx, 'moderer_temoignage', args, [[t.pk, t.status, t.is_featured, _exact(t.updated_at)] for t in items], recap)
    if pending:
        return pending
    note = str(args.get('note') or '').strip()
    for t in items:
        if target == 'approved':
            t.approve(by=ctx.user)
        elif target == 'rejected':
            t.reject(by=ctx.user, note=note)
        else:
            t.archive(by=ctx.user)
        extra = []
        if note and target != 'rejected':
            t.moderation_note = (t.moderation_note.rstrip() + '\n' + note) if t.moderation_note else note
            extra.append('moderation_note')
        if featured is not None:
            t.is_featured = bool(featured)
            extra.append('is_featured')
        if extra:
            t.save(update_fields=extra)
        _log(ctx, t, f'Témoignage : {t.get_status_display().lower()}')
    return {'resultat': f'{len(items)} témoignage(s) : {items[0].get_status_display().lower()}.',
            'ids': [t.pk for t in items]}


COMMENT_DECISIONS = {'approuver': 'approved', 'rejeter': 'rejected'}


@tool('moderer_commentaire', 'Modérer des commentaires',
      "Approuve (visible sous l'épisode) ou rejette un ou plusieurs commentaires d'épisodes. Premier appel : "
      "récapitulatif et code. Second appel avec le code, après l'accord de la personne.",
      perms=('emissions.change_episodecomment',), scope=PUBLISH_SCOPE, read_only=False, admin_only=True,
      properties={'id': ID, 'ids': IDS,
                  'decision': {'type': 'string', 'enum': list(COMMENT_DECISIONS)},
                  'note': {**TEXT, 'description': 'Note interne (motif du rejet).'},
                  'code_confirmation': CODE},
      required=('decision',))
def moderer_commentaire(ctx: Ctx, args: dict):
    from apps.emissions.models import EpisodeComment
    decision = args.get('decision')
    if decision not in COMMENT_DECISIONS:
        raise ToolError('« decision » : approuver ou rejeter.')
    items = _fetch(EpisodeComment.objects.select_related('episode'), _ids(args), 'Commentaire(s)')
    target = COMMENT_DECISIONS[decision]
    recap = {
        'action': 'Approuvés : visibles sous l’épisode.' if target == 'approved' else 'Rejetés : jamais affichés.',
        'commentaires': [{'id': c.pk, 'auteur': c.author_name, 'episode': c.episode.title,
                          'texte': short(c.body, 200), 'statut_avant': c.get_status_display()} for c in items],
    }
    pending = confirmation(ctx, 'moderer_commentaire', args, [[c.pk, c.status, _exact(c.updated_at)] for c in items], recap)
    if pending:
        return pending
    for c in items:
        if target == 'approved':
            c.approve()
        else:
            c.reject(note=str(args.get('note') or '').strip())
        _log(ctx, c, f'Commentaire : {c.get_status_display().lower()}')
    return {'resultat': f'{len(items)} commentaire(s) : {items[0].get_status_display().lower()}.',
            'ids': [c.pk for c in items]}


# ---------------------------------------------------------------------------
# Notification composée à la main
# ---------------------------------------------------------------------------
def _push_link(ctx: Ctx, value) -> str:
    value = str(value or '').strip() or '/'
    if value.startswith('/') and not value.startswith('//'):
        return value
    if value.startswith(ctx.base_url + '/') or value == ctx.base_url:
        return value[len(ctx.base_url):] or '/'
    raise ToolError(f'« lien » doit être une page du site : un chemin (/articles/…) ou une adresse {ctx.base_url}/….')


@tool('envoyer_notification', 'Envoyer une notification aux abonnés',
      "Envoie une notification composée à la main à TOUS les abonnés du site, tout de suite ou à une date. "
      "Pour un nouvel épisode ou article, préférez publier_episode / publier_article avec mettre_en_avant "
      "(la notification part toute seule). Premier appel : récapitulatif (texte exact, nombre d'abonnés) et "
      "code, rien n'est envoyé. Second appel avec le code, après l'accord de la personne.",
      perms=('notifications.add_pushcampaign',), scope=PUBLISH_SCOPE, read_only=False, admin_only=True,
      properties={'titre': {**TEXT, 'maxLength': 100},
                  'texte': {**TEXT, 'maxLength': 280},
                  'lien': {**TEXT, 'description': 'Page ouverte au clic : chemin (/emissions/…) ou adresse du site. '
                                                  "Par défaut, l'accueil."},
                  'image': {**TEXT, 'description': "Adresse https d'une image (facultatif)."},
                  'quand': {**TEXT, 'description': 'Date et heure d’envoi (AAAA-MM-JJTHH:MM). Absent : tout de suite.'},
                  'code_confirmation': CODE},
      required=('titre', 'texte'))
def envoyer_notification(ctx: Ctx, args: dict):
    from apps.notifications.models import PushCampaign
    from apps.notifications.tasks import send_campaign

    title = str(args.get('titre') or '').strip()
    body = str(args.get('texte') or '').strip()
    if not title or not body:
        raise ToolError('Donnez « titre » et « texte ».')
    if len(title) > 100 or len(body) > 280:
        raise ToolError(f'Trop long : titre {len(title)}/100, texte {len(body)}/280 caractères.')
    link = _push_link(ctx, args.get('lien'))
    image = str(args.get('image') or '').strip()
    if image and not image.startswith('https://'):
        raise ToolError('« image » doit être une adresse https.')
    now = timezone.now()
    when = _datetime_arg(args, 'quand') or now
    if when < now - timedelta(minutes=5):
        raise ToolError('« quand » est dans le passé.')
    later = when > now + timedelta(minutes=1)
    recap = {
        'action': f'Notification programmée pour le {_when(when)}.' if later else 'Notification envoyée tout de suite.',
        'titre': title, 'texte': body, 'ouvre': ctx.site(link),
        'abonnes_vises': _subscribers(),
        'a_savoir': 'Une notification envoyée ne peut pas être reprise.',
    }
    if image:
        recap['image'] = image
    pending = confirmation(ctx, 'envoyer_notification', args, None, recap)
    if pending:
        return pending
    # Toujours « programmée » (pour maintenant si besoin) : si la file d'envoi est indisponible,
    # la tâche de chaque minute l'envoie ; l'envoi est réservé une seule fois, pas de doublon.
    campaign = PushCampaign.objects.create(
        title=title, body=body, url=link, image=image, audience=PushCampaign.Audience.ALL,
        trigger_type=PushCampaign.TriggerType.MANUAL, status=PushCampaign.Status.SCHEDULED,
        scheduled_at=when if later else now, created_by=ctx.user)
    if not later:
        try:
            send_campaign.apply_async((campaign.pk,))
        except Exception:  # noqa: BLE001
            pass
    _log(ctx, campaign, f'Programmée pour le {_when(when)}' if later else 'Envoyée')
    return {'resultat': f'Notification programmée pour le {_when(when)}.' if later else 'Notification en cours d’envoi.',
            'id': campaign.pk, 'abonnes_vises': recap['abonnes_vises'],
            'lien': ctx.admin(f'/admin/notifications/pushcampaign/{campaign.pk}/change/')}
