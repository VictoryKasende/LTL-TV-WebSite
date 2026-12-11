"""Every new episode or article gets its own slot in the programme grid.

When an ``Episode`` or an ``Article`` is published, a ``WeeklyProgram``
is created from it — date/time, title, speaker/author, cover… — and
linked to it, so the grid shows it and a click opens it.

That programme is flagged ``auto_created`` and keeps following its
source (date moved, title fixed, unpublished…) until an editor changes
it by hand in the admin (see ``WeeklyProgramAdmin.save_model``).

No duplicate: if the content is already in the grid — a programme
linked to it, or (episodes) one carrying the same YouTube video — that
one is used instead.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from django.db.models.signals import post_save, pre_delete
from django.dispatch import receiver
from django.utils import timezone

EPISODE_PROGRAM_TYPE = ('Émission', 'tv')
ARTICLE_PROGRAM_TYPE = ('Article', 'newspaper')


def _program_type(spec):
    from .models import ProgramType

    name, icon = spec
    program_type, _ = ProgramType.objects.get_or_create(name=name, defaults={'icon': icon})
    return program_type


def _local_slot(moment):
    when = timezone.localtime(moment)
    return when, when.time().replace(second=0, microsecond=0)


def _episode_fields(episode) -> dict:
    """What the grid entry says about its episode."""
    from .models import WeeklyProgram

    # When it airs: first broadcast, else site publication, else when it was added.
    when, start = _local_slot(episode.aired_at or episode.published_at or episode.created_at)
    end = None
    if episode.duration_seconds:
        finish = datetime.combine(when.date(), start) + timedelta(seconds=episode.duration_seconds)
        if finish.date() == when.date():
            end = finish.time().replace(second=0, microsecond=0)
    return {
        'date': when.date(),
        'start_time': start,
        'end_time': end,
        'title': episode.title[:200],
        'description': episode.excerpt or episode.subtitle,
        'responsable': episode.speaker,
        'program_type': _program_type(EPISODE_PROGRAM_TYPE),
        'mode': WeeklyProgram.Mode.ONLINE,
        'youtube_url': episode.youtube_url,
        'youtube_id': episode.youtube_id,
        'image': episode.cover.name if episode.cover else None,
        'status': episode.status,
    }


def _article_fields(article) -> dict:
    """What the grid entry says about its article. Unlike episodes (shown
    ahead as "Disponible le …"), a scheduled article only enters the grid
    once it's online: the programme shares its publication date."""
    from .models import WeeklyProgram

    when, start = _local_slot(article.published_at or article.created_at)
    author = article.author_name or (
        (article.author.get_full_name() or article.author.username) if article.author else ''
    )
    return {
        'date': when.date(),
        'start_time': start,
        'end_time': None,
        'title': article.title[:200],
        'description': article.excerpt or article.subtitle,
        'responsable': author[:200],
        'program_type': _program_type(ARTICLE_PROGRAM_TYPE),
        'mode': WeeklyProgram.Mode.ONLINE,
        'image': article.cover.name if article.cover else None,
        'status': article.status,
        'published_at': article.published_at,
    }


def _sync(source, link_field: str, fields: dict) -> None:
    from .models import WeeklyProgram

    auto = WeeklyProgram.objects.filter(**{link_field: source}, auto_created=True).first()
    if auto:
        for field, value in fields.items():
            setattr(auto, field, value)
        auto.save()
        return
    if source.status != source.Status.PUBLISHED:
        return  # drafts don't go in the grid (yet)
    if WeeklyProgram.objects.filter(**{link_field: source}).exists():
        return  # already scheduled by hand
    WeeklyProgram.objects.create(**{link_field: source}, auto_created=True, **fields)


def sync_programme_from_episode(episode) -> None:
    from .models import WeeklyProgram

    if (
        episode.status == episode.Status.PUBLISHED
        and episode.youtube_id
        and not WeeklyProgram.objects.filter(episode=episode).exists()
    ):
        # A programme created before its episode, for the same video: link it.
        same_video = WeeklyProgram.objects.filter(youtube_id=episode.youtube_id)
        if same_video.exists():
            for program in same_video.filter(episode__isnull=True):
                program.episode = episode
                program.save(update_fields=['episode', 'updated_at'])
            return
    _sync(episode, 'episode', _episode_fields(episode))


def sync_programme_from_article(article) -> None:
    _sync(article, 'article', _article_fields(article))


@receiver(post_save, sender='emissions.Episode')
def _programme_on_episode_saved(sender, instance, raw=False, **kwargs):
    if not raw:  # loaddata
        sync_programme_from_episode(instance)


@receiver(post_save, sender='articles.Article')
def _programme_on_article_saved(sender, instance, raw=False, **kwargs):
    if not raw:
        sync_programme_from_article(instance)


@receiver(pre_delete, sender='emissions.Episode')
@receiver(pre_delete, sender='articles.Article')
def _programme_on_source_deleted(sender, instance, **kwargs):
    """An auto-created programme goes away with its episode / article; one
    an editor made or edited stays (it just loses the link)."""
    from .models import WeeklyProgram

    link_field = 'episode' if sender._meta.model_name == 'episode' else 'article'
    WeeklyProgram.objects.filter(**{link_field: instance}, auto_created=True).delete()
