from django.contrib.sessions.models import Session
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
import pyotp

from apps.audit.models import AuditLog
from .models import LoginLockout, TwoFactorSettings, User


class TwoFactorTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            "twofa-admin", password="AdminPass2026!", phone="01780000001")
        self.manager = User.objects.create_user(
            "twofa-manager", password="ManagerPass2026!", phone="01780000002",
            role=User.Role.DIV_MANAGER, reports_to=self.admin)

    def login_admin_password(self):
        return self.client.post(reverse("login"), {
            "username": self.admin.username, "password": "AdminPass2026!",
        })

    def finish_admin_setup(self):
        response = self.login_admin_password()
        self.assertRedirects(response, reverse("two_factor_setup"), fetch_redirect_response=False)
        self.client.get(reverse("two_factor_setup"))
        self.admin.refresh_from_db()
        code = pyotp.TOTP(self.admin.totp_secret).now()
        return self.client.post(reverse("two_factor_setup"), {"code": code})

    def test_required_admin_enrolls_totp_with_recovery_codes_and_qr(self):
        response = self.login_admin_password()
        self.assertRedirects(response, reverse("two_factor_setup"), fetch_redirect_response=False)
        setup = self.client.get(reverse("two_factor_setup"))
        self.assertEqual(setup.status_code, 200)
        self.admin.refresh_from_db()
        self.assertEqual(self.client.get(reverse("two_factor_qr")).status_code, 200)
        self.assertIn("image/svg+xml", self.client.get(reverse("two_factor_qr"))["Content-Type"])

        code = pyotp.TOTP(self.admin.totp_secret).now()
        response = self.client.post(reverse("two_factor_setup"), {"code": code})
        self.assertEqual(response.status_code, 200)
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.two_factor_enabled)
        self.assertEqual(len(self.admin.totp_recovery_codes), 8)
        self.assertContains(response, "Save your recovery codes")
        self.assertTrue(AuditLog.objects.filter(action="TWO_FACTOR_ENABLED").exists())
        self.assertNotContains(response, self.admin.totp_secret)

    def test_second_login_requires_totp_and_one_time_recovery_code(self):
        response = self.finish_admin_setup()
        self.assertEqual(response.status_code, 200)
        recovery_code = response.context["codes"][0]
        self.client.post(reverse("logout"))

        response = self.login_admin_password()
        self.assertRedirects(response, reverse("two_factor_verify"), fetch_redirect_response=False)
        code = pyotp.TOTP(self.admin.totp_secret).now()
        response = self.client.post(reverse("two_factor_verify"), {"code": code})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(self.client.session["two_factor_verified"])
        self.client.post(reverse("logout"))

        self.login_admin_password()
        response = self.client.post(reverse("two_factor_verify"), {"code": recovery_code})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(AuditLog.objects.filter(action="TWO_FACTOR_RECOVERY_USED").exists())
        self.client.post(reverse("logout"))
        self.login_admin_password()
        response = self.client.post(reverse("two_factor_verify"), {"code": recovery_code})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(self.client.session.get("two_factor_verified", False))

    def test_admin_policy_can_require_manager_and_admin_can_reset_factor(self):
        self.finish_admin_setup()
        config = TwoFactorSettings.load()
        config.required_roles = ["SUPER_ADMIN", "DIV_MANAGER"]
        config.save()
        self.client.post(reverse("logout"))

        self.assertTrue(self.client.login(username=self.manager.username, password="ManagerPass2026!"))
        response = self.client.get(reverse("profile"))
        self.assertRedirects(response, reverse("two_factor_setup"))

        self.client.logout()
        self.login_admin_password()
        self.client.post(reverse("two_factor_verify"), {
            "code": pyotp.TOTP(self.admin.totp_secret).now(),
        })
        self.manager.totp_secret = pyotp.random_base32()
        self.manager.two_factor_enabled = True
        self.manager.save(update_fields=["totp_secret", "two_factor_enabled"])
        other_client = self.client_class()
        other_client.force_login(self.manager)
        session_key = other_client.session.session_key
        self.assertTrue(Session.objects.filter(session_key=session_key).exists())
        response = self.client.post(reverse("two_factor_reset", args=[self.manager.pk]))
        self.assertRedirects(response, reverse("two_factor_settings"))
        self.manager.refresh_from_db()
        self.assertFalse(self.manager.two_factor_enabled)
        self.assertFalse(self.manager.totp_secret)
        self.assertFalse(Session.objects.filter(session_key=session_key).exists())
        self.assertTrue(AuditLog.objects.filter(action="TWO_FACTOR_RESET").exists())

    def test_super_admin_can_enter_edit_mode_and_save_policy(self):
        self.client.force_login(self.admin)
        url = reverse("two_factor_settings")

        view_response = self.client.get(url)
        self.assertContains(view_response, 'name="action" value="edit"')
        self.assertNotContains(view_response, 'name="action" value="save"')
        self.assertTrue(view_response.context["form"].fields["required_roles"].disabled)

        edit_response = self.client.post(url, {"action": "edit"})
        self.assertContains(edit_response, 'name="action" value="save"')
        self.assertContains(edit_response, "Cancel")
        self.assertFalse(edit_response.context["form"].fields["required_roles"].disabled)

        save_response = self.client.post(url, {
            "action": "save",
            "required_roles": [User.Role.DIV_MANAGER],
        })

        self.assertRedirects(save_response, url)
        self.assertEqual(TwoFactorSettings.load().required_roles, [
            User.Role.SUPER_ADMIN, User.Role.DIV_MANAGER,
        ])

    def test_super_admin_can_toggle_two_factor_system(self):
        self.client.force_login(self.admin)
        url = reverse("two_factor_settings")

        response = self.client.post(url, {"action": "toggle"})
        self.assertRedirects(response, url)
        config = TwoFactorSettings.load()
        self.assertFalse(config.enabled)
        self.assertEqual(config.updated_by, self.admin)

        self.client.post(reverse("logout"))
        response = self.login_admin_password()
        self.assertRedirects(response, reverse("dashboard"), fetch_redirect_response=False)

        self.client.force_login(self.admin)
        self.client.post(url, {"action": "toggle"})
        config.refresh_from_db()
        self.assertTrue(config.enabled)
        self.client.post(reverse("logout"))
        response = self.login_admin_password()
        self.assertRedirects(response, reverse("two_factor_setup"), fetch_redirect_response=False)

        self.assertEqual(
            AuditLog.objects.filter(action="TWO_FACTOR_SYSTEM_TOGGLED").count(), 2)

    def test_failed_totp_audits_without_storing_code_and_uses_login_lockout(self):
        self.finish_admin_setup()
        self.client.post(reverse("logout"))
        self.login_admin_password()
        invalid_code = "000000" if pyotp.TOTP(self.admin.totp_secret).now() != "000000" else "000001"
        for _ in range(5):
            response = self.client.post(reverse("two_factor_verify"), {"code": invalid_code})
        self.assertRedirects(response, reverse("login"), fetch_redirect_response=False)
        lockout = LoginLockout.objects.get(username=self.admin.username, ip_address="127.0.0.1")
        self.assertEqual(lockout.failed_attempts, 5)
        events = AuditLog.objects.filter(action="TWO_FACTOR_FAILED")
        self.assertEqual(events.count(), 5)
        self.assertNotIn(invalid_code, str(list(events.values("details"))))
