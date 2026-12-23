from django.apps import AppConfig


class PlanningPushConfig(AppConfig):
    """Notifications push de LTL Plan (ajout propre à ltltv.com).

    Chaque notification de la cloche de l'app part aussi en notification push
    vers les navigateurs où le membre l'a activée (site plan.ltltv.com, iPhone
    avec le site sur l'écran d'accueil). Rien n'est changé dans apps.planning :
    une tâche Celery relève les nouvelles notifications de la cloche.
    """

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.planning_push"
    label = "planning_push"
    verbose_name = "LTL Plan — notifications push"
