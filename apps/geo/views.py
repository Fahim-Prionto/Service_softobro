from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.utils.translation import get_language
from .models import District, Upazila


@login_required
def districts(request):
    qs = District.objects.filter(division_id=request.GET.get("division") or 0)
    name = "name_bn" if get_language().startswith("bn") else "name_en"
    return JsonResponse([{"id": d.id, "label": getattr(d, name)} for d in qs], safe=False)


@login_required
def upazilas(request):
    district_id = request.GET.get("district")
    division_id = request.GET.get("division")
    if district_id:
        qs = Upazila.objects.filter(district_id=district_id)
    elif division_id:
        qs = Upazila.objects.filter(district__division_id=division_id)
    else:
        qs = Upazila.objects.none()
    name = "name_bn" if get_language().startswith("bn") else "name_en"
    return JsonResponse([{"id": u.id, "label": getattr(u, name)} for u in qs], safe=False)
