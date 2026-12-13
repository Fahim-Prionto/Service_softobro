from django.contrib.sessions.models import Session
from django.test import TestCase
from django.urls import reverse

from apps.accounts.forms import UserCreateForm
from apps.audit.models import AuditLog
from .models import LoginLockout, User


class AuthenticationSecurityTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            "admin", password="AdminPass2026!", phone="01700000000")
        self.user = User.objects.create_user(
            "01711111111", password="TempPass2026!", phone="01711111111",
            role=User.Role.DIV_SALES, must_change_password=True)

    def test_login_accepts_email_case_insensitively(self):
        self.user.email = "sales@example.com"
        self.user.must_change_password = False
        self.user.save(update_fields=["email", "must_change_password"])

        response = self.client.post(reverse("login"), {
            "username": "SALES@EXAMPLE.COM", "password": "TempPass2026!",
        })

        self.assertRedirects(response, reverse("dashboard"), fetch_redirect_response=False)

    def test_duplicate_email_does_not_authenticate_ambiguous_account(self):
        self.user.email = "shared@example.com"
        self.user.save(update_fields=["email"])
        User.objects.create_user(
            "duplicate", password="OtherPass2026!", phone="01711111112",
            email="SHARED@example.com", role=User.Role.DIV_SALES)

        response = self.client.post(reverse("login"), {
            "username": "shared@example.com", "password": "TempPass2026!",
        })

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_user_creation_rejects_duplicate_email_case_insensitively(self):
        self.user.email = "sales@example.com"
        self.user.save(update_fields=["email"])

        form = UserCreateForm(data={"email": "SALES@example.com"}, creator=self.admin)

        self.assertIn("email", form.errors)

    def test_login_lockout_and_superuser_unlock(self):
        url = reverse("login")
        for _ in range(5):
            self.client.post(url, {"username": self.user.phone, "password": "wrong"})
        lock = LoginLockout.objects.get(username=self.user.username, ip_address="127.0.0.1")
        self.assertTrue(lock.is_locked)
        self.assertEqual(lock.failed_attempts, 5)
        self.assertTrue(AuditLog.objects.filter(action="LOGIN_LOCKED").exists())

        response = self.client.post(url, {"username": self.user.phone, "password": "TempPass2026!"})
        self.assertContains(response, "Too many attempts. Try again later.")

        self.client.force_login(self.admin)
        session = self.client.session
        session["two_factor_verified"] = True
        session.save()
        self.assertContains(self.client.get(reverse("locked_accounts")), self.user.username)
        self.client.post(reverse("unlock_account", args=[lock.pk]))
        lock.refresh_from_db()
        self.assertFalse(lock.is_locked)

    def test_first_login_requires_password_change_and_clears_flag(self):
        self.client.post(reverse("login"), {
            "username": self.user.phone, "password": "TempPass2026!"})
        response = self.client.get(reverse("dashboard"))
        self.assertRedirects(response, reverse("password_change"))

        response = self.client.post(reverse("password_change"), {
            "old_password": "TempPass2026!",
            "new_password1": "ChangedPass2026!",
            "new_password2": "ChangedPass2026!",
        })
        self.assertRedirects(response, reverse("profile"))
        self.user.refresh_from_db()
        self.assertFalse(self.user.must_change_password)
        self.assertEqual(self.client.get(reverse("profile")).status_code, 200)

    def test_deactivation_and_password_change_delete_sessions(self):
        self.client.force_login(self.user)
        session_key = self.client.session.session_key
        self.assertTrue(Session.objects.filter(session_key=session_key).exists())

        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        self.assertFalse(Session.objects.filter(session_key=session_key).exists())
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 302)

        self.user.is_active = True
        self.user.save(update_fields=["is_active"])
        self.client.force_login(self.user)
        session_key = self.client.session.session_key
        self.user.set_password("AnotherPass2026!")
        self.user.save(update_fields=["password"])
        self.assertFalse(Session.objects.filter(session_key=session_key).exists())
