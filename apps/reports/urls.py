from django.urls import path
from . import views

urlpatterns = [
    path("", views.report_list, name="report_list"),
    path("today/", views.report_today, name="report_today"),
    path("team/", views.report_team, name="report_team"),
    path("edit/<str:day>/", views.report_edit, name="report_edit"),
    path("<int:pk>/", views.report_detail, name="report_detail"),
    path("<int:pk>/review/", views.report_review, name="report_review"),
]
