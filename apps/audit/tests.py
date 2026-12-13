from io import BytesIO

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from apps.accounts.models import User
from apps.clients.models import Client
from apps.geo.models import District, Division, Upazila
from apps.visits.models import Visit
from .models import AuditLog


class Step5Tests(TestCase):
    def setUp(self):
        self.div = Division.objects.create(name_en="Dhaka", name_bn="ঢাকা", code="1")
        self.dist = District.objects.create(division=self.div, name_en="Gazipur", name_bn="গাজীপুর", code="1")
        self.dist2 = District.objects.create(division=self.div, name_en="Tangail", name_bn="টাঙ্গাইল", code="2")
        self.upa = Upazila.objects.create(district=self.dist, name_en="Kaliganj", name_bn="কালীগঞ্জ", code="1")
        mk = lambda n, ph, role, parent, **kw: User.objects.create_user(
            n, password="pass12345", phone=ph, role=role, reports_to=parent, first_name=n, **kw)
        self.admin = User.objects.create_superuser("admin", password="pass12345", phone="01700000000")
        self.mgr = mk("mgr", "01711111111", "DIV_MANAGER", self.admin, division=self.div)
        self.ds = mk("ds", "01722222222", "DIV_SALES", self.mgr, division=self.div)
        self.up = mk("up", "01733333333", "UPAZILA_SALES", self.ds, upazila=self.upa, district=self.dist, division=self.div)
        self.dsales = mk("dsales", "01744444444", "DISTRICT_SALES", self.ds, district=self.dist, division=self.div)

    def login(self, n):
        self.client.logout()
        self.assertTrue(self.client.login(username=n, password="pass12345"))
        user = User.objects.get(username=n)
        if user.requires_two_factor:
            session = self.client.session
            session["two_factor_verified"] = True
            session.save()

    def visit(self, user=None, client_name="Rahim Traders", done=True):
        user = user or self.up
        c = Client.objects.create(name=client_name, division=self.div, district=self.dist, owner=user)
        now = timezone.now()
        return Visit.objects.create(user=user, client=c, purpose="Demo", check_in_at=now, check_in_lat="23.999000",
                                    check_in_lng="90.420000", met_person_name="Karim", met_person_phone="01766666666",
                                    check_out_at=now if done else None, notes="Talked", outcome="Good")

    # ---- audit
    def test_audit_records_key_actions(self):
        self.login("admin")                                          # successful login is logged
        self.client.post(reverse("user_create"), {
            "first_name": "New", "phone": "01755555555", "password": "pass12345", "role": "DIV_MANAGER",
            "reports_to": self.admin.pk, "division": self.div.pk})
        self.client.logout()
        self.client.post(reverse("login"), {"username": "01700000000", "password": "wrong"})
        actions = list(AuditLog.objects.values_list("action", flat=True))
        for a in ("LOGIN", "USER_CREATE", "LOGIN_FAILED"):
            self.assertIn(a, actions)
        self.assertIsNotNone(AuditLog.objects.get(action="USER_CREATE").ip)

    def test_audit_page_is_super_admin_only(self):
        self.login("ds")
        self.assertEqual(self.client.get(reverse("audit_list")).status_code, 403)
        self.login("admin")
        self.assertContains(self.client.get(reverse("audit_list")), "LOGIN")

    # ---- export
    def test_excel_export_is_scoped_safe_and_logged(self):
        self.visit(self.up, client_name="=HYPERLINK(\"x\")")
        self.visit(self.dsales, client_name="Not mine")
        self.login("up")
        r = self.client.get(reverse("visit_list") + "?export=xlsx")
        self.assertIn("spreadsheetml", r["Content-Type"])
        ws = load_workbook(BytesIO(r.content)).active
        cells = [c.value for row in ws.iter_rows(min_row=2) for c in row]
        self.assertTrue(any(str(v).startswith("'=HYPERLINK") for v in cells))      # formula neutralised
        self.assertFalse(any(v == "Not mine" for v in cells))                       # only own visits
        self.assertEqual(ws.max_row, 2)
        self.assertTrue(AuditLog.objects.filter(action="EXPORT", actor=self.up).exists())

    def test_other_exports_work(self):
        self.visit()
        self.login("ds")
        for name in ("client_list", "sale_list", "commission_list", "report_team"):
            r = self.client.get(reverse(name) + "?export=xlsx")
            self.assertEqual(r.status_code, 200, name)
            self.assertIn("spreadsheetml", r["Content-Type"], name)

    # ---- map
    def test_map_scope_and_coverage(self):
        self.visit()
        self.login("ds")
        data = self.client.get(reverse("visit_map_data")).json()["points"]
        self.assertEqual(len(data), 1); self.assertEqual(data[0]["client"], "Rahim Traders")
        page = self.client.get(reverse("visit_map")).content.decode()
        self.assertIn("Tangail", page); self.assertIn("No visits", page)            # uncovered district flagged
        self.login("dsales")
        self.assertEqual(self.client.get(reverse("visit_map_data")).json()["points"], [])   # not in their scope

    # ---- correction
    def test_visit_correction_needs_manager_reason_and_is_audited(self):
        v = self.visit()
        url = reverse("visit_correct", args=[v.pk])
        self.login("up")
        self.assertEqual(self.client.get(url).status_code, 403)                     # owner cannot correct own visit
        self.login("ds")
        base = {"met_person_name": "Karim", "met_person_designation": "", "met_person_phone": "01766666666",
                "notes": "Corrected notes", "outcome": "Good", "next_action": ""}
        self.client.post(url, {**base, "last_correction_reason": ""})
        v.refresh_from_db(); self.assertEqual(v.notes, "Talked")                    # reason required
        self.client.post(url, {**base, "last_correction_reason": "Typo in notes"})
        v.refresh_from_db()
        self.assertEqual((v.notes, v.corrected_by), ("Corrected notes", self.ds))
        entry = AuditLog.objects.get(action="VISIT_CORRECT")
        self.assertEqual(entry.details["before"]["notes"], "Talked")
        self.assertEqual(entry.details["reason"], "Typo in notes")
        self.assertContains(self.client.get(reverse("visit_detail", args=[v.pk])), "Typo in notes")
        open_v = self.visit(client_name="Open one", done=False)
        self.assertEqual(self.client.get(reverse("visit_correct", args=[open_v.pk])).status_code, 403)
