from django.urls import path
from . import views

urlpatterns = [
    path("", views.visit_list, name="visit_list"),
    path("map/", views.visit_map, name="visit_map"),
    path("map/data/", views.visit_map_data, name="visit_map_data"),
    path("start/", views.visit_start, name="visit_start"),
    path("<int:pk>/", views.visit_detail, name="visit_detail"),
    path("<int:pk>/photos/", views.visit_photos, name="visit_photos"),
    path("<int:pk>/correct/", views.visit_correct, name="visit_correct"),
    path("<int:pk>/checkout/", views.visit_checkout, name="visit_checkout"),
]
