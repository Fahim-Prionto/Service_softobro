from django.urls import path
from . import views as v

urlpatterns = [
    path("sales/", v.sale_list, name="sale_list"),
    path("sales/new/", v.sale_create, name="sale_create"),
    path("sales/<int:pk>/approve/", v.sale_approve, name="sale_approve"),
    path("sales/<int:pk>/reject/", v.sale_reject, name="sale_reject"),
    path("sales/<int:pk>/collect/", v.sale_collect, name="sale_collect"),
    path("targets/", v.targets, name="targets"),
    path("targets/set/", v.targets_set, name="targets_set"),
    path("commission/", v.commission_list, name="commission_list"),
    path("commission/calculate/", v.commission_calculate, name="commission_calculate"),
    path("commission/paid-all/", v.commission_paid_all, name="commission_paid_all"),
    path("commission/<int:pk>/paid/", v.commission_paid, name="commission_paid"),
    path("commission/<int:pk>/slip/", v.commission_slip, name="commission_slip"),
    path("commission/settings/", v.commission_settings, name="commission_settings"),
    path("commission/slabs/<int:pk>/delete/", v.slab_delete, name="slab_delete"),
]
