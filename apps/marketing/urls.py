from django.urls import path

from . import views

urlpatterns = [
    path("", views.dashboard, name="crm_dashboard"),
    path("leads/new/", views.lead_create, name="crm_lead_create"),
    path("leads/<int:pk>/", views.lead_detail, name="crm_lead_detail"),
    path("leads/<int:pk>/update/", views.lead_update, name="crm_lead_update"),
    path("leads/<int:pk>/note/", views.lead_note, name="crm_lead_note"),
    path("categories/new/", views.category_create, name="crm_category_create"),
]
