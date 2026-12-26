"""Étape 2 du connecteur Claude : préparer des brouillons, sans rien publier.

- creer_episode / modifier_episode, creer_article / modifier_article : toujours
  en brouillon, invisibles sur le site. Un élément déjà publié ou programmé
  n'est jamais modifié ici (ce serait visible tout de suite).
- creer_diffusion : une diffusion au statut « Idée » ou « Confirmé » dans LTL
  Plan (le planning interne de l'équipe, pas le site public).

Chaque création ou modification est notée dans l'historique de l'admin
(« par Claude ») et, pour LTL Plan, dans l'historique du planning.
Il faut l'autorisation « ltltv.drafts » sur le jeton, et le droit d'ajouter ou
de modifier la table concernée.
"""
from __future__ import annotations

import html
import json
import re
from datetime import datetime, time as dtime
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.utils import timezone

from .tools import DRAFTS_SCOPE, Ctx, ToolError, date_arg, iso, publish_state, tool

VIA = ' (par Claude, connecteur LTL TV)'

TEXT = {'type': 'string'}


def _log(ctx: Ctx, obj, created: bool, fields: list[str]):
    from django.contrib.admin.models import ADDITION, CHANGE, LogEntry
    from django.contrib.contenttypes.models import ContentType

    if created:
        message = 'Brouillon créé' + VIA
    else:
        message = 'Modifié' + VIA + ' : ' + ', '.join(fields)
    LogEntry.objects.log_action(
        user_id=ctx.user.pk,
        content_type_id=ContentType.objects.get_for_model(obj).pk,
        object_id=obj.pk,
        object_repr=str(obj)[:200],
        action_flag=ADDITION if created else CHANGE,
        change_message=message[:500],
    )


def _datetime_arg(args: dict, key: str):
    raw = args.get(key)
    if not raw:
        return None
    raw = str(raw).strip()
    try:
        if len(raw) == 10:
            day = datetime.fromisoformat(raw).date()
            return timezone.make_aware(datetime.combine(day, dtime(12, 0)))
        value = datetime.fromisoformat(raw)
    except ValueError:
        raise ToolError(f'« {key} » doit être une date (AAAA-MM-JJ) ou une date et une heure (AAAA-MM-JJTHH:MM).')
    return value if timezone.is_aware(value) else timezone.make_aware(value)


def _youtube_title(url: str) -> str | None:
    """Le titre d'une vidéo YouTube (service oEmbed public), ou None."""
    try:
        query = urlencode({'url': url, 'format': 'json'})
        with urlopen(Request(f'https://www.youtube.com/oembed?{query}', headers={'User-Agent': 'LTL-TV'}),
                     timeout=5) as response:
            return (json.loads(response.read().decode('utf-8')).get('title') or '').strip() or None
    except Exception:  # noqa: BLE001 — sans titre, on demande à Claude d'en donner un
        return None


def _show(value):
    from apps.emissions.models import Show
    value = str(value or '').strip()
    if not value:
        raise ToolError('Donnez « emission » (son titre ou son identifiant).')
    if value.isdigit():
        show = Show.objects.filter(pk=int(value)).first()
    else:
        matches = list(Show.objects.filter(title__icontains=value)[:5])
        if len(matches) > 1:
            exact = [s for s in matches if s.title.lower() == value.lower()]
            if len(exact) != 1:
                raise ToolError('Plusieurs émissions correspondent : ' + ', '.join(s.title for s in matches)
                                + '. Précisez le titre.')
            matches = exact
        show = matches[0] if matches else None
    if not show:
        raise ToolError(f'Aucune émission ne correspond à « {value} » (voir lister_emissions).')
    return show


def _series(value, show):
    from apps.emissions.models import Series
    if value in (None, ''):
        return None
    value = str(value).strip()
    qs = Series.objects.filter(show=show)
    series = qs.filter(pk=int(value)).first() if value.isdigit() else qs.filter(title__icontains=value).first()
    if not series:
        raise ToolError(f'Aucune série de « {show.title} » ne correspond à « {value} » (voir lister_series).')
    return series


def _categories(names):
    from apps.emissions.models import Category
    if not names:
        return []
    if not isinstance(names, list):
        raise ToolError('« categories » doit être une liste de noms.')
    found, missing = [], []
    for name in names:
        cat = Category.objects.filter(name__iexact=str(name).strip()).first()
        (found if cat else missing).append(cat or name)
    if missing:
        existing = ', '.join(Category.objects.values_list('name', flat=True)[:30])
        raise ToolError(f'Catégories inconnues : {", ".join(map(str, missing))}. Catégories existantes : {existing}.')
    return found


def _guests(value):
    if value in (None, ''):
        return []
    if not isinstance(value, list):
        raise ToolError('« invites » doit être une liste.')
    out = []
    for g in value[:20]:
        if isinstance(g, dict) and g.get('nom'):
            out.append({'name': str(g['nom'])[:120], 'role': str(g.get('role') or '')[:120]})
        elif isinstance(g, str) and g.strip():
            out.append({'name': g.strip()[:120], 'role': ''})
    return out


EPISODE_FIELDS = {
    'emission': {**TEXT, 'description': "Titre ou identifiant de l'émission (voir lister_emissions)."},
    'titre': {**TEXT, 'maxLength': 200, 'description': "Titre de l'épisode. Facultatif à la création si "
                                                       "lien_youtube est donné : on reprend le titre de la vidéo."},
    'lien_youtube': {**TEXT, 'description': 'Lien de la vidéo YouTube (youtube.com/watch?v=… ou youtu.be/…).'},
    'sous_titre': {**TEXT, 'maxLength': 200},
    'resume': {**TEXT, 'description': 'Court résumé affiché sur les vignettes (2 ou 3 phrases).'},
    'description': {**TEXT, 'description': 'Texte complet, paragraphes séparés par une ligne vide.'},
    'intervenant': {**TEXT, 'maxLength': 120, 'description': "Nom de l'orateur ou de l'intervenant principal."},
    'invites': {'type': 'array', 'items': {'type': 'object', 'properties': {'nom': TEXT, 'role': TEXT}},
                'description': 'Invités : [{"nom": "…", "role": "…"}].'},
    'serie': {**TEXT, 'description': "Titre ou identifiant d'une série de cette émission."},
    'numero': {'type': 'integer', 'minimum': 1, 'description': "Numéro de l'épisode dans la série."},
    'diffuse_le': {**TEXT, 'description': 'Date (AAAA-MM-JJ) ou date et heure (AAAA-MM-JJTHH:MM) de diffusion.'},
    'categories': {'type': 'array', 'items': TEXT, 'description': 'Noms de catégories existantes.'},
}


def _apply_episode(episode, args: dict, creating: bool) -> list[str]:
    from apps.emissions.youtube import extract_youtube_id

    changed = []
    if 'emission' in args or creating:
        show = _show(args.get('emission'))
        if creating or show.pk != episode.show_id:
            episode.show = show
            changed.append('émission')
    if args.get('lien_youtube'):
        url = str(args['lien_youtube']).strip()
        video_id = extract_youtube_id(url)
        if not video_id:
            raise ToolError("« lien_youtube » n'est pas un lien de vidéo YouTube valide.")
        episode.youtube_url, episode.youtube_id = url, video_id
        changed.append('lien YouTube')
    if args.get('titre'):
        episode.title = str(args['titre']).strip()[:200]
        changed.append('titre')
    elif creating:
        title = _youtube_title(episode.youtube_url) if episode.youtube_url else None
        if not title:
            raise ToolError('Donnez « titre » (le titre de la vidéo YouTube n’a pas pu être lu).')
        episode.title = title[:200]
    for key, attr, label in (('sous_titre', 'subtitle', 'sous-titre'), ('resume', 'excerpt', 'résumé'),
                             ('description', 'description', 'description'), ('intervenant', 'speaker', 'intervenant')):
        if key in args and args[key] is not None:
            setattr(episode, attr, str(args[key]).strip())
            changed.append(label)
    if 'invites' in args:
        episode.guests = _guests(args['invites'])
        changed.append('invités')
    if 'serie' in args:
        episode.series = _series(args['serie'], episode.show)
        changed.append('série')
    if 'numero' in args:
        episode.episode_number = args['numero'] or None
        changed.append('numéro')
    if 'diffuse_le' in args:
        episode.aired_at = _datetime_arg(args, 'diffuse_le')
        changed.append('date de diffusion')
    return changed


def _episode_result(ctx, episode, created):
    return {
        'resultat': 'Brouillon créé.' if created else 'Brouillon modifié.',
        'id': episode.pk, 'titre': episode.title, 'emission': episode.show.title,
        'serie': episode.series.title if episode.series_id else None, 'statut': publish_state(episode),
        'youtube': episode.youtube_url, 'diffuse_le': iso(episode.aired_at),
        'visible_sur_le_site': False,
        'lien': ctx.admin(f'/admin/emissions/episode/{episode.pk}/change/'),
        'a_savoir': "Rien n'est publié : l'épisode reste en brouillon jusqu'à sa publication dans l'administration.",
    }


@tool('creer_episode', 'Créer un brouillon d’épisode',
      "Crée un épisode EN BROUILLON (invisible sur le site, aucune notification). Le plus simple : "
      "l'émission et le lien YouTube, le titre étant repris de la vidéo. On peut aussi donner résumé, "
      "description, intervenant, invités, série, numéro, date de diffusion et catégories. Avant d'appeler "
      "l'outil, montrez à la personne ce qui va être créé.",
      perms=('emissions.add_episode',), scope=DRAFTS_SCOPE, read_only=False,
      properties=EPISODE_FIELDS, required=('emission',))
def creer_episode(ctx: Ctx, args: dict):
    from apps.emissions.models import Episode
    episode = Episode(status=Episode.Status.DRAFT)
    _apply_episode(episode, args, creating=True)
    episode.save()
    if args.get('categories'):
        episode.categories.set(_categories(args['categories']))
    _log(ctx, episode, created=True, fields=[])
    return _episode_result(ctx, episode, created=True)


@tool('modifier_episode', 'Modifier un brouillon d’épisode',
      "Modifie un épisode qui est ENCORE EN BROUILLON (seuls les champs donnés changent). Refuse un "
      "épisode publié ou programmé : sa modification serait visible tout de suite sur le site.",
      perms=('emissions.change_episode',), scope=DRAFTS_SCOPE, read_only=False,
      properties={'id': {'type': 'integer', 'description': "Identifiant de l'épisode."}, **EPISODE_FIELDS},
      required=('id',))
def modifier_episode(ctx: Ctx, args: dict):
    from apps.emissions.models import Episode
    episode = Episode.objects.select_related('show', 'series').filter(pk=args.get('id')).first()
    if not episode:
        raise ToolError('Épisode introuvable.')
    if episode.status != Episode.Status.DRAFT:
        raise ToolError(f'Cet épisode est {publish_state(episode)} : modifier_episode ne touche que les '
                        "brouillons. Pour corriger ce qui est en ligne : modifier_episode_publie "
                        "(administrateurs, avec confirmation) ou l'administration.")
    changes = {k: v for k, v in args.items() if k != 'id'}
    if not changes:
        raise ToolError('Donnez au moins un champ à modifier.')
    changed = _apply_episode(episode, changes, creating=False)
    episode.save()
    if 'categories' in changes:
        episode.categories.set(_categories(changes['categories']))
        changed.append('catégories')
    _log(ctx, episode, created=False, fields=changed)
    return _episode_result(ctx, episode, created=False)


# ---------------------------------------------------------------------------
# Articles
# ---------------------------------------------------------------------------
def to_html(text: str) -> str:
    """Un texte simple (paragraphes, « ## titre », listes « - ») en HTML ; le HTML passe tel quel.

    Le modèle nettoie ensuite ce HTML (balises autorisées seulement)."""
    text = (text or '').strip()
    if re.search(r'<(p|h[1-6]|ul|ol|li|strong|em|blockquote|br|a)\b', text, re.I):
        return text
    blocks, out = re.split(r'\n\s*\n', text), []
    for block in blocks:
        lines = [l.rstrip() for l in block.strip().splitlines() if l.strip()]
        if not lines:
            continue
        if all(re.match(r'^[-*•]\s+', l) for l in lines):
            out.append('<ul>' + ''.join(f'<li>{html.escape(re.sub(r"^[-*•]\s+", "", l))}</li>' for l in lines) + '</ul>')
        elif len(lines) == 1 and re.match(r'^#{2,3}\s+', lines[0]):
            level = 'h2' if lines[0].startswith('## ') else 'h3'
            out.append(f'<{level}>{html.escape(re.sub(r"^#+\s+", "", lines[0]))}</{level}>')
        else:
            out.append('<p>' + '<br>'.join(html.escape(l) for l in lines) + '</p>')
    return ''.join(out)


ARTICLE_FIELDS = {
    'titre': {**TEXT, 'maxLength': 200},
    'sous_titre': {**TEXT, 'maxLength': 200},
    'resume': {**TEXT, 'description': 'Court résumé (sinon tiré du début du texte).'},
    'texte': {**TEXT, 'description': "Le texte de l'article : HTML simple (p, h2, h3, strong, em, ul, ol, li, "
                                     "blockquote, a) ou texte avec paragraphes séparés par une ligne vide, "
                                     "« ## » pour un intertitre, « - » pour une liste."},
    'categorie': {**TEXT, 'description': "Nom d'une catégorie d'articles existante."},
    'auteur': {**TEXT, 'maxLength': 120, 'description': "Nom d'auteur affiché (sinon le compte connecté)."},
}


def _article_category(name):
    from apps.articles.models import Category
    if not name:
        return None
    cat = Category.objects.filter(name__iexact=str(name).strip()).first() \
        or Category.objects.filter(name__icontains=str(name).strip()).first()
    if not cat:
        existing = ', '.join(Category.objects.values_list('name', flat=True)[:30])
        raise ToolError(f'Catégorie inconnue : « {name} ». Catégories existantes : {existing}.')
    return cat


def _apply_article(article, args: dict) -> list[str]:
    changed = []
    if args.get('titre'):
        article.title = str(args['titre']).strip()[:200]
        changed.append('titre')
    for key, attr, label in (('sous_titre', 'subtitle', 'sous-titre'), ('resume', 'excerpt', 'résumé'),
                             ('auteur', 'author_name', 'auteur')):
        if key in args and args[key] is not None:
            setattr(article, attr, str(args[key]).strip())
            changed.append(label)
    if 'texte' in args and args['texte'] is not None:
        article.content_md = to_html(str(args['texte']))
        changed.append('texte')
    if 'categorie' in args:
        article.category = _article_category(args['categorie'])
        changed.append('catégorie')
    return changed


def _article_result(ctx, article, created):
    return {
        'resultat': 'Brouillon créé.' if created else 'Brouillon modifié.',
        'id': article.pk, 'titre': article.title, 'statut': publish_state(article),
        'categorie': article.category.name if article.category_id else None,
        'temps_de_lecture_minutes': article.reading_time_minutes, 'visible_sur_le_site': False,
        'lien': ctx.admin(f'/admin/articles/article/{article.pk}/change/'),
        'a_savoir': "Rien n'est publié : l'article reste en brouillon jusqu'à sa publication dans l'administration.",
    }


@tool('creer_article', 'Créer un brouillon d’article',
      "Crée un article EN BROUILLON (invisible sur le site, aucune notification) : titre et texte, et si "
      "besoin sous-titre, résumé, catégorie, auteur. Avant d'appeler l'outil, montrez le texte à la personne.",
      perms=('articles.add_article',), scope=DRAFTS_SCOPE, read_only=False,
      properties=ARTICLE_FIELDS, required=('titre', 'texte'))
def creer_article(ctx: Ctx, args: dict):
    from apps.articles.models import Article
    if not str(args.get('titre') or '').strip() or not str(args.get('texte') or '').strip():
        raise ToolError('Donnez « titre » et « texte ».')
    article = Article(status=Article.Status.DRAFT, author=ctx.user)
    _apply_article(article, args)
    article.save()
    _log(ctx, article, created=True, fields=[])
    return _article_result(ctx, article, created=True)


@tool('modifier_article', 'Modifier un brouillon d’article',
      "Modifie un article qui est ENCORE EN BROUILLON (seuls les champs donnés changent ; « texte » "
      "remplace tout le texte). Refuse un article publié ou programmé.",
      perms=('articles.change_article',), scope=DRAFTS_SCOPE, read_only=False,
      properties={'id': {'type': 'integer'}, **ARTICLE_FIELDS}, required=('id',))
def modifier_article(ctx: Ctx, args: dict):
    from apps.articles.models import Article
    article = Article.objects.select_related('category').filter(pk=args.get('id')).first()
    if not article:
        raise ToolError('Article introuvable.')
    if article.status != Article.Status.DRAFT:
        raise ToolError(f'Cet article est {publish_state(article)} : modifier_article ne touche que les '
                        "brouillons. Pour corriger ce qui est en ligne : modifier_article_publie "
                        "(administrateurs, avec confirmation) ou l'administration.")
    changes = {k: v for k, v in args.items() if k != 'id'}
    if not changes:
        raise ToolError('Donnez au moins un champ à modifier.')
    changed = _apply_article(article, changes)
    article.save()
    _log(ctx, article, created=False, fields=changed)
    return _article_result(ctx, article, created=False)


# ---------------------------------------------------------------------------
# LTL Plan
# ---------------------------------------------------------------------------
def _program(value):
    from apps.planning.models import Program
    value = str(value or '').strip()
    if not value:
        raise ToolError("Donnez « emission » (le code ou le nom de l'émission du planning).")
    program = Program.objects.filter(code__iexact=value).first()
    if not program:
        matches = list(Program.objects.filter(name__icontains=value)[:5])
        if len(matches) > 1:
            raise ToolError('Plusieurs émissions du planning correspondent : '
                            + ', '.join(f'{p.name} ({p.code})' for p in matches) + '.')
        program = matches[0] if matches else None
    if not program:
        names = ', '.join(f'{p.name} ({p.code})' for p in Program.objects.filter(active=True)[:20])
        raise ToolError(f'Aucune émission du planning ne correspond à « {value} ». Émissions : {names}.')
    return program


def _speaker(value):
    from apps.planning.models import Speaker
    if not value:
        return None
    value = str(value).strip()
    qs = Speaker.objects.filter(archived=False)
    exact = list(qs.filter(name__iexact=value)[:2])
    matches = exact or list(qs.filter(name__icontains=value)[:5])
    if len(matches) == 1:
        return matches[0]
    if matches:
        raise ToolError('Plusieurs orateurs correspondent : ' + ', '.join(s.name for s in matches) + '.')
    raise ToolError(f"Aucun orateur « {value} » dans LTL Plan : ajoutez-le d'abord dans l'app ou l'administration.")


@tool('creer_diffusion', 'Créer une diffusion dans LTL Plan',
      "Ajoute une diffusion au planning interne LTL Plan (pas au site public) : émission, date, et si "
      "besoin thème, orateur (déjà connu de LTL Plan), résumé et statut (idée par défaut, ou confirmé). "
      "Une seule diffusion par émission et par date. L'équipe la verra dans l'app LTL Plan.",
      perms=('planning.add_broadcast',), scope=DRAFTS_SCOPE, read_only=False,
      properties={
          'emission': {**TEXT, 'description': "Code ou nom de l'émission du planning (voir voir_planning)."},
          'date': {**TEXT, 'format': 'date', 'description': 'Date de diffusion (AAAA-MM-JJ).'},
          'theme': {**TEXT, 'maxLength': 300},
          'orateur': {**TEXT, 'description': "Nom d'un orateur déjà enregistré dans LTL Plan."},
          'resume': {**TEXT, 'description': 'Résumé ou synopsis.'},
          'statut': {'type': 'string', 'enum': ['idée', 'confirmé'], 'description': 'idée (défaut) ou confirmé.'},
      },
      required=('emission', 'date'))
def creer_diffusion(ctx: Ctx, args: dict):
    from apps.planning import history
    from apps.planning.models import Activity, Broadcast, Status

    program = _program(args.get('emission'))
    day = date_arg(args, 'date')
    if not day:
        raise ToolError('Donnez « date » (AAAA-MM-JJ).')
    if Broadcast.objects.filter(program=program.code, air_date=day).exists():
        raise ToolError(f'Une diffusion de « {program.name} » existe déjà le {day:%d/%m/%Y}.')
    broadcast = Broadcast.objects.create(
        program=program.code, air_date=day, theme=str(args.get('theme') or '').strip()[:300],
        synopsis=str(args.get('resume') or '').strip(), speaker=_speaker(args.get('orateur')),
        status=Status.CONFIRMED if args.get('statut') == 'confirmé' else Status.IDEA,
        updated_by=ctx.user,
    )
    history.log(ctx.user, Activity.Action.CREATED, broadcast)
    _log(ctx, broadcast, created=True, fields=[])
    return {
        'resultat': 'Diffusion ajoutée à LTL Plan.',
        'emission': program.name, 'date': iso(day), 'theme': broadcast.theme,
        'orateur': broadcast.speaker.name if broadcast.speaker_id else None,
        'statut': broadcast.get_status_display(),
        'lien': ctx.admin(f'/admin/planning/broadcast/{broadcast.pk}/change/'),
    }
