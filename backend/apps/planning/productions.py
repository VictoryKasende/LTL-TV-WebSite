"""Productions : le calendrier de l'équipe production (« + Nouvelle production »).

Une production est une fiche interne : un contenu à tourner, monter puis publier sur des
plateformes. L'enregistrer ne publie rien sur les réseaux, n'envoie aucun fichier et aucun
e-mail ; seules les tâches confiées préviennent la personne (cloche et push, comme ailleurs).

- Tout membre connecté consulte les productions.
- Le droit « Productions » (ou administrateur) crée, modifie et change le statut.
- Sans ce droit, on coche seulement ses propres tâches.
- Seul un administrateur supprime (corbeille, 30 jours pour restaurer, tâches comprises).

Mêmes conventions que les diffusions : l'app choisit l'identifiant, PUT crée ou remplace,
les tâches voyagent avec la fiche. En plus : un numéro de version (409 si la fiche a changé
entre-temps) et la répétition des directs et événements, créée par le serveur.
"""

import calendar
import re
import uuid
from datetime import date, timedelta
from urllib.parse import urlsplit, urlunsplit

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import serializers, status
from rest_framework.response import Response

from . import history, sync
from .api import api_view
from .exceptions import ApiError, task_items
from .history import log, snapshot, trash
from .models import Activity, Notification, Production, ProductionFormat, ProductionStatus, ProductionTask, Program
from .rights import Rights

# --- Règles du formulaire ---

VIDEO_CHANNELS = ("instagram", "tiktok", "youtube", "whatsapp")
POST_CHANNELS = ("instagram", "whatsapp", "youtubePost")
TIMED_FORMATS = (ProductionFormat.LIVE, ProductionFormat.EVENT)  # heure et répétition
MAX_GUESTS, MAX_SESSIONS = 40, 20
REPEAT_INTERVALS = ("weekly", "fortnightly", "monthly")
REPEAT_MIN, REPEAT_MAX = 2, 52
ONEDRIVE_HOSTS = ("1drv.ms", "onedrive.live.com")
FIRST_DAY = date(1900, 1, 1)
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def status_code(value):
    """« planned » (clé du document de la démo) vaut « idea ». Le reste passe tel quel."""
    return ProductionStatus.IDEA.value if value == "planned" else value


def allowed_channels(fmt):
    return POST_CHANNELS if fmt == ProductionFormat.POST else VIDEO_CHANNELS


def onedrive_url(value, label):
    """Lien OneDrive personnel en HTTPS, sans identifiant ni port. Renvoie le lien normalisé."""
    value = (value or "").strip()
    if not value:
        return ""
    if len(value) > 2048:
        raise serializers.ValidationError(f"{label} : 2 048 caractères au plus.")
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        port = -1
    host = (parts.hostname or "").lower() if port != -1 else ""
    if (parts.scheme.lower() != "https" or host not in ONEDRIVE_HOSTS or port is not None
            or parts.username or parts.password or parts.netloc.lower() != host):
        raise serializers.ValidationError(
            f"{label} : seuls les liens OneDrive (https://1drv.ms/… ou https://onedrive.live.com/…) sont acceptés."
        )
    return urlunsplit(("https", host, parts.path or "/", parts.query, parts.fragment))


def clean_guests(value):
    """Les 40 premiers noms, chacun coupé à 120 caractères, sans vide ni doublon."""
    if value in (None, ""):
        return []
    if not isinstance(value, list):
        raise serializers.ValidationError("Les invités doivent être une liste de noms.")
    out = []
    for name in value[:MAX_GUESTS]:
        name = str(name or "").strip()[:120].strip()
        if name and name not in out:
            out.append(name)
    return out


def clean_sessions(value):
    if value in (None, ""):
        return []
    if not isinstance(value, list):
        raise serializers.ValidationError("Les séances doivent être une liste.")
    if len(value) > MAX_SESSIONS:
        raise serializers.ValidationError(f"{MAX_SESSIONS} séances au plus.")
    out = []
    for i, item in enumerate(value, start=1):
        if not isinstance(item, dict):
            raise serializers.ValidationError(f"Séance {i} : format invalide.")
        title = str(item.get("title") or "").strip()
        if not title:
            raise serializers.ValidationError(f"Séance {i} : le titre est obligatoire.")
        if len(title) > 120:
            raise serializers.ValidationError(f"Séance {i} : titre de 120 caractères au plus.")
        try:
            day = parse_date(str(item.get("date") or "")) if item.get("date") else None
        except ValueError:
            day = None
        if day is None or day < FIRST_DAY:
            raise serializers.ValidationError(f"Séance {i} : date obligatoire au format AAAA-MM-JJ.")
        time = str(item.get("time") or "").strip()
        if time and not _HHMM.match(time):
            raise serializers.ValidationError(f"Séance {i} : heure attendue entre 00:00 et 23:59.")
        moderators = str(item.get("moderators") or "").strip()
        if len(moderators) > 300:
            raise serializers.ValidationError(f"Séance {i} : modérateurs, 300 caractères au plus.")
        out.append({"title": title, "date": day.isoformat(), "time": time, "moderators": moderators})
    return out


# --- Tâches ---


class ProductionTaskSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(required=False)
    assignee_id = serializers.PrimaryKeyRelatedField(
        source="assignee", queryset=get_user_model().objects.all(), allow_null=True, required=False,
    )
    done = serializers.BooleanField(required=False, default=False)
    due_date = serializers.DateField(required=False, allow_null=True)
    done_by = serializers.SerializerMethodField()

    class Meta:
        model = ProductionTask
        fields = ["id", "title", "assignee_id", "due_date", "done", "order", "done_by", "done_at",
                  "assigned_by_id", "assigned_at"]
        read_only_fields = ["done_at", "assigned_by_id", "assigned_at"]

    def get_done_by(self, obj):
        return history.user_name(obj.done_by) or None

    def validate_title(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("La tâche n'a pas de titre.")
        return value


def save_tasks(production, tasks, actor):
    """Remplace les tâches de la production par celles reçues (même identifiant = même tâche)."""
    keep = []
    for i, t in enumerate(tasks):
        t = dict(t)
        tid = t.pop("id", None)
        existing = ProductionTask.objects.filter(pk=tid, production=production).first() if tid else None
        if existing is None and tid and ProductionTask.objects.filter(pk=tid).exists():
            tid = None  # identifiant déjà pris par une autre production
        task = existing or ProductionTask(production=production, **({"id": tid} if tid else {}))
        was_done, before = existing is not None and existing.done, task.assignee_id
        for k, v in t.items():
            setattr(task, k, v)
        if task.assignee_id != before:
            task.assigned_by = actor if task.assignee_id else None
            task.assigned_at = timezone.now() if task.assignee_id else None
        task.order = t.get("order", i)
        if task.done and not was_done:
            task.done_by, task.done_at = actor, timezone.now()
        elif not task.done:
            task.done_by, task.done_at = None, None
        task.save()
        keep.append(task.pk)
    production.tasks.exclude(pk__in=keep).delete()


# --- La fiche ---


class ProductionSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(required=False)
    title = serializers.CharField(max_length=200, allow_blank=True)
    program = serializers.CharField(max_length=40, required=False, allow_blank=True, allow_null=True)
    format = serializers.ChoiceField(choices=ProductionFormat.choices)
    speaker = serializers.CharField(max_length=120, required=False, allow_blank=True, allow_null=True)
    status = serializers.ChoiceField(choices=ProductionStatus.choices, required=False)
    filming_date = serializers.DateField(required=False, allow_null=True)
    editing_date = serializers.DateField(required=False, allow_null=True)
    channels = serializers.JSONField(required=False)
    synopsis = serializers.CharField(max_length=2000, required=False, allow_blank=True, allow_null=True)
    notes = serializers.CharField(max_length=4000, required=False, allow_blank=True, allow_null=True)
    video_url = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    folder_url = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    guests = serializers.JSONField(required=False)
    time = serializers.TimeField(required=False, allow_null=True, format="%H:%M", input_formats=["%H:%M"])
    moderators = serializers.CharField(max_length=300, required=False, allow_blank=True, allow_null=True)
    sessions = serializers.JSONField(required=False)
    tasks = ProductionTaskSerializer(many=True, required=False)
    series_id = serializers.UUIDField(read_only=True)
    version = serializers.IntegerField(read_only=True)
    created_by = serializers.SerializerMethodField()
    created_by_id = serializers.IntegerField(read_only=True)
    updated_by = serializers.SerializerMethodField()

    class Meta:
        model = Production
        fields = [
            "id", "title", "program", "format", "speaker", "status", "release_date", "filming_date",
            "editing_date", "channels", "synopsis", "notes", "video_url", "folder_url", "guests", "time",
            "moderators", "sessions", "tasks", "series_id", "version",
            "created_at", "updated_at", "created_by", "created_by_id", "updated_by",
        ]
        read_only_fields = ["created_at", "updated_at"]

    # Une chaîne vide convient aux dates et à l'heure facultatives.
    def to_internal_value(self, data):
        data = dict(data)
        for key in ("filming_date", "editing_date", "time"):
            if data.get(key) == "":
                data[key] = None
        if "status" in data:
            data["status"] = status_code(data["status"])
        return super().to_internal_value(data)

    def get_created_by(self, obj):
        return history.user_name(obj.created_by) or None

    def get_updated_by(self, obj):
        return history.user_name(obj.updated_by) or None

    def validate_title(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Le titre est obligatoire.")
        if len(value) > 120:
            raise serializers.ValidationError("Le titre fait 120 caractères au plus.")
        return value

    def validate_program(self, value):
        value = (value or "").strip()
        if value in ("", "other"):
            return ""
        if not Program.objects.filter(code=value).exists():
            raise serializers.ValidationError("Émission inconnue.")
        return value

    def validate_video_url(self, value):
        return onedrive_url(value, "Lien vidéo")

    def validate_folder_url(self, value):
        return onedrive_url(value, "Lien du dossier")

    def validate_guests(self, value):
        return clean_guests(value)

    def validate_sessions(self, value):
        return clean_sessions(value)

    def validate(self, attrs):
        for key in ("speaker", "synopsis", "notes", "moderators"):
            if key in attrs:
                attrs[key] = (attrs[key] or "").strip()
        # PUT remplace toute la fiche : ce qui n'est pas envoyé est vidé.
        for key, empty in (("program", ""), ("speaker", ""), ("status", ProductionStatus.IDEA), ("filming_date", None),
                           ("editing_date", None), ("channels", []), ("synopsis", ""), ("notes", ""),
                           ("video_url", ""), ("folder_url", ""), ("guests", []), ("time", None),
                           ("moderators", ""), ("sessions", [])):
            attrs.setdefault(key, empty)
        for key, label in (("release_date", "Date de publication"), ("filming_date", "Tournage prévu"),
                           ("editing_date", "Montage prévu")):
            if attrs.get(key) and attrs[key] < FIRST_DAY:
                raise serializers.ValidationError({key: f"{label} : date avant 1900."})
        fmt = attrs["format"]

        channels = attrs["channels"]
        if channels in (None, ""):
            channels = []
        if not isinstance(channels, list) or not all(isinstance(c, str) for c in channels):
            raise serializers.ValidationError({"channels": "Les plateformes doivent être une liste."})
        allowed = allowed_channels(fmt)
        wrong = [c for c in channels if c not in allowed]
        if wrong:
            raise serializers.ValidationError(
                {"channels": f"« {wrong[0]} » n'est pas possible pour le format {ProductionFormat(fmt).label}."})
        attrs["channels"] = list(dict.fromkeys(channels))

        # Ce qui est propre au direct (et à l'événement pour l'heure) disparaît pour les autres formats.
        if fmt not in TIMED_FORMATS:
            attrs["time"] = None
        if fmt != ProductionFormat.LIVE:
            attrs["moderators"], attrs["sessions"] = "", []
        return attrs

    def create(self, validated_data):
        tasks = validated_data.pop("tasks", None)
        production = super().create(validated_data)
        if tasks is not None:
            save_tasks(production, tasks, self.context.get("user"))
        return production

    def update(self, instance, validated_data):
        # Sans « tasks » (app plus ancienne, ou simple modification), les tâches restent.
        tasks = validated_data.pop("tasks", None)
        production = super().update(instance, validated_data)
        if tasks is not None:
            save_tasks(production, tasks, self.context.get("user"))
        return production


# --- Répétition ---


def _add_months(start, months):
    """Même jour du mois, ramené au dernier jour si besoin (31 janv. → 28 févr. → 31 mars)."""
    y, m = divmod(start.month - 1 + months, 12)
    y, m = start.year + y, m + 1
    return date(y, m, min(start.day, calendar.monthrange(y, m)[1]))


def occurrence_dates(start, interval, count):
    if interval == "weekly":
        return [start + timedelta(weeks=k) for k in range(count)]
    if interval == "fortnightly":
        return [start + timedelta(weeks=2 * k) for k in range(count)]
    return [_add_months(start, k) for k in range(count)]


def parse_repeat(raw, fmt):
    """L'objet « repeat » de la création : None pour une fiche unique."""
    if raw in (None, {}, ""):
        return None
    if fmt not in TIMED_FORMATS:
        raise ApiError("Seuls les directs et les événements peuvent être répétés.", code="invalid_repeat")
    if not isinstance(raw, dict) or raw.get("interval") not in REPEAT_INTERVALS:
        raise ApiError("Répétition : chaque semaine, toutes les deux semaines ou chaque mois.", code="invalid_repeat")
    count = raw.get("count")
    if isinstance(count, bool) or not isinstance(count, int) or not REPEAT_MIN <= count <= REPEAT_MAX:
        raise ApiError(f"Répétition : de {REPEAT_MIN} à {REPEAT_MAX} dates, la première comprise.",
                       code="invalid_repeat")
    return raw["interval"], count


def _shift(day, delta):
    return day + delta if day else day


def create_occurrences(first, interval, count, actor):
    """Crée les dates suivantes d'une production répétée (sans ses tâches : chacune a les siennes)."""
    first.series_id = uuid.uuid4()
    first.save(update_fields=["series_id"])
    created = []
    for day in occurrence_dates(first.release_date, interval, count)[1:]:
        delta = day - first.release_date
        sessions = [{**s, "date": (date.fromisoformat(s["date"]) + delta).isoformat()} for s in first.sessions]
        created.append(Production.objects.create(
            title=first.title, program=first.program, format=first.format, speaker=first.speaker,
            status=first.status, release_date=day, filming_date=_shift(first.filming_date, delta),
            editing_date=_shift(first.editing_date, delta), channels=list(first.channels),
            synopsis=first.synopsis, notes=first.notes, video_url=first.video_url, folder_url=first.folder_url,
            guests=list(first.guests), time=first.time, moderators=first.moderators, sessions=sessions,
            series_id=first.series_id, created_by=actor, updated_by=actor,
        ))
    for p in created:
        log(actor, Activity.Action.CREATED, p)
    return created


# --- Cloche ---


def notify_tasks(actor, production, before_tasks):
    """Prévient la personne à qui on vient de confier une tâche (cloche, puis push)."""
    label = history.label(production)
    notes = []
    for task in production.tasks.exclude(assignee=None):
        if before_tasks.get(task.pk) != task.assignee_id and task.assignee_id != actor.pk:
            due = f" (avant le {task.due_date:%d/%m})" if task.due_date else ""
            notes.append(Notification(user_id=task.assignee_id, production=production,
                                      text=f"Tâche pour vous : {task.title}{due} · {label}"[:300]))
    if notes:
        Notification.objects.bulk_create(notes)
        sync.bump("notifications")


# --- Adresses ---


def _forbidden(message):
    return ApiError(message, code="forbidden", status_code=status.HTTP_403_FORBIDDEN)


def _not_found():
    return ApiError("Production introuvable.", code="not_found", status_code=status.HTTP_404_NOT_FOUND)


def _check_version(request, production):
    """Si l'app envoie la version qu'elle a modifiée, elle doit être la version actuelle."""
    sent = request.data.get("version") if hasattr(request.data, "get") else None
    if sent is None:
        return
    if isinstance(sent, bool) or not isinstance(sent, int):
        raise ApiError("Version invalide.", code="invalid")
    if sent != production.version:
        raise ApiError(
            "Cette production a été modifiée entre-temps. Rechargez-la et vérifiez les changements avant "
            "d'enregistrer.", code="version_conflict", status_code=status.HTTP_409_CONFLICT,
        )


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


def _queryset():
    return Production.objects.select_related("created_by", "updated_by").prefetch_related(
        "tasks__done_by")


@api_view(["GET"])
def productions(request):
    """Les productions, triées par date de publication, titre puis identifiant."""
    qs = _queryset()
    date_from, date_to = _date_param(request, "from"), _date_param(request, "to")
    if date_from:
        qs = qs.filter(release_date__gte=date_from)
    if date_to:
        qs = qs.filter(release_date__lte=date_to)
    if "program" in request.query_params:
        program = request.query_params["program"]
        qs = qs.filter(program="" if program == "other" else program)
    status_filter = request.query_params.get("status")
    if status_filter:
        status_filter = status_code(status_filter)
        if status_filter not in ProductionStatus.values:
            raise ApiError("Statut inconnu.", code="invalid_status")
        qs = qs.filter(status=status_filter)
    # « ?type= » et non « ?format= », que DRF réserve au format de la réponse.
    fmt = request.query_params.get("type")
    if fmt:
        if fmt not in ProductionFormat.values:
            raise ApiError("Format inconnu.", code="invalid_format")
        qs = qs.filter(format=fmt)
    return Response({"data": ProductionSerializer(qs, many=True).data})


@api_view(["GET", "PUT", "PATCH", "DELETE"])
def production_detail(request, pk):
    rights = Rights(request.user)

    if request.method == "GET":
        production = _queryset().filter(pk=pk).first()
        if production is None:
            raise _not_found()
        return Response(ProductionSerializer(production).data)

    if request.method == "DELETE":
        if not rights.is_admin:
            raise _forbidden("Seul un administrateur peut supprimer une production.")
        production = Production.objects.filter(pk=pk).first()
        if production is not None:
            trash(production, request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)

    if not isinstance(request.data, dict):
        raise ApiError("Corps JSON attendu (un objet).", code="invalid")

    with transaction.atomic():
        production = Production.objects.select_for_update().filter(pk=pk).first()
        if production is None and Production.all_objects.filter(pk=pk).exists():
            raise ApiError("Cette production est dans la corbeille. Restaurez-la pour la modifier.",
                           code="in_trash", status_code=status.HTTP_409_CONFLICT)

        if not rights.productions:
            # Sans le droit : seulement cocher ses propres tâches.
            if request.method == "PUT" and production is not None \
                    and production.tasks.filter(assignee=request.user).exists():
                return _update_own_tasks(request, production)
            raise _forbidden("Vous n'avez pas le droit de modifier les productions.")

        if request.method == "PATCH":
            return _patch_status(request, production)

        if production is not None:
            _check_version(request, production)
        repeat = None
        if production is None:
            repeat = parse_repeat(request.data.get("repeat"), request.data.get("format"))

        before = snapshot(production)
        before_tasks = dict(production.tasks.values_list("pk", "assignee_id")) if production else {}
        data = {k: v for k, v in request.data.items() if k not in ("repeat", "version")}
        data["id"] = str(pk)
        serializer = ProductionSerializer(instance=production, data=data, context={"user": request.user})
        serializer.is_valid(raise_exception=True)
        extra = {"updated_by": request.user}
        if production is None:
            extra["created_by"] = request.user
        else:
            extra["version"] = production.version + 1
        created = production is None
        production = serializer.save(**extra)
        log(request.user, Activity.Action.CREATED if created else Activity.Action.UPDATED, production, before)
        if repeat:
            create_occurrences(production, *repeat, request.user)

    notify_tasks(request.user, production, before_tasks)
    production = _queryset().get(pk=production.pk)
    return Response(ProductionSerializer(production).data,
                    status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


def _patch_status(request, production):
    """Changer seulement le statut (menu rapide de la fiche). Le reste est conservé."""
    if production is None:
        raise _not_found()
    _check_version(request, production)
    new = status_code(request.data.get("status"))
    if new not in ProductionStatus.values:
        raise ApiError("Statut inconnu.", code="invalid_status")
    if new != production.status:
        before = snapshot(production)
        production.status, production.updated_by = new, request.user
        production.version += 1
        production.save(update_fields=["status", "updated_by", "version", "updated_at"])
        log(request.user, Activity.Action.UPDATED, production, before)
    return Response(ProductionSerializer(_queryset().get(pk=production.pk)).data)


def _update_own_tasks(request, production):
    """Une personne sans le droit « Productions » coche ou décoche les tâches qui lui sont confiées."""
    mine = {str(t.pk): t for t in production.tasks.filter(assignee=request.user)}
    before = snapshot(production)
    changed = False
    for item in task_items(request):
        task = mine.get(str(item.get("id")))
        done = item.get("done")
        if task is None or not isinstance(done, bool) or done == task.done:
            continue
        task.done = done
        task.done_by, task.done_at = (request.user, timezone.now()) if done else (None, None)
        task.save(update_fields=["done", "done_by", "done_at"])
        changed = True
    if changed:
        production.updated_by = request.user
        production.version += 1
        production.save(update_fields=["updated_by", "version", "updated_at"])
        log(request.user, Activity.Action.UPDATED, production, before)
    return Response(ProductionSerializer(_queryset().get(pk=production.pk)).data)
