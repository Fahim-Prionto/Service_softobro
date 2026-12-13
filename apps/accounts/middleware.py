from django.conf import settings
from django.shortcuts import redirect
from django.utils import translation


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
                and (user.requires_two_factor or user.two_factor_enabled)
                and not request.session.get("two_factor_verified")
                and request.path not in self.allowed_paths
                and not request.path.startswith("/security/2fa/")
                and not request.path.startswith(static_prefix)):
            return redirect("two_factor_verify" if user.two_factor_enabled else "two_factor_setup")
        return self.get_response(request)
