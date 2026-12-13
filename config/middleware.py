import logging

from django.core.exceptions import PermissionDenied

security_logger = logging.getLogger("security")


class SecurityEventLoggingMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        if isinstance(exception, PermissionDenied):
            user_id = request.user.pk if request.user.is_authenticated else "anonymous"
            security_logger.warning(
                "Permission denied user=%s method=%s path=%s",
                user_id, request.method, request.path,
            )
        return None
