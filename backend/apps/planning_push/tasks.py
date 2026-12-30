"""Envoi des notifications push de LTL Plan (Celery).

``push_new_notifications`` tourne toutes les 30 secondes (CELERY_BEAT_SCHEDULE) :
il relève les notifications de la cloche créées depuis son dernier passage et
les met en file vers les appareils du membre. ``send_plan_push`` envoie une
notification à un appareil.
"""

from __future__ import annotations

import json
import logging
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from pywebpush import WebPushException, webpush

from .models import PlanPushSubscription, PushCursor

log = logging.getLogger(__name__)

# Une notification plus vieille n'est pas poussée (Celery arrêté longtemps, etc.) :
# elle reste dans la cloche de l'app.
MAX_AGE = timedelta(minutes=30)
TTL = 60 * 60 * 4  # le service de push garde le message 4 h si l'appareil est éteint


def notification_payload(n):
    """Ce que reçoit le service worker de l'app (JSON)."""
    return {
        "title": "LTL Plan",
        "body": n.text,
        "url": "/",
        "tag": f"ltlplan-{n.pk}",
        "notification_id": n.pk,
        "event_id": str(n.event_id) if n.event_id else None,
        "broadcast_id": str(n.broadcast_id) if n.broadcast_id else None,
        "task_id": str(n.task_id) if n.task_id else None,
        "production_id": str(n.production_id) if n.production_id else None,
    }


@shared_task(ignore_result=True)
def push_new_notifications():
    from apps.planning.models import Notification

    with transaction.atomic():
        cursor, created = PushCursor.objects.select_for_update().get_or_create(pk=1)
        if created:
            # Premier passage : on part de maintenant, sans pousser tout l'historique.
            cursor.last_notification_id = Notification.objects.aggregate(m=Max("pk"))["m"] or 0
            cursor.save()
            return "start"
        new = list(Notification.objects.filter(pk__gt=cursor.last_notification_id).order_by("pk")[:500])
        if not new:
            return "none"
        cursor.last_notification_id = new[-1].pk
        cursor.updated_at = timezone.now()
        cursor.save()

    oldest = timezone.now() - MAX_AGE
    queued = 0
    for n in new:
        if n.read or n.created_at < oldest:
            continue
        payload = notification_payload(n)
        for sub_id in PlanPushSubscription.objects.filter(user_id=n.user_id, is_active=True) \
                .values_list("pk", flat=True):
            send_plan_push.delay(sub_id, payload)
            queued += 1
    return f"queued:{queued}"


@shared_task(bind=True, ignore_result=True, max_retries=3)
def send_plan_push(self, subscription_id, payload):
    from apps.planning.models import Notification

    sub = PlanPushSubscription.objects.filter(pk=subscription_id, is_active=True).first()
    if not sub:
        return "skipped:inactive"
    if not settings.VAPID_PRIVATE_KEY:
        log.error("VAPID_PRIVATE_KEY manquante : notification push de LTL Plan impossible")
        return "skipped:no-vapid-key"
    nid = payload.get("notification_id")
    if nid and Notification.objects.filter(pk=nid, read=True).exists():
        return "skipped:read"  # déjà vue dans l'app entre-temps

    try:
        webpush(
            subscription_info=sub.to_web_push_dict(),
            data=json.dumps(payload, ensure_ascii=False),
            vapid_private_key=settings.VAPID_PRIVATE_KEY,
            vapid_claims={"sub": f"mailto:{settings.VAPID_EMAIL}"},
            ttl=TTL,
            timeout=10,
        )
    except WebPushException as e:
        code = e.response.status_code if e.response is not None else 0
        if code in (404, 410):  # abonnement supprimé par le navigateur
            PlanPushSubscription.objects.filter(pk=sub.pk).update(is_active=False)
            return f"dead:{code}"
        PlanPushSubscription.objects.filter(pk=sub.pk).update(failed_count=sub.failed_count + 1)
        if code == 0 or code >= 500:
            raise self.retry(countdown=60 * 2 ** self.request.retries)
        log.warning("Notification push LTL Plan refusée (%s) pour l'appareil %s", code, sub.pk)
        return f"refused:{code}"
    except Exception as e:  # réseau
        raise self.retry(exc=e, countdown=60 * 2 ** self.request.retries)

    PlanPushSubscription.objects.filter(pk=sub.pk).update(last_success_at=timezone.now(), failed_count=0)
    return "delivered"
