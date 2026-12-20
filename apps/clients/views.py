from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.accounts.exports import xlsx_response
from .forms import ClientForm, ContactForm
from .models import Client


def visible_clients(user):
    return user.scope(Client.objects.select_related("division", "district", "upazila", "owner"), "owner")


def can_edit(user, client):
    return user.role != user.Role.DIV_MANAGER and (
        client.owner_id == user.pk or user.can_manage(client.owner))


@login_required
def client_list(request):
    qs = visible_clients(request.user)
    q, status, mine = request.GET.get("q", ""), request.GET.get("status", ""), request.GET.get("mine", "")
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(phone__icontains=q) | Q(contacts__name__icontains=q)).distinct()
    if status:
        qs = qs.filter(status=status)
    if mine:
        qs = qs.filter(owner=request.user)
    if request.GET.get("export") == "xlsx":
        return xlsx_response(request, "clients", [
            "Client", "Type", "Phone", "Status", "Division", "District", "Upazila", "Address", "Interested in", "Owner", "Created"],
            ([c.name, c.get_client_type_display(), c.phone, c.get_status_display(), c.division.name_en, c.district.name_en,
              c.upazila.name_en if c.upazila else "", c.address, c.service_interest, c.owner.display_name, c.created_at]
             for c in qs), "clients")
    page = Paginator(qs, 25).get_page(request.GET.get("page"))
    return render(request, "clients/list.html", {
        "page": page, "q": q, "status": status, "mine": mine, "statuses": Client.Status.choices})


@login_required
def client_create(request):
    u = request.user
    form = ClientForm(request.POST or None, initial={
        "division": u.division_id, "district": u.district_id, "upazila": u.upazila_id})
    if request.method == "POST" and form.is_valid():
        client = form.save(commit=False)
        client.owner = u
        client.save()
        messages.success(request, _("Client added. You can now add contact persons."))
        return redirect("client_detail", pk=client.pk)
    return render(request, "clients/form.html", {"form": form, "title": _("Add client")})


@login_required
def client_detail(request, pk):
    client = get_object_or_404(visible_clients(request.user), pk=pk)
    editable = can_edit(request.user, client)
    return render(request, "clients/detail.html", {
        "c": client, "editable": editable, "contacts": client.contacts.all(),
        "visits": client.visits.select_related("user")[:10],
        "contact_form": ContactForm() if editable else None})


@login_required
def client_edit(request, pk):
    client = get_object_or_404(visible_clients(request.user), pk=pk)
    if not can_edit(request.user, client):
        raise PermissionDenied
    form = ClientForm(request.POST or None, instance=client)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, _("Client updated."))
        return redirect("client_detail", pk=pk)
    return render(request, "clients/form.html", {
        "form": form, "title": _("Edit %(name)s") % {"name": client.name}})


@login_required
@require_POST
def contact_add(request, pk):
    client = get_object_or_404(visible_clients(request.user), pk=pk)
    if not can_edit(request.user, client):
        raise PermissionDenied
    form = ContactForm(request.POST)
    if form.is_valid():
        c = form.save(commit=False)
        c.client = client
        c.save()
        messages.success(request, _("Contact person added."))
    else:
        messages.error(request, _("Contact not saved: %(errors)s") % {
            "errors": "; ".join(e for l in form.errors.values() for e in l)})
    return redirect("client_detail", pk=pk)
