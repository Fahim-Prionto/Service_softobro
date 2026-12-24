from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.attendance.models import AttendanceRecord
from apps.clients.models import Client
from apps.followups.models import FollowUp
from apps.geo.models import District, Division, Upazila
from apps.performance.models import Sale, Target
from apps.reports.models import DailyReport
from apps.visits.models import Visit
from .models import DeletionRequest, User


class HierarchyTests(TestCase):
    def setUp(self):
        self.dhaka = Division.objects.create(name_en="Dhaka", name_bn="ঢাকা", code="1")
        self.ctg = Division.objects.create(name_en="Chattogram", name_bn="চট্টগ্রাম", code="2")
        self.gazipur = District.objects.create(division=self.dhaka, name_en="Gazipur", name_bn="গাজীপুর", code="1")
        self.kaliganj = Upazila.objects.create(district=self.gazipur, name_en="Kaliganj", name_bn="কালীগঞ্জ", code="1")
        self.kapasia = Upazila.objects.create(district=self.gazipur, name_en="Kapasia", name_bn="কাপাসিয়া", code="2")
        self.narayanganj = District.objects.create(
            division=self.dhaka, name_en="Narayanganj", name_bn="নারায়ণগঞ্জ", code="2")
        self.sonargaon = Upazila.objects.create(
            district=self.narayanganj, name_en="Sonargaon", name_bn="সোনারগাঁ", code="3")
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
        self.make("DIV_SALES", mgr, division=self.dhaka)
        ds = User.objects.get(role="DIV_SALES")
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

    def test_manager_can_view_multiple_divisions_but_cannot_create_sales_users(self):
        extra = Division.objects.create(name_en="Sylhet", name_bn="সিলেট", code="3")
        self.login("admin")
        form_response = self.client.get(reverse("user_create"))
        self.assertContains(form_response, 'id="id_managed_divisions_0"')
        response = self.client.post(reverse("user_create"), {
            "first_name": "Multi Division Manager", "phone": "01710000001",
            "password": "pass12345", "role": "DIV_MANAGER", "reports_to": self.admin.pk,
            "managed_divisions": [self.dhaka.pk, self.ctg.pk],
        })
        self.assertEqual(response.status_code, 302)
        manager = User.objects.get(phone="01710000001")
        self.assertSetEqual(set(manager.divisions_managed()), {self.dhaka, self.ctg})
        self.assertIn("Dhaka", manager.area_display)
        self.assertIn("Chattogram", manager.area_display)
        chattogram_district = District.objects.create(
            division=self.ctg, name_en="Rangamati", name_bn="রাঙামাটি", code="3")

        self.login(manager.username)
        map_response = self.client.get(reverse("visit_map"))
        self.assertSetEqual(
            {row["d"].division for row in map_response.context["coverage"]},
            {self.gazipur.division, self.narayanganj.division, chattogram_district.division},
        )
        self.assertEqual(self.client.get(reverse("user_create")).status_code, 403)
        self.assertEqual(self.client.post(reverse("user_create"), {
            "first_name": "Chattogram Sales", "phone": "01710000002",
            "password": "pass12345", "role": "DIV_SALES", "reports_to": manager.pk,
            "division": self.ctg.pk,
        }).status_code, 403)

        self.login("admin")
        valid = self.client.post(reverse("user_create"), {
            "first_name": "Chattogram Sales", "phone": "01710000002",
            "password": "pass12345", "role": "DIV_SALES", "reports_to": manager.pk,
            "division": self.ctg.pk, "managed_divisions": [extra.pk],
        })
        self.assertEqual(valid.status_code, 302)
        sales_user = User.objects.get(phone="01710000002")
        self.assertEqual(sales_user.division, self.ctg)
        self.assertFalse(sales_user.managed_divisions.exists())
        self.client.post(reverse("user_create"), {
            "first_name": "Sylhet Sales", "phone": "01710000003",
            "password": "pass12345", "role": "DIV_SALES", "reports_to": manager.pk,
            "division": extra.pk,
        })
        self.assertFalse(User.objects.filter(phone="01710000003").exists())

    def test_digital_marketer_can_be_assigned_multiple_divisions(self):
        self.login("admin")
        form_response = self.client.get(reverse("user_create"))
        self.assertContains(form_response, 'id="id_assigned_divisions_0"')
        response = self.client.post(reverse("user_create"), {
            "first_name": "Multi Division Marketer", "phone": "01710000005",
            "password": "pass12345", "role": "DIGITAL_MARKETER",
            "reports_to": self.admin.pk,
            "assigned_divisions": [self.dhaka.pk, self.ctg.pk],
        })
        self.assertEqual(response.status_code, 302)
        marketer = User.objects.get(phone="01710000005")
        self.assertSetEqual(set(marketer.assigned_divisions.all()), {self.dhaka, self.ctg})
        self.assertIn("Dhaka", marketer.area_display)
        self.assertIn("Chattogram", marketer.area_display)

        response = self.client.post(reverse("user_create"), {
            "first_name": "Unassigned Marketer", "phone": "01710000006",
            "password": "pass12345", "role": "DIGITAL_MARKETER",
            "reports_to": self.admin.pk,
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(phone="01710000006").exists())

    def test_division_and_district_sales_can_have_multiple_upazilas(self):
        self.login("admin")
        self.make("DIV_MANAGER", self.admin, division=self.dhaka)
        manager = User.objects.get(role="DIV_MANAGER")
        self.login(manager.username)
        self.assertEqual(self.client.get(reverse("user_create")).status_code, 403)
        division_choices = self.client.get(reverse("geo_upazilas"), {"division": self.dhaka.pk}).json()
        district_choices = self.client.get(reverse("geo_upazilas"), {"district": self.gazipur.pk}).json()
        self.assertSetEqual(
            {item["id"] for item in division_choices}, {self.kaliganj.pk, self.kapasia.pk, self.sonargaon.pk})
        self.assertSetEqual(
            {item["id"] for item in district_choices}, {self.kaliganj.pk, self.kapasia.pk})
        self.login("admin")
        form_response = self.client.get(reverse("user_create"))
        self.assertContains(form_response, 'id="assigned-upazila-choice"')
        self.assertContains(form_response, "Add upazila")
        response = self.client.post(reverse("user_create"), {
            "first_name": "Division Sales", "phone": "01710000002", "password": "pass12345",
            "role": "DIV_SALES", "reports_to": manager.pk, "division": self.dhaka.pk,
            "assigned_upazilas": [self.kaliganj.pk, self.sonargaon.pk],
        })
        self.assertEqual(response.status_code, 302)
        division_sales = User.objects.get(phone="01710000002")
        self.assertSetEqual(
            set(division_sales.assigned_upazilas.all()), {self.kaliganj, self.sonargaon})

        self.client.post(reverse("user_create"), {
            "first_name": "Invalid District Sales", "phone": "01710000003", "password": "pass12345",
            "role": "DISTRICT_SALES", "reports_to": division_sales.pk, "district": self.gazipur.pk,
            "assigned_upazilas": [self.sonargaon.pk],
        })
        self.assertFalse(User.objects.filter(phone="01710000003").exists())
        response = self.client.post(reverse("user_create"), {
            "first_name": "District Sales", "phone": "01710000004", "password": "pass12345",
            "role": "DISTRICT_SALES", "reports_to": division_sales.pk, "district": self.gazipur.pk,
            "assigned_upazilas": [self.kaliganj.pk, self.kapasia.pk],
        })
        self.assertEqual(response.status_code, 302)
        district_sales = User.objects.get(phone="01710000004")
        self.assertSetEqual(
            set(district_sales.assigned_upazilas.all()), {self.kaliganj, self.kapasia})
        self.assertIn("Kaliganj", district_sales.area_display)
        self.assertIn("Kapasia", district_sales.area_display)

    def test_field_staff_cannot_create(self):
        self.login("admin")
        self.make("DIV_MANAGER", self.admin, division=self.dhaka)
        mgr = User.objects.get(role="DIV_MANAGER")
        self.login(mgr.username)
        response = self.make("DIV_SALES", mgr, division=self.dhaka)
        self.assertEqual(response.status_code, 403)
        self.assertFalse(User.objects.filter(role="DIV_SALES").exists())

    def test_divisional_manager_is_read_only_but_can_view_team_information(self):
        manager = User.objects.create_user(
            "readonly-manager", password="pass12345", phone="01710000012",
            role=User.Role.DIV_MANAGER, reports_to=self.admin, division=self.dhaka)
        target = User.objects.create_user(
            "readonly-target", password="pass12345", phone="01710000013",
            role=User.Role.DIV_SALES, reports_to=manager, division=self.dhaka)
        self.login(manager.username)

        check_in_url = reverse("attendance_check_in")
        self.assertEqual(self.client.get(check_in_url).status_code, 200)
        self.assertEqual(self.client.post(check_in_url, {}).status_code, 200)

        for route_name in (
            "user_create", "client_create", "sale_create", "visit_start",
            "followup_create", "leave_request",
        ):
            url = reverse(route_name)
            self.assertEqual(self.client.get(url).status_code, 403, route_name)
            self.assertEqual(self.client.post(url, {}).status_code, 403, route_name)

        response = self.client.get(reverse("user_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, target.display_name)
        self.assertNotContains(response, reverse("user_edit", args=[target.pk]))
        self.assertNotContains(response, "Add member")
        self.assertEqual(self.client.get(reverse("user_edit", args=[target.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse("user_edit", args=[target.pk]), {}).status_code, 403)
        self.assertEqual(self.client.post(reverse("user_toggle", args=[target.pk]), {}).status_code, 403)
        self.assertFalse(DeletionRequest.objects.exists())
        target.refresh_from_db()
        self.assertTrue(target.is_active)
        dashboard = self.client.get(reverse("dashboard"))
        self.assertEqual(dashboard.status_code, 200)
        self.assertContains(dashboard, "Check in")
        self.assertContains(dashboard, check_in_url)

        record = AttendanceRecord.objects.create(
            user=manager, date=timezone.localdate(), check_in_at=timezone.now(),
            check_in_lat="23.810300", check_in_lng="90.412500", check_in_accuracy=10,
        )
        check_out_url = reverse("attendance_check_out", args=[record.pk])
        self.assertEqual(self.client.get(check_out_url).status_code, 200)
        dashboard = self.client.get(reverse("dashboard"))
        self.assertContains(dashboard, "Check out")
        self.assertContains(dashboard, check_out_url)

    def test_deactivated_user_cannot_login_and_scope_on_edit(self):
        self.login("admin")
        self.make("DIV_MANAGER", self.admin, division=self.dhaka)
        mgr = User.objects.get(role="DIV_MANAGER")
        self.client.post(reverse("user_toggle", args=[mgr.pk]))
        self.client.logout()
        self.assertFalse(self.client.login(username=mgr.phone, password="pass12345"))

    def test_non_super_admin_must_request_deletion_and_admin_must_approve(self):
        manager = User.objects.create_user(
            "manager", password="pass12345", phone="01710000010",
            role=User.Role.DIV_MANAGER, reports_to=self.admin, division=self.dhaka)
        requester = User.objects.create_user(
            "requester", password="pass12345", phone="01710000014",
            role=User.Role.DIV_SALES, reports_to=manager, division=self.dhaka)
        target = User.objects.create_user(
            "target", password="pass12345", phone="01710000011",
            role=User.Role.DISTRICT_SALES, reports_to=requester, division=self.dhaka)

        self.login(requester.username)
        response = self.client.post(reverse("user_toggle", args=[target.pk]), {"reason": "Duplicate account"})
        self.assertEqual(response.status_code, 302)
        target.refresh_from_db()
        self.assertTrue(target.is_active)
        request = DeletionRequest.objects.get(target_object_id=str(target.pk))
        self.assertEqual(request.status, DeletionRequest.Status.PENDING)
        self.assertEqual(request.reason, "Duplicate account")

        self.client.force_login(self.admin)
        session = self.client.session
        session["two_factor_verified"] = True
        session.save()
        response = self.client.post(
            reverse("deletion_request_decide", args=[request.pk]),
            {"action": "approve"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(User.objects.filter(pk=target.pk).exists())
        request.refresh_from_db()
        self.assertEqual(request.status, DeletionRequest.Status.APPROVED)


class DivisionDashboardTests(TestCase):
    def setUp(self):
        self.dhaka = Division.objects.create(name_en="Dhaka", name_bn="ঢাকা", code="DHK")
        self.chattogram = Division.objects.create(name_en="Chattogram", name_bn="চট্টগ্রাম", code="CTG")
        self.district = District.objects.create(
            division=self.dhaka, name_en="Gazipur", name_bn="গাজীপুর", code="GAZ")
        self.admin = User.objects.create_superuser(
            "admin", password="pass12345", phone="01700000000")
        self.member = User.objects.create_user(
            "member", password="pass12345", phone="01711111111",
            role=User.Role.DIV_SALES, reports_to=self.admin, division=self.dhaka)
        self.today = timezone.localdate()

    def login(self, user):
        self.client.force_login(user)
        if user.requires_two_factor:
            session = self.client.session
            session["two_factor_verified"] = True
            session.save()

    def test_super_admin_sees_monthly_division_performance(self):
        client = Client.objects.create(
            name="Monthly client", division=self.dhaka, district=self.district, owner=self.member)
        Sale.objects.create(
            client=client, user=self.member, amount=1500, sold_on=self.today, status=Sale.Status.APPROVED)
        Visit.objects.create(
            client=client, user=self.member, purpose="Demo", check_in_at=timezone.now(),
            check_in_lat="23.810300", check_in_lng="90.412500", check_out_at=timezone.now(),
            met_person_name="Contact", met_person_phone="01711111111")
        DailyReport.objects.create(
            user=self.member, date=self.today, status=DailyReport.Status.SUBMITTED)
        Target.objects.create(
            user=self.member, set_by=self.admin, metric=Target.Metric.REVENUE,
            year=self.today.year, month=self.today.month, value=2000)

        self.login(self.admin)
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "Division comparison")
        self.assertContains(response, "Needs attention")
        self.assertContains(response, "Salary and commission")
        self.assertEqual(len(response.context["division_rows"]), 2)
        dhaka = next(row for row in response.context["division_rows"] if row["division"] == self.dhaka)
        self.assertEqual(
            (dhaka["members"], dhaka["target"], dhaka["sales"], dhaka["achievement"],
             dhaka["deals"], dhaka["visits"], dhaka["new_clients"], dhaka["reports"]),
            (1, 2000, 1500, 75, 1, 1, 1, 1))

        previous_month = self.client.get(reverse("dashboard"), {"ym": "2020-01"})
        old_dhaka = next(
            row for row in previous_month.context["division_rows"] if row["division"] == self.dhaka)
        self.assertEqual((old_dhaka["members"], old_dhaka["target"], old_dhaka["sales"]), (1, 0, 0))

    def test_division_performance_is_not_shown_to_other_roles(self):
        self.login(self.member)
        response = self.client.get(reverse("dashboard"))
        self.assertNotContains(response, "Division performance")
        self.assertContains(response, "dashboard-attendance-top")
        self.assertContains(response, reverse("attendance_check_in"))
        self.assertLess(
            response.content.decode().index("dashboard-attendance-top"),
            response.content.decode().index("quick-actions"),
        )
        self.assertEqual(response.context["division_rows"], [])

        upazila = Upazila.objects.create(
            district=self.district, name_en="Kaliganj", name_bn="কালীগঞ্জ", code="KAL")
        upazila_sales = User.objects.create_user(
            "upazila-sales", password="pass12345", phone="01711112226",
            role=User.Role.UPAZILA_SALES, reports_to=self.member,
            division=self.dhaka, district=self.district, upazila=upazila,
        )
        self.login(upazila_sales)
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "dashboard-attendance-top")
        self.assertContains(response, reverse("attendance_check_in"))

    def test_district_sales_dashboard_calculates_prorated_salary_and_commission_threshold(self):
        salesperson = User.objects.create_user(
            "district-sales", password="pass12345", phone="01711112222",
            role=User.Role.DISTRICT_SALES, reports_to=self.member,
            division=self.dhaka, district=self.district,
        )
        client = Client.objects.create(
            name="District customer", division=self.dhaka, district=self.district, owner=salesperson)
        Target.objects.create(
            user=salesperson, set_by=self.admin, metric="REVENUE",
            year=self.today.year, month=self.today.month, value=1000,
        )
        sale = Sale.objects.create(
            client=client, user=salesperson, amount=750, sold_on=self.today, status=Sale.Status.APPROVED)
        Visit.objects.create(
            client=client, user=salesperson, purpose="Product demo", check_in_at=timezone.now(),
            check_in_lat="23.810300", check_in_lng="90.412500",
            met_person_name="Contact", met_person_phone="01711112222",
        )
        FollowUp.objects.create(
            client=client, assigned_to=salesperson, assigned_by=self.member,
            due_date=self.today, note="Call today",
        )

        self.login(salesperson)
        response = self.client.get(reverse("dashboard"))
        self.assertTemplateUsed(response, "accounts/district_sales_dashboard.html")
        self.assertContains(response, "District customer")
        self.assertContains(response, "Call today")
        self.assertContains(response, "New client visit")
        self.assertContains(response, "Add sale")
        self.assertContains(response, reverse("attendance_check_in"))
        self.assertEqual(response.context["achievement"], 75)
        self.assertEqual(response.context["salary_earned"], 11250)
        self.assertFalse(response.context["commission_eligible"])
        self.assertEqual(response.context["commission"], 0)

        sale.amount = 800
        sale.save(update_fields=["amount"])
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.context["achievement"], 80)
        self.assertEqual(response.context["salary_earned"], 15000)
        self.assertTrue(response.context["commission_eligible"])
        self.assertEqual(response.context["commission"], 40)

    def test_divisional_manager_dashboard_shows_team_and_salary_progress(self):
        manager = User.objects.create_user(
            "division-manager", password="pass12345", phone="01711112223",
            role=User.Role.DIV_MANAGER, reports_to=self.admin, division=self.dhaka,
        )
        leader = User.objects.create_user(
            "division-leader", password="pass12345", phone="01711112224",
            role=User.Role.DIV_SALES, reports_to=manager, division=self.dhaka,
        )
        salesperson = User.objects.create_user(
            "district-officer", password="pass12345", phone="01711112225",
            role=User.Role.DISTRICT_SALES, reports_to=leader,
            division=self.dhaka, district=self.district,
        )
        Target.objects.create(
            user=manager, set_by=self.admin, metric="REVENUE",
            year=self.today.year, month=self.today.month, value=1000,
        )
        Target.objects.create(
            user=leader, set_by=manager, metric="REVENUE",
            year=self.today.year, month=self.today.month, value=500,
        )
        Target.objects.create(
            user=salesperson, set_by=manager, metric="REVENUE",
            year=self.today.year, month=self.today.month, value=1000,
        )
        for owner, amount in ((leader, 400), (salesperson, 700)):
            client = Client.objects.create(
                name=f"Customer {owner.username}", division=self.dhaka,
                district=self.district, owner=owner,
            )
            Sale.objects.create(
                client=client, user=owner, amount=amount, sold_on=self.today,
                status=Sale.Status.APPROVED,
            )
        client = Client.objects.get(owner=salesperson)
        Visit.objects.create(
            client=client, user=salesperson, purpose="Visit", check_in_at=timezone.now(),
            check_in_lat="23.810300", check_in_lng="90.412500",
            check_out_at=timezone.now(), met_person_name="Contact",
            met_person_phone="01711112225",
        )
        FollowUp.objects.create(
            client=client, assigned_to=salesperson, assigned_by=manager,
            due_date=self.today - timedelta(days=1),
        )
        FollowUp.objects.create(
            client=client, assigned_to=salesperson, assigned_by=manager,
            due_date=self.today, status=FollowUp.Status.DONE, completed_at=timezone.now(),
        )

        self.login(manager)
        response = self.client.get(reverse("dashboard"))
        self.assertTemplateUsed(response, "accounts/division_manager_dashboard.html")
        self.assertEqual(response.context["achievement"], 110)
        self.assertEqual(response.context["salary_earned"], 22000)
        self.assertEqual(response.context["commission"], 22)
        self.assertEqual(response.context["visit_count"], 1)
        self.assertEqual(response.context["followups_overdue"], 1)
        self.assertEqual(response.context["followups_done"], 1)
        self.assertEqual(response.context["leader_rows"][0]["dso_count"], 1)
        self.assertEqual(response.context["leader_rows"][0]["achievement"], 80)
        self.assertEqual(response.context["below_threshold"][0]["user"], salesperson)
        self.assertEqual(response.context["dso_rows"][0]["visits"], 1)
        self.assertEqual(response.context["dso_rows"][0]["followups_overdue"], 1)
        self.assertContains(response, "Live attendance")
        self.assertContains(response, "District sales officers")
        self.assertContains(response, "Attendance today")
        self.assertContains(response, "Check in")

        filtered = self.client.get(reverse("dashboard"), {
            "leader": str(leader.pk), "below": "1",
        })
        self.assertEqual([row["user"] for row in filtered.context["dso_rows"]], [salesperson])

        salary_response = self.client.get(reverse("salary_overview"), {
            "ym": f"{self.today.year}-{self.today.month:02d}",
        })
        self.assertTemplateUsed(salary_response, "performance/salary_overview.html")
        self.assertTrue(salary_response.context["is_manager"])
        self.assertEqual(salary_response.context["rows"][0]["employee"], manager)
        self.assertEqual(salary_response.context["rows"][0]["earned_salary"], 22000)
        self.assertEqual(salary_response.context["rows"][0]["commission"], 22)

    def test_dashboard_filters_monthly_metrics_by_division(self):
        other_district = District.objects.create(
            division=self.chattogram, name_en="Rangamati", name_bn="রাঙামাটি", code="CTG-1")
        other_member = User.objects.create_user(
            "other", password="pass12345", phone="01722222222",
            role=User.Role.DIV_SALES, reports_to=self.admin, division=self.chattogram)
        for owner, district, amount in (
            (self.member, self.district, 1000),
            (other_member, other_district, 500),
        ):
            client = Client.objects.create(
                name=f"Client {owner.username}", division=owner.division, district=district, owner=owner)
            Sale.objects.create(
                client=client, user=owner, amount=amount, sold_on=self.today, status=Sale.Status.APPROVED)

        self.login(self.admin)
        response = self.client.get(reverse("dashboard"), {"division": self.dhaka.pk})
        self.assertEqual(response.context["performance"]["sales"], 1000)
        self.assertEqual(response.context["performance"]["active_employees"], 1)
        self.assertEqual(response.context["selected_division"], self.dhaka)
