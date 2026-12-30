import base64

from django import forms
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from rest_framework.authtoken.models import TokenProxy
from unfold.admin import ModelAdmin, TabularInline
from unfold.widgets import UnfoldAdminRadioSelectWidget, UnfoldBooleanSwitchWidget

from apps.accounts.admin import SimplePasswordChangeForm, SimpleUserChangeForm, SimpleUserCreationForm

from .models import (
    DeviceToken,
    Activity,
    EmailTemplate,
    ReminderRule,
    ReminderSettings,
    SentReminder,
    Broadcast,
    BroadcastTask,
    LiveSession,
    Department,
    Event,
    EventGuest,
    EventTask,
    MemberRights,
    MonthlyTheme,
    Production,
    ProductionTask,
    Program,
    ProgramAccess,
    Speaker,
    TaskTemplate,
    TeamMember,
)
from apps.common.admin_quick import AccountActiveToggleMixin, QuickActionsMixin

from .rights import is_planning_admin

# Les jetons de rest_framework.authtoken ne servent à rien ici (l'app a ses
# propres connexions, « Connexions à l'app »). Les groupes et les utilisateurs
# restent ceux du site.
if admin.site.is_registered(TokenProxy):
    admin.site.unregister(TokenProxy)

# Unfold 0.42 (celui du site) n'a pas encore de case à cocher multiple stylée.
UnfoldAdminCheckboxSelectMultipleWidget = forms.CheckboxSelectMultiple

MAX_LOGO_BYTES = 500 * 1024
LOGO_TYPES = {"image/png": "PNG", "image/svg+xml": "SVG"}


# --- Émissions ---


class ProgramForm(forms.ModelForm):
    """Formulaire d'émission : on y dépose le logo (PNG ou SVG), gardé dans la base."""

    logo_file = forms.FileField(
        label="Logo (PNG ou SVG)",
        required=False,
        help_text="500 Ko maximum. Un logo blanc sur fond transparent rend le mieux sur la couleur de l'émission.",
    )
    remove_logo = forms.BooleanField(label="Retirer le logo", required=False)

    class Meta:
        model = Program
        fields = "__all__"
        widgets = {"color": forms.TextInput(attrs={"type": "color", "style": "height:42px;width:96px;padding:2px"})}

    def clean_color(self):
        value = (self.cleaned_data.get("color") or "").strip().upper()
        if len(value) != 7 or not value.startswith("#"):
            raise forms.ValidationError("Couleur attendue au format #RRGGBB.")
        return value

    def clean_logo_file(self):
        f = self.cleaned_data.get("logo_file")
        if not f:
            return None
        if f.size > MAX_LOGO_BYTES:
            raise forms.ValidationError("Le logo dépasse 500 Ko. Réduisez-le avant de le déposer.")
        data = f.read()
        name = (f.name or "").lower()
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            mime = "image/png"
        elif name.endswith(".svg") or b"<svg" in data[:2048].lower():
            mime = "image/svg+xml"
            lowered = data.lower()
            if b"<script" in lowered or b"javascript:" in lowered:
                raise forms.ValidationError("Ce SVG contient du code : exportez-le à nouveau sans script.")
        else:
            raise forms.ValidationError("Seuls les fichiers PNG et SVG sont acceptés.")
        return (data, mime)

    def save(self, commit=True):
        program = super().save(commit=False)
        upload = self.cleaned_data.get("logo_file")
        if upload:
            program.logo, program.logo_mime = upload
        elif self.cleaned_data.get("remove_logo"):
            program.logo, program.logo_mime = None, ""
        if commit:
            program.save()
        return program


@admin.register(Program)
class ProgramAdmin(QuickActionsMixin, ModelAdmin):
    quick_toggles = ("active",)
    form = ProgramForm
    list_display = ["badge", "name", "rhythm_label", "channel", "monthly_theme", "quick_toggle__active", "order"]
    list_display_links = ["badge", "name"]
    list_editable = ["order"]
    list_filter = ["active", "rhythm"]
    search_fields = ["name", "code"]
    readonly_fields = ["logo_preview"]
    fieldsets = (
        ("Émission", {"fields": ("name", "short_name", "code", "channel", "active", "order")}),
        ("Diffusion", {"fields": ("rhythm", "weekday", "monthly_theme")}),
        ("Apparence", {"fields": ("color", "logo_preview", "logo_file", "remove_logo", "logo_tint_white", "logo_scale")}),
    )

    def get_readonly_fields(self, request, obj=None):
        # Le code ne change plus une fois l'émission créée : les diffusions s'y rattachent.
        return [*super().get_readonly_fields(request, obj), *(["code"] if obj else [])]

    @admin.display(description="")
    def badge(self, obj):
        return format_html(
            '<span style="display:inline-block;width:14px;height:14px;border-radius:50%;background:{}"></span>', obj.color
        )

    @admin.display(description="Rythme")
    def rhythm_label(self, obj):
        return "Lundi – Vendredi" if obj.rhythm == "week" else obj.get_weekday_display()

    @admin.display(description="Aperçu")
    def logo_preview(self, obj):
        if not obj or not obj.logo:
            return "Aucun logo : le nom de l'émission s'affiche à la place."
        data = base64.b64encode(bytes(obj.logo)).decode()
        tint = "filter:brightness(0) invert(1);" if obj.logo_tint_white else ""
        return format_html(
            '<div style="background:{};padding:16px 20px;border-radius:12px;display:inline-block">'
            '<img src="data:{};base64,{}" style="height:44px;max-width:260px;object-fit:contain;{}"></div>'
            '<div style="font-size:12px;opacity:.7;margin-top:6px">{} · {} Ko</div>',
            obj.color, obj.logo_mime, data, tint, LOGO_TYPES.get(obj.logo_mime, "?"), round(len(obj.logo) / 1024),
        )


# --- Planning ---


@admin.register(Speaker)
class SpeakerAdmin(ModelAdmin):
    list_display = ["name", "specialty", "email", "archived", "updated_at"]
    list_filter = ["archived"]
    search_fields = ["name", "specialty"]


class BroadcastTaskInline(TabularInline):
    model = BroadcastTask
    extra = 0
    fields = ["title", "assignee", "due_date", "done", "order"]


@admin.register(Broadcast)
class BroadcastAdmin(ModelAdmin):
    list_display = ["air_date", "program_name", "theme", "speaker", "status", "updated_by", "updated_at"]
    list_filter = ["program", "status"]
    search_fields = ["theme", "synopsis", "speaker__name"]
    date_hierarchy = "air_date"
    autocomplete_fields = ["speaker"]
    readonly_fields = ["updated_by", "created_at", "updated_at"]
    inlines = [BroadcastTaskInline]

    @admin.display(description="Émission", ordering="program")
    def program_name(self, obj):
        p = Program.objects.filter(code=obj.program).first()
        return p.name if p else obj.program


class ProductionTaskInline(TabularInline):
    model = ProductionTask
    extra = 0
    fields = ["title", "assignee", "due_date", "done", "order"]


@admin.register(Production)
class ProductionAdmin(ModelAdmin):
    list_display = ["release_date", "title", "format", "program_name", "status", "updated_by", "updated_at"]
    list_filter = ["format", "status", "program"]
    search_fields = ["title", "speaker", "synopsis", "notes"]
    date_hierarchy = "release_date"
    readonly_fields = ["series_id", "version", "created_by", "updated_by", "created_at", "updated_at"]
    inlines = [ProductionTaskInline]
    fieldsets = (
        (None, {"fields": ("title", "program", "format", "speaker", "status")}),
        ("Calendrier", {"fields": ("release_date", "filming_date", "editing_date", "time")}),
        ("Publication", {"fields": ("channels", "synopsis", "notes", "video_url", "folder_url")}),
        ("Direct et invités", {"fields": ("guests", "moderators", "sessions")}),
        ("Suivi", {"fields": ("series_id", "version", "created_by", "updated_by", "created_at", "updated_at")}),
    )

    @admin.display(description="Émission", ordering="program")
    def program_name(self, obj):
        if not obj.program:
            return "Autres contenus"
        p = Program.objects.filter(code=obj.program).first()
        return p.name if p else obj.program

    def save_model(self, request, obj, form, change):
        obj.updated_by = request.user
        if not change:
            obj.created_by = request.user
        else:
            obj.version += 1  # l'app saura que la fiche a changé
        super().save_model(request, obj, form, change)


class GuestInline(TabularInline):
    model = EventGuest
    extra = 0


class TaskInline(TabularInline):
    model = EventTask
    extra = 0
    fields = ["title", "assignee", "due_date", "status", "order"]


class SessionInline(TabularInline):
    model = LiveSession
    extra = 0
    fields = ["title", "start_time", "end_time", "speakers", "moderators", "order"]


@admin.register(Event)
class EventAdmin(ModelAdmin):
    list_display = ["start_date", "title", "kind", "status", "created_by", "updated_at"]
    list_filter = ["kind", "status"]
    search_fields = ["title", "location", "notes", "objectives"]
    date_hierarchy = "start_date"
    filter_horizontal = ["speakers", "users", "departments", "moderators"]
    raw_id_fields = ["parent"]
    readonly_fields = ["created_by", "updated_by", "created_at", "updated_at"]
    inlines = [GuestInline, TaskInline, SessionInline]


@admin.register(TaskTemplate)
class TaskTemplateAdmin(ModelAdmin):
    list_display = ["title", "kind", "days_offset", "order"]
    list_editable = ["days_offset", "order"]
    list_filter = ["kind"]


@admin.register(MonthlyTheme)
class MonthlyThemeAdmin(ModelAdmin):
    list_display = ["title", "program_name", "month", "year", "updated_by", "updated_at"]
    list_filter = ["year", "program"]
    search_fields = ["title", "description"]
    readonly_fields = ["updated_by", "created_at", "updated_at"]

    @admin.display(description="Émission", ordering="program")
    def program_name(self, obj):
        p = Program.objects.filter(code=obj.program).first()
        return p.name if p else obj.program


# --- Équipe ---


@admin.register(DeviceToken)
class DeviceTokenAdmin(ModelAdmin):
    """Les appareils connectés. Supprimer une ligne déconnecte cet appareil."""

    list_display = ("user", "device", "created_at", "last_used_at")
    list_filter = ("user",)
    search_fields = ("user__email", "user__first_name", "device")
    readonly_fields = ("user", "device", "created_at", "last_used_at")
    fields = readonly_fields

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(Department)
class DepartmentAdmin(ModelAdmin):
    list_display = ["name", "head_names", "member_count", "order"]
    list_editable = ["order"]
    search_fields = ["name"]
    filter_horizontal = ["members", "heads"]
    fields = ["name", "heads", "members", "order"]

    @admin.display(description="Membres")
    def member_count(self, obj):
        return obj.members.count()

    @admin.display(description="Responsables")
    def head_names(self, obj):
        return ", ".join(u.get_full_name() or u.email for u in obj.heads.all()) or "—"


# --- Droits : un choix simple, avec « Sur mesure » pour le détail ---

PROFILE_MEMBER, PROFILE_PLANNER, PROFILE_EVENTS = "member", "planner", "events"
PROFILE_CUSTOM, PROFILE_ADMIN = "custom", "admin"
PROFILES = [
    (PROFILE_MEMBER, "Membre : consulte le planning et coche ses propres tâches"),
    (PROFILE_PLANNER, "Planificateur : toutes les émissions, tous les événements et les orateurs"),
    (PROFILE_EVENTS, "Événements seulement : Live, Réunion, Mes vacances et Autre"),
    (PROFILE_CUSTOM, "Sur mesure : je choisis ce que la personne peut modifier"),
    (PROFILE_ADMIN, "Administrateur : tout, y compris cette administration"),
]
# Ce que chaque profil donne : (émissions, événements, orateurs)
PRESETS = {
    PROFILE_MEMBER: (ProgramAccess.NONE, False, False),
    PROFILE_PLANNER: (ProgramAccess.ALL, True, True),
    PROFILE_EVENTS: (ProgramAccess.NONE, True, False),
}


def profile_of(user):
    if is_planning_admin(user):
        return PROFILE_ADMIN
    rights = MemberRights.objects.filter(user=user).first()
    if rights is None:
        return PROFILE_MEMBER
    current = (rights.programs_access, rights.events, rights.speakers)
    for name, preset in PRESETS.items():
        if current == preset:
            return name
    return PROFILE_CUSTOM


class TeamMemberForm(SimpleUserChangeForm):
    """Fiche d'un membre : identité, ce qu'il peut faire, ses départements."""

    profile = forms.ChoiceField(
        label="Que peut faire cette personne ?", choices=PROFILES, widget=UnfoldAdminRadioSelectWidget,
        help_text="Tout le monde voit le planning. Les réunions ne sont visibles que par les personnes concernées "
                  "et par ceux qui planifient.",
    )
    programs_access = forms.ChoiceField(
        label="Émissions qu'elle planifie", choices=ProgramAccess.choices, widget=UnfoldAdminRadioSelectWidget,
        required=False, help_text="Diffusions et thèmes du mois. « Toutes » inclut les émissions ajoutées plus tard.",
    )
    programs = forms.ModelMultipleChoiceField(
        label="Lesquelles", queryset=Program.objects.filter(active=True), required=False,
        widget=UnfoldAdminCheckboxSelectMultipleWidget,
    )
    events_right = forms.BooleanField(
        label="Créer et modifier tous les événements", required=False, widget=UnfoldBooleanSwitchWidget,
        help_text="Live, Réunion, Mes vacances et Autre.",
    )
    speakers_right = forms.BooleanField(
        label="Ajouter et modifier les orateurs", required=False, widget=UnfoldBooleanSwitchWidget,
    )
    productions_right = forms.BooleanField(
        label="Gérer les productions", required=False, widget=UnfoldBooleanSwitchWidget,
        help_text="Équipe production : créer et modifier les productions et leurs tâches. Tout le monde les "
                  "consulte ; seul un administrateur les supprime. Indépendant du choix ci-dessus.",
    )
    member_of = forms.ModelMultipleChoiceField(
        label="Membre des départements", queryset=Department.objects.all(), required=False,
        widget=UnfoldAdminCheckboxSelectMultipleWidget,
    )
    head_of = forms.ModelMultipleChoiceField(
        label="Responsable des départements", queryset=Department.objects.all(), required=False,
        widget=UnfoldAdminCheckboxSelectMultipleWidget,
        help_text="Un responsable crée les réunions de son département, même s'il n'est que « Membre ».",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        user = self.instance
        if not user.pk:
            return
        # « Administrateur » ne se donne pas ici : c'est le rôle « Admin » du site
        # (page Utilisateurs). On l'affiche seulement pour ceux qui l'ont déjà.
        if is_planning_admin(user):
            self.fields["profile"].choices = [
                (PROFILE_ADMIN, "Administrateur du site : tout. Se règle dans « Utilisateurs » (groupe Admin).")]
        else:
            self.fields["profile"].choices = [c for c in PROFILES if c[0] != PROFILE_ADMIN]
        self.fields["profile"].initial = profile_of(user)
        rights = MemberRights.objects.filter(user=user).first()
        self.fields["programs_access"].initial = rights.programs_access if rights else ProgramAccess.NONE
        self.fields["programs"].initial = list(rights.programs.all()) if rights else []
        self.fields["events_right"].initial = bool(rights and rights.events)
        self.fields["speakers_right"].initial = bool(rights and rights.speakers)
        if "productions_right" in self.fields:
            self.fields["productions_right"].initial = bool(rights and rights.productions)
        self.fields["member_of"].initial = list(user.departments.all())
        self.fields["head_of"].initial = list(user.headed_departments.all())

    def clean(self):
        data = super().clean()
        if data.get("profile") == PROFILE_CUSTOM and data.get("programs_access") == ProgramAccess.SOME \
                and not data.get("programs"):
            self.add_error("programs", "Cochez au moins une émission, ou choisissez « Aucune émission ».")
        return data


@admin.register(TeamMember)
class TeamMemberAdmin(AccountActiveToggleMixin, UserAdmin, ModelAdmin):
    """Membres de l'équipe : « Ajouter » crée un compte, « Changer le mot de passe » le réinitialise.

    Les comptes sont ceux du site. Cette page ne règle que ce que la personne peut faire
    dans l'app et ses départements : jamais l'accès à l'administration ni les groupes du
    site. Elle crée et modifie des comptes (mots de passe compris) : réservée aux
    administrateurs du site.
    """

    form = TeamMemberForm
    add_form = SimpleUserCreationForm
    change_password_form = SimplePasswordChangeForm
    list_display = ["email", "full_name", "access_summary", "department_names", "quick_toggle__is_active", "last_login"]
    ordering = ["email"]
    search_fields = ["email", "first_name", "last_name"]
    list_filter = ["is_active", "departments"]
    fieldsets = (
        ("Identité", {"fields": ("email", "first_name", "last_name", "username", "password_link")}),
        ("Droits dans l'app", {
            "fields": ("profile", "programs_access", "programs", "events_right", "speakers_right",
                       "productions_right"),
        }),
        ("Équipe", {"fields": ("member_of", "head_of")}),
        ("Compte", {"fields": ("is_active", "last_login", "date_joined")}),
    )
    readonly_fields = ["password_link", "last_login", "date_joined"]
    # « Sur mesure » affiche le détail ; les émissions à cocher n'apparaissent que pour « certaines ».
    conditional_fields = {
        "programs_access": "profile == 'custom'",
        "programs": "profile == 'custom' && programs_access == 'some'",
        "events_right": "profile == 'custom'",
        "speakers_right": "profile == 'custom'",
    }
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "description": "L'e-mail sert d'identifiant dans l'app. Mettez-le aussi comme nom d'utilisateur. "
                               "Vous choisirez ensuite ce que la personne peut faire.",
                "fields": ("username", "email", "first_name", "last_name", "password1", "password2"),
            },
        ),
    )

    def has_module_permission(self, request):
        return is_planning_admin(request.user)

    def has_view_permission(self, request, obj=None):
        return is_planning_admin(request.user)

    def has_add_permission(self, request):
        return is_planning_admin(request.user)

    def has_change_permission(self, request, obj=None):
        return is_planning_admin(request.user)

    def has_delete_permission(self, request, obj=None):
        return False  # un compte se supprime dans « Utilisateurs », pas depuis le planning

    def save_model(self, request, obj, form, change):
        profile = form.cleaned_data.get("profile") if change else None
        super().save_model(request, obj, form, change)
        if profile is None or profile == PROFILE_ADMIN:
            return
        rights, _ = MemberRights.objects.get_or_create(user=obj)
        rights.productions = form.cleaned_data.get("productions_right", False)
        if profile in PRESETS:
            rights.programs_access, rights.events, rights.speakers = PRESETS[profile]
            rights.save()
            rights.programs.clear()
        elif profile == PROFILE_CUSTOM:
            rights.programs_access = form.cleaned_data.get("programs_access") or ProgramAccess.NONE
            rights.events = form.cleaned_data.get("events_right", False)
            rights.speakers = form.cleaned_data.get("speakers_right", False)
            rights.save()
            rights.programs.set(
                form.cleaned_data.get("programs") or [] if rights.programs_access == ProgramAccess.SOME else []
            )

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        if change:
            user = form.instance
            user.departments.set(form.cleaned_data.get("member_of") or [])
            user.headed_departments.set(form.cleaned_data.get("head_of") or [])

    @admin.display(description="Mot de passe")
    def password_link(self, obj):
        if not obj or not obj.pk:
            return "—"
        return format_html(
            '<a href="../password/" class="text-primary-600 font-medium">Changer le mot de passe</a>'
            '<div class="text-xs opacity-70 mt-1">Le mot de passe actuel n’est jamais visible.</div>'
        )

    @admin.display(description="Nom", ordering="first_name")
    def full_name(self, obj):
        return obj.get_full_name() or "—"

    @admin.display(description="Droits")
    def access_summary(self, obj):
        profile = profile_of(obj)
        if profile == PROFILE_ADMIN:
            return "Administrateur"
        if profile == PROFILE_MEMBER:
            text = "Membre"
        elif profile == PROFILE_PLANNER:
            text = "Planificateur"
        elif profile == PROFILE_EVENTS:
            text = "Événements"
        else:
            rights = MemberRights.objects.get(user=obj)
            parts = []
            if rights.programs_access == ProgramAccess.ALL:
                parts.append("toutes les émissions")
            elif rights.programs_access == ProgramAccess.SOME:
                parts.append(", ".join(p.short_name or p.name for p in rights.programs.all()))
            if rights.events:
                parts.append("événements")
            if rights.speakers:
                parts.append("orateurs")
            text = "Sur mesure : " + (" · ".join(parts) or "rien")
        if MemberRights.objects.filter(user=obj, productions=True).exists():
            text += " · productions"
        heads = list(obj.headed_departments.values_list("name", flat=True))
        if heads:
            text += f" · responsable {', '.join(heads)}"
        return text

    @admin.display(description="Départements")
    def department_names(self, obj):
        return ", ".join(d.name for d in obj.departments.all()) or "—"


# --- Historique (lecture seule) ---


@admin.register(Activity)
class ActivityAdmin(ModelAdmin):
    list_display = ["created_at", "user_name", "action", "kind", "label", "change_summary"]
    list_filter = ["action", "kind", "user"]
    search_fields = ["label", "user_name"]
    date_hierarchy = "created_at"
    list_per_page = 50

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description="Changements")
    def change_summary(self, obj):
        if not obj.changes:
            return "—"
        shown = obj.changes[:6]
        return format_html(
            "<br>".join(["{}"] * len(shown)),
            *[f"{c['field']} : {c['old'] or '∅'} → {c['new'] or '∅'}" for c in shown],
        )



# --- Rappels par e-mail ---


@admin.register(ReminderSettings)
class ReminderSettingsAdmin(ModelAdmin):
    """Une seule fiche : l'heure d'envoi et l'interrupteur général."""

    fields = ["enabled", "send_hour"]

    def has_add_permission(self, request):
        return not ReminderSettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        from django.shortcuts import redirect

        return redirect("admin:planning_remindersettings_change", ReminderSettings.get().pk)


@admin.register(ReminderRule)
class ReminderRuleAdmin(QuickActionsMixin, ModelAdmin):
    quick_toggles = ("active",)
    list_display = ["target", "days_before", "when", "quick_toggle__active"]
    list_display_links = ["target"]
    list_editable = ["days_before"]
    fields = ["target", "days_before", "active", "order"]

    @admin.display(description="Envoyé")
    def when(self, obj):
        conf = ReminderSettings.get()
        if not conf.enabled:
            return f"{obj.when_label} · rappels désactivés"
        return f"{obj.when_label}, à {conf.send_hour:02d}:00"


@admin.register(EmailTemplate)
class EmailTemplateAdmin(ModelAdmin):
    list_display = ["key", "subject", "updated_at"]
    fields = ["key", "variables", "subject", "body", "preview"]
    readonly_fields = ["key", "variables", "preview"]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        field = super().formfield_for_dbfield(db_field, request, **kwargs)
        if db_field.name == "body":
            field.widget.attrs["rows"] = 12
        return field

    @admin.display(description="Variables")
    def variables(self, obj):
        from .reminders import VARIABLES

        chips = "".join(
            format_html(
                '<code style="display:inline-block;margin:0 6px 6px 0;padding:2px 8px;border-radius:6px;'
                'background:rgba(61,83,234,.08);color:#3D53EA">{{{}}}</code>', v)
            for v in VARIABLES.get(obj.key, [])
        )
        return format_html(
            '{}<div style="font-size:12px;opacity:.7;margin-top:4px">Écrivez-les avec les accolades : elles sont '
            "remplacées à l'envoi. Les détails (date, lieu, lien…) s'ajoutent tout seuls sous le message.</div>",
            mark_safe(chips),
        )

    @admin.display(description="Aperçu")
    def preview(self, obj):
        from .reminders import example_html

        from django.conf import settings
        from django.templatetags.static import static

        subject, html = example_html(obj.key)
        # Dans l'aperçu, l'icône vient de ce serveur (l'adresse publique sert aux vrais e-mails).
        html = html.replace(f"{settings.PUBLIC_URL.rstrip('/')}/static/ltl/email-icon.png", static("ltl/email-icon.png"))
        return format_html(
            '<div style="font-size:13px;margin-bottom:8px"><strong>Objet :</strong> {}</div>'
            '<iframe srcdoc="{}" style="width:100%;max-width:640px;height:620px;border:1px solid #E2E8F0;'
            'border-radius:12px;background:#F1F5F9"></iframe>'
            '<div style="font-size:12px;opacity:.7;margin-top:6px">Exemple avec des données fictives. '
            "« Enregistrer et continuer » met l'aperçu à jour.</div>",
            subject, html,
        )


@admin.register(SentReminder)
class SentReminderAdmin(ModelAdmin):
    list_display = ["sent_at", "label", "name", "email", "how", "ok"]
    list_filter = ["kind", "ok"]
    search_fields = ["label", "name", "email"]
    date_hierarchy = "sent_at"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    @admin.display(description="Comment")
    def how(self, obj):
        if obj.sent_by_id:
            return f"À la main · {obj.sent_by.get_full_name() or obj.sent_by.email}"
        return f"Automatique · {obj.rule.when_label}" if obj.rule else "Automatique"
