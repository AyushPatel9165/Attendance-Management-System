import secrets

from django.contrib.auth.hashers import check_password
from django.core import signing
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.decorators import api_view
from rest_framework.response import Response

from .face_reco import send_leave_status_email
from .models import Company, Employee, LeaveRequest, ShiftRule
from .record import get_dashboard_analytics, get_record, get_shift_rule_values

API_TOKEN_SALT = "attendance-api-token"
API_TOKEN_MAX_AGE = 60 * 60 * 24 * 7  # 7 days


class ShiftRuleSerializer(serializers.ModelSerializer):
    class Meta:
        model = ShiftRule
        fields = ["shift_start", "grace_minutes", "half_day_hours", "full_day_hours"]

    def validate(self, attrs):
        half_day = attrs.get(
            "half_day_hours",
            getattr(self.instance, "half_day_hours", None),
        )
        full_day = attrs.get(
            "full_day_hours",
            getattr(self.instance, "full_day_hours", None),
        )
        if half_day is not None and full_day is not None and full_day < half_day:
            raise serializers.ValidationError(
                "full_day_hours must be greater than or equal to half_day_hours."
            )
        return attrs


class LeaveRequestSerializer(serializers.ModelSerializer):
    employee_id = serializers.CharField(
        source="employee.employee_id", read_only=True
    )
    employee_name = serializers.CharField(source="employee.name", read_only=True)

    class Meta:
        model = LeaveRequest
        fields = [
            "id",
            "employee_id",
            "employee_name",
            "leave_type",
            "start_date",
            "end_date",
            "reason",
            "status",
            "reviewed_at",
            "created_at",
        ]
        read_only_fields = ["id", "status", "reviewed_at", "created_at"]

    def validate(self, attrs):
        if attrs["end_date"] < attrs["start_date"]:
            raise serializers.ValidationError(
                "end_date cannot be earlier than start_date."
            )
        return attrs


def _verify_password(raw_password, stored_password):
    try:
        return check_password(raw_password, stored_password)
    except ValueError:
        return secrets.compare_digest(raw_password, stored_password)


def _get_api_scope(request):
    """Resolve (company_id, employee_id) from session or X-API-Token header."""
    company_id = request.session.get("company_id")
    employee_id = request.session.get("employee_id")
    if company_id or employee_id:
        return company_id, employee_id

    auth_header = request.headers.get("Authorization", "")
    token = request.headers.get("X-API-Token", "")
    if not token and auth_header.startswith("Bearer "):
        token = auth_header[7:].strip()
    if not token:
        return None, None

    try:
        payload = signing.loads(
            token, salt=API_TOKEN_SALT, max_age=API_TOKEN_MAX_AGE
        )
    except signing.BadSignature:
        return None, None

    return payload.get("company_id"), payload.get("employee_id")


@api_view(["POST"])
def api_login(request):
    account_type = request.data.get("account_type", "employee").strip().lower()
    email = request.data.get("email", "").strip()
    password = request.data.get("password", "")

    if not email or not password:
        return Response(
            {"detail": "email and password are required."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if account_type == "company":
        company = Company.objects.filter(email=email).first()
        if company is None or not _verify_password(password, company.password):
            return Response(
                {"detail": "Invalid credentials."},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        request.session.flush()
        request.session["company_id"] = company.pk
        request.session["company_email"] = company.email
        token = signing.dumps(
            {"company_id": company.pk, "employee_id": None},
            salt=API_TOKEN_SALT,
        )
        return Response(
            {
                "account_type": "company",
                "id": company.pk,
                "name": company.name,
                "email": company.email,
                "token": token,
            }
        )

    company_id = request.data.get("company_id")
    qs = Employee.objects.filter(email=email)
    if company_id:
        qs = qs.filter(company_id=company_id)
    employee = qs.first()
    if employee is None or not _verify_password(password, employee.password):
        return Response(
            {"detail": "Invalid credentials."},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    request.session.flush()
    request.session["employee_id"] = employee.pk
    request.session["employee_email"] = employee.email
    token = signing.dumps(
        {"company_id": None, "employee_id": employee.pk},
        salt=API_TOKEN_SALT,
    )
    return Response(
        {
            "account_type": "employee",
            "id": employee.pk,
            "employee_id": employee.employee_id,
            "name": employee.name,
            "email": employee.email,
            "token": token,
        }
    )


@api_view(["GET"])
def api_dashboard(request):
    company_id, employee_id = _get_api_scope(request)
    if not company_id and not employee_id:
        return Response(
            {"detail": "Authentication required."},
            status=status.HTTP_401_UNAUTHORIZED,
        )
    data = get_dashboard_analytics(
        company_id=company_id,
        employee_id=employee_id if not company_id else None,
    )
    return Response(data)


@api_view(["GET"])
def api_records(request):
    company_id, employee_id = _get_api_scope(request)
    if not company_id and not employee_id:
        return Response(
            {"detail": "Authentication required."},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    emp_param = request.query_params.get("employee", "").strip()
    filter_employee_id = int(emp_param) if company_id and emp_param.isdigit() else None

    rows = get_record(
        company_id=company_id,
        employee_id=employee_id if not company_id else None,
        start_date=request.query_params.get("start_date") or None,
        end_date=request.query_params.get("end_date") or None,
        search=request.query_params.get("q") or None,
        status_filter=request.query_params.get("status") or None,
        filter_employee_id=filter_employee_id,
    )
    return Response({"count": len(rows), "results": rows})


@api_view(["GET"])
def api_employees(request):
    company_id, _ = _get_api_scope(request)
    if not company_id:
        return Response(
            {"detail": "Company authentication required."},
            status=status.HTTP_403_FORBIDDEN,
        )
    employees = (
        Employee.objects.filter(company_id=company_id)
        .prefetch_related("extra_faces")
        .order_by("name")
    )
    results = [
        {
            "id": emp.pk,
            "employee_id": emp.employee_id,
            "name": emp.name,
            "email": emp.email,
            "has_face_image": bool(emp.face_image),
            "extra_faces_count": emp.extra_faces.count(),
        }
        for emp in employees
    ]
    return Response({"count": len(results), "results": results})


@api_view(["GET", "POST"])
def api_leaves(request):
    company_id, employee_id = _get_api_scope(request)
    if not company_id and not employee_id:
        return Response(
            {"detail": "Authentication required."},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    if request.method == "POST":
        if not employee_id:
            return Response(
                {"detail": "Only employees can submit leave requests."},
                status=status.HTTP_403_FORBIDDEN,
            )
        serializer = LeaveRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        leave = serializer.save(employee_id=employee_id)
        return Response(
            LeaveRequestSerializer(leave).data, status=status.HTTP_201_CREATED
        )

    qs = LeaveRequest.objects.select_related("employee")
    if company_id:
        qs = qs.filter(employee__company_id=company_id)
    else:
        qs = qs.filter(employee_id=employee_id)

    status_filter = request.query_params.get("status", "").strip()
    if status_filter in {"pending", "approved", "rejected"}:
        qs = qs.filter(status=status_filter)

    serializer = LeaveRequestSerializer(qs, many=True)
    return Response({"count": qs.count(), "results": serializer.data})


@api_view(["POST"])
def api_leave_action(request, leave_id):
    company_id, _ = _get_api_scope(request)
    if not company_id:
        return Response(
            {"detail": "Company authentication required."},
            status=status.HTTP_403_FORBIDDEN,
        )

    leave = LeaveRequest.objects.select_related("employee").filter(
        pk=leave_id, employee__company_id=company_id
    ).first()
    if leave is None:
        return Response(
            {"detail": "Leave request not found."},
            status=status.HTTP_404_NOT_FOUND,
        )

    action = str(request.data.get("action", "")).strip().lower()
    if action not in {"approved", "rejected"}:
        return Response(
            {"detail": "action must be 'approved' or 'rejected'."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    leave.status = action
    leave.reviewed_at = timezone.now()
    leave.save(update_fields=["status", "reviewed_at"])
    send_leave_status_email(leave)
    return Response(LeaveRequestSerializer(leave).data)


@api_view(["GET", "PUT", "PATCH"])
def api_shift_rules(request):
    company_id, _ = _get_api_scope(request)
    if not company_id:
        return Response(
            {"detail": "Company authentication required."},
            status=status.HTTP_403_FORBIDDEN,
        )

    if request.method == "GET":
        rule = ShiftRule.objects.filter(company_id=company_id).first()
        if rule is None:
            defaults = get_shift_rule_values(company_id)
            return Response(
                {
                    "shift_start": defaults["shift_start"].strftime("%H:%M:%S"),
                    "grace_minutes": defaults["grace_minutes"],
                    "half_day_hours": f"{defaults['half_day_hours']:.2f}",
                    "full_day_hours": f"{defaults['full_day_hours']:.2f}",
                }
            )
        return Response(ShiftRuleSerializer(rule).data)

    rule, _ = ShiftRule.objects.get_or_create(company_id=company_id)
    serializer = ShiftRuleSerializer(
        rule, data=request.data, partial=(request.method == "PATCH")
    )
    serializer.is_valid(raise_exception=True)
    serializer.save()
    return Response(serializer.data)
