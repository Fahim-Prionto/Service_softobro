from django.urls import path

from . import views

urlpatterns = [
    path("", views.attendance_dashboard, name="attendance_dashboard"),
    path("check-in/", views.attendance_check_in, name="attendance_check_in"),
    path("check-out/<int:pk>/", views.attendance_check_out, name="attendance_check_out"),
    path("records/", views.attendance_list, name="attendance_list"),
    path("export/monthly/", views.attendance_monthly_export, name="attendance_monthly_export"),
    path("records/<int:pk>/", views.attendance_detail, name="attendance_detail"),
    path("records/<int:pk>/correct/", views.attendance_correct, name="attendance_correct"),
    path("settings/", views.attendance_settings, name="attendance_settings"),
    path("leave/", views.leave_list, name="leave_list"),
    path("leave/new/", views.leave_request, name="leave_request"),
    path("leave/<int:pk>/review/", views.leave_review, name="leave_review"),
]
