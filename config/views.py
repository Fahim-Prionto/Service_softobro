import logging
import mimetypes
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from django.conf import settings
from django.db import DatabaseError, connection
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET

logger = logging.getLogger(__name__)


@require_GET
def healthz(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except DatabaseError:
        logger.exception("Health check database query failed")
        return JsonResponse({"status": "unavailable"}, status=503)
    return JsonResponse({"status": "ok"})


@require_GET
def protected_media(request, relative_path):
    if not request.user.is_authenticated:
        raise Http404
    if "\\" in relative_path or "\x00" in relative_path:
        raise Http404
    parts = PurePosixPath(relative_path).parts
    if not parts or any(part in ("", ".", "..") for part in parts) or relative_path.startswith("/"):
        raise Http404

    from apps.accounts.models import User
    from apps.visits.models import VisitPhoto

    allowed = False
    if VisitPhoto.objects.filter(image=relative_path).exists():
        from apps.visits.views import visible_visits
        allowed = VisitPhoto.objects.filter(image=relative_path, visit__in=visible_visits(request.user)).exists()
    else:
        profile_owner = User.objects.filter(photo=relative_path).first()
        allowed = bool(profile_owner and request.user.visible_users().filter(pk=profile_owner.pk).exists())
    if not allowed:
        raise Http404

    try:
        media_root = Path(settings.MEDIA_ROOT).resolve(strict=True)
        file_path = media_root.joinpath(*parts).resolve(strict=True)
        file_path.relative_to(media_root)
    except (OSError, ValueError):
        raise Http404
    if not file_path.is_file():
        raise Http404

    if settings.MEDIA_ACCEL_REDIRECT:
        response = HttpResponse(content_type=mimetypes.guess_type(file_path.name)[0] or "application/octet-stream")
        response["X-Accel-Redirect"] = "/protected-media-internal/" + quote(relative_path, safe="/")
        response["X-Content-Type-Options"] = "nosniff"
        return response
    return FileResponse(file_path.open("rb"), content_type=mimetypes.guess_type(file_path.name)[0])


def error_403(request, exception=None):
    return render(request, "errors/403.html", status=403)


def error_404(request, exception=None):
    return render(request, "errors/404.html", status=404)


def error_500(request):
    return render(request, "errors/500.html", status=500)
