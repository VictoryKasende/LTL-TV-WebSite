"""Celery tasks for Web Push delivery.

- ``send_push_to_subscription`` is atomic per subscription. On 410/404
  the endpoint is marked dead. On 5xx it retries with exponential backoff.
- ``send_campaign`` fans out ``send_push_to_subscription`` for every
  eligible subscriber.
"""
from __future__ import annotations

import json
from datetime import timedelta
import logging

from celery import shared_task
from django.conf import settings
from django.db.models import F
from django.utils import timezone
from pywebpush import WebPushException, webpush

logger = logging.getLogger(__name__)

# Statuses a campaign can be sent from (admin "Envoyer maintenant", API, sweep).
SENDABLE = ('draft', 'scheduled', 'failed')
# A due campaign older than this is not sent automatically any more.
MISSED_AFTER = timedelta(hours=24)
# Leaves the immediate dispatch time to run before the sweep steps in.
IMMEDIATE_GRACE = timedelta(minutes=2)


@shared_task(
    bind=True,
    autoretry_for=(Exception,),
    retry_kwargs={'max_retries': 3},
    retry_backoff=True,
    retry_jitter=True,
)
def send_push_to_subscription(self, subscription_id: int, payload: dict,
                              campaign_id: int | None = None) -> str:
    """Send one push. Returns a short status string for logging."""
    from .models import PushCampaign, PushSubscription

    try:
        sub = PushSubscription.objects.get(pk=subscription_id, is_active=True)
    except PushSubscription.DoesNotExist:
        return 'skipped:inactive-or-missing'

    if not settings.VAPID_PRIVATE_KEY:
        logger.error('VAPID_PRIVATE_KEY not configured — cannot send push')
        return 'skipped:no-vapid-key'

    try:
        webpush(
            subscription_info=sub.to_web_push_dict(),
            data=json.dumps(payload),
            vapid_private_key=settings.VAPID_PRIVATE_KEY,
            vapid_claims={'sub': f'mailto:{settings.VAPID_EMAIL}'},
            # pywebpush defaults to ttl=0, which WNS (Windows/Edge push) rejects
            # with "Ttl value conflicts with X-WNS-Cache-Policy" — give it a real TTL.
            ttl=60 * 60 * 4,
            timeout=10,
        )
    except WebPushException as e:
        status_code = e.response.status_code if e.response is not None else 0
        if status_code in (404, 410):
            # Endpoint permanently gone (user revoked, browser cleared).
            sub.mark_dead(status_code)
            if campaign_id:
                PushCampaign.objects.filter(pk=campaign_id).update(
                    failed_count=F('failed_count') + 1,
                )
            return f'dead:{status_code}'
        if status_code >= 500:
            # Push service transient error — let autoretry handle it.
            sub.note_failure(status_code)
            raise
        # 400 / 401 / 403 — bad payload / auth — don't retry, don't kill sub.
        logger.warning('Push refused for sub %s: %s', sub.pk, status_code)
        sub.note_failure(status_code)
        if campaign_id:
            PushCampaign.objects.filter(pk=campaign_id).update(
                failed_count=F('failed_count') + 1,
            )
        return f'refused:{status_code}'
    else:
        sub.last_seen_at = timezone.now()
        sub.save(update_fields=['last_seen_at'])
        if campaign_id:
            PushCampaign.objects.filter(pk=campaign_id).update(
                delivered_count=F('delivered_count') + 1,
            )
        return 'delivered'


@shared_task
def send_campaign(campaign_id: int) -> str:
    """Dispatch a campaign to every eligible subscriber."""
    from .models import PushCampaign

    try:
        campaign = PushCampaign.objects.get(pk=campaign_id)
    except PushCampaign.DoesNotExist:
        return 'missing'

    # A campaign can be queued more than once (admin click, the minute sweep
    # below, broker redelivery): never send it twice, nor early.
    if campaign.status in {PushCampaign.Status.SENDING, PushCampaign.Status.SENT}:
        return 'already-sent'
    if campaign.scheduled_at and campaign.scheduled_at > timezone.now():
        return 'not-yet'  # dispatch_due_campaigns sends it when its time comes

    # Claim it atomically: of two workers racing here, only one sends.
    claimed = PushCampaign.objects.filter(pk=campaign.pk, status__in=SENDABLE).update(
        status=PushCampaign.Status.SENDING,
    )
    if not claimed:
        return 'already-sent'
    campaign.status = PushCampaign.Status.SENDING

    payload = campaign.to_payload()
    subs = campaign.get_target_subscriptions()
    target_ids = list(subs.values_list('pk', flat=True))
    campaign.target_count = len(target_ids)

    for sub_id in target_ids:
        send_push_to_subscription.delay(sub_id, payload, campaign.pk)

    campaign.status = PushCampaign.Status.SENT
    campaign.sent_at = timezone.now()
    campaign.save(update_fields=['status', 'sent_at', 'target_count'])
    return f'dispatched:{len(target_ids)}'


@shared_task
def dispatch_due_campaigns() -> str:
    """Every minute (Celery beat): send what should have gone out and hasn't.

    - a scheduled campaign whose time has come (content published for later,
      or a campaign composed and scheduled in the admin);
    - an automatic campaign (new article, episode, programme) whose
      immediate dispatch never ran — e.g. the queue was down at publish time.

    Older than ``MISSED_AFTER``, a campaign is left alone: a push for content
    published long ago would surprise subscribers. It can still be sent by
    hand from the admin ("Envoyer maintenant").
    """
    from django.db.models import Q

    from .models import PushCampaign

    now = timezone.now()
    # Battement de cœur : le tableau de bord de l'admin s'en sert pour dire
    # si la file d'envoi tourne (apps.dashboard.home.health).
    from django.core.cache import cache
    cache.set('ltl:heartbeat:beat', now, None)

    oldest = now - MISSED_AFTER
    due = PushCampaign.objects.filter(
        Q(status=PushCampaign.Status.SCHEDULED, scheduled_at__lte=now, scheduled_at__gte=oldest)
        | (Q(status=PushCampaign.Status.DRAFT, scheduled_at__isnull=True,
            created_at__lte=now - IMMEDIATE_GRACE, created_at__gte=oldest)
           & ~Q(trigger_type=PushCampaign.TriggerType.MANUAL)),
    )
    ids = list(due.values_list('pk', flat=True))
    for pk in ids:
        send_campaign.delay(pk)
    return f'due:{len(ids)}'
