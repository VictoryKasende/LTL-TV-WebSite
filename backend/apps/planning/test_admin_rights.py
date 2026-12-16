from django.contrib.auth import get_user_model
from django.test import TestCase

from .models import Department, MemberRights, Program

User = get_user_model()


class AdminRightsScreenTests(TestCase):
    """L'écran « Droits » de l'admin enregistre bien ce qu'on choisit."""

    def setUp(self):
        self.boss = User.objects.create_superuser("boss@ltltv.com", "boss@ltltv.com", "motdepasse-2")
        self.client.force_login(self.boss)
        self.rita = User.objects.create_user("rita@ltltv.com", "rita@ltltv.com", "motdepasse-9", first_name="Rita")
        self.tech = Department.objects.create(name="Technique")

    def _post(self, **fields):
        url = f"/admin/planning/teammember/{self.rita.pk}/change/"
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        data = {"email": "rita@ltltv.com", "username": "rita@ltltv.com", "first_name": "Rita", "last_name": "",
                "is_active": "on", "programs_access": "none", **fields}
        return self.client.post(url, data)

    def test_page_shows_rights_section(self):
        html = self.client.get(f"/admin/planning/teammember/{self.rita.pk}/change/").content.decode()
        self.assertIn("Que peut faire cette personne", html)
        self.assertIn("Sur mesure", html)
        self.assertIn("Responsable des départements", html)

    def test_custom_rights_and_head(self):
        raf = Program.objects.get(code="rafraichissement")
        r = self._post(profile="custom", programs_access="some", programs=[raf.pk], speakers_right="on",
                       member_of=[self.tech.pk], head_of=[self.tech.pk])
        self.assertEqual(r.status_code, 302, r.content.decode()[:3000])
        rights = MemberRights.objects.get(user=self.rita)
        self.assertEqual((rights.programs_access, rights.events, rights.speakers), ("some", False, True))
        self.assertEqual([p.code for p in rights.programs.all()], ["rafraichissement"])
        self.assertTrue(self.tech.heads.filter(pk=self.rita.pk).exists())
        self.assertTrue(self.tech.members.filter(pk=self.rita.pk).exists())
        listing = self.client.get("/admin/planning/teammember/").content.decode()
        self.assertIn("Sur mesure : Rafraîchissement · orateurs · responsable Technique", listing)

    def test_presets_and_admin(self):
        self._post(profile="planner")
        rights = MemberRights.objects.get(user=self.rita)
        self.assertEqual((rights.programs_access, rights.events, rights.speakers), ("all", True, True))
        # ltltv.com : « Administrateur » est le rôle Admin du site, il ne se donne pas ici…
        r = self._post(profile="admin")
        self.assertEqual(r.status_code, 200)
        self.rita.refresh_from_db()
        self.assertFalse(self.rita.is_superuser or self.rita.is_staff)
        # … et les droits dans l'app ne touchent jamais à l'accès à l'admin du site
        # (un rédacteur du site reste rédacteur).
        self.rita.is_staff = True
        self.rita.save()
        self._post(profile="member")
        self.rita.refresh_from_db()
        self.assertTrue(self.rita.is_staff)
        self.assertEqual(MemberRights.objects.get(user=self.rita).programs_access, "none")

    def test_site_admin_is_admin_in_the_app(self):
        from django.contrib.auth.models import Group
        from apps.common.permissions import GROUP_ADMIN
        from .rights import Rights
        self.assertFalse(Rights(self.rita).is_admin)
        self.rita.is_staff = True  # rédacteur du site : pas administrateur de l'app
        self.rita.save()
        self.assertFalse(Rights(self.rita).is_admin)
        self.rita.groups.add(Group.objects.get_or_create(name=GROUP_ADMIN)[0])
        self.rita = User.objects.get(pk=self.rita.pk)
        self.assertTrue(Rights(self.rita).is_admin)
        self.assertIn("Administrateur du site", self.client.get(
            f"/admin/planning/teammember/{self.rita.pk}/change/").content.decode())

    def test_members_page_is_for_site_admins_only(self):
        editor = User.objects.create_user("ed@ltltv.com", "ed@ltltv.com", "motdepasse-9", is_staff=True)
        self.client.force_login(editor)
        self.assertNotEqual(self.client.get("/admin/planning/teammember/").status_code, 200)

    def test_some_programs_needs_one_ticked(self):
        r = self._post(profile="custom", programs_access="some")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Cochez au moins une émission", r.content.decode())

    def test_history_page_opens(self):
        self.assertEqual(self.client.get("/admin/planning/activity/").status_code, 200)
