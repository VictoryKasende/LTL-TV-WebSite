from datetime import timedelta

from django.utils import timezone
from rest_framework import exceptions
from rest_framework.authentication import BaseAuthentication, get_authorization_header

from .models import DeviceToken


class BearerTokenAuthentication(BaseAuthentication):
    """Lit la clé dans « Authorization: Bearer … ».

    Une clé par appareil ; elle expire après 90 jours sans utilisation. Une clé refusée
    renvoie 401, et l'app ramène alors à l'écran de connexion.
    """

    keyword = "Bearer"
    # On note l'utilisation au plus une fois par heure (pas d'écriture à chaque requête).
    TOUCH_EVERY = timedelta(hours=1)

    def authenticate(self, request):
        parts = get_authorization_header(request).split()
        if not parts or parts[0].lower() != self.keyword.lower().encode():
            return None
        if len(parts) != 2:
            raise exceptions.AuthenticationFailed("En-tête d'autorisation invalide.")
        try:
            key = parts[1].decode()
        except UnicodeError:
            raise exceptions.AuthenticationFailed("En-tête d'autorisation invalide.")

        token = DeviceToken.objects.select_related("user").filter(digest=DeviceToken.hash(key)).first()
        if token is None:
            raise exceptions.AuthenticationFailed("Session expirée. Reconnectez-vous.")
        now = timezone.now()
        if now - token.last_used_at > timedelta(days=DeviceToken.IDLE_LIFETIME_DAYS):
            token.delete()
            raise exceptions.AuthenticationFailed("Session expirée. Reconnectez-vous.")
        if not token.user.is_active:
            raise exceptions.AuthenticationFailed("Ce compte est désactivé.")
        if now - token.last_used_at > self.TOUCH_EVERY:
            DeviceToken.objects.filter(pk=token.pk).update(last_used_at=now)
        return token.user, token

    def authenticate_header(self, request):
        return self.keyword
