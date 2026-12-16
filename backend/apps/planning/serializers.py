import re

from rest_framework import serializers

import base64

from django.contrib.auth import get_user_model
from django.utils import timezone

from .rights import is_planning_admin
from .models import (
    Broadcast,
    BroadcastTask,
    LiveSession,
    Department,
    Event,
    EventGuest,
    EventKind,
    EventStatus,
    EventTask,
    MonthlyTheme,
    Program,
    Speaker,
    Status,
    Task,
    TaskStatus,
)

User = get_user_model()

_HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


class SpeakerSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(required=False)

    class Meta:
        model = Speaker
        fields = ["id", "name", "specialty", "email", "color", "archived", "created_at", "updated_at"]
        read_only_fields = ["created_at", "updated_at"]

    def validate_name(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Le nom est obligatoire.")
        return value

    def validate_color(self, value):
        if not _HEX.match(value or ""):
            raise serializers.ValidationError("Couleur attendue au format #RRGGBB.")
        return value.upper()


class BroadcastTaskSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(required=False)
    assignee_id = serializers.PrimaryKeyRelatedField(
        source="assignee", queryset=User.objects.all(), allow_null=True, required=False
    )
    done = serializers.BooleanField(required=False, default=False)
    due_date = serializers.DateField(required=False, allow_null=True)
    done_by = serializers.SerializerMethodField()

    class Meta:
        model = BroadcastTask
        fields = ["id", "title", "assignee_id", "due_date", "done", "order", "done_by", "done_at",
                  "assigned_by_id"]
        read_only_fields = ["done_at", "assigned_by_id"]

    def get_done_by(self, obj):
        return _user_name(obj.done_by)

    def validate_title(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("La tâche n'a pas de titre.")
        return value


def set_assigner(task, before, actor):
    """Retient qui a confié la tâche, quand la personne responsable vient de changer."""
    if task.assignee_id != before:
        task.assigned_by = actor if task.assignee_id else None


def save_broadcast_tasks(broadcast, tasks, actor):
    """Remplace les tâches de la diffusion par celles reçues (même identifiant = même tâche)."""
    keep = []
    for i, t in enumerate(tasks):
        t = dict(t)
        tid = t.pop("id", None)
        existing = BroadcastTask.objects.filter(pk=tid, broadcast=broadcast).first() if tid else None
        # Un identifiant déjà pris par une autre diffusion : on en crée un nouveau.
        if existing is None and tid and BroadcastTask.objects.filter(pk=tid).exists():
            tid = None
        task = existing or BroadcastTask(broadcast=broadcast, **({"id": tid} if tid else {}))
        was_done = existing is not None and existing.done
        before = task.assignee_id
        for k, v in t.items():
            setattr(task, k, v)
        set_assigner(task, before, actor)
        task.order = t.get("order", i)
        if task.done and not was_done:
            task.done_by, task.done_at = actor, timezone.now()
        elif not task.done:
            task.done_by, task.done_at = None, None
        task.save()
        keep.append(task.pk)
    broadcast.tasks.exclude(pk__in=keep).delete()


class BroadcastSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(required=False)
    program = serializers.CharField(max_length=40)
    status = serializers.ChoiceField(choices=Status.choices, required=False)
    speaker_id = serializers.PrimaryKeyRelatedField(
        source="speaker", queryset=Speaker.objects.all(), allow_null=True, required=False
    )
    updated_by = serializers.SerializerMethodField()
    tasks = BroadcastTaskSerializer(many=True, required=False)

    class Meta:
        model = Broadcast
        fields = [
            "id",
            "program",
            "air_date",
            "speaker_id",
            "theme",
            "synopsis",
            "status",
            "tasks",
            "created_at",
            "updated_at",
            "updated_by",
        ]
        read_only_fields = ["created_at", "updated_at"]
        # L'unicité (émission, date) est gérée dans la vue : on remplace l'ancienne diffusion.
        validators = []

    def get_updated_by(self, obj):
        user = obj.updated_by
        if user is None:
            return None
        return user.get_full_name() or user.email or user.username

    def validate_program(self, value):
        if not Program.objects.filter(code=value).exists():
            raise serializers.ValidationError("Émission inconnue.")
        return value

    def create(self, validated_data):
        tasks = validated_data.pop("tasks", None)
        broadcast = super().create(validated_data)
        if tasks is not None:
            save_broadcast_tasks(broadcast, tasks, self.context.get("user"))
        return broadcast

    def update(self, instance, validated_data):
        # Une app plus ancienne n'envoie pas « tasks » : on garde alors les tâches existantes.
        tasks = validated_data.pop("tasks", None)
        broadcast = super().update(instance, validated_data)
        if tasks is not None:
            save_broadcast_tasks(broadcast, tasks, self.context.get("user"))
        return broadcast


class ProgramSerializer(serializers.ModelSerializer):
    """Une émission, logo compris (en base64) : l'app la garde pour fonctionner hors ligne."""

    logo = serializers.SerializerMethodField()

    class Meta:
        model = Program
        fields = [
            "code", "name", "short_name", "channel", "rhythm", "weekday", "color",
            "logo", "logo_mime", "logo_scale", "logo_tint_white", "monthly_theme", "order", "active", "updated_at",
        ]

    def get_logo(self, obj):
        return base64.b64encode(bytes(obj.logo)).decode() if obj.logo else None


class MonthlyThemeSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(required=False)
    year = serializers.IntegerField(min_value=2000, max_value=2100)
    month = serializers.IntegerField(min_value=1, max_value=12)
    updated_by = serializers.SerializerMethodField()

    class Meta:
        model = MonthlyTheme
        fields = ["id", "program", "year", "month", "title", "description", "created_at", "updated_at", "updated_by"]
        read_only_fields = ["created_at", "updated_at"]
        # L'unicité (émission, année, mois) est gérée dans la vue : on remplace l'ancien thème.
        validators = []

    def get_updated_by(self, obj):
        return _user_name(obj.updated_by)

    def validate_title(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Le thème est obligatoire.")
        return value

    def validate_program(self, value):
        if not Program.objects.filter(code=value).exists():
            raise serializers.ValidationError("Émission inconnue.")
        return value


def _user_name(user):
    if user is None:
        return None
    return user.get_full_name() or user.email or user.username


class GuestSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    email = serializers.EmailField(required=False, allow_blank=True, default="")


class TaskSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(required=False)
    assignee_id = serializers.PrimaryKeyRelatedField(
        source="assignee", queryset=User.objects.all(), allow_null=True, required=False
    )
    status = serializers.ChoiceField(choices=TaskStatus.choices, required=False)
    done_by = serializers.SerializerMethodField()

    class Meta:
        model = EventTask
        fields = ["id", "title", "assignee_id", "due_date", "status", "note", "order", "done_by", "done_at",
                  "assigned_by_id"]
        read_only_fields = ["done_at", "assigned_by_id"]

    def get_done_by(self, obj):
        return _user_name(obj.done_by)


class OwnTaskSerializer(serializers.ModelSerializer):
    """Une tâche indépendante (liée à aucun événement ni diffusion)."""

    id = serializers.UUIDField(required=False)
    assignee_id = serializers.PrimaryKeyRelatedField(
        source="assignee", queryset=User.objects.all(), allow_null=True, required=False
    )
    due_date = serializers.DateField(required=False, allow_null=True)
    done = serializers.BooleanField(required=False, default=False)
    done_by = serializers.SerializerMethodField()

    class Meta:
        model = Task
        fields = ["id", "title", "created_by_id", "assignee_id", "due_date", "done", "done_by", "done_at",
                  "created_at", "updated_at"]
        read_only_fields = ["created_by_id", "done_at", "created_at", "updated_at"]

    def get_done_by(self, obj):
        return _user_name(obj.done_by)

    def validate_title(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Donnez un titre à la tâche.")
        return value


class LiveSessionSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(required=False)
    start_time = serializers.TimeField(required=False, allow_null=True, format="%H:%M")
    end_time = serializers.TimeField(required=False, allow_null=True, format="%H:%M")
    speaker_ids = serializers.PrimaryKeyRelatedField(
        source="speakers", queryset=Speaker.objects.all(), many=True, required=False
    )
    moderator_ids = serializers.PrimaryKeyRelatedField(
        source="moderators", queryset=User.objects.all(), many=True, required=False
    )

    class Meta:
        model = LiveSession
        fields = ["id", "title", "start_time", "end_time", "speaker_ids", "moderator_ids", "notes", "order"]

    def validate_title(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("La session n'a pas de titre.")
        return value


class EventSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(required=False)
    # Texte libre : « zoom.us/j/123 » est accepté et complété en « https://zoom.us/j/123 ».
    link = serializers.CharField(max_length=500, required=False, allow_blank=True)
    everyone = serializers.BooleanField(required=False)
    department_ids = serializers.PrimaryKeyRelatedField(
        source="departments", queryset=Department.objects.all(), many=True, required=False
    )
    user_ids = serializers.PrimaryKeyRelatedField(source="users", queryset=User.objects.all(), many=True, required=False)
    host_id = serializers.PrimaryKeyRelatedField(source="host", queryset=User.objects.all(), allow_null=True, required=False)
    # Un live peut faire partie d'une période « Mes vacances ».
    parent_id = serializers.PrimaryKeyRelatedField(
        source="parent", queryset=Event.objects.filter(kind=EventKind.VACATION), allow_null=True, required=False
    )
    guests = GuestSerializer(many=True, required=False)
    tasks = TaskSerializer(many=True, required=False)
    # Live : modérateurs et sessions.
    moderator_ids = serializers.PrimaryKeyRelatedField(
        source="moderators", queryset=User.objects.all(), many=True, required=False
    )
    sessions = LiveSessionSerializer(many=True, required=False)
    # Événement répété : identifiant de la série et règle (créés par l'app).
    series_id = serializers.UUIDField(required=False, allow_null=True)
    recurrence = serializers.JSONField(required=False)
    kind = serializers.ChoiceField(choices=EventKind.choices, required=False)
    status = serializers.ChoiceField(choices=EventStatus.choices, required=False)
    speaker_ids = serializers.PrimaryKeyRelatedField(
        source="speakers", queryset=Speaker.objects.all(), many=True, required=False
    )
    # Sans date de fin : l'événement dure un seul jour.
    end_date = serializers.DateField(required=False, allow_null=True)
    start_time = serializers.TimeField(required=False, allow_null=True, format="%H:%M")
    end_time = serializers.TimeField(required=False, allow_null=True, format="%H:%M")
    created_by = serializers.SerializerMethodField()
    created_by_id = serializers.IntegerField(read_only=True)
    updated_by = serializers.SerializerMethodField()

    class Meta:
        model = Event
        fields = [
            "id", "title", "kind", "start_date", "end_date", "all_day", "start_time", "end_time",
            "location", "notes", "objectives", "link", "status", "speaker_ids",
            "everyone", "department_ids", "user_ids", "host_id", "parent_id", "guests", "tasks",
            "moderator_ids", "sessions", "series_id", "recurrence",
            "created_at", "updated_at", "created_by", "created_by_id", "updated_by",
        ]
        read_only_fields = ["created_at", "updated_at"]

    def get_created_by(self, obj):
        return _user_name(obj.created_by)

    def get_updated_by(self, obj):
        return _user_name(obj.updated_by)

    def validate_title(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Le titre est obligatoire.")
        return value

    def validate_link(self, value):
        from django.core.exceptions import ValidationError as DjangoValidationError
        from django.core.validators import URLValidator

        value = (value or "").strip()
        if not value:
            return ""
        if "://" not in value:
            value = "https://" + value
        try:
            URLValidator(schemes=["http", "https"])(value)
        except DjangoValidationError:
            raise serializers.ValidationError("Ce lien n'est pas valide (ex. https://zoom.us/j/123).")
        return value

    def validate(self, attrs):
        start = attrs.get("start_date", getattr(self.instance, "start_date", None))
        # PUT remplace tout l'événement : sans date de fin, il dure un seul jour.
        end = attrs.get("end_date") or start
        if start and end and end < start:
            raise serializers.ValidationError("La date de fin est avant la date de début.")
        attrs["end_date"] = end
        # PUT remplace tout : ce qui n'est pas envoyé est vidé.
        for key, empty in (("speakers", []), ("departments", []), ("users", []), ("guests", []), ("tasks", []),
                           ("everyone", False), ("link", ""), ("host", None),
                           ("objectives", ""), ("parent", None)):
            attrs.setdefault(key, empty)
        # Une app plus ancienne n'envoie ni sessions, ni modérateurs, ni série : on garde ce qui existe.
        if self.instance is None:
            for key, empty in (("moderators", []), ("sessions", []), ("series_id", None), ("recurrence", {})):
                attrs.setdefault(key, empty)
        if "recurrence" in attrs and not isinstance(attrs["recurrence"], dict):
            attrs["recurrence"] = {}
        if attrs.get("recurrence") is None:
            attrs["recurrence"] = {}
        # Seul un live se rattache à une période « Mes vacances » et a des sessions.
        if attrs.get("kind", getattr(self.instance, "kind", None)) != EventKind.LIVE:
            attrs["parent"] = None
            if "sessions" in attrs:
                attrs["sessions"] = []
            if "moderators" in attrs:
                attrs["moderators"] = []
        if attrs.get("all_day", getattr(self.instance, "all_day", True)):
            attrs["start_time"] = None
            attrs["end_time"] = None
        return attrs

    def _save_sessions(self, event, sessions):
        if sessions is None:
            return
        keep = []
        for i, data in enumerate(sessions):
            data = dict(data)
            sid = data.pop("id", None)
            speakers, moderators = data.pop("speakers", []), data.pop("moderators", [])
            existing = LiveSession.objects.filter(pk=sid, event=event).first() if sid else None
            if existing is None and sid and LiveSession.objects.filter(pk=sid).exists():
                sid = None
            session = existing or LiveSession(event=event, **({"id": sid} if sid else {}))
            for k, v in data.items():
                setattr(session, k, v)
            session.order = data.get("order", i)
            session.save()
            session.speakers.set(speakers)
            session.moderators.set(moderators)
            keep.append(session.pk)
        event.sessions.exclude(pk__in=keep).delete()

    def _save_nested(self, event, guests, tasks):
        event.guests.all().delete()
        EventGuest.objects.bulk_create([EventGuest(event=event, **g) for g in guests])

        actor = self.context.get("user")
        keep = []
        for i, t in enumerate(tasks):
            tid = t.pop("id", None)
            existing = EventTask.objects.filter(pk=tid, event=event).first() if tid else None
            task = existing or EventTask(event=event, **({"id": tid} if tid else {}))
            was_done = existing is not None and existing.status == TaskStatus.DONE
            before = task.assignee_id
            for k, v in t.items():
                setattr(task, k, v)
            set_assigner(task, before, actor)
            task.order = t.get("order", i)
            # Qui a coché la tâche, et quand.
            if task.status == TaskStatus.DONE and not was_done:
                task.done_by, task.done_at = actor, timezone.now()
            elif task.status != TaskStatus.DONE:
                task.done_by, task.done_at = None, None
            task.save()
            keep.append(task.pk)
        event.tasks.exclude(pk__in=keep).delete()

    def create(self, validated_data):
        guests, tasks = validated_data.pop("guests", []), validated_data.pop("tasks", [])
        sessions = validated_data.pop("sessions", None)
        event = super().create(validated_data)
        self._save_nested(event, guests, tasks)
        self._save_sessions(event, sessions)
        return event

    def update(self, instance, validated_data):
        guests, tasks = validated_data.pop("guests", []), validated_data.pop("tasks", [])
        sessions = validated_data.pop("sessions", None)
        event = super().update(instance, validated_data)
        self._save_nested(event, guests, tasks)
        self._save_sessions(event, sessions)
        return event


class UserSerializer(serializers.Serializer):
    def to_representation(self, user):
        return {
            "id": user.pk,
            "email": user.email,
            "name": user.get_full_name() or user.email or user.username,
            "is_admin": is_planning_admin(user),
        }
