"""Qui peut faire quoi. Toutes les vérifications de droits passent par ici.

- Administrateur (accès à l'admin) : tout.
- Émissions : aucune, toutes, ou seulement certaines (diffusions et thèmes du mois de ces émissions).
- Événements : créer et modifier tous les événements (Live, Réunion, Mes vacances, Autre).
- Orateurs : ajouter et modifier les orateurs.
- Productions : créer et modifier les productions et leurs tâches (équipe production).
  Tout le monde les consulte ; seul un administrateur les supprime.
- Responsable de département : créer les réunions de son département et modifier celles qu'il a créées.
- Sans droit : consulter, et cocher ses propres tâches.

Les planificateurs (au moins un droit) voient toutes les réunions ; les autres membres
ne voient que celles qui les concernent.
"""

from django.db.models import Q

from apps.common.permissions import is_full_site_admin

from .models import Event, EventKind, MemberRights, ProgramAccess


def is_planning_admin(user) -> bool:
    """Administrator of the app: everything, everywhere.

    On the reference server that was anyone with admin access (``is_staff``).
    On ltltv.com ``is_staff`` also covers the website's editors and
    moderators, so it's the site's own top role instead: a superuser or a
    member of the « Admin » group. Everyone else gets their rights from
    « Membres et droits » (``MemberRights``)."""
    return bool(user and user.is_authenticated and is_full_site_admin(user))


class Rights:
    def __init__(self, user):
        self.user = user
        self.is_admin = is_planning_admin(user)
        record = None
        if user and user.is_authenticated and not self.is_admin:
            record = MemberRights.objects.filter(user=user).prefetch_related("programs").first()
        if self.is_admin:
            self.programs_access = ProgramAccess.ALL
            self.program_codes = set()
            self.events = self.speakers = self.productions = True
        elif record:
            self.programs_access = record.programs_access
            self.program_codes = {p.code for p in record.programs.all()}
            self.events, self.speakers = record.events, record.speakers
            self.productions = record.productions
        else:
            self.programs_access, self.program_codes = ProgramAccess.NONE, set()
            self.events = self.speakers = self.productions = False
        self.headed_department_ids = (
            set(user.headed_departments.values_list("pk", flat=True)) if user and user.is_authenticated else set()
        )

    # --- Émissions ---

    def can_edit_program(self, code):
        if self.programs_access == ProgramAccess.ALL:
            return True
        return self.programs_access == ProgramAccess.SOME and code in self.program_codes

    @property
    def has_program_rights(self):
        return self.programs_access == ProgramAccess.ALL or (
            self.programs_access == ProgramAccess.SOME and bool(self.program_codes)
        )

    # --- Profil ---

    @property
    def is_planner(self):
        """Au moins un droit de planification : voit toutes les réunions et l'historique complet."""
        return self.is_admin or self.events or self.speakers or self.has_program_rights

    @property
    def is_head(self):
        return bool(self.headed_department_ids)

    # --- Événements ---

    def can_see_event(self, event):
        if event.kind != EventKind.MEETING or self.is_planner:
            return True
        return concerns(event, self.user)

    def visible_events(self, qs):
        if self.is_planner:
            return qs
        u = self.user
        mine = (
            Q(everyone=True) | Q(users=u) | Q(departments__members=u) | Q(host=u) | Q(created_by=u)
            | Q(tasks__assignee=u) | Q(moderators=u) | Q(sessions__moderators=u)
        )
        return qs.filter(~Q(kind=EventKind.MEETING) | mine).distinct()

    def can_edit_event(self, event):
        """Modifier ou supprimer un événement existant."""
        if self.events:
            return True
        # Un responsable modifie les réunions qu'il a créées.
        return self.is_head and event.kind == EventKind.MEETING and event.created_by_id == self.user.pk

    def head_can_save(self, data):
        """Un responsable peut enregistrer une réunion de ses départements (sans « toute l'équipe »)."""
        if not self.is_head or data.get("kind") != EventKind.MEETING or data.get("everyone"):
            return False
        departments = {d.pk for d in data.get("departments", [])}
        return departments <= self.headed_department_ids

    # --- Sérialisation pour l'app ---

    def as_dict(self):
        return {
            "admin": self.is_admin,
            "programs": "all" if self.programs_access == ProgramAccess.ALL
            else sorted(self.program_codes) if self.programs_access == ProgramAccess.SOME else [],
            "events": self.events,
            "speakers": self.speakers,
            "productions": self.productions,
            "head_of": sorted(self.headed_department_ids),
            "planner": self.is_planner,
        }


def concerns(event, user):
    """La personne est concernée par l'événement (invitée, son département, l'anime, l'a créé, a une tâche)."""
    if event.everyone or event.created_by_id == user.pk or event.host_id == user.pk:
        return True
    if event.users.filter(pk=user.pk).exists():
        return True
    if event.departments.filter(members=user).exists():
        return True
    if event.moderators.filter(pk=user.pk).exists() or event.sessions.filter(moderators=user).exists():
        return True
    return event.tasks.filter(assignee=user).exists()


def visible_meeting_ids_for(user):
    """Identifiants des réunions visibles (pour filtrer l'historique)."""
    return set(Rights(user).visible_events(Event.all_objects.filter(kind=EventKind.MEETING)).values_list("pk", flat=True))
