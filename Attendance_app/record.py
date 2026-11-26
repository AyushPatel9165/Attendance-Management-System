from datetime import datetime, time, timedelta
from decimal import Decimal
from io import BytesIO

from django.db.models import Q
from django.utils import timezone
from openpyxl import Workbook

from .models import AttendanceRecord, Employee, LeaveRequest, ShiftRule

DEFAULT_SHIFT_START = time(9, 30)
DEFAULT_GRACE_MINUTES = 15
DEFAULT_HALF_DAY_HOURS = Decimal("4.00")
DEFAULT_FULL_DAY_HOURS = Decimal("8.00")


def get_shift_rule_values(company_id):
    """Return shift rule settings for a company, falling back to defaults."""
    rule = ShiftRule.objects.filter(company_id=company_id).first()
    if rule is None:
        return {
            "shift_start": DEFAULT_SHIFT_START,
            "grace_minutes": DEFAULT_GRACE_MINUTES,
            "half_day_hours": float(DEFAULT_HALF_DAY_HOURS),
            "full_day_hours": float(DEFAULT_FULL_DAY_HOURS),
        }
    return {
        "shift_start": rule.shift_start,
        "grace_minutes": rule.grace_minutes,
        "half_day_hours": float(rule.half_day_hours),
        "full_day_hours": float(rule.full_day_hours),
    }


def evaluate_record_status(check_in_local, check_out_local, rule_values):
    """Compute punctuality ('On Time'/'Late') and work status for an attendance row."""
    shift_dt = datetime.combine(check_in_local.date(), rule_values["shift_start"])
    cutoff_time = (shift_dt + timedelta(minutes=rule_values["grace_minutes"])).time()
    is_late = check_in_local.time() > cutoff_time
    punctuality = "Late" if is_late else "On Time"

    if check_out_local is None:
        return {
            "is_late": is_late,
            "punctuality": punctuality,
            "work_status": "In Progress",
            "worked_hours": 0.0,
        }

    worked_hours = max(0.0, (check_out_local - check_in_local).total_seconds() / 3600.0)
    if worked_hours >= rule_values["full_day_hours"]:
        work_status = "Full Day"
    elif worked_hours >= rule_values["half_day_hours"]:
        work_status = "Half Day"
    else:
        work_status = "Short"

    return {
        "is_late": is_late,
        "punctuality": punctuality,
        "work_status": work_status,
        "worked_hours": round(worked_hours, 2),
    }


def get_record(
    company_id=None,
    employee_id=None,
    year=None,
    month=None,
    start_date=None,
    end_date=None,
    search=None,
    status_filter=None,
    filter_employee_id=None,
):
    records = AttendanceRecord.objects.select_related(
        "employee", "employee__company"
    )

    if company_id is not None:
        records = records.filter(employee__company_id=company_id)
        if filter_employee_id:
            records = records.filter(employee_id=filter_employee_id)
    elif employee_id is not None:
        records = records.filter(employee_id=employee_id)
    else:
        return []

    if year is not None:
        records = records.filter(attendance_date__year=year)
    if month is not None:
        records = records.filter(attendance_date__month=month)
    if start_date:
        records = records.filter(attendance_date__gte=start_date)
    if end_date:
        records = records.filter(attendance_date__lte=end_date)
    if search:
        term = search.strip()
        if term:
            records = records.filter(
                Q(employee__name__icontains=term)
                | Q(employee__employee_id__icontains=term)
            )

    rule_cache = {}
    rows = []
    for record in records:
        comp_id = record.employee.company_id
        if comp_id not in rule_cache:
            rule_cache[comp_id] = get_shift_rule_values(comp_id)
        rule_values = rule_cache[comp_id]

        check_in = timezone.localtime(record.check_in)
        check_out = (
            timezone.localtime(record.check_out) if record.check_out else None
        )
        duration = ""
        if check_out:
            total_minutes = int((check_out - check_in).total_seconds() // 60)
            duration = f"{total_minutes // 60:02}:{total_minutes % 60:02}"

        eval_info = evaluate_record_status(check_in, check_out, rule_values)

        if status_filter:
            normalized = status_filter.strip().lower()
            if normalized not in {
                eval_info["punctuality"].lower(),
                eval_info["work_status"].lower(),
            }:
                continue

        rows.append(
            {
                "employee_id": record.employee.employee_id,
                "name": record.employee.name,
                "date": record.attendance_date.isoformat(),
                "in_time": check_in.strftime("%H:%M:%S"),
                "out_time": check_out.strftime("%H:%M:%S") if check_out else "",
                "duration": duration,
                "punctuality": eval_info["punctuality"],
                "work_status": eval_info["work_status"],
                "is_late": eval_info["is_late"],
            }
        )
    return rows


def get_dashboard_analytics(company_id=None, employee_id=None, days=30):
    """Build summary metrics and a 7-day trend for the dashboard."""
    today = timezone.localdate()
    period_start = today - timedelta(days=days - 1)
    trend_start = today - timedelta(days=6)

    if company_id is not None:
        total_employees = Employee.objects.filter(company_id=company_id).count()
        pending_leaves = LeaveRequest.objects.filter(
            employee__company_id=company_id, status="pending"
        ).count()
        period_rows = get_record(
            company_id=company_id, start_date=period_start, end_date=today
        )
        rule_values = get_shift_rule_values(company_id)
    elif employee_id is not None:
        employee = Employee.objects.filter(pk=employee_id).first()
        total_employees = 1 if employee else 0
        pending_leaves = LeaveRequest.objects.filter(
            employee_id=employee_id, status="pending"
        ).count()
        period_rows = get_record(
            employee_id=employee_id, start_date=period_start, end_date=today
        )
        rule_values = (
            get_shift_rule_values(employee.company_id)
            if employee
            else get_shift_rule_values(None)
        )
    else:
        return {}

    today_iso = today.isoformat()
    today_rows = [r for r in period_rows if r["date"] == today_iso]
    today_present = len(today_rows)
    today_late = sum(1 for r in today_rows if r["is_late"])
    today_on_time = today_present - today_late

    total_records = len(period_rows)
    late_count = sum(1 for r in period_rows if r["is_late"])
    on_time_count = total_records - late_count
    full_day_count = sum(1 for r in period_rows if r["work_status"] == "Full Day")
    half_day_count = sum(1 for r in period_rows if r["work_status"] == "Half Day")

    completed_minutes = []
    for r in period_rows:
        if r["duration"]:
            hh, mm = r["duration"].split(":")
            completed_minutes.append(int(hh) * 60 + int(mm))
    avg_hours = (
        round(sum(completed_minutes) / len(completed_minutes) / 60.0, 1)
        if completed_minutes
        else 0.0
    )

    on_time_rate = (
        round((on_time_count / total_records) * 100) if total_records else 0
    )

    trend = []
    max_present = 1
    for offset in range(7):
        day = trend_start + timedelta(days=offset)
        day_iso = day.isoformat()
        day_rows = [r for r in period_rows if r["date"] == day_iso]
        present = len(day_rows)
        late = sum(1 for r in day_rows if r["is_late"])
        if present > max_present:
            max_present = present
        trend.append(
            {
                "label": day.strftime("%a"),
                "date": day_iso,
                "present": present,
                "late": late,
            }
        )

    for item in trend:
        item["height_pct"] = round((item["present"] / max_present) * 100) if max_present else 0

    return {
        "total_employees": total_employees,
        "today_present": today_present,
        "today_late": today_late,
        "today_on_time": today_on_time,
        "pending_leaves": pending_leaves,
        "total_records": total_records,
        "late_count": late_count,
        "on_time_count": on_time_count,
        "on_time_rate": on_time_rate,
        "avg_hours": avg_hours,
        "full_day_count": full_day_count,
        "half_day_count": half_day_count,
        "shift_start": rule_values["shift_start"].strftime("%H:%M"),
        "grace_minutes": rule_values["grace_minutes"],
        "trend": trend,
    }


def build_workbook(records):
    workbook = Workbook()
    worksheet = workbook.active
    if worksheet is None:
        raise RuntimeError("Workbook did not create an active worksheet.")
    worksheet.title = "Attendance"
    headers = [
        ("Employee ID", "employee_id"),
        ("Name", "name"),
        ("Date", "date"),
        ("In Time", "in_time"),
        ("Out Time", "out_time"),
        ("Duration", "duration"),
    ]
    worksheet.append([label for label, _ in headers])

    for record in records:
        worksheet.append([record.get(key, "") for _, key in headers])

    output = BytesIO()
    workbook.save(output)
    return output.getvalue()
