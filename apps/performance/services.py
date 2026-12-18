from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Count, Sum
from django.utils import timezone

from apps.accounts.models import User
from apps.clients.models import Client
from apps.followups.models import FollowUp
from apps.visits.models import Visit
from .models import CommissionRecord, CommissionSettings, Sale, Target
from .utils import month_bounds

CENT = Decimal("0.01")
ZERO = Decimal("0")
q2 = lambda x: Decimal(x).quantize(CENT, rounding=ROUND_HALF_UP)

DISTRICT_SALES_BASIC_SALARY = Decimal("8000.00")
DISTRICT_SALES_ALLOWANCES = Decimal("7000.00")
DIVISION_MANAGER_BASIC_SALARY = Decimal("15000.00")
DIVISION_MANAGER_ALLOWANCES = Decimal("7000.00")


def salary_payroll(sales, target, basic_salary, allowances, commission_rate, minimum_achievement):
    achievement = sales * 100 / target if target else None
    eligible = achievement is not None and achievement >= minimum_achievement
    earned_salary = None
    commission = ZERO
    if achievement is not None:
        salary_ratio = min(max(achievement, ZERO) / 100, Decimal("1"))
        if eligible:
            salary_ratio = Decimal("1")
        earned_salary = q2((basic_salary + allowances) * salary_ratio)
        if eligible:
            commission = q2(sales * commission_rate / 100)
    return {
        "achievement": achievement,
        "eligible": eligible,
        "earned_salary": earned_salary,
        "commission": commission,
    }


def district_sales_payroll(sales, target, settings=None):
    settings = settings or CommissionSettings.load()
    return salary_payroll(
        sales, target, DISTRICT_SALES_BASIC_SALARY, DISTRICT_SALES_ALLOWANCES,
        settings.sales_commission_pct, settings.minimum_achievement_pct,
    )


def division_manager_payroll(sales, target, settings=None):
    settings = settings or CommissionSettings.load()
    return salary_payroll(
        sales, target, DIVISION_MANAGER_BASIC_SALARY, DIVISION_MANAGER_ALLOWANCES,
        settings.div_manager_commission_pct, settings.minimum_achievement_pct,
    )


def month_actuals(ids, y, m):
    """{user_id: {metric: value}} for approved sales, completed visits and new clients in a month."""
    start, end = month_bounds(y, m)
    basis = CommissionSettings.load().basis
    out = {i: {"VISITS": 0, "FOLLOWUPS": 0, "NEW_CLIENTS": 0, "DEALS_WON": 0, "REVENUE": ZERO} for i in ids}
    for uid, n in Visit.objects.filter(user_id__in=ids, check_out_at__isnull=False, check_in_at__date__gte=start,
                                       check_in_at__date__lt=end).values_list("user").annotate(n=Count("id")):
        out[uid]["VISITS"] = n
    for uid, n in FollowUp.objects.filter(
        assigned_to_id__in=ids, status=FollowUp.Status.DONE,
        completed_at__date__gte=start, completed_at__date__lt=end,
    ).values_list("assigned_to").annotate(n=Count("id")):
        out[uid]["FOLLOWUPS"] = n
    for uid, n in Client.objects.filter(owner_id__in=ids, created_at__date__gte=start,
                                        created_at__date__lt=end).values_list("owner").annotate(n=Count("id")):
        out[uid]["NEW_CLIENTS"] = n
    for uid, n, a, c in Sale.objects.filter(user_id__in=ids, status=Sale.Status.APPROVED, sold_on__gte=start,
                                            sold_on__lt=end).values_list("user").annotate(
            n=Count("id"), a=Sum("amount"), c=Sum("collected_amount")):
        out[uid]["DEALS_WON"] = n
        out[uid]["REVENUE"] = c if basis == CommissionSettings.Basis.COLLECTED else a
    return out


def locked(sale):
    """True if commission for the sale's month is already paid for the seller or anyone above them."""
    ids = [int(x) for x in sale.user.path.strip("/").split("/")]
    return CommissionRecord.objects.filter(user_id__in=ids, year=sale.sold_on.year, month=sale.sold_on.month,
                                           status=CommissionRecord.Status.PAID).exists()


def calculate_month(y, m):
    """(Re)calculate commission for a month. Paid records are never changed. Returns number of records."""
    cfg, start_end = CommissionSettings.load(), month_bounds(y, m)
    sales_roles = {User.Role.DIV_SALES, User.Role.DISTRICT_SALES, User.Role.UPAZILA_SALES}
    personal, team = defaultdict(lambda: ZERO), defaultdict(lambda: ZERO)
    rows = Sale.objects.filter(status=Sale.Status.APPROVED, sold_on__gte=start_end[0], sold_on__lt=start_end[1]) \
        .values_list("user_id", "user__path", "amount", "collected_amount")
    for uid, path, amount, collected in rows:
        base = min(collected, amount) if cfg.basis == CommissionSettings.Basis.COLLECTED else amount
        personal[uid] += base
        for anc in [int(x) for x in path.strip("/").split("/")][:-1]:     # everyone above the seller
            team[anc] += base
    targets = dict(Target.objects.filter(year=y, month=m, metric=Target.Metric.REVENUE).values_list("user_id", "value"))
    ids = set(personal) | set(team)
    roles = dict(User.objects.filter(id__in=ids).values_list("id", "role"))
    paid = set(CommissionRecord.objects.filter(year=y, month=m, status=CommissionRecord.Status.PAID).values_list("user_id", flat=True))
    kept = set()
    for uid in ids:
        if uid in paid:
            kept.add(uid)
            continue
        pb, tb, target = personal.get(uid, ZERO), team.get(uid, ZERO), targets.get(uid)
        role = roles.get(uid)
        division_base = pb + tb
        measured_base = division_base if role == User.Role.DIV_MANAGER else pb
        ach = measured_base / target * 100 if target else None
        eligible = ach is not None and ach >= cfg.minimum_achievement_pct
        prate = cfg.sales_commission_pct if role in sales_roles and eligible else ZERO
        orate = cfg.div_manager_commission_pct if role == User.Role.DIV_MANAGER and eligible else ZERO
        pc = q2(pb * prate / 100)
        oc = q2(division_base * orate / 100)
        if pc == 0 and oc == 0:
            continue
        kept.add(uid)
        CommissionRecord.objects.update_or_create(user_id=uid, year=y, month=m, defaults=dict(
            personal_base=pb, revenue_target=target, achievement_pct=q2(ach) if ach is not None else None,
            personal_rate=prate, personal_commission=pc,
            team_base=division_base if role == User.Role.DIV_MANAGER else ZERO,
            override_rate=orate,
            override_commission=oc, total=pc + oc, basis=cfg.basis, status=CommissionRecord.Status.CALCULATED))
    CommissionRecord.objects.filter(year=y, month=m).exclude(user_id__in=kept).delete()   # stale, unpaid
    return len(kept)
