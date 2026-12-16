"""Connexions par appareil, adresses d'agenda."""

from datetime import timedelta

from django.utils import timezone
from rest_framework.test import APIClient

from .models import CalendarToken, DeviceToken
from .tests import User, _SignedIn


def _client(key):
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f"Bearer {key}")
    return c


class DeviceTokenTests(_SignedIn):
    def _login(self):
        r = APIClient().post("/v1/auth/login", {"email": "ana@ltltv.com", "password": "motdepasse-1"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()["token"]

    def test_each_login_is_its_own_device(self):
        phone, mac = self._login(), self._login()
        self.assertNotEqual(phone, mac)
        # Se déconnecter du téléphone ne déconnecte pas le Mac.
        self.assertEqual(_client(phone).post("/v1/auth/logout").status_code, 204)
        self.assertEqual(_client(phone).get("/v1/auth/me").status_code, 401)
        self.assertEqual(_client(mac).get("/v1/auth/me").status_code, 200)

    def test_only_a_fingerprint_is_stored(self):
        key = self._login()
        self.assertFalse(DeviceToken.objects.filter(digest=key).exists())
        self.assertTrue(DeviceToken.objects.filter(digest=DeviceToken.hash(key)).exists())

    def test_unused_for_90_days_expires(self):
        old = timezone.now() - timedelta(days=DeviceToken.IDLE_LIFETIME_DAYS + 1)
        DeviceToken.objects.filter(user=self.user).update(last_used_at=old)
        self.assertEqual(self.client.get("/v1/auth/me").status_code, 401)
        self.assertFalse(DeviceToken.objects.filter(user=self.user).exists())

    def test_use_keeps_it_alive(self):
        old = timezone.now() - timedelta(days=30)
        DeviceToken.objects.filter(user=self.user).update(last_used_at=old)
        self.assertEqual(self.client.get("/v1/auth/me").status_code, 200)
        self.assertGreater(DeviceToken.objects.get(user=self.user).last_used_at, old)

    def test_deactivated_member_is_refused(self):
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        self.assertEqual(self.client.get("/v1/auth/me").status_code, 401)

    def test_password_change_signs_out_other_devices(self):
        other = self._login()
        r = self.client.post("/v1/auth/change-password",
                             {"current_password": "motdepasse-1", "new_password": "un-nouveau-mot-2"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(_client(other).get("/v1/auth/me").status_code, 401)
        self.assertEqual(_client(r.json()["token"]).get("/v1/auth/me").status_code, 200)


class CalendarLinkTests(_SignedIn):
    def test_reset_gives_a_new_address_and_kills_the_old(self):
        old = self.client.get("/v1/auth/calendar").json()["feed_url"]
        token = CalendarToken.objects.get(user=self.user).token
        self.assertEqual(APIClient().get(f"/calendar/{token}.ics").status_code, 200)
        new = self.client.post("/v1/auth/calendar/reset").json()["feed_url"]
        self.assertNotEqual(old, new)
        self.assertEqual(APIClient().get(f"/calendar/{token}.ics").status_code, 404)

    def test_deactivated_member_calendar_stops(self):
        self.client.get("/v1/auth/calendar")
        token = CalendarToken.objects.get(user=self.user).token
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        self.assertEqual(APIClient().get(f"/calendar/{token}.ics").status_code, 404)

