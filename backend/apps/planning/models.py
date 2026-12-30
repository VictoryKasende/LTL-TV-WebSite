import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q

# Combien de jours un élément supprimé reste dans la corbeille.
TRASH_DAYS = 30


class AliveManager(models.Manager):
    """Les éléments qui ne sont pas dans la corbeille."""

    def get_queryset(self):
        return super().get_queryset().filter(deleted_at__isnull=True)


class Trashable(models.Model):
    """Suppression « douce » : l'élément part dans la corbeille, d'où on peut le restaurer pendant 30 jours."""

    deleted_at = models.DateTimeField("supprimé le", null=True, blank=True, editable=False)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="supprimé par", null=True, blank=True, editable=False,
        on_delete=models.SET_NULL, related_name="+",
    )

    objects = AliveManager()
    all_objects = models.Manager()

    class Meta:
        abstract = True
        base_manager_name = "all_objects"


class Rhythm(models.TextChoices):
    WEEK = "week", "Toute la semaine (du lundi au vendredi)"
    DAY = "day", "Un jour fixe par semaine"


class Weekday(models.IntegerChoices):
    MONDAY = 1, "Lundi"
    TUESDAY = 2, "Mardi"
    WEDNESDAY = 3, "Mercredi"
    THURSDAY = 4, "Jeudi"
    FRIDAY = 5, "Vendredi"
    SATURDAY = 6, "Samedi"
    SUNDAY = 7, "Dimanche"


class Program(models.Model):
    """Une émission de LTL TV. Gérée depuis l'admin ; l'app s'adapte toute seule."""

    code = models.SlugField(
        "code", max_length=40, unique=True,
        help_text="Identifiant technique, sans espace ni accent (ex. prends_courage). Ne le changez plus ensuite.",
    )
    name = models.CharField("nom", max_length=80)
    short_name = models.CharField("nom court", max_length=40, blank=True, default="",
                                  help_text="Pour les colonnes étroites (ex. « Profondeurs »).")
    channel = models.CharField("canal", max_length=40, default="Vidéo", help_text="Ex. WhatsApp, Vidéo, Radio.")
    rhythm = models.CharField("rythme", max_length=8, choices=Rhythm.choices, default=Rhythm.DAY)
    weekday = models.PositiveSmallIntegerField("jour de diffusion", choices=Weekday.choices, default=Weekday.MONDAY,
                                               help_text="Utilisé quand le rythme est « un jour fixe ».")
    color = models.CharField("couleur", max_length=7, default="#3D53EA")
    logo = models.BinaryField("logo", null=True, blank=True, editable=False)
    logo_mime = models.CharField(max_length=40, blank=True, default="", editable=False)
    logo_scale = models.FloatField("taille du logo", default=1.0,
                                   help_text="Agrandit ou réduit le logo dans les bandeaux (1 = normal).")
    logo_tint_white = models.BooleanField("logo en blanc", default=True,
                                          help_text="Affiche le logo en blanc sur la couleur de l'émission.")
    monthly_theme = models.BooleanField("thème du mois", default=True,
                                        help_text="L'émission a un thème par mois (décocher si les thèmes sont par semaine).")
    order = models.PositiveSmallIntegerField("ordre", default=0)
    active = models.BooleanField("active", default=True,
                                 help_text="Décocher pour arrêter l'émission : elle disparaît du planning, l'historique reste.")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["order", "name"]
        verbose_name = "émission"

    def __str__(self):
        return self.name


class Department(models.Model):
    """Un département de l'équipe (Technique, Communication…)."""

    name = models.CharField("nom", max_length=80, unique=True)
    members = models.ManyToManyField(settings.AUTH_USER_MODEL, verbose_name="membres", blank=True,
                                     related_name="departments")
    heads = models.ManyToManyField(
        settings.AUTH_USER_MODEL, verbose_name="responsables", blank=True, related_name="headed_departments",
        help_text="Un responsable peut créer les réunions de son département.",
    )
    order = models.PositiveSmallIntegerField("ordre", default=0)

    class Meta:
        ordering = ["order", "name"]
        verbose_name = "département"

    def __str__(self):
        return self.name


class Status(models.TextChoices):
    IDEA = "idea", "Idée"
    CONFIRMED = "confirmed", "Confirmé"
    RECORDED = "recorded", "Enregistré"
    PUBLISHED = "published", "Publié"


class EventKind(models.TextChoices):
    LIVE = "live", "Live"
    MEETING = "meeting", "Réunion"
    VACATION = "vacation", "Mes vacances"
    OTHER = "other", "Autre"


class EventStatus(models.TextChoices):
    PLANNED = "planned", "Prévu"
    CONFIRMED = "confirmed", "Confirmé"
    DONE = "done", "Terminé"
    CANCELLED = "cancelled", "Annulé"


class Speaker(models.Model):
    """Un orateur. On l'archive au lieu de l'effacer, pour garder l'historique."""

    # Identifiant UUID créé par l'app (accepté tel quel à la création).
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField("nom", max_length=120)
    specialty = models.CharField("spécialité", max_length=200, blank=True, default="")
    email = models.EmailField("e-mail", blank=True, default="", help_text="Facultatif : pour recevoir les invitations.")
    color = models.CharField("couleur", max_length=7, default="#3D53EA")
    archived = models.BooleanField("archivé", default=False)
    # Mis dans la corbeille depuis l'app (l'orateur est archivé ; on peut le restaurer pendant 30 jours).
    deleted_at = models.DateTimeField("supprimé le", null=True, blank=True, editable=False)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="supprimé par", null=True, blank=True, editable=False,
        on_delete=models.SET_NULL, related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "orateur"

    def __str__(self):
        return self.name


class Broadcast(Trashable):
    """Une diffusion : une émission à une date. Une seule par (émission, date)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # Code de l'émission (Program.code). Gardé en texte pour que l'historique survive à une émission archivée.
    program = models.CharField("émission", max_length=40)
    air_date = models.DateField("date de diffusion")
    speaker = models.ForeignKey(
        Speaker, verbose_name="orateur", null=True, blank=True, on_delete=models.SET_NULL, related_name="broadcasts"
    )
    theme = models.CharField("thème", max_length=300, blank=True, default="")
    synopsis = models.TextField(blank=True, default="")
    status = models.CharField("statut", max_length=16, choices=Status.choices, default=Status.IDEA)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="modifié par",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta(Trashable.Meta):
        ordering = ["air_date", "program"]
        verbose_name = "diffusion"
        constraints = [
            # Une diffusion dans la corbeille ne bloque pas le créneau.
            models.UniqueConstraint(fields=["program", "air_date"], condition=Q(deleted_at__isnull=True),
                                    name="one_live_broadcast_per_program_and_date"),
        ]

    def get_program_display(self):
        """Le nom de l'émission (le champ ne garde que son code)."""
        program = Program.objects.filter(code=self.program).only("name").first()
        return program.name if program else self.program

    def __str__(self):
        return f"{self.get_program_display()} · {self.air_date:%d/%m/%Y}"


class Event(Trashable):
    """Un événement qui n'est pas une émission : live, réunion, vacances…"""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField("titre", max_length=200)
    kind = models.CharField("type", max_length=16, choices=EventKind.choices, default=EventKind.OTHER)
    start_date = models.DateField("début")
    end_date = models.DateField("fin")
    all_day = models.BooleanField("toute la journée", default=True)
    start_time = models.TimeField("heure de début", null=True, blank=True)
    end_time = models.TimeField("heure de fin", null=True, blank=True)
    location = models.CharField("lieu", max_length=200, blank=True, default="")
    notes = models.TextField(blank=True, default="")
    # Réunion : un objectif par ligne.
    objectives = models.TextField("objectifs", blank=True, default="")

    @property
    def objective_list(self):
        return [line.strip(" -•\t") for line in (self.objectives or "").splitlines() if line.strip(" -•\t")]
    link = models.URLField("lien (Zoom, live…)", max_length=500, blank=True, default="")
    status = models.CharField("statut", max_length=16, choices=EventStatus.choices, default=EventStatus.PLANNED)
    speakers = models.ManyToManyField(Speaker, verbose_name="orateurs", blank=True, related_name="events")
    host = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="animée par", null=True, blank=True,
                             on_delete=models.SET_NULL, related_name="hosted_events")
    # Un live peut faire partie d'une période « Mes vacances » (facultatif, modifiable à tout moment).
    parent = models.ForeignKey("self", verbose_name="fait partie de", null=True, blank=True,
                               on_delete=models.SET_NULL, related_name="children")
    # Live : les modérateurs (membres de l'équipe). Chaque session peut aussi avoir les siens.
    moderators = models.ManyToManyField(settings.AUTH_USER_MODEL, verbose_name="modérateurs", blank=True,
                                        related_name="moderated_events")
    # Événement répété : toutes les dates d'une même série partagent ce numéro.
    series_id = models.UUIDField("série", null=True, blank=True, db_index=True, editable=False)
    # La règle de la série, pour l'afficher (« Chaque mardi, jusqu'au 30 juin »).
    recurrence = models.JSONField("répétition", default=dict, blank=True, editable=False)
    # Personnes concernées : toute l'équipe, des départements, des membres et des invités (EventGuest).
    everyone = models.BooleanField("toute l'équipe", default=False)
    departments = models.ManyToManyField("Department", verbose_name="départements", blank=True, related_name="events")
    users = models.ManyToManyField(settings.AUTH_USER_MODEL, verbose_name="membres", blank=True,
                                   related_name="invited_events")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="créé par", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="modifié par", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )

    class Meta(Trashable.Meta):
        ordering = ["start_date", "start_time"]
        verbose_name = "événement"

    def __str__(self):
        return f"{self.title} · {self.start_date:%d/%m/%Y}"


class MonthlyTheme(Trashable):
    """Le thème d'une émission pour un mois (ex. Prends Courage, décembre 2026 : « La grâce »)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    program = models.CharField("émission", max_length=40)
    year = models.PositiveSmallIntegerField("année")
    month = models.PositiveSmallIntegerField("mois")
    title = models.CharField("thème", max_length=200)
    description = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="modifié par", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )

    class Meta(Trashable.Meta):
        ordering = ["year", "month", "program"]
        verbose_name = "thème du mois"
        verbose_name_plural = "thèmes du mois"
        constraints = [
            models.UniqueConstraint(fields=["program", "year", "month"], condition=Q(deleted_at__isnull=True),
                                    name="one_live_theme_per_program_and_month"),
        ]

    def __str__(self):
        return f"{self.title} · {self.month:02d}/{self.year}"



class EventGuest(models.Model):
    """Une personne sans compte invitée à un événement (partenaire, candidat…)."""

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="guests")
    name = models.CharField("nom", max_length=120)
    email = models.EmailField("e-mail", blank=True, default="")

    class Meta:
        verbose_name = "invité"

    def __str__(self):
        return self.name


class TaskStatus(models.TextChoices):
    TODO = "todo", "À faire"
    DOING = "doing", "En cours"
    DONE = "done", "Fait"


class EventTask(models.Model):
    """Une tâche de préparation d'un événement (affiche, test technique…)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="tasks")
    title = models.CharField("tâche", max_length=200)
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="responsable", null=True, blank=True,
                                 on_delete=models.SET_NULL, related_name="event_tasks")
    # Qui l'a confiée (rempli par le serveur quand la personne responsable change).
    assigned_by = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="confiée par", null=True, blank=True,
                                    editable=False, on_delete=models.SET_NULL, related_name="+")
    due_date = models.DateField("à faire avant", null=True, blank=True)
    status = models.CharField("statut", max_length=8, choices=TaskStatus.choices, default=TaskStatus.TODO)
    note = models.TextField(blank=True, default="")
    order = models.PositiveSmallIntegerField(default=0)
    done_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="+")
    done_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["order", "due_date"]
        verbose_name = "tâche"

    def __str__(self):
        return self.title


class LiveSession(models.Model):
    """Une session d'un live (accueil, enseignement, questions…), avec ses heures, orateurs et modérateurs."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="sessions")
    title = models.CharField("session", max_length=200)
    start_time = models.TimeField("début", null=True, blank=True)
    end_time = models.TimeField("fin", null=True, blank=True)
    speakers = models.ManyToManyField(Speaker, verbose_name="orateurs", blank=True, related_name="live_sessions")
    moderators = models.ManyToManyField(settings.AUTH_USER_MODEL, verbose_name="modérateurs", blank=True,
                                        related_name="moderated_sessions")
    notes = models.TextField(blank=True, default="")
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "start_time"]
        verbose_name = "session"

    def __str__(self):
        return self.title


class BroadcastTask(models.Model):
    """Une tâche d'une diffusion (préparer les visuels, monter la vidéo…)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    broadcast = models.ForeignKey(Broadcast, on_delete=models.CASCADE, related_name="tasks")
    title = models.CharField("tâche", max_length=200)
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="responsable", null=True, blank=True,
                                 on_delete=models.SET_NULL, related_name="broadcast_tasks")
    # Qui l'a confiée (rempli par le serveur quand la personne responsable change).
    assigned_by = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="confiée par", null=True, blank=True,
                                    editable=False, on_delete=models.SET_NULL, related_name="+")
    due_date = models.DateField("à faire avant", null=True, blank=True)
    done = models.BooleanField("fait", default=False)
    order = models.PositiveSmallIntegerField(default=0)
    done_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="+")
    done_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["order", "due_date"]
        verbose_name = "tâche de diffusion"
        verbose_name_plural = "tâches de diffusion"

    def __str__(self):
        return self.title


class Task(Trashable):
    """Une tâche indépendante, liée à aucun événement ni diffusion.

    Privée : seules la personne qui l'a créée et celle à qui elle est confiée la voient
    (elle n'apparaît ni dans l'historique, ni dans la corbeille, ni dans l'admin).
    Les tâches liées restent dans EventTask et BroadcastTask.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField("tâche", max_length=200)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="créée par", on_delete=models.CASCADE,
                                   related_name="created_tasks")
    # Vide (compte supprimé) : la tâche revient à la personne qui l'a créée.
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="confiée à", null=True, blank=True,
                                 on_delete=models.SET_NULL, related_name="tasks")
    due_date = models.DateField("à faire avant", null=True, blank=True)
    done = models.BooleanField("fait", default=False)
    done_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="+")
    done_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta(Trashable.Meta):
        abstract = False
        ordering = ["due_date", "created_at"]
        verbose_name = "tâche indépendante"
        verbose_name_plural = "tâches indépendantes"

    def __str__(self):
        return self.title


# --- Productions (équipe production) ---


class ProductionFormat(models.TextChoices):
    POST = "post", "Post"
    PODCAST = "podcast", "Podcast"
    SHORT = "short", "Short / Reel"
    TEACHING = "teaching", "Enseignement"
    LIVE = "live", "Direct"
    EVENT = "event", "Événement"
    OTHER = "other", "Autre"


class ProductionStatus(models.TextChoices):
    """Les étapes d'une production, dans l'ordre du menu (aucune n'est obligatoire).

    Les quatre premières clés sont celles des diffusions. « Idée » vaut « idea »
    (« planned » est aussi accepté à l'entrée, comme dans le document de la démo).
    """

    IDEA = "idea", "Idée"
    CONFIRMED = "confirmed", "Confirmé"
    RECORDED = "recorded", "Enregistré"
    FILMING = "filming", "Tournage"
    EDITING = "editing", "En montage"
    REVIEW = "review", "À valider"
    APPROVED = "approved", "Validé"
    SCHEDULED = "scheduled", "Programmé"
    PUBLISHED = "published", "Publié"


class Production(Trashable):
    """Un contenu à préparer puis publier : tournage, montage, plateformes, tâches.

    Une fiche interne : l'enregistrer ne publie rien sur les réseaux, n'envoie aucun fichier
    et aucun e-mail. Le détail propre au format (invités, heure, modérateurs, séances du direct)
    est gardé en JSON, validé par le serializer.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField("titre", max_length=120)
    # Code de l'émission (Program.code), vide = « Autres contenus ». En texte comme pour les diffusions.
    program = models.CharField("émission", max_length=40, blank=True, default="")
    format = models.CharField("format", max_length=12, choices=ProductionFormat.choices)
    speaker = models.CharField("orateur", max_length=120, blank=True, default="")
    status = models.CharField("statut", max_length=16, choices=ProductionStatus.choices,
                              default=ProductionStatus.IDEA)
    release_date = models.DateField("date de publication", db_index=True)
    filming_date = models.DateField("tournage prévu", null=True, blank=True)
    editing_date = models.DateField("montage prévu", null=True, blank=True)
    channels = models.JSONField("plateformes", default=list, blank=True)
    synopsis = models.TextField("description", max_length=2000, blank=True, default="")
    notes = models.TextField("notes de production", max_length=4000, blank=True, default="")
    video_url = models.URLField("lien vidéo", max_length=2048, blank=True, default="")
    folder_url = models.URLField("lien du dossier", max_length=2048, blank=True, default="")
    guests = models.JSONField("invités", default=list, blank=True)
    time = models.TimeField("heure", null=True, blank=True)
    moderators = models.CharField("modérateurs", max_length=300, blank=True, default="")
    sessions = models.JSONField("séances", default=list, blank=True)
    # Production répétée (direct ou événement) : toutes les dates partagent cet identifiant.
    series_id = models.UUIDField("série", null=True, blank=True, db_index=True, editable=False)
    # Augmente à chaque enregistrement : deux personnes qui modifient la même version → la seconde reçoit 409.
    version = models.PositiveIntegerField(default=1, editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="créée par", null=True, blank=True,
                                   editable=False, on_delete=models.SET_NULL, related_name="+")
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="modifiée par", null=True, blank=True,
                                   editable=False, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta(Trashable.Meta):
        ordering = ["release_date", "title", "id"]
        verbose_name = "production"
        verbose_name_plural = "productions"

    def __str__(self):
        return f"{self.title} · {self.release_date:%d/%m/%Y}"


class ProductionTask(models.Model):
    """Une tâche d'une production (tourner, monter, préparer la miniature…)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    production = models.ForeignKey(Production, on_delete=models.CASCADE, related_name="tasks")
    title = models.CharField("tâche", max_length=200)
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="responsable", null=True, blank=True,
                                 on_delete=models.SET_NULL, related_name="production_tasks")
    # Qui l'a confiée et quand (remplis par le serveur quand la personne responsable change).
    assigned_by = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="confiée par", null=True, blank=True,
                                    editable=False, on_delete=models.SET_NULL, related_name="+")
    assigned_at = models.DateTimeField("confiée le", null=True, blank=True, editable=False)
    due_date = models.DateField("à faire avant", null=True, blank=True)
    done = models.BooleanField("fait", default=False)
    order = models.PositiveSmallIntegerField(default=0)
    done_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="+")
    done_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["order", "due_date"]
        verbose_name = "tâche de production"
        verbose_name_plural = "tâches de production"

    def __str__(self):
        return self.title


class TaskTemplate(models.Model):
    """Modèle de préparation : les tâches créées d'un clic pour un type d'événement."""

    kind = models.CharField("type d'événement", max_length=16, choices=EventKind.choices, default=EventKind.LIVE)
    title = models.CharField("tâche", max_length=200)
    days_offset = models.IntegerField(
        "jours par rapport à l'événement", default=-7,
        help_text="Négatif = avant (−7 : une semaine avant), positif = après (1 : le lendemain).",
    )
    order = models.PositiveSmallIntegerField("ordre", default=0)

    class Meta:
        ordering = ["kind", "order", "days_offset"]
        verbose_name = "modèle de tâche"
        verbose_name_plural = "modèles de tâches"

    def __str__(self):
        return f"{self.get_kind_display()} · {self.title} (J{self.days_offset:+d})"


class DeviceToken(models.Model):
    """Une connexion à l'app, sur un appareil. Expire après 90 jours sans utilisation.

    On n'enregistre que l'empreinte (SHA-256) de la clé : une copie de la base ne permet
    pas de se connecter. Se déconnecter supprime seulement la connexion de cet appareil.
    """

    IDLE_LIFETIME_DAYS = 90

    digest = models.CharField(max_length=64, primary_key=True, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="membre", on_delete=models.CASCADE,
                             related_name="device_tokens")
    device = models.CharField("appareil", max_length=160, blank=True, default="")
    created_at = models.DateTimeField("connecté le", auto_now_add=True)
    last_used_at = models.DateTimeField("dernière utilisation", auto_now_add=True)

    class Meta:
        verbose_name = "connexion"
        verbose_name_plural = "connexions"
        ordering = ["-last_used_at"]

    def __str__(self):
        return f"{self.user} · {self.device or 'appareil'}"

    @staticmethod
    def hash(key):
        import hashlib
        return hashlib.sha256(key.encode()).hexdigest()

    @classmethod
    def issue(cls, user, device=""):
        """Crée une connexion et renvoie la clé à donner à l'app (elle n'est plus lisible ensuite)."""
        import secrets
        key = secrets.token_hex(32)
        cls.objects.create(digest=cls.hash(key), user=user, device=device[:160])
        return key


class CalendarToken(models.Model):
    """Adresse secrète de l'agenda d'un membre (abonnement dans Google Agenda, Apple Calendrier…)."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="calendar_token")
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)


class Notification(models.Model):
    """Une notification dans l'app (la cloche)."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    text = models.CharField(max_length=300)
    event = models.ForeignKey(Event, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    broadcast = models.ForeignKey(Broadcast, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    task = models.ForeignKey(Task, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    production = models.ForeignKey(Production, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]



# --- Droits ---


class ProgramAccess(models.TextChoices):
    NONE = "none", "Aucune émission"
    ALL = "all", "Toutes les émissions"
    SOME = "some", "Seulement certaines émissions"


class MemberRights(models.Model):
    """Ce qu'un membre peut modifier dans l'app. Sans droit coché, il consulte seulement."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="rights")
    programs_access = models.CharField("émissions", max_length=8, choices=ProgramAccess.choices,
                                       default=ProgramAccess.NONE)
    programs = models.ManyToManyField(Program, verbose_name="émissions choisies", blank=True, related_name="+")
    events = models.BooleanField("tous les événements", default=False)
    speakers = models.BooleanField("orateurs", default=False)
    productions = models.BooleanField("productions", default=False)

    class Meta:
        verbose_name = "droits"
        verbose_name_plural = "droits"

    def __str__(self):
        return f"Droits de {self.user}"


# --- Historique ---


class Activity(models.Model):
    """Une action dans l'app : qui a créé, modifié, supprimé ou restauré quoi, et quand."""

    class Action(models.TextChoices):
        CREATED = "created", "a créé"
        UPDATED = "updated", "a modifié"
        DELETED = "deleted", "a supprimé"
        RESTORED = "restored", "a restauré"
        REMINDED = "reminded", "a envoyé un rappel pour"

    class Kind(models.TextChoices):
        BROADCAST = "broadcast", "Diffusion"
        EVENT = "event", "Événement"
        SPEAKER = "speaker", "Orateur"
        THEME = "theme", "Thème du mois"
        PRODUCTION = "production", "Production"

    created_at = models.DateTimeField("date", auto_now_add=True, db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="par", null=True, blank=True,
                             on_delete=models.SET_NULL, related_name="+")
    # Le nom est gardé tel quel, même si le compte est supprimé plus tard.
    user_name = models.CharField("par", max_length=150, blank=True, default="")
    action = models.CharField("action", max_length=10, choices=Action.choices)
    kind = models.CharField("type", max_length=10, choices=Kind.choices)
    object_id = models.CharField(max_length=64, db_index=True)
    label = models.CharField("élément", max_length=300)
    # Ce qui a changé : [{"field": "Orateur", "old": "…", "new": "…"}]
    changes = models.JSONField("changements", default=list, blank=True)
    # Pour les réunions : qui peut voir cette ligne d'historique (vide = tout le monde).
    meeting = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = "action"
        verbose_name_plural = "historique"

    def __str__(self):
        return f"{self.user_name} {self.get_action_display()} {self.label}"



# --- Rappels par e-mail ---


class EmailTemplate(models.Model):
    """Le texte d'un e-mail de rappel. Modifiable dans l'admin ; les {variables} sont remplacées à l'envoi."""

    class Key(models.TextChoices):
        SPEAKER = "speaker", "Rappel à l'orateur (diffusion)"
        EVENT = "event", "Rappel d'événement"
        TASK = "task", "Rappel de tâche"

    key = models.CharField("utilisé pour", max_length=16, choices=Key.choices, unique=True)
    subject = models.CharField("objet", max_length=200)
    body = models.TextField("message", help_text="Une ligne vide sépare les paragraphes.")
    updated_at = models.DateTimeField("modifié le", auto_now=True)

    class Meta:
        ordering = ["key"]
        verbose_name = "modèle d'e-mail"
        verbose_name_plural = "modèles d'e-mail"

    def __str__(self):
        return self.get_key_display()


class ReminderRule(models.Model):
    """Un rappel automatique : quoi, combien de jours avant, avec quel modèle."""

    class Target(models.TextChoices):
        BROADCAST = "broadcast", "Diffusion → l'orateur"
        EVENT = "event", "Événement → les personnes concernées"
        TASK = "task", "Tâche → la personne responsable"

    target = models.CharField("rappel", max_length=12, choices=Target.choices)
    days_before = models.IntegerField(
        "jours avant", default=1,
        help_text="Jours avant la date : 7 = une semaine avant, 1 = la veille, 0 = le jour même, "
                  "-1 = le lendemain (pour une tâche en retard).",
    )
    active = models.BooleanField("actif", default=True)
    order = models.PositiveSmallIntegerField("ordre", default=0)

    class Meta:
        ordering = ["order", "target", "-days_before"]
        verbose_name = "rappel automatique"
        verbose_name_plural = "rappels automatiques"

    def __str__(self):
        return f"{self.get_target_display()} · {self.when_label}"

    @property
    def when_label(self):
        d = self.days_before
        if d == 0:
            return "le jour même"
        if d == 1:
            return "la veille"
        if d > 1:
            return f"{d} jours avant"
        if d == -1:
            return "le lendemain (en retard)"
        return f"{-d} jours après (en retard)"

    @property
    def template_key(self):
        return {"broadcast": "speaker", "event": "event", "task": "task"}[self.target]


class ReminderSettings(models.Model):
    """Réglages généraux des rappels (une seule ligne)."""

    # Version actuelle : rappels à la main seulement. L'automatique viendra dans une prochaine version.
    enabled = models.BooleanField("rappels automatiques activés", default=False)
    send_hour = models.PositiveSmallIntegerField(
        "heure d'envoi", default=8, choices=[(h, f"{h:02d}:00") for h in range(5, 23)],
        help_text="Heure de Windhoek à laquelle partent les rappels du jour.",
    )

    class Meta:
        verbose_name = "réglages des rappels"
        verbose_name_plural = "réglages des rappels"

    def __str__(self):
        return "Réglages des rappels"

    @classmethod
    def get(cls):
        return cls.objects.get_or_create(pk=1)[0]


class SentReminder(models.Model):
    """Un rappel envoyé (automatique ou à la main). Sert aussi à ne jamais envoyer deux fois le même."""

    sent_at = models.DateTimeField("envoyé le", auto_now_add=True, db_index=True)
    rule = models.ForeignKey(ReminderRule, verbose_name="rappel automatique", null=True, blank=True,
                             on_delete=models.SET_NULL, related_name="+")
    kind = models.CharField("type", max_length=10)
    object_id = models.CharField(max_length=64, db_index=True)
    label = models.CharField("élément", max_length=300)
    email = models.EmailField("destinataire")
    name = models.CharField("nom", max_length=150, blank=True, default="")
    # Pour un rappel automatique : la date concernée (une échéance qui change donne un nouveau rappel).
    target_date = models.DateField(null=True, blank=True)
    sent_by = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="envoyé par", null=True, blank=True,
                                on_delete=models.SET_NULL, related_name="+")
    ok = models.BooleanField("parti", default=True)

    class Meta:
        ordering = ["-sent_at"]
        verbose_name = "rappel envoyé"
        verbose_name_plural = "rappels envoyés"

    def __str__(self):
        return f"{self.label} → {self.email}"

    @property
    def automatic(self):
        return self.sent_by_id is None


class SyncVersion(models.Model):
    """Compteur de changements par liste (diffusions, événements…).

    Les apps demandent ces compteurs toutes les 20 secondes et ne téléchargent
    une liste que si son compteur a changé. Mis à jour tout seul (voir sync.py).
    """

    name = models.CharField(max_length=40, primary_key=True)
    version = models.BigIntegerField(default=0)

    class Meta:
        verbose_name = "version de synchronisation"


# --- Membres de l'équipe (ltltv.com) ---

from apps.accounts.models import User as _SiteUser  # noqa: E402


class TeamMember(_SiteUser):
    """Les comptes du site, vus depuis le planning : la page « Membres et droits ».

    Sur ltltv.com, la page « Utilisateurs » appartient au site (groupes, accès à
    l'administration). Ce modèle proxy donne au planning sa propre page, qui ne
    règle que les droits dans l'app et les départements, sans toucher aux accès du site.
    """

    class Meta:
        proxy = True
        verbose_name = "membre de l'équipe"
        verbose_name_plural = "membres et droits"
