from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User

from .models import Lead, LeadActivity, LeadCategory


class LeadCrmTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            "admin", password="pass12345", phone="01700000000")
        self.marketer = User.objects.create_user(
            "01710000001", password="pass12345", phone="01710000001",
            first_name="Marketing One", role=User.Role.DIGITAL_MARKETER,
            reports_to=self.admin)
        self.other_marketer = User.objects.create_user(
            "01710000002", password="pass12345", phone="01710000002",
            first_name="Marketing Two", role=User.Role.DIGITAL_MARKETER,
            reports_to=self.admin)
        self.category = LeadCategory.objects.create(name="Education")

    def login(self, user):
        self.client.force_login(user)
        if user.requires_two_factor:
            session = self.client.session
            session["two_factor_verified"] = True
            session.save()

    def make_lead(self, name, assigned_to, **kwargs):
        return Lead.objects.create(
            name=name, phone="01720000000", category=self.category,
            created_by=assigned_to, assigned_to=assigned_to, **kwargs)

    def test_super_admin_can_create_digital_marketer(self):
        self.login(self.admin)
        response = self.client.post(reverse("user_create"), {
            "first_name": "New marketer",
            "phone": "01710000003",
            "password": "pass12345",
            "role": User.Role.DIGITAL_MARKETER,
            "reports_to": self.admin.pk,
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(User.objects.filter(
            phone="01710000003", role=User.Role.DIGITAL_MARKETER).exists())

    def test_marketer_sees_only_own_work_and_is_confined_to_crm(self):
        own = self.make_lead("My lead", self.marketer)
        self.make_lead("Other lead", self.other_marketer)
        self.login(self.marketer)

        response = self.client.get(reverse("crm_dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, own.name)
        self.assertNotContains(response, "Other lead")
        self.assertEqual(
            self.client.get(reverse("client_list")).url, reverse("crm_dashboard"))

    def test_sales_roles_can_use_crm_within_their_reporting_team(self):
        manager = User.objects.create_user(
            "01730000001", password="pass12345", phone="01730000001",
            first_name="Division Manager", role=User.Role.DIV_MANAGER,
            reports_to=self.admin)
        sales = User.objects.create_user(
            "01730000002", password="pass12345", phone="01730000002",
            first_name="Division Sales", role=User.Role.DIV_SALES,
            reports_to=manager)
        district_sales = User.objects.create_user(
            "01730000003", password="pass12345", phone="01730000003",
            first_name="District Sales", role=User.Role.DISTRICT_SALES,
            reports_to=sales)
        other_manager = User.objects.create_user(
            "01730000004", password="pass12345", phone="01730000004",
            first_name="Other Manager", role=User.Role.DIV_MANAGER,
            reports_to=self.admin)
        team_lead = self.make_lead("District team lead", district_sales)
        other_lead = self.make_lead("Different team lead", other_manager)

        for user in (manager, sales, district_sales):
            with self.subTest(role=user.role):
                self.login(user)
                response = self.client.get(reverse("crm_dashboard"))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, team_lead.name)
                self.assertNotContains(response, other_lead.name)
                self.assertContains(response, "Lead CRM")

    def test_manager_can_create_and_assign_lead_to_team_member(self):
        manager = User.objects.create_user(
            "01730000005", password="pass12345", phone="01730000005",
            first_name="Division Manager", role=User.Role.DIV_MANAGER,
            reports_to=self.admin)
        sales = User.objects.create_user(
            "01730000006", password="pass12345", phone="01730000006",
            first_name="Division Sales", role=User.Role.DIV_SALES,
            reports_to=manager)
        self.login(manager)
        form_response = self.client.get(reverse("crm_lead_create"))
        self.assertContains(form_response, sales.display_name)
        self.assertNotContains(form_response, sales.username)

        response = self.client.post(reverse("crm_lead_create"), {
            "name": "Manager-assigned lead",
            "phone": "01740000001",
            "source": Lead.Source.FACEBOOK,
            "category": self.category.pk,
            "assigned_to": sales.pk,
        })

        self.assertEqual(response.status_code, 302)
        lead = Lead.objects.get(phone="01740000001")
        self.assertEqual(lead.created_by, manager)
        self.assertEqual(lead.assigned_to, sales)
        response = self.client.post(reverse("crm_lead_update", args=[lead.pk]), {
            "status": Lead.Status.CONNECTED,
            "assigned_to": sales.pk,
            "next_follow_up": "",
        })
        self.assertEqual(response.status_code, 302)
        lead.refresh_from_db()
        self.assertEqual(lead.status, Lead.Status.CONNECTED)

    def test_super_admin_dashboard_shows_followups_and_team_workload(self):
        due_date = timezone.localdate() - timedelta(days=1)
        lead = self.make_lead(
            "Due lead", self.marketer, next_follow_up=due_date)
        self.login(self.admin)

        response = self.client.get(reverse("crm_dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, lead.name)
        self.assertContains(response, self.marketer.display_name)
        self.assertEqual(response.context["due_count"], 1)
        self.assertEqual(response.context["overdue_count"], 1)
        self.assertEqual(self.client.get(reverse("crm_lead_create")).status_code, 200)
        self.assertEqual(
            self.client.get(reverse("crm_lead_detail", args=[lead.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("crm_category_create")).status_code, 200)

    def test_duplicate_phone_is_rejected_when_adding_lead(self):
        self.make_lead("Existing", self.marketer)
        self.login(self.marketer)

        response = self.client.post(reverse("crm_lead_create"), {
            "name": "Duplicate",
            "phone": "01720000000",
            "source": Lead.Source.FACEBOOK,
            "category": self.category.pk,
            "assigned_to": self.marketer.pk,
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "A lead with this phone number already exists.")
        self.assertEqual(Lead.objects.count(), 1)

    def test_new_lead_followup_date_defaults_to_today(self):
        self.login(self.marketer)

        response = self.client.get(reverse("crm_lead_create"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["form"]["next_follow_up"].value(), timezone.localdate())

    def test_only_super_admin_can_manage_categories(self):
        self.login(self.marketer)
        response = self.client.get(reverse("crm_category_create"))
        self.assertEqual(response.status_code, 403)

    def test_status_assignment_and_note_are_recorded_in_lead_history(self):
        lead = self.make_lead("History lead", self.marketer)
        self.login(self.admin)
        response = self.client.post(reverse("crm_lead_update", args=[lead.pk]), {
            "status": Lead.Status.FOLLOW_UP,
            "assigned_to": self.other_marketer.pk,
            "next_follow_up": timezone.localdate().isoformat(),
        })
        self.assertEqual(response.status_code, 302)
        lead.refresh_from_db()
        self.assertEqual(lead.status, Lead.Status.FOLLOW_UP)
        self.assertEqual(lead.assigned_to, self.other_marketer)
        update = lead.activities.get(kind=LeadActivity.Kind.UPDATED)
        self.assertIn("Status:", update.note)
        self.assertIn(self.other_marketer.display_name, update.note)

        response = self.client.post(reverse("crm_lead_note", args=[lead.pk]), {
            "note": "Spoke with the customer; send the proposal tomorrow.",
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(lead.activities.filter(
            kind=LeadActivity.Kind.NOTE,
            note="Spoke with the customer; send the proposal tomorrow.",
            actor=self.admin,
        ).exists())
