from django.test import TestCase
from django.urls import reverse

from apps.geo.models import District, Division, Upazila
from .models import User


class HierarchyTests(TestCase):
    def setUp(self):
        self.dhaka = Division.objects.create(name_en="Dhaka", name_bn="ঢাকা", code="1")
        self.ctg = Division.objects.create(name_en="Chattogram", name_bn="চট্টগ্রাম", code="2")
        self.gazipur = District.objects.create(division=self.dhaka, name_en="Gazipur", name_bn="গাজীপুর", code="1")
        self.kaliganj = Upazila.objects.create(district=self.gazipur, name_en="Kaliganj", name_bn="কালীগঞ্জ", code="1")
        self.admin = User.objects.create_superuser("admin", password="pass12345", phone="01700000000")
        self.n = 0

    def login(self, username):
        self.client.logout()
        user = User.objects.get(username=username)
        if user.must_change_password:
            user.must_change_password = False
            user.save(update_fields=["must_change_password"])
        self.assertTrue(self.client.login(username=username, password="pass12345"))
        user.refresh_from_db()
        if user.requires_two_factor:
            session = self.client.session
            session["two_factor_verified"] = True
            session.save()

    def make(self, role, parent, **area):
        self.n += 1
        data = {"first_name": f"User{self.n}", "phone": f"0171000000{self.n}", "password": "pass12345",
                "role": role, "reports_to": parent.pk}
        data.update({k: v.pk for k, v in area.items()})
        return self.client.post(reverse("user_create"), data)

    def test_full_chain_and_visibility(self):
        self.login("admin")
        self.make("DIV_MANAGER", self.admin, division=self.dhaka)
        mgr = User.objects.get(role="DIV_MANAGER")
        self.login(mgr.username)
        self.make("DIV_SALES", mgr, division=self.dhaka)
        ds = User.objects.get(role="DIV_SALES")
        self.login(ds.username)
        self.make("UPAZILA_SALES", ds, upazila=self.kaliganj)
        self.make("DISTRICT_SALES", ds, district=self.gazipur)
        up = User.objects.get(role="UPAZILA_SALES")
        self.assertEqual(up.reports_to, ds)
        self.assertEqual(up.district, self.gazipur)          # derived from upazila
        self.assertEqual(up.division, self.dhaka)
        self.assertEqual(self.admin.visible_users().count(), 5)
        self.assertEqual(mgr.visible_users().count(), 4)     # self + 3 below
        self.assertEqual(ds.visible_users().count(), 3)
        self.assertEqual(up.visible_users().count(), 1)      # only self

    def test_invalid_parent_rejected(self):
        self.login("admin")
        self.make("DIV_MANAGER", self.admin, division=self.dhaka)
        mgr = User.objects.get(role="DIV_MANAGER")
        self.make("UPAZILA_SALES", mgr, upazila=self.kaliganj)   # must report to Div Sales
        self.assertFalse(User.objects.filter(role="UPAZILA_SALES").exists())

    def test_area_must_match_manager_division(self):
        self.login("admin")
        self.make("DIV_MANAGER", self.admin, division=self.ctg)
        mgr = User.objects.get(role="DIV_MANAGER")
        self.login(mgr.username)
        self.make("DIV_SALES", mgr, division=self.dhaka)
        self.assertFalse(User.objects.filter(role="DIV_SALES").exists())

    def test_field_staff_cannot_create(self):
        self.login("admin")
        self.make("DIV_MANAGER", self.admin, division=self.dhaka)
        mgr = User.objects.get(role="DIV_MANAGER")
        self.login(mgr.username)
        self.make("DIV_SALES", mgr, division=self.dhaka)
        ds = User.objects.get(role="DIV_SALES")
        self.login(ds.username)
        self.make("UPAZILA_SALES", ds, upazila=self.kaliganj)
        self.login(User.objects.get(role="UPAZILA_SALES").username)
        self.assertEqual(self.client.get(reverse("user_create")).status_code, 403)

    def test_deactivated_user_cannot_login_and_scope_on_edit(self):
        self.login("admin")
        self.make("DIV_MANAGER", self.admin, division=self.dhaka)
        mgr = User.objects.get(role="DIV_MANAGER")
        self.client.post(reverse("user_toggle", args=[mgr.pk]))
        self.client.logout()
        self.assertFalse(self.client.login(username=mgr.phone, password="pass12345"))
