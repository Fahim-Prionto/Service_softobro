from django.urls import path
from . import views

urlpatterns = [
    path("districts/", views.districts, name="geo_districts"),
    path("upazilas/", views.upazilas, name="geo_upazilas"),
]
