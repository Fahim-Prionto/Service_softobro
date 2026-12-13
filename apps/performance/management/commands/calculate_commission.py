from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.performance.services import calculate_month


class Command(BaseCommand):
    help = "Calculate commission for a month (default: current). Example: calculate_commission --year 2026 --month 12"

    def add_arguments(self, parser):
        t = timezone.localdate()
        parser.add_argument("--year", type=int, default=t.year)
        parser.add_argument("--month", type=int, default=t.month)

    def handle(self, *a, year, month, **o):
        n = calculate_month(year, month)
        self.stdout.write(self.style.SUCCESS(f"{n} commission record(s) for {year}-{month:02d}."))
