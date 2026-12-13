from django.apps import AppConfig


class AuditConfig(AppConfig):
    name = "apps.audit"

    def ready(self):
        from django.contrib.auth.signals import user_logged_in, user_login_failed
        from .services import log

        def ok(sender, request, user, **kw):
            log(request if request is not None and hasattr(request, "META") else user, "LOGIN", user,
                f"{user.display_name} logged in")

        def failed(sender, credentials, request=None, **kw):
            log(None, "LOGIN_FAILED", None, "Failed login attempt", username=str(credentials.get("username", ""))[:150],
                _request=request)

        user_logged_in.connect(ok, dispatch_uid="audit_login_ok")
        user_login_failed.connect(failed, dispatch_uid="audit_login_failed")
