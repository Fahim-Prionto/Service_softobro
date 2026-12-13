from django.urls import path
from . import views

urlpatterns = [
    path("", views.followup_list, name="followup_list"),
    path("new/", views.followup_create, name="followup_create"),
    path("<int:pk>/done/", views.followup_done, name="followup_done"),
    path("<int:pk>/cancel/", views.followup_cancel, name="followup_cancel"),
]
