from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from . import views

urlpatterns = [
    path("healthz/", views.healthz, name="healthz"),
    path("protected-media/<path:relative_path>", views.protected_media, name="protected_media"),
    path("admin/", admin.site.urls),
    path("clients/", include("apps.clients.urls")),
    path("visits/", include("apps.visits.urls")),
    path("followups/", include("apps.followups.urls")),
    path("reports/", include("apps.reports.urls")),
    path("attendance/", include("apps.attendance.urls")),
    path("notifications/", include("apps.notifications.urls")),
    path("", include("apps.performance.urls")),
    path("audit/", include("apps.audit.urls")),
    path("geo/", include("apps.geo.urls")),
    path("crm/", include("apps.marketing.urls")),
    path("", include("apps.accounts.urls")),
]

handler403 = "config.views.error_403"
handler404 = "config.views.error_404"
handler500 = "config.views.error_500"
