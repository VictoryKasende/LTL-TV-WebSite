from django.apps import AppConfig


class ProgrammesConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.programmes'
    verbose_name = 'Programmes TV'

    def ready(self):
        from . import signals  # noqa: F401
