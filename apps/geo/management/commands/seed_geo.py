import json
from pathlib import Path

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.geo.models import District, Division, Upazila

DATA = Path(__file__).resolve().parents[2] / "data"


def load(name):
    with open(DATA / f"{name}.json", encoding="utf-8") as f:
        return next(x["data"] for x in json.load(f) if x.get("type") == "table")


class Command(BaseCommand):
    help = "Load Bangladesh divisions, districts and upazilas (safe to run again)."

    @transaction.atomic
    def handle(self, *args, **opts):
        divs, dists = {}, {}
        for d in load("divisions"):
            divs[d["id"]], _ = Division.objects.update_or_create(
                code=d["id"], defaults={"name_en": d["name"], "name_bn": d["bn_name"]})
        for d in load("districts"):
            dists[d["id"]], _ = District.objects.update_or_create(
                code=d["id"], defaults={"division": divs[d["division_id"]],
                                        "name_en": d["name"], "name_bn": d["bn_name"]})
        for u in load("upazilas"):
            Upazila.objects.update_or_create(
                code=u["id"], defaults={"district": dists[u["district_id"]],
                                        "name_en": u["name"], "name_bn": u["bn_name"]})
        self.stdout.write(self.style.SUCCESS(
            f"Loaded {Division.objects.count()} divisions, {District.objects.count()} districts, "
            f"{Upazila.objects.count()} upazilas."))
