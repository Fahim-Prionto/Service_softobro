from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.clients.models import Client
from apps.followups.models import FollowUp
from apps.geo.models import District, Division, Upazila
from apps.visits.models import Visit


class WorkflowTests(TestCase):
    def setUp(self):
        self.div = Division.objects.create(name_en="Dhaka", name_bn="ঢাকা", code="1")
        self.dist = District.objects.create(division=self.div, name_en="Gazipur", name_bn="গাজীপুর", code="1")
        self.upa = Upazila.objects.create(district=self.dist, name_en="Kaliganj", name_bn="কালীগঞ্জ", code="1")
        mk = lambda n, ph, role, parent, **kw: User.objects.create_user(
            n, password="pass12345", phone=ph, role=role, reports_to=parent, first_name=n, **kw)
        admin = User.objects.create_superuser("admin", password="pass12345", phone="01700000000")
        mgr = mk("mgr", "01711111111", "DIV_MANAGER", admin, division=self.div)
        self.ds = mk("ds", "01722222222", "DIV_SALES", mgr, division=self.div)
        self.up = mk("up", "01733333333", "UPAZILA_SALES", self.ds, upazila=self.upa, district=self.dist, division=self.div)
        self.other = mk("other", "01744444444", "DISTRICT_SALES", self.ds, district=self.dist, division=self.div)
        self.today = timezone.localdate()

    def login(self, n):
        self.client.logout()
        self.assertTrue(self.client.login(username=n, password="pass12345"))

    def make_client(self):
        return Client.objects.create(name="Rahim Traders", division=self.div, district=self.dist,
                                     upazila=self.upa, owner=self.up)

    def visit(self, c, followup=None):
        self.client.post(reverse("visit_start"), {"client": c.pk, "purpose": "Demo", "met_person_name": "Karim",
                         "met_person_phone": "01766666666", "check_in_lat": "23.999000", "check_in_lng": "90.420000"})
        v = Visit.objects.filter(user__username="up", check_out_at__isnull=True).get()
        data = {"notes": "Talked", "outcome": "Interested", "check_out_lat": "23.999100", "check_out_lng": "90.420100"}
        if followup:
            data.update(next_followup_date=followup.isoformat(), next_action="Send quote")
        self.client.post(reverse("visit_checkout", args=[v.pk]), data)
        return v

    # ---------------- follow-ups
    def test_checkout_creates_followup_and_next_visit_completes_it(self):
        self.login("up"); c = self.make_client()
        self.visit(c, followup=self.today + timedelta(days=3))
        f = FollowUp.objects.get()
        self.assertEqual((f.assigned_to, f.status, f.note), (self.up, "PENDING", "Send quote"))
        self.visit(c)                                    # visiting again closes the pending follow-up
        f.refresh_from_db()
        self.assertEqual(f.status, "DONE"); self.assertIsNotNone(f.completed_by_visit)

    def test_assigning_and_permissions(self):
        c = self.make_client()
        self.login("ds")
        post = lambda who: self.client.post(reverse("followup_create"), {
            "client": c.pk, "assigned_to": who.pk, "due_date": (self.today + timedelta(days=1)).isoformat(), "note": "Call"})
        post(self.other)                                  # other cannot see up's client -> rejected
        self.assertEqual(FollowUp.objects.count(), 0)
        post(self.up)
        f = FollowUp.objects.get()
        self.login("up")
        self.assertContains(self.client.get(reverse("followup_list") + "?tab=upcoming"), "Rahim Traders")
        self.assertEqual(self.client.post(reverse("followup_cancel", args=[f.pk])).status_code, 403)  # not theirs to cancel
        self.client.post(reverse("followup_done", args=[f.pk]), {"result_note": "Called"})
        f.refresh_from_db(); self.assertEqual(f.status, "DONE")
        self.login("other")
        self.assertEqual(self.client.post(reverse("followup_done", args=[f.pk])).status_code, 404)

    def test_overdue_listed_and_flagged(self):
        c = self.make_client()
        f = FollowUp.objects.create(client=c, assigned_to=self.up, assigned_by=self.ds, due_date=self.today - timedelta(days=2))
        self.assertTrue(f.is_overdue)
        self.login("up")
        r = self.client.get(reverse("followup_list"))
        self.assertContains(r, "Overdue"); self.assertContains(self.client.get("/"), "overdue follow-up")

    # ---------------- daily reports
    def test_report_submit_review_cycle(self):
        self.login("up"); c = self.make_client(); self.visit(c)
        day = self.today.isoformat()
        self.assertContains(self.client.get(reverse("report_edit", args=[day])), "Rahim Traders")  # auto-built from visits
        self.client.post(reverse("report_edit", args=[day]), {"summary": "", "calls_made": 0, "action": "submit"})
        self.assertFalse(User.objects.get(username="up").reports.exclude(status="DRAFT").exists())
        self.client.post(reverse("report_edit", args=[day]), {"summary": "Good day", "calls_made": 4, "action": "submit"})
        r = self.up.reports.get()
        self.assertEqual(r.status, "SUBMITTED"); self.assertFalse(r.is_late)
        self.assertEqual(self.client.post(reverse("report_review", args=[r.pk]), {"action": "approve"}).status_code, 403)
        self.login("other")
        self.assertEqual(self.client.get(reverse("report_detail", args=[r.pk])).status_code, 404)
        self.login("ds")
        self.assertContains(self.client.get(reverse("report_team")), "Submitted")
        self.client.post(reverse("report_review", args=[r.pk]), {"action": "return", "comment": ""})
        r.refresh_from_db(); self.assertEqual(r.status, "SUBMITTED")              # return needs a comment
        self.client.post(reverse("report_review", args=[r.pk]), {"action": "return", "comment": "Add details"})
        r.refresh_from_db(); self.assertEqual(r.status, "RETURNED")
        self.login("up")
        self.assertContains(self.client.get(reverse("report_edit", args=[day])), "Add details")
        self.client.post(reverse("report_edit", args=[day]), {"summary": "More detail", "calls_made": 4, "action": "submit"})
        self.login("ds")
        self.client.post(reverse("report_review", args=[r.pk]), {"action": "approve"})
        r.refresh_from_db(); self.assertEqual(r.status, "APPROVED"); self.assertEqual(r.reviewed_by, self.ds)
        self.login("up")                                                          # approved reports are locked
        self.assertEqual(self.client.get(reverse("report_edit", args=[day])).status_code, 302)

    def test_open_visit_blocks_submit_and_late_flag(self):
        self.login("up"); c = self.make_client()
        self.client.post(reverse("visit_start"), {"client": c.pk, "purpose": "Demo", "met_person_name": "K",
                         "met_person_phone": "01766666666", "check_in_lat": "23.9", "check_in_lng": "90.4"})
        day = self.today.isoformat()
        self.client.post(reverse("report_edit", args=[day]), {"summary": "x", "calls_made": 0, "action": "submit"})
        self.assertFalse(self.up.reports.filter(status="SUBMITTED").exists())
        from apps.reports.models import DailyReport
        r = DailyReport.objects.create(user=self.up, date=self.today - timedelta(days=1), status="SUBMITTED",
                                       submitted_at=timezone.now())
        self.assertTrue(r.is_late)

    def test_future_or_old_dates_rejected(self):
        self.login("up")
        self.assertEqual(self.client.get(reverse("report_edit", args=[(self.today + timedelta(days=1)).isoformat()])).status_code, 404)
        self.assertEqual(self.client.get(reverse("report_edit", args=[(self.today - timedelta(days=30)).isoformat()])).status_code, 404)
