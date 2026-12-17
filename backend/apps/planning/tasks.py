"""Envoi des e-mails d'événement par la file Celery (Redis) du site.

send_event_email (emails.py) met en file la liste des e-mails d'un événement. Chacun part
séparément : si l'un échoue (serveur d'envoi injoignable…), lui seul est retenté plus tard,
sans renvoyer les autres.
"""

from celery import shared_task

from . import emails

RETRY_DELAYS = [60, 300, 900, 3600, 3 * 3600]  # 1 min, 5 min, 15 min, 1 h, 3 h


@shared_task(ignore_result=True)
def send_event_emails(payloads):
    for payload in payloads:
        if not emails._send(payload):
            send_email.apply_async(args=(payload,), countdown=RETRY_DELAYS[0])


@shared_task(bind=True, ignore_result=True, max_retries=len(RETRY_DELAYS) - 1)
def send_email(self, payload):
    """Nouvel essai pour un seul e-mail. Après le dernier, l'échec reste dans les journaux."""
    if emails._send(payload):
        return
    attempt = self.request.retries + 1
    if attempt >= len(RETRY_DELAYS):
        emails.log.warning("E-mail abandonné après %d essais : « %s »", attempt + 1, payload.get("subject"))
        return
    raise self.retry(countdown=RETRY_DELAYS[attempt])
