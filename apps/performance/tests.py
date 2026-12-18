from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.clients.models import Client
from apps.followups.models import FollowUp
from apps.geo.models import District, Division, Upazila
from .models import CommissionRecord, CommissionSettings, Sale, Target
from .services import calculate_month, month_actuals


class CommissionTests(TestCase):
    def setUp(self):
        self.div = Division.objects.create(name_en="Dhaka", name_bn="ঢাকা", code="1")
        self.dist = District.objects.create(division=self.div, name_en="Gazipur", name_bn="গাজীপুর", code="1")
        self.upa = Upazila.objects.create(district=self.dist, name_en="Kaliganj", name_bn="কালীগঞ্জ", code="1")
        mk = lambda n, ph, role, parent, **kw: User.objects.create_user(
            n, password="pass12345", phone=ph, role=role, reports_to=parent, first_name=n, **kw)
        self.admin = User.objects.create_superuser("admin", password="pass12345", phone="01700000000")
        self.mgr = mk("mgr", "01711111111", "DIV_MANAGER", self.admin, division=self.div)
        self.ds = mk("ds", "01722222222", "DIV_SALES", self.mgr, division=self.div)
        self.up = mk("up", "01733333333", "UPAZILA_SALES", self.ds, upazila=self.upa, district=self.dist, division=self.div)
        self.dsales = mk("dsales", "01744444444", "DISTRICT_SALES", self.ds, district=self.dist, division=self.div)
        t = timezone.localdate()
        self.y, self.m, self.ym = t.year, t.month, f"{t.year}-{t.month:02d}"
        CommissionSettings.load()

    def login(self, n):
        self.client.logout()
        self.assertTrue(self.client.login(username=n, password="pass12345"))
        user = User.objects.get(username=n)
        if user.requires_two_factor:
            session = self.client.session
            session["two_factor_verified"] = True
            session.save()

    def sale(self, user, amount, collected=0, status="APPROVED"):
        c = Client.objects.create(name=f"C{Sale.objects.count()}", division=self.div, district=self.dist, owner=user)
        return Sale.objects.create(client=c, user=user, amount=amount, collected_amount=collected,
                                   sold_on=timezone.localdate(), status=status)

    def rec(self, user):
        return CommissionRecord.objects.filter(user=user, year=self.y, month=self.m).first()

    def test_commission_threshold_and_division_manager_calculation(self):
        settings = CommissionSettings.load()
        self.assertEqual(
            (settings.sales_commission_pct, settings.minimum_achievement_pct,
             settings.div_manager_commission_pct),
            (Decimal("5.00"), Decimal("80.00"), Decimal("2.00")),
        )
        for user, target in ((self.up, 100000), (self.dsales, 100000),
                             (self.ds, 100000), (self.mgr, 300000)):
            Target.objects.create(
                user=user, set_by=self.admin, metric=Target.Metric.REVENUE,
                year=self.y, month=self.m, value=target,
            )
        self.sale(self.up, 80000)
        self.sale(self.dsales, 70000)
        self.sale(self.ds, 80000)
        self.sale(self.mgr, 10000)
        calculate_month(self.y, self.m)
        self.assertEqual(self.rec(self.up).total, Decimal("4000.00"))       # 80% exactly qualifies at 5%
        self.assertIsNone(self.rec(self.dsales))                            # 70% does not qualify
        self.assertEqual(self.rec(self.ds).total, Decimal("4000.00"))       # divisional sales role is team leader
        manager_record = self.rec(self.mgr)
        self.assertEqual(manager_record.team_base, Decimal("240000.00"))    # includes manager's own approved sales
        self.assertEqual(manager_record.achievement_pct, Decimal("80.00"))
        self.assertEqual(manager_record.total, Decimal("4800.00"))          # 2% of full division sales
        self.assertIsNone(self.rec(self.admin))

    def test_commission_basis_controls_eligibility_and_amount(self):
        Target.objects.create(
            user=self.up, set_by=self.ds, metric=Target.Metric.REVENUE,
            year=self.y, month=self.m, value=100000,
        )
        self.sale(self.up, 120000, collected=60000)
        calculate_month(self.y, self.m)
        self.assertEqual(self.rec(self.up).total, Decimal("6000.00"))
        CommissionSettings.objects.update(basis="COLLECTED")
        calculate_month(self.y, self.m)
        self.assertIsNone(self.rec(self.up))                                # 60% collected is below the gate

    def test_super_admin_can_update_policy_and_percentages_are_bounded(self):
        self.login("admin")
        response = self.client.post(reverse("commission_settings"), {
            "action": "settings",
            "basis": CommissionSettings.Basis.SALE,
            "sales_commission_pct": "6.5",
            "minimum_achievement_pct": "85",
            "div_manager_commission_pct": "2.5",
        })
        self.assertEqual(response.status_code, 302)
        settings = CommissionSettings.load()
        self.assertEqual(
            (settings.sales_commission_pct, settings.minimum_achievement_pct,
             settings.div_manager_commission_pct),
            (Decimal("6.50"), Decimal("85.00"), Decimal("2.50")),
        )

        response = self.client.post(reverse("commission_settings"), {
            "action": "settings",
            "basis": CommissionSettings.Basis.SALE,
            "sales_commission_pct": "101",
            "minimum_achievement_pct": "85",
            "div_manager_commission_pct": "2.5",
        })
        self.assertEqual(response.status_code, 200)
        settings.refresh_from_db()
        self.assertEqual(settings.sales_commission_pct, Decimal("6.50"))

    def test_pending_sales_do_not_count(self):
        self.sale(self.up, 100000, status="PENDING")
        calculate_month(self.y, self.m)
        self.assertEqual(CommissionRecord.objects.count(), 0)

    def test_sale_approval_flow(self):
        self.login("up")
        c = Client.objects.create(name="Rahim", division=self.div, district=self.dist, owner=self.up)
        self.client.post(reverse("sale_create"), {"client": c.pk, "amount": "50000", "sold_on": timezone.localdate().isoformat()})
        s = Sale.objects.get()
        self.assertEqual(s.status, "PENDING")
        self.assertEqual(self.client.post(reverse("sale_approve", args=[s.pk])).status_code, 403)   # not their own
        self.assertEqual(self.client.post(reverse("sale_collect", args=[s.pk]), {"collected_amount": "1"}).status_code, 403)
        self.login("dsales")
        self.assertEqual(self.client.post(reverse("sale_approve", args=[s.pk])).status_code, 404)   # not in their team
        self.login("ds")
        self.client.post(reverse("sale_reject", args=[s.pk]), {"reason": ""})
        s.refresh_from_db(); self.assertEqual(s.status, "PENDING")                                    # reason required
        self.client.post(reverse("sale_approve", args=[s.pk]))
        s.refresh_from_db(); c.refresh_from_db()
        self.assertEqual((s.status, c.status, s.approved_by), ("APPROVED", "WON", self.ds))
        self.client.post(reverse("sale_collect", args=[s.pk]), {"collected_amount": "99999999"})
        s.refresh_from_db(); self.assertEqual(s.collected_amount, 0)                                  # cannot exceed amount
        self.client.post(reverse("sale_collect", args=[s.pk]), {"collected_amount": "20000"})
        s.refresh_from_db(); self.assertEqual(s.collected_amount, 20000)

    def test_paid_month_is_locked(self):
        Target.objects.create(
            user=self.up, set_by=self.ds, metric=Target.Metric.REVENUE,
            year=self.y, month=self.m, value=100000,
        )
        self.sale(self.up, 100000)
        self.login("admin")
        self.client.post(reverse("commission_calculate"), {"ym": self.ym})
        self.client.post(reverse("commission_paid", args=[self.rec(self.up).pk]))
        pending = self.sale(self.up, 40000, status="PENDING")
        self.login("ds")
        self.client.post(reverse("sale_approve", args=[pending.pk]))
        pending.refresh_from_db(); self.assertEqual(pending.status, "PENDING")                        # locked
        CommissionSettings.objects.update(basis="COLLECTED")
        self.login("admin")
        self.client.post(reverse("commission_calculate"), {"ym": self.ym})
        r = self.rec(self.up)
        self.assertEqual((r.status, r.personal_base), ("PAID", Decimal("100000.00")))                 # paid record unchanged

    def test_targets_grid_and_progress(self):
        self.login("ds")
        self.client.post(reverse("targets_set"), {"ym": self.ym, f"t_{self.up.pk}_REVENUE": "100000",
                                                  f"t_{self.up.pk}_VISITS": "20", f"t_{self.admin.pk}_REVENUE": "5"})
        self.assertEqual(Target.objects.count(), 2)                     # admin is outside ds's team: ignored
        self.assertEqual(Target.objects.get(metric="REVENUE").set_by, self.ds)
        self.login("up")
        self.assertEqual(self.client.post(reverse("targets_set"), {"ym": self.ym}).status_code, 403)
        self.sale(self.up, 120000)
        self.assertContains(self.client.get(reverse("targets")), "120%")

    def test_followup_target_counts_completed_contacts_not_reminders(self):
        client = Client.objects.create(name="Follow-up client", division=self.div, district=self.dist, owner=self.up)
        FollowUp.objects.create(
            client=client, assigned_to=self.up, assigned_by=self.ds,
            due_date=timezone.localdate(), status=FollowUp.Status.DONE, completed_at=timezone.now(),
        )
        FollowUp.objects.create(
            client=client, assigned_to=self.up, assigned_by=self.ds,
            due_date=timezone.localdate(),
        )
        Target.objects.create(
            user=self.up, set_by=self.ds, metric=Target.Metric.FOLLOWUPS,
            year=self.y, month=self.m, value=10,
        )

        self.assertEqual(month_actuals([self.up.pk], self.y, self.m)[self.up.pk]["FOLLOWUPS"], 1)
        self.login("up")
        response = self.client.get(reverse("targets"))
        followups = next(
            row for row in response.context["mine"] if row["metric"] == Target.Metric.FOLLOWUPS)
        self.assertEqual((followups["actual"], followups["target"], followups["pct"]), (1, 10, 10))

    def test_permissions_and_visibility(self):
        Target.objects.create(
            user=self.up, set_by=self.ds, metric=Target.Metric.REVENUE,
            year=self.y, month=self.m, value=100000,
        )
        self.sale(self.up, 100000)
        calculate_month(self.y, self.m)
        self.login("up")
        self.assertEqual(self.client.get(reverse("commission_settings")).status_code, 403)
        self.assertEqual(self.client.post(reverse("commission_calculate"), {"ym": self.ym}).status_code, 403)
        self.assertContains(self.client.get(reverse("commission_list")), "5000.00")
        self.login("dsales")
        self.assertNotContains(self.client.get(reverse("commission_list")), "5000.00")
        self.login("ds")
        self.assertContains(self.client.get(reverse("commission_list") + f"?scope=team&ym={self.ym}"), "5000.00")

    def test_super_admin_salary_overview_lists_district_sales_progress(self):
        Target.objects.create(
            user=self.dsales, set_by=self.admin, metric=Target.Metric.REVENUE,
            year=self.y, month=self.m, value=100000,
        )
        self.sale(self.dsales, 80000)

        self.login("admin")
        response = self.client.get(reverse("salary_overview"), {"ym": self.ym})
        self.assertTemplateUsed(response, "performance/salary_overview.html")
        self.assertEqual(len(response.context["rows"]), 1)
        row = response.context["rows"][0]
        self.assertEqual(row["employee"], self.dsales)
        self.assertEqual(row["achievement"], 80)
        self.assertEqual(row["earned_salary"], Decimal("15000.00"))
        self.assertEqual(row["commission"], Decimal("4000.00"))
        self.assertContains(response, "Salary")
        self.assertEqual(response.context["salary_total"], Decimal("15000.00"))

        self.login("up")
        self.assertEqual(self.client.get(reverse("salary_overview")).status_code, 403)

    def test_commission_slip_is_scoped_to_user_and_managers(self):
        record = CommissionRecord.objects.create(
            user=self.up, year=self.y, month=self.m, personal_base=10000,
            revenue_target=8000, achievement_pct=125, personal_rate=5,
            personal_commission=500, team_base=10000, override_rate=1,
            override_commission=100, total=600, basis="SALE")
        outsider = User.objects.create_user(
            "other-manager", password="pass12345", phone="01755555555",
            role=User.Role.DIV_MANAGER, reports_to=self.admin)

        self.login("up")
        self.assertContains(self.client.get(reverse("commission_slip", args=[record.pk])), "600.00")
        self.login("ds")
        self.assertContains(self.client.get(reverse("commission_slip", args=[record.pk])), "Commission statement")
        self.login(outsider.username)
        self.assertEqual(self.client.get(reverse("commission_slip", args=[record.pk])).status_code, 404)
