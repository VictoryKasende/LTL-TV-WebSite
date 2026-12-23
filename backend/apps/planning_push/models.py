from django.conf import settings
from django.db import models
from django.utils import timezone


class PlanPushSubscription(models.Model):
    """Un navigateur où un membre a activé les notifications de LTL Plan."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name="plan_push_subscriptions", verbose_name="membre")
    endpoint = models.URLField("adresse d'envoi", max_length=500, unique=True)
    p256dh_key = models.CharField("clé p256dh", max_length=255)
    auth_key = models.CharField("clé auth", max_length=255)
    user_agent = models.CharField("navigateur", max_length=280, blank=True)
    is_active = models.BooleanField("actif", default=True, db_index=True)
    created_at = models.DateTimeField("activé le", auto_now_add=True)
    last_success_at = models.DateTimeField("dernier envoi réussi", null=True, blank=True)
    failed_count = models.PositiveIntegerField("échecs", default=0)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "appareil avec notifications"
        verbose_name_plural = "appareils avec notifications"

    def __str__(self):
        return f"{self.user} · {self.user_agent[:40] or self.endpoint[:40]}"

    def to_web_push_dict(self):
        return {"endpoint": self.endpoint, "keys": {"p256dh": self.p256dh_key, "auth": self.auth_key}}


class PushCursor(models.Model):
    """Une seule ligne : la dernière notification de la cloche déjà traitée."""

    last_notification_id = models.BigIntegerField(default=0)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "curseur des notifications push"
