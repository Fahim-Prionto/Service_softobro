from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.accounts.models import User

from .constants import CRM_ACCESS_ROLES, CRM_ASSIGNABLE_ROLES
from .forms import (
    LeadCategoryForm, LeadCreateForm, LeadNoteForm, LeadUpdateForm, assignable_users,
)
from .models import Lead, LeadActivity, LeadCategory


def crm_access_required(view):
    @login_required
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if request.user.role not in CRM_ACCESS_ROLES:
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return wrapped


def visible_leads(user):
    qs = Lead.objects.select_related("category", "assigned_to", "created_by")
    if user.role == User.Role.SUPER_ADMIN:
        return qs
    if user.role == User.Role.DIGITAL_MARKETER:
        return qs.filter(Q(assigned_to=user) | Q(created_by=user, assigned_to__isnull=True))
    return qs.filter(
        Q(assigned_to__path__startswith=user.path)
        | Q(created_by__path__startswith=user.path, assigned_to__isnull=True)
    )


def lead_update_note(changes):
    return "; ".join(changes)


@crm_access_required
def dashboard(request):
    today = timezone.localdate()
    leads = visible_leads(request.user)
    q, category, source, assignee = (
        request.GET.get(key, "") for key in ("q", "category", "source", "assigned_to"))
    if q:
        leads = leads.filter(Q(name__icontains=q) | Q(phone__icontains=q))
    if category:
        leads = leads.filter(category_id=category)
    if source:
        leads = leads.filter(source=source)
    if assignee:
        leads = leads.filter(assigned_to_id=assignee)

    stages = [
        (value, label, list(leads.filter(status=value)))
        for value, label in Lead.Status.choices
    ]
    visible = visible_leads(request.user)
    active_leads = visible.exclude(status__in=[Lead.Status.WON, Lead.Status.LOST])
    due_leads = active_leads.filter(next_follow_up__lte=today).order_by("next_follow_up")
    team_rows = []
    if request.user.role == User.Role.SUPER_ADMIN:
        team_rows = User.objects.filter(
            role__in=CRM_ASSIGNABLE_ROLES, is_active=True
        ).annotate(
            lead_count=Count("marketing_leads"),
            due_count=Count(
                "marketing_leads",
                filter=Q(marketing_leads__next_follow_up__lte=today)
                & ~Q(marketing_leads__status__in=[Lead.Status.WON, Lead.Status.LOST]),
            ),
        ).order_by("first_name", "last_name")

    return render(request, "marketing/dashboard.html", {
        "stages": stages,
        "status_choices": Lead.Status.choices,
        "total_leads": visible.count(),
        "open_leads": active_leads.count(),
        "due_leads": due_leads,
        "due_count": due_leads.count(),
        "overdue_count": due_leads.filter(next_follow_up__lt=today).count(),
        "won_count": visible.filter(status=Lead.Status.WON).count(),
        "categories": LeadCategory.objects.all(),
        "sources": Lead.Source.choices,
        "selected_q": q,
        "selected_category": category,
        "selected_source": source,
        "selected_assignee": assignee,
        "assignees": assignable_users(request.user),
        "team_rows": team_rows,
        "today": today,
    })


@crm_access_required
def lead_create(request):
    form = LeadCreateForm(request.POST or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            lead = form.save(commit=False)
            lead.created_by = request.user
            lead.save()
            LeadActivity.objects.create(
                lead=lead, actor=request.user, kind=LeadActivity.Kind.CREATED,
                note=_("Lead added to the CRM."),
            )
        messages.success(request, _("Lead added."))
        return redirect("crm_lead_detail", pk=lead.pk)
    return render(request, "marketing/lead_form.html", {"form": form, "title": _("Add lead")})


@crm_access_required
def lead_detail(request, pk):
    lead = get_object_or_404(visible_leads(request.user), pk=pk)
    return render(request, "marketing/lead_detail.html", {
        "lead": lead,
        "update_form": LeadUpdateForm(instance=lead, user=request.user),
        "note_form": LeadNoteForm(),
        "activities": lead.activities.select_related("actor")[:50],
    })


@crm_access_required
@require_POST
def lead_update(request, pk):
    lead = get_object_or_404(visible_leads(request.user), pk=pk)
    old_status = lead.get_status_display()
    old_assignee = lead.assigned_to.display_name if lead.assigned_to else _("Unassigned")
    old_follow_up = lead.next_follow_up
    form = LeadUpdateForm(request.POST, instance=lead, user=request.user)
    if form.is_valid():
        with transaction.atomic():
            updated = form.save()
            changes = []
            if old_status != updated.get_status_display():
                changes.append(_("Status: %(value)s") % {"value": updated.get_status_display()})
            new_assignee = updated.assigned_to.display_name if updated.assigned_to else _("Unassigned")
            if old_assignee != new_assignee:
                changes.append(_("Assigned to: %(value)s") % {"value": new_assignee})
            if old_follow_up != updated.next_follow_up:
                changes.append(_("Next follow-up: %(value)s") % {
                    "value": updated.next_follow_up or _("Not scheduled")})
            if changes:
                LeadActivity.objects.create(
                    lead=updated, actor=request.user, kind=LeadActivity.Kind.UPDATED,
                    note=lead_update_note(changes),
                )
        messages.success(request, _("Lead updated."))
    else:
        messages.error(request, _("Lead not updated: %(errors)s") % {
            "errors": "; ".join(error for errors in form.errors.values() for error in errors)})
    return redirect("crm_lead_detail", pk=pk)


@crm_access_required
@require_POST
def lead_note(request, pk):
    lead = get_object_or_404(visible_leads(request.user), pk=pk)
    form = LeadNoteForm(request.POST)
    if form.is_valid():
        with transaction.atomic():
            activity = form.save(commit=False)
            activity.lead = lead
            activity.actor = request.user
            activity.kind = LeadActivity.Kind.NOTE
            activity.save()
            lead.save(update_fields=["updated_at"])
        messages.success(request, _("Follow-up note saved."))
    else:
        messages.error(request, _("Note not saved: %(errors)s") % {
            "errors": "; ".join(error for errors in form.errors.values() for error in errors)})
    return redirect("crm_lead_detail", pk=pk)


@crm_access_required
def category_create(request):
    if request.user.role != User.Role.SUPER_ADMIN:
        raise PermissionDenied
    form = LeadCategoryForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        category = form.save()
        messages.success(request, _("Category %(name)s added.") % {"name": category.name})
        return redirect("crm_dashboard")
    return render(request, "marketing/category_form.html", {"form": form})
