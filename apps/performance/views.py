from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.accounts.exports import xlsx_response
from apps.accounts.models import User
from apps.audit.services import log
from apps.notifications.services import notify_sale_decision
from .forms import SaleForm, SettingsForm, SlabForm
from .models import CommissionRecord, CommissionSettings, CommissionSlab, Sale, Target
from .services import calculate_month, locked, month_actuals
from .utils import month_bounds, parse_ym

SALE = Sale.Status
METRICS = Target.Metric.choices


def _ym(request, source="GET"):
    t = timezone.localdate()
    y, m = parse_ym(getattr(request, source).get("ym")) or (t.year, t.month)
    return y, m, f"{y}-{m:02d}"


def _admin_only(user):
    if user.role != User.Role.SUPER_ADMIN:
        raise PermissionDenied


# ------------------------------------------------------------------ sales
def visible_sales(user):
    return user.scope(Sale.objects.select_related("client", "user"), "user")


@login_required
def sale_list(request):
    me = request.user
    has_team = bool(me.creatable_roles())
    scope = request.GET.get("scope", "mine") if has_team else "mine"
    qs = visible_sales(me)
    qs = qs.filter(user=me) if scope == "mine" else qs.exclude(user=me)
    status, ym = request.GET.get("status", ""), request.GET.get("ym", "")
    if status:
        qs = qs.filter(status=status)
    if parse_ym(ym):
        a, b = month_bounds(*parse_ym(ym))
        qs = qs.filter(sold_on__gte=a, sold_on__lt=b)
    if request.GET.get("export") == "xlsx":
        return xlsx_response(request, "sales", ["Date", "Client", "Salesperson", "Amount", "Collected", "Status", "Approved/rejected by", "Reject reason", "Note"], (
            [s.sold_on, s.client.name, s.user.display_name, s.amount, s.collected_amount, s.get_status_display(),
             s.approved_by.display_name if s.approved_by else "", s.reject_reason, s.note]
            for s in qs.select_related("approved_by")), "sales")
    totals = qs.filter(status=SALE.APPROVED).aggregate(a=Sum("amount"), c=Sum("collected_amount"))
    page = Paginator(qs, 25).get_page(request.GET.get("page"))
    for s in page:
        s.can_review = s.user_id != me.pk and me.can_manage(s.user)
    return render(request, "performance/sale_list.html", {
        "page": page, "scope": scope, "has_team": has_team, "status": status, "ym": ym,
        "totals": totals, "statuses": SALE.choices})


@login_required
def sale_create(request):
    form = SaleForm(request.POST or None, user=request.user, initial={"client": request.GET.get("client")})
    if request.method == "POST" and form.is_valid():
        s = form.save(commit=False)
        s.user = request.user
        s.save()
        messages.success(request, _("Sale submitted. It counts after your manager approves it."))
        return redirect("sale_list")
    return render(request, "performance/sale_form.html", {"form": form})


def _reviewable_sale(request, pk):
    s = get_object_or_404(visible_sales(request.user), pk=pk)
    if not request.user.can_manage(s.user):
        raise PermissionDenied
    return s


def _blocked(request, s):
    if locked(s):
        messages.error(request, _("Commission for that month is already paid, so this sale can no longer change."))
        return True
    return False


@login_required
@require_POST
def sale_approve(request, pk):
    s = _reviewable_sale(request, pk)
    if s.status == SALE.PENDING and not _blocked(request, s):
        s.status, s.approved_by, s.approved_at = SALE.APPROVED, request.user, timezone.now()
        s.save()
        if s.client.status != "WON":
            s.client.status = "WON"
            s.client.save(update_fields=["status"])
        log(request, "SALE_APPROVE", s, f"Approved sale of {s.amount} by {s.user.display_name} ({s.client.name})")
        notify_sale_decision(s.user, s.pk, True, "/sales/")
        messages.success(request, _("Sale approved."))
    return redirect(request.META.get("HTTP_REFERER") or "sale_list")


@login_required
@require_POST
def sale_reject(request, pk):
    s = _reviewable_sale(request, pk)
    reason = request.POST.get("reason", "").strip()[:250]
    if not reason:
        messages.error(request, _("Please give a reason for rejecting."))
    elif s.status == SALE.PENDING:
        s.status, s.reject_reason, s.approved_by, s.approved_at = SALE.REJECTED, reason, request.user, timezone.now()
        s.save()
        log(request, "SALE_REJECT", s, f"Rejected sale of {s.amount} by {s.user.display_name}", reason=reason)
        notify_sale_decision(s.user, s.pk, False, "/sales/")
        messages.success(request, _("Sale rejected."))
    return redirect(request.META.get("HTTP_REFERER") or "sale_list")


@login_required
@require_POST
def sale_collect(request, pk):
    s = _reviewable_sale(request, pk)
    try:
        c = Decimal(request.POST.get("collected_amount", ""))
    except InvalidOperation:
        c = None
    if s.status != SALE.APPROVED or c is None or not 0 <= c <= s.amount:
        messages.error(request, _("Collected amount must be between 0 and the sale amount, on an approved sale."))
    elif not _blocked(request, s):
        s.collected_amount = c
        s.save(update_fields=["collected_amount"])
        log(request, "SALE_COLLECTED", s, f"Collected amount of sale by {s.user.display_name} set to {c}", amount=s.amount)
        messages.success(request, _("Collected amount updated."))
    return redirect(request.META.get("HTTP_REFERER") or "sale_list")


# ---------------------------------------------------------------- targets
def _rows(users, y, m):
    ids = [u.pk for u in users]
    actual = month_actuals(ids, y, m)
    tg = {}
    for t in Target.objects.filter(user_id__in=ids, year=y, month=m):
        tg.setdefault(t.user_id, {})[t.metric] = t.value
    rows = []
    for u in users:
        cells = []
        for metric, label in METRICS:
            a, t = actual[u.pk][metric], tg.get(u.pk, {}).get(metric)
            pct = int(a * 100 / t) if t else None
            cells.append({"metric": metric, "label": label, "actual": a, "target": t, "pct": pct,
                          "w": min(pct, 100) if pct is not None else 0})
        rows.append({"u": u, "cells": cells})
    return rows


@login_required
def targets(request):
    me = request.user
    y, m, ym = _ym(request)
    mine = _rows([me], y, m)[0]["cells"]
    team_rows, page = [], None
    if me.creatable_roles():
        qs = me.visible_users().exclude(pk=me.pk).filter(is_active=True).order_by("role", "first_name")
        q = request.GET.get("q", "")
        if q:
            qs = qs.filter(Q(first_name__icontains=q) | Q(phone__icontains=q))
        page = Paginator(qs, 50).get_page(request.GET.get("page"))
        team_rows = _rows(list(page), y, m)
    return render(request, "performance/targets.html", {"mine": mine, "team_rows": team_rows, "page": page,
                                                        "ym": ym, "q": request.GET.get("q", ""), "metrics": METRICS})


@login_required
def targets_set(request):
    me = request.user
    if not me.creatable_roles():
        raise PermissionDenied
    y, m, ym = _ym(request, "POST" if request.method == "POST" else "GET")
    qs = me.visible_users().exclude(pk=me.pk).filter(is_active=True).order_by("role", "first_name")
    q = request.GET.get("q", "")
    if q:
        qs = qs.filter(Q(first_name__icontains=q) | Q(phone__icontains=q))
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    users = list(page)
    if request.method == "POST":
        saved = 0
        for u in users:                                    # only people on this page and inside my team
            for metric, _ in METRICS:
                raw = request.POST.get(f"t_{u.pk}_{metric}", "").strip()
                if raw == "":
                    continue
                try:
                    v = Decimal(raw)
                except InvalidOperation:
                    continue
                if v < 0:
                    continue
                Target.objects.update_or_create(user=u, metric=metric, year=y, month=m,
                                                defaults={"value": v, "set_by": me})
                saved += 1
        log(request, "TARGETS_SET", None, f"Set {saved} target value(s) for {ym}", month=ym)
        messages.success(request, f"{saved} target value(s) saved.")
        return redirect(f"{request.path}?ym={ym}&page={page.number}&q={q}")
    cur = {(t.user_id, t.metric): t.value for t in Target.objects.filter(user__in=users, year=y, month=m)}
    rows = [{"u": u, "cells": [{"name": f"t_{u.pk}_{k}", "value": cur.get((u.pk, k), "")} for k, _ in METRICS]} for u in users]
    return render(request, "performance/targets_set.html", {"rows": rows, "page": page, "ym": ym, "q": q, "metrics": METRICS})


# ------------------------------------------------------------- commission
@login_required
def commission_list(request):
    me = request.user
    has_team = bool(me.creatable_roles())
    scope = request.GET.get("scope", "mine") if has_team else "mine"
    y, m, ym = _ym(request)
    if scope == "mine":
        qs, total = CommissionRecord.objects.filter(user=me), None
    else:
        qs = me.scope(CommissionRecord.objects.select_related("user"), "user").exclude(user=me) \
            .filter(year=y, month=m).order_by("-total")
        total = qs.aggregate(t=Sum("total"))["t"] or 0
    if request.GET.get("export") == "xlsx":
        return xlsx_response(request, "commission", [
            "Month", "Name", "Role", "Phone", "Sales base", "Revenue target", "Achievement %", "Rate %", "Personal commission",
            "Team base", "Override %", "Override commission", "Total", "Basis", "Status", "Paid at"], (
            [f"{r.year}-{r.month:02d}", r.user.display_name, r.user.get_role_display(), r.user.phone, r.personal_base,
             r.revenue_target, r.achievement_pct, r.personal_rate, r.personal_commission, r.team_base, r.override_rate,
             r.override_commission, r.total, r.basis, r.get_status_display(), r.paid_at or ""]
            for r in qs.select_related("user")), "commission")
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    return render(request, "performance/commission_list.html", {
        "page": page, "scope": scope, "has_team": has_team, "ym": ym, "total": total,
        "is_admin": me.role == User.Role.SUPER_ADMIN})


@login_required
def commission_slip(request, pk):
    record = get_object_or_404(
        request.user.scope(CommissionRecord.objects.select_related("user"), "user"), pk=pk)
    return render(request, "performance/commission_slip.html", {"record": record})


@login_required
@require_POST
def commission_calculate(request):
    _admin_only(request.user)
    y, m, ym = _ym(request, "POST")
    n = calculate_month(y, m)
    log(request, "COMMISSION_CALC", None, f"Calculated commission for {ym} ({n} records)", month=ym, records=n)
    messages.success(request, _("Commission calculated for %(ym)s: %(count)s record(s). Paid records were left unchanged.") % {
        "ym": ym, "count": n})
    return redirect(f"/commission/?scope=team&ym={ym}")


@login_required
@require_POST
def commission_paid(request, pk):
    _admin_only(request.user)
    r = get_object_or_404(CommissionRecord, pk=pk)
    r.status, r.paid_at, r.paid_by = CommissionRecord.Status.PAID, timezone.now(), request.user
    r.save()
    log(request, "COMMISSION_PAID", r, f"Marked paid: {r.user.display_name} {r.year}-{r.month:02d}", total=r.total)
    messages.success(request, _("Marked paid: %(name)s.") % {"name": r.user.display_name})
    return redirect(request.META.get("HTTP_REFERER") or "commission_list")


@login_required
@require_POST
def commission_paid_all(request):
    _admin_only(request.user)
    y, m, ym = _ym(request, "POST")
    n = CommissionRecord.objects.filter(year=y, month=m, status=CommissionRecord.Status.CALCULATED).update(
        status=CommissionRecord.Status.PAID, paid_at=timezone.now(), paid_by=request.user)
    log(request, "COMMISSION_PAID", None, f"Marked {n} record(s) paid for {ym}", month=ym, records=n)
    messages.success(request, _("%(count)s record(s) marked paid for %(ym)s.") % {"count": n, "ym": ym})
    return redirect(f"/commission/?scope=team&ym={ym}")


@login_required
def commission_settings(request):
    _admin_only(request.user)
    cfg = CommissionSettings.load()
    sform, slab_form = SettingsForm(instance=cfg), SlabForm()
    if request.method == "POST":
        if request.POST.get("action") == "settings":
            sform = SettingsForm(request.POST, instance=cfg)
            if sform.is_valid():
                sform.save()
                log(request, "COMMISSION_SETTINGS", cfg, "Changed commission settings", fields=sform.changed_data,
                    basis=sform.cleaned_data["basis"], div_sales=sform.cleaned_data["override_div_sales_pct"],
                    div_manager=sform.cleaned_data["override_div_manager_pct"])
                messages.success(request, _("Settings saved. Recalculate a month to apply them."))
                return redirect("commission_settings")
        else:
            slab_form = SlabForm(request.POST)
            if slab_form.is_valid():
                slab_form.save()
                log(request, "SLAB_ADD", None, f"Added slab {slab_form.cleaned_data['achievement_from_pct']}% -> {slab_form.cleaned_data['rate_pct']}%")
                messages.success(request, _("Slab added. Recalculate a month to apply it."))
                return redirect("commission_settings")
    return render(request, "performance/commission_settings.html", {
        "sform": sform, "slab_form": slab_form, "slabs": CommissionSlab.objects.all()})


@login_required
@require_POST
def slab_delete(request, pk):
    _admin_only(request.user)
    slab = get_object_or_404(CommissionSlab, pk=pk)
    log(request, "SLAB_DELETE", None, f"Deleted slab {slab.achievement_from_pct}% -> {slab.rate_pct}%")
    slab.delete()
    return redirect("commission_settings")
