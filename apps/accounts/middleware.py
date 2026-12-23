from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.utils import translation

from .two_factor import two_factor_system_enabled


class DivisionManagerReadOnlyMiddleware:
    allowed_write_views = {
        "logout",
        "profile",
        "language_switch",
        "password_change",
        "crm_lead_create",
        "crm_lead_update",
        "crm_lead_note",
        "two_factor_setup",
        "two_factor_verify",
        "two_factor_disable",
        "attendance_check_in",
        "attendance_check_out",
        "notifications:mark_read",
        "notifications:mark_all_read",
    }
    form_views = {
        "client_create", "client_edit", "followup_create", "visit_start", "visit_correct",
        "attendance_correct", "leave_request",
        "report_edit", "sale_create", "targets_set", "user_create", "user_edit",
    }

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        if (not request.user.is_authenticated
                or request.user.role != request.user.Role.DIV_MANAGER):
            return None

        view_name = request.resolver_match.view_name
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            if view_name not in self.allowed_write_views:
                raise PermissionDenied
        elif request.method == "GET" and view_name in self.form_views:
            raise PermissionDenied
        return None


class DigitalMarketingAccessMiddleware:
    allowed_views = {
        "crm_dashboard", "crm_lead_create", "crm_lead_detail", "crm_lead_update",
        "crm_lead_note", "crm_category_create", "logout", "profile", "language_switch",
        "password_change", "two_factor_setup", "two_factor_qr", "two_factor_verify",
        "two_factor_disable",
    }

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        if (request.user.is_authenticated
                and request.user.role == request.user.Role.DIGITAL_MARKETER
                and request.resolver_match.view_name not in self.allowed_views
                and not request.path.startswith("/static/")):
            from django.shortcuts import redirect

            return redirect("crm_dashboard")
        return None


class MustChangePasswordMiddleware:
    allowed_paths = {"/login/", "/logout/", "/password/", "/healthz/"}

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = request.user
        static_prefix = "/" + settings.STATIC_URL.lstrip("/")
        if (user.is_authenticated and getattr(user, "must_change_password", False)
                and request.path not in self.allowed_paths
                and not request.path.startswith(static_prefix)):
            return redirect("password_change")
        return self.get_response(request)


class UserLanguageMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        language = request.session.get("django_language")
        if language not in ("en", "bn") and request.user.is_authenticated:
            language = getattr(request.user, "language", "en")
        if language in ("en", "bn"):
            translation.activate(language)
            request.LANGUAGE_CODE = language
        return self.get_response(request)


class TwoFactorMiddleware:
    allowed_paths = {"/login/", "/logout/", "/password/", "/healthz/"}

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = request.user
        static_prefix = "/" + settings.STATIC_URL.lstrip("/")
        if (user.is_authenticated and not user.must_change_password
                and two_factor_system_enabled()
                and (user.requires_two_factor or user.two_factor_enabled)
                and not request.session.get("two_factor_verified")
                and request.path not in self.allowed_paths
                and not request.path.startswith("/security/2fa/")
                and not request.path.startswith(static_prefix)):
            return redirect("two_factor_verify" if user.two_factor_enabled else "two_factor_setup")
        return self.get_response(request)
