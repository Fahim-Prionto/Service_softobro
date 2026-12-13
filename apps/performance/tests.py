from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.clients.models import Client
from apps.geo.models import District, Division, Upazila
from .models import CommissionRecord, CommissionSettings, Sale, Target
from .services import calculate_month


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

    def test_slabs_overrides_and_basis(self):
        Target.objects.create(user=self.up, set_by=self.ds, metric="REVENUE", year=self.y, month=self.m, value=100000)
        s_up = self.sale(self.up, 120000)
        self.sale(self.dsales, 50000)                         # no target -> lowest slab
        calculate_month(self.y, self.m)
        self.assertEqual(self.rec(self.up).total, Decimal("6000.00"))       # 120% -> 5% of 120,000
        self.assertEqual(self.rec(self.dsales).total, Decimal("1500.00"))   # 3% of 50,000
        self.assertEqual(self.rec(self.ds).total, Decimal("1700.00"))       # 1% override on 170,000
        self.assertEqual(self.rec(self.mgr).total, Decimal("850.00"))       # 0.5% override
        self.assertIsNone(self.rec(self.admin))
        # switch to collected basis
        CommissionSettings.objects.update(basis="COLLECTED")
        Sale.objects.filter(pk=s_up.pk).update(collected_amount=60000)
        calculate_month(self.y, self.m)
        self.assertEqual(self.rec(self.up).total, Decimal("1800.00"))       # 60% -> 3% of 60,000
        self.assertEqual(self.rec(self.ds).total, Decimal("600.00"))
        self.assertIsNone(self.rec(self.dsales))                            # nothing collected -> stale record removed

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

    def test_permissions_and_visibility(self):
        self.sale(self.up, 100000)
        calculate_month(self.y, self.m)
        self.login("up")
        self.assertEqual(self.client.get(reverse("commission_settings")).status_code, 403)
        self.assertEqual(self.client.post(reverse("commission_calculate"), {"ym": self.ym}).status_code, 403)
        self.assertContains(self.client.get(reverse("commission_list")), "3000.00")
        self.login("dsales")
        self.assertNotContains(self.client.get(reverse("commission_list")), "3000.00")
        self.login("ds")
        self.assertContains(self.client.get(reverse("commission_list") + f"?scope=team&ym={self.ym}"), "3000.00")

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
