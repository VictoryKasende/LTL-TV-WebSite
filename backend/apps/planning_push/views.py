"""/v1/push/… : activer les notifications push de LTL Plan sur un navigateur.

Même connexion (jeton Bearer), mêmes formats d'erreur que le reste de /v1.
"""

from django.conf import settings
from rest_framework import status
from rest_framework.response import Response

from apps.planning.api import api_view
from apps.planning.exceptions import ApiError

from .models import PlanPushSubscription
from .tasks import send_plan_push


def _require_push():
    if not (settings.VAPID_PUBLIC_KEY and settings.VAPID_PRIVATE_KEY):
        raise ApiError("Les notifications push ne sont pas activées sur le serveur.",
                       code="push_disabled", status_code=status.HTTP_503_SERVICE_UNAVAILABLE)


def _endpoint(request):
    data = request.data if isinstance(request.data, dict) else {}
    endpoint = str(data.get("endpoint") or "").strip()
    if not endpoint.startswith("https://") or len(endpoint) > 500:
        raise ApiError("« endpoint » manque ou n'est pas une adresse https valide.", code="invalid_subscription")
    return endpoint, data


@api_view(["GET"])
def key(request):
    """La clé publique à passer à pushManager.subscribe (applicationServerKey)."""
    _require_push()
    return Response({"public_key": settings.VAPID_PUBLIC_KEY})


@api_view(["POST"])
def subscribe(request):
    """Enregistre (ou réenregistre) l'abonnement de ce navigateur pour le membre connecté."""
    _require_push()
    endpoint, data = _endpoint(request)
    keys = data.get("keys") if isinstance(data.get("keys"), dict) else {}
    p256dh, auth = str(keys.get("p256dh") or "").strip(), str(keys.get("auth") or "").strip()
    if not p256dh or not auth:
        raise ApiError("« keys.p256dh » et « keys.auth » sont requis.", code="invalid_subscription")
    _, created = PlanPushSubscription.objects.update_or_create(
        endpoint=endpoint,
        defaults={
            "user": request.user,
            "p256dh_key": p256dh[:255],
            "auth_key": auth[:255],
            "user_agent": (request.META.get("HTTP_USER_AGENT") or "")[:280],
            "is_active": True,
            "failed_count": 0,
        },
    )
    return Response({"ok": True}, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


@api_view(["POST"])
def unsubscribe(request):
    """Coupe les notifications sur ce navigateur (à appeler aussi à la déconnexion)."""
    endpoint, _ = _endpoint(request)
    PlanPushSubscription.objects.filter(endpoint=endpoint, user=request.user).update(is_active=False)
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(["POST"])
def test(request):
    """Envoie une notification d'essai à tous les appareils du membre connecté."""
    _require_push()
    ids = list(PlanPushSubscription.objects.filter(user=request.user, is_active=True).values_list("pk", flat=True))
    for pk in ids:
        send_plan_push.delay(pk, {"title": "LTL Plan", "body": "Les notifications fonctionnent sur cet appareil.",
                                  "url": "/", "tag": "ltlplan-test"})
    return Response({"devices": len(ids)})
