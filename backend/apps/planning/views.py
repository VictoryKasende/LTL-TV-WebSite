from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import status
from rest_framework.decorators import authentication_classes, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle

from .api import api_view

import hmac
import os

from . import sync, emails, history, ics, reminders
from .exceptions import ApiError, task_items
from .history import log, snapshot, trash
from .models import (
    Activity,
    Broadcast,
    BroadcastTask,
    CalendarToken,
    DeviceToken,
    Department,
    Event,
    EventStatus,
    MonthlyTheme,
    Notification,
    Production,
    Program,
    Speaker,
    Task,
    TaskStatus,
    TaskTemplate,
)
from .rights import Rights
from .serializers import (
    BroadcastSerializer,
    EventSerializer,
    MonthlyThemeSerializer,
    OwnTaskSerializer,
    ProgramSerializer,
    SpeakerSerializer,
    UserSerializer,
)

User = get_user_model()


def forbidden(message="Vous n'avez pas le droit de faire cela."):
    return ApiError(message, code="forbidden", status_code=status.HTTP_403_FORBIDDEN)


def _with_rights(user):
    return {**UserSerializer(user).data, "rights": Rights(user).as_dict()}


# --- Connexion ---


def _device_name(request):
    """Nom lisible de l'appareil (pour la liste des connexions dans l'admin)."""
    given = str(request.data.get("device", "")).strip() if hasattr(request, "data") else ""
    return (given or request.headers.get("User-Agent", ""))[:160]


class LoginThrottle(AnonRateThrottle):
    scope = "login"


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([LoginThrottle])
def login(request):
    email = str(request.data.get("email", "")).strip()
    password = str(request.data.get("password", ""))
    if not email or not password:
        raise ApiError("Saisissez votre e-mail et votre mot de passe.", code="missing_credentials")

    # On accepte l'e-mail (ou, à défaut, le nom d'utilisateur de l'admin Django).
    user = User.objects.filter(email__iexact=email).first() or User.objects.filter(username__iexact=email).first()
    if user is None or not user.is_active or not user.check_password(password):
        raise ApiError(
            "E-mail ou mot de passe incorrect.",
            code="invalid_credentials",
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    key = DeviceToken.issue(user, device=_device_name(request))
    return Response({"token": key, "user": _with_rights(user)})


@api_view(["GET"])
def sync_versions(request):
    """Compteurs de changements : l'app ne retélécharge que les listes qui ont changé."""
    return Response({"versions": sync.versions()})


@api_view(["GET"])
def me(request):
    return Response(_with_rights(request.user))


@api_view(["POST"])
def logout(request):
    # Seulement cet appareil : les autres restent connectés.
    if isinstance(request.auth, DeviceToken):
        request.auth.delete()
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(["POST"])
def change_password(request):
    current = str(request.data.get("current_password", ""))
    new = str(request.data.get("new_password", ""))
    if not request.user.check_password(current):
        raise ApiError("Le mot de passe actuel est incorrect.", code="wrong_password")
    try:
        validate_password(new, request.user)
    except DjangoValidationError as e:
        raise ApiError(" ".join(e.messages), code="weak_password")
    request.user.set_password(new)
    request.user.save()
    # Les autres appareils sont déconnectés ; celui-ci reçoit un nouveau jeton.
    DeviceToken.objects.filter(user=request.user).delete()
    return Response({"token": DeviceToken.issue(request.user, device=_device_name(request))})


# --- Émissions ---


@api_view(["GET"])
def programs(request):
    """Toutes les émissions, archivées comprises (pour afficher l'historique)."""
    return Response({"data": ProgramSerializer(Program.objects.all(), many=True).data})


# --- Orateurs ---


def _save_speaker(request, speaker=None):
    serializer = SpeakerSerializer(instance=speaker, data=request.data)
    serializer.is_valid(raise_exception=True)
    return serializer.save()


@api_view(["GET", "POST"])
def speakers(request):
    if request.method == "GET":
        qs = Speaker.objects.all()
        if request.query_params.get("include_archived", "").lower() != "true":
            qs = qs.filter(archived=False)
        return Response({"data": SpeakerSerializer(qs, many=True).data})

    # POST : création avec l'identifiant de l'app. Renvoyer deux fois le même ne crée pas de doublon.
    if not Rights(request.user).speakers:
        raise forbidden("Vous n'avez pas le droit de modifier les orateurs.")
    existing = Speaker.objects.filter(pk=request.data.get("id")).first() if request.data.get("id") else None
    before = snapshot(existing)
    speaker = _save_speaker(request, existing)
    if existing:
        log(request.user, Activity.Action.UPDATED, speaker, before)
    else:
        log(request.user, Activity.Action.CREATED, speaker)
    return Response(SpeakerSerializer(speaker).data, status=status.HTTP_200_OK if existing else status.HTTP_201_CREATED)


@api_view(["PUT", "DELETE"])
def speaker_detail(request, pk):
    if not Rights(request.user).speakers:
        raise forbidden("Vous n'avez pas le droit de modifier les orateurs.")
    speaker = Speaker.objects.filter(pk=pk).first()

    if request.method == "DELETE":
        if speaker is None:
            raise ApiError("Orateur introuvable.", code="not_found", status_code=status.HTTP_404_NOT_FOUND)
        if speaker.deleted_at is None:
            trash(speaker, request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)

    before = snapshot(speaker)
    data = {**request.data, "id": str(pk)}
    serializer = SpeakerSerializer(instance=speaker, data=data)
    serializer.is_valid(raise_exception=True)
    created = speaker is None
    speaker = serializer.save()
    log(request.user, Activity.Action.CREATED if created else Activity.Action.UPDATED, speaker, before)
    return Response(SpeakerSerializer(speaker).data)


# --- Diffusions ---


def _date_param(request, name):
    raw = request.query_params.get(name)
    if not raw:
        return None
    try:
        value = parse_date(raw)
    except ValueError:  # bon format mais date impossible (2027-02-30)
        value = None
    if value is None:
        raise ApiError(f"Date invalide pour « {name} » (format attendu : AAAA-MM-JJ).", code="invalid_date")
    return value


@api_view(["GET"])
def broadcasts(request):
    qs = Broadcast.objects.select_related("updated_by")
    date_from, date_to = _date_param(request, "from"), _date_param(request, "to")
    if date_from:
        qs = qs.filter(air_date__gte=date_from)
    if date_to:
        qs = qs.filter(air_date__lte=date_to)
    program = request.query_params.get("program")
    if program:
        if not Program.objects.filter(code=program).exists():
            raise ApiError("Émission inconnue.", code="invalid_program")
        qs = qs.filter(program=program)
    return Response({"data": BroadcastSerializer(qs, many=True).data})


def _program_forbidden(code):
    return forbidden(f"Vous n'avez pas le droit de planifier « {history._program_name(code)} ».")


@api_view(["PUT", "DELETE"])
def broadcast_detail(request, pk):
    rights = Rights(request.user)
    broadcast = Broadcast.objects.filter(pk=pk).first()
    if broadcast is not None and not rights.can_edit_program(broadcast.program):
        # Sans droit sur l'émission : on peut seulement cocher ses propres tâches.
        if request.method == "PUT" and broadcast.tasks.filter(assignee=request.user).exists():
            return _update_own_broadcast_tasks(request, broadcast)
        raise _program_forbidden(broadcast.program)

    if request.method == "DELETE":
        if broadcast is not None:
            trash(broadcast, request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)

    # PUT : crée ou remplace la diffusion portant cet identifiant.
    if broadcast is None and Broadcast.all_objects.filter(pk=pk).exists():
        raise ApiError("Cette diffusion est dans la corbeille. Restaurez-la pour la modifier.", code="in_trash",
                       status_code=status.HTTP_409_CONFLICT)
    data = {**request.data, "id": str(pk)}
    serializer = BroadcastSerializer(instance=broadcast, data=data, context={"user": request.user})
    serializer.is_valid(raise_exception=True)
    if not rights.can_edit_program(serializer.validated_data["program"]):
        raise _program_forbidden(serializer.validated_data["program"])
    before = snapshot(broadcast)
    before_tasks = dict(broadcast.tasks.values_list("pk", "assignee_id")) if broadcast else {}
    with transaction.atomic():
        # Une seule diffusion par (émission, date) : celle qui occupait la place part dans la corbeille.
        for old in Broadcast.objects.filter(
            program=serializer.validated_data["program"],
            air_date=serializer.validated_data["air_date"],
        ).exclude(pk=pk):
            trash(old, request.user)
        created = broadcast is None
        broadcast = serializer.save(updated_by=request.user)
        log(request.user, Activity.Action.CREATED if created else Activity.Action.UPDATED, broadcast, before)
    _notify_broadcast_tasks(request.user, broadcast, before_tasks)
    return Response(BroadcastSerializer(broadcast).data)


def _notify_broadcast_tasks(actor, broadcast, before_tasks):
    """Prévient (la cloche) la personne à qui on vient de confier une tâche."""
    label = history.label(broadcast)
    notes = []
    for task in broadcast.tasks.exclude(assignee=None):
        if before_tasks.get(task.pk) != task.assignee_id and task.assignee_id != actor.pk:
            due = f" (avant le {task.due_date:%d/%m})" if task.due_date else ""
            notes.append(Notification(user_id=task.assignee_id, broadcast=broadcast,
                                      text=f"Tâche pour vous : {task.title}{due} · {label}"[:300]))
    Notification.objects.bulk_create(notes)
    sync.bump("notifications")


def _update_own_broadcast_tasks(request, broadcast):
    """Une personne sans droit sur l'émission coche ou décoche les tâches qui lui sont confiées."""
    mine = {str(t.pk): t for t in broadcast.tasks.filter(assignee=request.user)}
    before = snapshot(broadcast)
    for item in task_items(request):
        task = mine.get(str(item.get("id")))
        done = item.get("done")
        if task is None or not isinstance(done, bool) or done == task.done:
            continue
        task.done = done
        task.done_by, task.done_at = (request.user, timezone.now()) if done else (None, None)
        task.save(update_fields=["done", "done_by", "done_at"])
    broadcast.updated_by = request.user
    broadcast.save(update_fields=["updated_by", "updated_at"])
    log(request.user, Activity.Action.UPDATED, broadcast, before)
    return Response(BroadcastSerializer(broadcast).data)


@api_view(["POST"])
def broadcast_move(request, pk):
    """Déplace une diffusion à une autre date de la même émission.

    Si la place est prise, les deux diffusions échangent leur date (tout leur contenu suit : orateur,
    thème, synopsis, statut, tâches). Les deux changements sont faits ensemble ou pas du tout.
    """
    rights = Rights(request.user)
    broadcast = Broadcast.objects.filter(pk=pk).first()
    if broadcast is None:
        raise ApiError("Diffusion introuvable. Elle n'est peut-être pas encore synchronisée.", code="not_found",
                       status_code=status.HTTP_404_NOT_FOUND)
    if not rights.can_edit_program(broadcast.program):
        raise _program_forbidden(broadcast.program)
    try:
        target = parse_date(str(request.data.get("air_date", "")))
    except ValueError:  # bon format mais date impossible
        target = None
    if target is None:
        raise ApiError("Date invalide (format attendu : AAAA-MM-JJ).", code="invalid_date")
    source = broadcast.air_date
    if target == source:
        return Response({"moved": BroadcastSerializer(broadcast).data, "swapped": None})
    other = Broadcast.objects.filter(program=broadcast.program, air_date=target).exclude(pk=pk).first()
    with transaction.atomic():
        before, before_other = snapshot(broadcast), snapshot(other)
        if other is not None:
            # Une date provisoire libère la place (une seule diffusion par émission et par date).
            other.air_date = date(1900, 1, 1)
            other.save(update_fields=["air_date"])
        broadcast.air_date, broadcast.updated_by = target, request.user
        broadcast.save(update_fields=["air_date", "updated_by", "updated_at"])
        log(request.user, Activity.Action.UPDATED, broadcast, before)
        if other is not None:
            other.air_date, other.updated_by = source, request.user
            other.save(update_fields=["air_date", "updated_by", "updated_at"])
            log(request.user, Activity.Action.UPDATED, other, before_other)
    return Response({
        "moved": BroadcastSerializer(broadcast).data,
        "swapped": BroadcastSerializer(other).data if other is not None else None,
    })


@api_view(["POST"])
def broadcasts_bulk_delete(request):
    ids = request.data.get("ids")
    if not isinstance(ids, list):
        raise ApiError("Liste « ids » attendue.", code="invalid")
    valid = []
    for value in ids:
        try:
            valid.append(Broadcast._meta.pk.to_python(value))
        except DjangoValidationError:
            raise ApiError(f"Identifiant invalide : {value}", code="invalid")
    rights = Rights(request.user)
    items = list(Broadcast.objects.filter(pk__in=valid))
    refused = {b.program for b in items if not rights.can_edit_program(b.program)}
    if refused:
        raise _program_forbidden(sorted(refused)[0])
    with transaction.atomic():
        for b in items:
            trash(b, request.user)
    return Response(status=status.HTTP_204_NO_CONTENT)


# --- Événements ---


@api_view(["GET"])
def events(request):
    qs = Rights(request.user).visible_events(
        Event.objects.select_related("created_by", "updated_by").prefetch_related("speakers")
    )
    date_from, date_to = _date_param(request, "from"), _date_param(request, "to")
    # Un événement sur plusieurs jours apparaît dès qu'il touche la période.
    if date_from:
        qs = qs.filter(end_date__gte=date_from)
    if date_to:
        qs = qs.filter(start_date__lte=date_to)
    return Response({"data": EventSerializer(qs, many=True).data})


@api_view(["PUT", "DELETE"])
def event_detail(request, pk):
    rights = Rights(request.user)
    event = Event.objects.filter(pk=pk).first()
    if event is not None and not rights.can_see_event(event):
        raise ApiError("Événement introuvable.", code="not_found", status_code=status.HTTP_404_NOT_FOUND)

    if request.method == "DELETE":
        if event is not None:
            if not rights.can_edit_event(event):
                raise forbidden("Vous n'avez pas le droit de supprimer cet événement.")
            trash(event, request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)

    if event is None and Event.all_objects.filter(pk=pk).exists():
        raise ApiError("Cet événement est dans la corbeille. Restaurez-le pour le modifier.", code="in_trash",
                       status_code=status.HTTP_409_CONFLICT)

    # Sans droit de modifier : on peut seulement cocher ses propres tâches.
    if event is not None and not rights.can_edit_event(event):
        return _update_own_tasks(request, event)

    # Ce qui change, pour prévenir les bonnes personnes.
    before_users = set(event.users.values_list("pk", flat=True)) if event else set()
    before_moderators = _moderator_ids(event) if event else set()
    before_tasks = dict(event.tasks.values_list("pk", "assignee_id")) if event else {}
    before_status = event.status if event else None
    before = snapshot(event)

    data = {**request.data, "id": str(pk)}
    serializer = EventSerializer(instance=event, data=data, context={"user": request.user})
    serializer.is_valid(raise_exception=True)
    if not rights.events and not rights.head_can_save(serializer.validated_data):
        if rights.is_head:
            raise forbidden("Vous pouvez créer des réunions pour vos départements seulement.")
        raise forbidden("Vous n'avez pas le droit d'ajouter ou de modifier des événements.")
    extra = {"updated_by": request.user}
    if event is None:
        extra["created_by"] = request.user
    # Événement répété : on ne prévient qu'une fois pour toute la série (pas un message par date).
    series = serializer.validated_data.get("series_id")
    quiet = bool(series) and Event.objects.filter(series_id=series).exclude(pk=pk).exists()
    with transaction.atomic():
        event = serializer.save(**extra)
        log(request.user, Activity.Action.UPDATED if before_status else Activity.Action.CREATED, event, before)
    _notify_changes(request.user, event, before_users, before_tasks, before_status, created=before_status is None,
                    before_moderators=before_moderators, quiet=quiet)
    return Response(EventSerializer(event).data)


def _moderator_ids(event):
    """Les membres qui modèrent le live ou une de ses sessions."""
    ids = set(event.moderators.values_list("pk", flat=True))
    ids |= set(event.sessions.values_list("moderators", flat=True))
    ids.discard(None)
    return ids


def _update_own_tasks(request, event):
    """Une personne sans droit de modification coche ou décoche les tâches qui lui sont confiées."""
    mine = {str(t.pk): t for t in event.tasks.filter(assignee=request.user)}
    if not mine:
        raise forbidden("Vous n'avez pas le droit de modifier cet événement.")
    before = snapshot(event)
    for item in task_items(request):
        task = mine.get(str(item.get("id")))
        new_status = item.get("status")
        if task is None or new_status not in TaskStatus.values or new_status == task.status:
            continue
        task.status = new_status
        if new_status == TaskStatus.DONE:
            task.done_by, task.done_at = request.user, timezone.now()
        else:
            task.done_by, task.done_at = None, None
        task.save(update_fields=["status", "done_by", "done_at"])
    event.updated_by = request.user
    event.save(update_fields=["updated_by", "updated_at"])
    log(request.user, Activity.Action.UPDATED, event, before)
    return Response(EventSerializer(event).data)


def when_label(event):
    d = event.start_date.strftime("%d/%m/%Y")
    if event.end_date != event.start_date:
        d = f"{d} au {event.end_date:%d/%m/%Y}"
    if not event.all_day and event.start_time:
        d = f"{d} à {event.start_time:%H:%M}"
    return d


def concerned_users(event):
    """Les membres (comptes) concernés : toute l'équipe, leurs départements, ou invités un par un."""
    tasks = Q(pk__in=event.tasks.exclude(assignee=None).values("assignee")) | Q(pk__in=_moderator_ids(event))
    if event.kind not in ("meeting", "other"):
        return User.objects.filter(Q(is_active=True) & tasks)
    q = Q(is_active=True) & (Q(departments__in=event.departments.all()) | Q(invited_events=event)
                             | Q(pk=event.host_id) | tasks)
    if event.everyone:
        q = Q(is_active=True)
    return User.objects.filter(q).distinct()


def _notify_changes(actor, event, before_users, before_tasks, before_status, created=False,
                    before_moderators=frozenset(), quiet=False):
    """Notifications dans l'app (la cloche) et, si activés, e-mails : à l'ajout puis à la confirmation.

    quiet : une autre date de la même série a déjà prévenu les personnes concernées.
    """
    if quiet:
        return
    notes = []
    when = when_label(event)
    for uid in _moderator_ids(event) - set(before_moderators):
        notes.append(Notification(user_id=uid, event=event, text=f"Vous modérez : {event.title} · {when}"))
    for uid in set(event.users.values_list("pk", flat=True)) - before_users:
        notes.append(Notification(user_id=uid, event=event, text=f"Vous êtes invité : {event.title} · {when}"))
    for task in event.tasks.all():
        if task.assignee_id and before_tasks.get(task.pk) != task.assignee_id:
            due = f" (avant le {task.due_date:%d/%m})" if task.due_date else ""
            notes.append(Notification(user_id=task.assignee_id, event=event,
                                      text=f"Tâche pour vous : {task.title}{due} · {event.title}"))
    confirmed_now = event.status == EventStatus.CONFIRMED and before_status != EventStatus.CONFIRMED
    if confirmed_now:
        for u in concerned_users(event):
            notes.append(Notification(user=u, event=event, text=f"Confirmé : {event.title} · {when}"))
    Notification.objects.bulk_create([n for n in notes if n.user_id != actor.pk])
    sync.bump("notifications")
    # Un seul e-mail à la création (formulé « confirmé » s'il l'est déjà), puis un à la confirmation.
    if created:
        emails.send_event_email(event, "confirmed" if confirmed_now else "created", exclude_email=actor.email)
    elif confirmed_now:
        emails.send_event_email(event, "confirmed", exclude_email=actor.email)



# --- Thèmes du mois ---


@api_view(["GET"])
def themes(request):
    qs = MonthlyTheme.objects.select_related("updated_by")
    year = request.query_params.get("year")
    if year:
        if not year.isdigit():
            raise ApiError("Année invalide.", code="invalid_year")
        qs = qs.filter(year=int(year))
    return Response({"data": MonthlyThemeSerializer(qs, many=True).data})


@api_view(["PUT", "DELETE"])
def theme_detail(request, pk):
    rights = Rights(request.user)
    theme = MonthlyTheme.objects.filter(pk=pk).first()
    if theme is not None and not rights.can_edit_program(theme.program):
        raise _program_forbidden(theme.program)
    if request.method == "DELETE":
        if theme is not None:
            trash(theme, request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)

    if theme is None and MonthlyTheme.all_objects.filter(pk=pk).exists():
        raise ApiError("Ce thème est dans la corbeille. Restaurez-le pour le modifier.", code="in_trash",
                       status_code=status.HTTP_409_CONFLICT)
    data = {**request.data, "id": str(pk)}
    serializer = MonthlyThemeSerializer(instance=theme, data=data)
    serializer.is_valid(raise_exception=True)
    v = serializer.validated_data
    if not rights.can_edit_program(v["program"]):
        raise _program_forbidden(v["program"])
    before = snapshot(theme)
    with transaction.atomic():
        # Un seul thème par (émission, mois) : celui qui occupait la place part dans la corbeille.
        for old in MonthlyTheme.objects.filter(program=v["program"], year=v["year"], month=v["month"]).exclude(pk=pk):
            trash(old, request.user)
        created = theme is None
        theme = serializer.save(updated_by=request.user)
        log(request.user, Activity.Action.CREATED if created else Activity.Action.UPDATED, theme, before)
    return Response(MonthlyThemeSerializer(theme).data)



# --- Tâches indépendantes (les tâches liées passent par l'événement ou la diffusion) ---

# Les tâches faites restent visibles un moment dans « Faites ».
DONE_TASKS_DAYS = 60


@api_view(["GET"])
def tasks(request):
    """Mes tâches indépendantes : celles que j'ai créées ou qu'on m'a confiées. Personne d'autre ne les voit."""
    since = timezone.now() - timedelta(days=DONE_TASKS_DAYS)
    qs = Task.objects.select_related("done_by").filter(
        Q(created_by=request.user) | Q(assignee=request.user), Q(done=False) | Q(done_at__gte=since)
    )
    return Response({"data": OwnTaskSerializer(qs, many=True).data})


@api_view(["PUT", "DELETE"])
def task_detail(request, pk):
    """La personne qui a créé la tâche peut tout changer ; celle à qui elle est confiée la coche."""
    user = request.user
    task = Task.all_objects.filter(pk=pk).first()
    owner = task is None or task.created_by_id == user.pk

    if request.method == "DELETE":
        if task is not None and task.deleted_at is None:
            if not owner:
                raise forbidden("Seule la personne qui a créé cette tâche peut la supprimer.")
            # (Pas d'historique : une tâche indépendante est privée.)
            task.deleted_at, task.deleted_by = timezone.now(), user
            task.save(update_fields=["deleted_at", "deleted_by", "updated_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)

    if not owner:
        if task.assignee_id != user.pk:
            raise forbidden("Cette tâche n'est plus à votre nom.")
        if task.deleted_at is not None:
            raise ApiError("Cette tâche a été supprimée.", code="deleted", status_code=status.HTTP_409_CONFLICT)
        done = request.data.get("done")
        if isinstance(done, bool) and done != task.done:
            task.done = done
            task.done_by, task.done_at = (user, timezone.now()) if done else (None, None)
            task.save(update_fields=["done", "done_by", "done_at", "updated_at"])
        return Response(OwnTaskSerializer(task).data)

    was_done, before_assignee = (task.done, task.assignee_id) if task else (False, None)
    serializer = OwnTaskSerializer(instance=task, data={**request.data, "id": str(pk)})
    serializer.is_valid(raise_exception=True)
    v = serializer.validated_data
    # Enregistrer une tâche supprimée la fait revenir (« Annuler » dans l'app).
    extra = {"assignee": v.get("assignee") or user, "deleted_at": None, "deleted_by": None}
    if v["done"] and not was_done:
        extra.update(done_by=user, done_at=timezone.now())
    elif not v["done"]:
        extra.update(done_by=None, done_at=None)
    if task is None:
        extra["created_by"] = user
    task = serializer.save(**extra)
    if task.assignee_id not in (before_assignee, user.pk):
        due = f" (avant le {task.due_date:%d/%m})" if task.due_date else ""
        Notification.objects.create(
            user_id=task.assignee_id, task=task,
            text=f"Tâche pour vous : {task.title}{due} · confiée par {history.user_name(user)}"[:300],
        )
    return Response(OwnTaskSerializer(task).data)


# --- Équipe (membres, départements, modèles de tâches) ---


@api_view(["GET"])
def team(request):
    users = User.objects.filter(is_active=True).order_by("first_name", "email")
    return Response({
        "users": [UserSerializer(u).data for u in users],
        "departments": [
            {"id": d.pk, "name": d.name, "member_ids": [u.pk for u in d.members.all()],
             "head_ids": [u.pk for u in d.heads.all()]}
            for d in Department.objects.prefetch_related("members", "heads")
        ],
        "task_templates": [
            {"kind": t.kind, "title": t.title, "days_offset": t.days_offset, "order": t.order}
            for t in TaskTemplate.objects.all()
        ],
        "emails_enabled": emails.is_enabled(),
    })


# --- Notifications (la cloche) ---


@api_view(["GET"])
def notifications(request):
    qs = Notification.objects.filter(user=request.user)[:50]
    return Response({"data": [
        {"id": n.pk, "text": n.text, "event_id": str(n.event_id) if n.event_id else None,
         "broadcast_id": str(n.broadcast_id) if n.broadcast_id else None,
         "task_id": str(n.task_id) if n.task_id else None,
         "production_id": str(n.production_id) if n.production_id else None,
         "read": n.read, "created_at": n.created_at.isoformat()}
        for n in qs
    ]})


@api_view(["POST"])
def notifications_read(request):
    Notification.objects.filter(user=request.user, read=False).update(read=True)
    sync.bump("notifications")
    return Response(status=status.HTTP_204_NO_CONTENT)


# --- Agenda ---


def _token_for(user):
    return CalendarToken.objects.get_or_create(user=user)[0].token


@api_view(["GET"])
def calendar_links(request):
    """Adresses d'agenda de la personne connectée (abonnement + modèle pour un événement)."""
    return _calendar_links_response(request, _token_for(request.user))


@api_view(["POST"])
def calendar_links_reset(request):
    """Nouvelle adresse d'agenda : l'ancienne cesse de marcher (adresse partagée par erreur)."""
    CalendarToken.objects.filter(user=request.user).delete()
    return _calendar_links_response(request, _token_for(request.user))


def _calendar_links_response(request, token):
    feed = request.build_absolute_uri(f"/calendar/{token}.ics")
    return Response({
        "feed_url": feed,
        "webcal_url": feed.replace("https://", "webcal://").replace("http://", "webcal://"),
        "event_url_template": request.build_absolute_uri(f"/calendar/{token}/events/") + "{id}.ics",
    })


def _calendar_user(token):
    """Le membre d'une adresse d'agenda. Un compte désactivé ne reçoit plus rien."""
    user = get_object_or_404(CalendarToken.objects.select_related("user"), token=token).user
    if not user.is_active:
        raise Http404
    return user


def _ics_response(text, filename):
    response = HttpResponse(text, content_type="text/calendar; charset=utf-8")
    response["Content-Disposition"] = f'inline; filename="{filename}"'
    return response


def calendar_feed(request, token):
    """Agenda d'un membre : les événements qui le concernent (sans connexion : l'adresse est secrète)."""
    user = _calendar_user(token)
    since = timezone.now().date() - timedelta(days=60)
    q = (Q(everyone=True) | Q(users=user) | Q(departments__members=user) | Q(moderators=user)
         | Q(sessions__moderators=user))
    events = Event.objects.filter(q, end_date__gte=since).exclude(status=EventStatus.CANCELLED).distinct()
    return _ics_response(ics.calendar(events, name="LTL Plan"), "ltl-plan.ics")


def calendar_event(request, token, pk):
    """Un événement à ajouter à son agenda."""
    user = _calendar_user(token)
    event = get_object_or_404(Event, pk=pk)
    if not Rights(user).can_see_event(event):
        raise Http404
    return _ics_response(ics.calendar([event], name=event.title), "evenement.ics")



# --- Historique et corbeille ---


@api_view(["GET"])
def activity(request):
    """L'historique. ?kind=event&id=… pour un seul élément, ?user=… pour une personne."""
    rights = Rights(request.user)
    kind, object_id = request.query_params.get("kind"), request.query_params.get("id")
    qs = Activity.objects.all()
    if kind and object_id:
        qs = qs.filter(kind=kind, object_id=object_id)
    elif not rights.is_planner:
        # Sans droit de planification : seulement ce qu'on a fait soi-même.
        qs = qs.filter(user=request.user)
    user_id = request.query_params.get("user")
    if user_id and user_id.isdigit():
        qs = qs.filter(user_id=int(user_id))
    if not rights.is_planner:
        from .rights import visible_meeting_ids_for

        visible = {str(pk) for pk in visible_meeting_ids_for(request.user)}
        qs = [a for a in qs[:500] if not a.meeting or a.object_id in visible]
    try:
        limit = min(int(request.query_params.get("limit", 150)), 500)
    except ValueError:
        limit = 150
    return Response({"data": [history.as_dict(a) for a in list(qs[:limit])]})


_TRASH_MODELS = {"broadcast": Broadcast, "event": Event, "theme": MonthlyTheme, "speaker": Speaker,
                 "production": Production}


def _can_manage(rights, obj):
    if isinstance(obj, (Broadcast, MonthlyTheme)):
        return rights.can_edit_program(obj.program)
    if isinstance(obj, Event):
        return rights.can_edit_event(obj)
    if isinstance(obj, Speaker):
        return rights.speakers
    if isinstance(obj, Production):
        return rights.is_admin  # seul un administrateur supprime, donc restaure
    return False


def _manager(model):
    return model.objects if model is Speaker else model.all_objects


@api_view(["GET"])
def trash_list(request):
    """La corbeille : ce que la personne peut restaurer (30 jours)."""
    history.purge()
    rights = Rights(request.user)
    items = []
    for kind, model in _TRASH_MODELS.items():
        for obj in _manager(model).filter(deleted_at__isnull=False).select_related("deleted_by"):
            if _can_manage(rights, obj):
                items.append({
                    "kind": kind,
                    "id": str(obj.pk),
                    "label": history.label(obj),
                    "deleted_at": obj.deleted_at.isoformat(),
                    "deleted_by": history.user_name(obj.deleted_by),
                    "purge_at": history.purge_date(obj).isoformat(),
                })
    items.sort(key=lambda i: i["deleted_at"], reverse=True)
    return Response({"data": items})


@api_view(["POST"])
def trash_restore(request, kind, pk):
    model = _TRASH_MODELS.get(kind)
    if model is None:
        raise ApiError("Type inconnu.", code="invalid")
    obj = _manager(model).filter(pk=pk, deleted_at__isnull=False).first()
    if obj is None:
        raise ApiError("Cet élément n'est plus dans la corbeille.", code="not_found",
                       status_code=status.HTTP_404_NOT_FOUND)
    if not _can_manage(Rights(request.user), obj):
        raise forbidden("Vous n'avez pas le droit de restaurer cet élément.")
    taken = None
    if isinstance(obj, Broadcast):
        taken = Broadcast.objects.filter(program=obj.program, air_date=obj.air_date).first()
    elif isinstance(obj, MonthlyTheme):
        taken = MonthlyTheme.objects.filter(program=obj.program, year=obj.year, month=obj.month).first()
    if taken is not None:
        raise ApiError(
            f"La place est déjà prise par « {history.label(taken)} ». Supprimez ou déplacez-le d'abord.",
            code="slot_taken", status_code=status.HTTP_409_CONFLICT,
        )
    obj.deleted_at, obj.deleted_by = None, None
    fields = ["deleted_at", "deleted_by", "updated_at"]
    if isinstance(obj, Speaker):
        obj.archived = False
        fields.append("archived")
    obj.save(update_fields=fields)
    log(request.user, Activity.Action.RESTORED, obj)
    return Response({"kind": kind, "id": str(obj.pk), "label": history.label(obj)})



# --- Rappels par e-mail ---


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def cron_reminders(request):
    """Appelée chaque heure par GitHub Actions. Protégée par le secret REMINDERS_SECRET."""
    secret = os.environ.get("REMINDERS_SECRET", "").strip()
    given = request.headers.get("X-Cron-Secret", "").strip()
    if not secret or not hmac.compare_digest(secret, given):
        raise forbidden("Accès refusé.")
    history.purge()
    result = reminders.run_due(force=request.query_params.get("force") == "1")
    return Response(result)


def _reminder_target(request, kind, pk):
    """L'élément d'un rappel à la main, si la personne a le droit de le modifier."""
    rights = Rights(request.user)
    if kind == "broadcast":
        obj = Broadcast.objects.filter(pk=pk).select_related("speaker").first()
        allowed = obj is not None and rights.can_edit_program(obj.program)
    elif kind == "event":
        obj = Event.objects.filter(pk=pk).first()
        allowed = obj is not None and rights.can_see_event(obj) and rights.can_edit_event(obj)
    else:
        raise ApiError("Type inconnu.", code="invalid")
    if obj is None:
        raise ApiError("Élément introuvable. Il n'est peut-être pas encore synchronisé.", code="not_found",
                       status_code=status.HTTP_404_NOT_FOUND)
    if not allowed:
        raise forbidden("Seules les personnes qui peuvent modifier cet élément envoient des rappels.")
    return obj


@api_view(["GET"])
def reminder_draft(request):
    kind, pk = request.query_params.get("kind", ""), request.query_params.get("id", "")
    try:
        obj = _reminder_target(request, kind, Event._meta.pk.to_python(pk))
    except DjangoValidationError:
        raise ApiError("Identifiant invalide.", code="invalid")
    return Response(reminders.draft(kind, obj))


@api_view(["POST"])
def reminder_send(request):
    kind = str(request.data.get("kind", ""))
    try:
        obj = _reminder_target(request, kind, Event._meta.pk.to_python(request.data.get("id")))
    except DjangoValidationError:
        raise ApiError("Identifiant invalide.", code="invalid")
    if not emails.is_enabled():
        raise ApiError("Les e-mails ne sont pas encore activés sur le serveur (expéditeur ou mot de passe SMTP manquant).", code="emails_disabled")
    subject = str(request.data.get("subject", "")).strip()
    body = str(request.data.get("body", "")).strip()
    chosen = request.data.get("recipients") or []
    if not subject or not body:
        raise ApiError("L'objet et le message sont obligatoires.", code="invalid")
    if not isinstance(chosen, list) or not chosen:
        raise ApiError("Choisissez au moins une personne.", code="invalid")
    sent, total = reminders.send_manual(request.user, kind, obj, subject[:200], body[:5000], chosen)
    if total and not sent:
        raise ApiError("Le rappel n'est pas parti (le serveur d'envoi l'a refusé). Réessayez dans un instant.",
                       code="send_failed", status_code=status.HTTP_502_BAD_GATEWAY)
    return Response({"sent": sent, "total": total})


def health(_request):
    """« Le serveur répond » (GET /), as on the reference server."""
    from django.http import JsonResponse
    return JsonResponse({"status": "ok"})
