from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST
from PIL import Image

from apps.followups.services import complete_for_visit, create_from_visit
from apps.accounts.exports import xlsx_response
from apps.audit.services import log
from apps.attendance.models import AttendanceRecord
from apps.geo.models import District
from .forms import VisitCheckoutForm, VisitCorrectionForm, VisitStartForm
from .models import Visit, VisitPhoto
from .utils import distance_m

MAX_PHOTOS, MAX_PHOTO_BYTES = 10, 10 * 1024 * 1024


def visible_visits(user):
    return user.scope(Visit.objects.select_related("user", "client"), "user")


def _dec(v):
    try:
        return Decimal(v).quantize(Decimal("0.000001"))
    except (InvalidOperation, TypeError):
        return None


def save_photos(request, visit):
    saved = skipped = 0
    room = MAX_PHOTOS - visit.photos.count()
    for f in request.FILES.getlist("photos"):
        ok = saved < room and f.size <= MAX_PHOTO_BYTES
        if ok:
            try:
                Image.open(f).verify()
                f.seek(0)
            except Exception:
                ok = False
        if not ok:
            skipped += 1
            continue
        VisitPhoto.objects.create(visit=visit, image=f, taken_at=timezone.now(),
                                  lat=_dec(request.POST.get("photo_lat")), lng=_dec(request.POST.get("photo_lng")))
        saved += 1
    if saved:
        messages.success(request, _("%(count)s photo(s) saved.") % {"count": saved})
    if skipped:
        messages.error(request, _("%(count)s file(s) skipped (not an image, over 10 MB, or more than %(max)s photos).") % {
            "count": skipped, "max": MAX_PHOTOS})


@login_required
def visit_list(request):
    qs = visible_visits(request.user)
    q, date, status = (request.GET.get(k, "") for k in ("q", "date", "status"))
    if q:
        qs = qs.filter(client__name__icontains=q)
    if date:
        qs = qs.filter(check_in_at__date=date)
    if status:
        qs = qs.filter(check_out_at__isnull=(status == "open"))
    if request.GET.get("export") == "xlsx":
        return xlsx_response(request, "visits", [
            "Check-in", "Check-out", "Minutes", "Salesperson", "Role", "Client", "Purpose", "Person met", "Designation",
            "Person's phone", "Outcome", "Notes", "Next action", "Next follow-up", "Latitude", "Longitude",
            "Metres from client", "Division", "District", "Upazila", "Corrected?"], (
            [v.check_in_at, v.check_out_at or "", v.duration_minutes, v.user.display_name, v.user.get_role_display(),
             v.client.name, v.purpose, v.met_person_name, v.met_person_designation, v.met_person_phone, v.outcome, v.notes,
             v.next_action, v.next_followup_date or "", v.check_in_lat, v.check_in_lng, v.distance_from_client_m,
             v.client.division.name_en, v.client.district.name_en, v.client.upazila.name_en if v.client.upazila else "",
             "Yes" if v.corrected_at else ""]
            for v in qs.select_related("client__division", "client__district", "client__upazila")), "visits")
    page = Paginator(qs, 25).get_page(request.GET.get("page"))
    return render(request, "visits/list.html", {"page": page, "q": q, "date": date, "status": status})


@login_required
def visit_start(request):
    open_visit = Visit.objects.filter(user=request.user, check_out_at__isnull=True).first()
    if open_visit:
        messages.info(request, _("Please check out of your open visit first."))
        return redirect("visit_detail", pk=open_visit.pk)
    form = VisitStartForm(request.POST or None, user=request.user,
                          initial={"client": request.GET.get("client")})
    if request.method == "POST" and form.is_valid():
        v = form.save(commit=False)
        v.user, v.check_in_at = request.user, timezone.now()
        c = v.client
        if c.lat is None:
            c.lat, c.lng = v.check_in_lat, v.check_in_lng
            c.save(update_fields=["lat", "lng"])
        else:
            v.distance_from_client_m = distance_m(v.check_in_lat, v.check_in_lng, c.lat, c.lng)
        v.save()
        messages.success(request, _("Checked in. Add photos during the visit and check out when you finish."))
        return redirect("visit_detail", pk=v.pk)
    return render(request, "visits/start.html", {"form": form})


@login_required
def visit_detail(request, pk):
    v = get_object_or_404(visible_visits(request.user), pk=pk)
    mine = v.user_id == request.user.pk
    return render(request, "visits/detail.html", {
        "v": v, "mine": mine, "photos": v.photos.all(),
        "can_correct": (
            request.user.role != "DIV_MANAGER"
            and not v.is_open and not mine and request.user.can_manage(v.user)
        ),
        "checkout_form": VisitCheckoutForm(instance=v) if mine and v.is_open else None})


def _own_open_visit(request, pk):
    v = get_object_or_404(visible_visits(request.user), pk=pk)
    if v.user_id != request.user.pk or not v.is_open:
        raise PermissionDenied
    return v


@login_required
@require_POST
def visit_photos(request, pk):
    v = _own_open_visit(request, pk)
    save_photos(request, v)
    return redirect("visit_detail", pk=pk)


@login_required
@require_POST
def visit_checkout(request, pk):
    v = _own_open_visit(request, pk)
    form = VisitCheckoutForm(request.POST, instance=v)
    if form.is_valid():
        v = form.save(commit=False)
        v.check_out_at = timezone.now()
        v.save()
        complete_for_visit(v)      # close pending follow-ups for this client first
        create_from_visit(v)       # then schedule the next one, if any
        save_photos(request, v)
        messages.success(request, _("Visit completed."))
        return redirect("visit_detail", pk=pk)
    return render(request, "visits/detail.html", {
        "v": Visit.objects.get(pk=pk), "mine": True, "photos": v.photos.all(), "checkout_form": form})


@login_required
def visit_correct(request, pk):
    v = get_object_or_404(visible_visits(request.user), pk=pk)
    if v.is_open or not request.user.can_manage(v.user):
        raise PermissionDenied
    form = VisitCorrectionForm(request.POST or None, instance=v)
    if request.method == "POST" and form.is_valid():
        changed = [f for f in form.changed_data if f != "last_correction_reason"]
        if not changed:
            form.add_error(None, _("Nothing was changed."))
        else:
            before = {f: str(form.initial.get(f, "")) for f in changed}
            v = form.save(commit=False)
            v.corrected_by, v.corrected_at = request.user, timezone.now()
            v.save()
            log(request, "VISIT_CORRECT", v, f"Corrected visit of {v.user.display_name} at {v.client.name}",
                reason=v.last_correction_reason, before=before, after={f: str(getattr(v, f)) for f in changed})
            messages.success(request, _("Visit corrected. The change and your reason are recorded."))
            return redirect("visit_detail", pk=pk)
    return render(request, "visits/correct.html", {"form": form, "v": v})


# ---------------------------------------------------------------- map
def _date(s, default):
    try:
        return date.fromisoformat(s)
    except (TypeError, ValueError):
        return default


def _range(request):
    today = timezone.localdate()
    d_to = _date(request.GET.get("to"), today)
    d_from = _date(request.GET.get("from"), d_to)
    if d_from > d_to:
        d_from, d_to = d_to, d_from
    return max(d_from, d_to - timedelta(days=31)), d_to


def _map_qs(request):
    d_from, d_to = _range(request)
    qs = visible_visits(request.user).filter(check_in_at__date__gte=d_from, check_in_at__date__lte=d_to)
    uid = request.GET.get("user", "")
    if uid.isdigit():
        qs = qs.filter(user_id=int(uid))
    return qs, d_from, d_to


@login_required
def visit_map(request):
    me = request.user
    qs, d_from, d_to = _map_qs(request)
    districts = District.objects.select_related("division")
    if me.role == "DIV_MANAGER":
        districts = districts.filter(division__in=me.divisions_managed())
    elif me.role != "SUPER_ADMIN" and me.division_id:
        districts = districts.filter(division_id=me.division_id)
    counts = dict(qs.order_by().values_list("client__district").annotate(n=Count("id")))
    coverage = [{"d": d, "n": counts.get(d.pk, 0)} for d in districts.order_by("division__name_en", "name_en")]
    people = me.visible_users().filter(is_active=True).order_by("first_name")[:500] if me.creatable_roles() else []
    return render(request, "visits/map.html", {
        "d_from": d_from, "d_to": d_to, "people": people, "uid": request.GET.get("user", ""),
        "coverage": coverage, "qs": request.GET.urlencode(),
        "show_attendance": request.GET.get("attendance") == "1"})


@login_required
def visit_map_data(request):
    qs, d_from, d_to = _map_qs(request)
    rows = qs.order_by("user_id", "check_in_at")[:3000]
    result = {"points": [{
        "id": v.pk, "u": v.user_id, "name": v.user.display_name, "client": v.client.name,
        "t": timezone.localtime(v.check_in_at).strftime("%d %b %I:%M %p"),
        "day": timezone.localtime(v.check_in_at).date().isoformat(),
        "lat": float(v.check_in_lat), "lng": float(v.check_in_lng), "far": v.is_far, "open": v.is_open}
        for v in rows]}
    if request.GET.get("attendance") == "1":
        attendance = request.user.scope(
            AttendanceRecord.objects.select_related("user"), "user"
        ).filter(date__gte=d_from, date__lte=d_to)
        uid = request.GET.get("user", "")
        if uid.isdigit():
            attendance = attendance.filter(user_id=int(uid))
        result["attendance_points"] = [{
            "u": record.user_id,
            "name": record.user.display_name,
            "t": timezone.localtime(record.check_in_at).strftime("%d %b %I:%M %p"),
            "day": record.date.isoformat(),
            "lat": float(record.check_in_lat),
            "lng": float(record.check_in_lng),
        } for record in attendance.order_by("user_id", "check_in_at")[:3000]]
    else:
        result["attendance_points"] = []
    return JsonResponse(result)
