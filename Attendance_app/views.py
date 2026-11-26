import base64
from datetime import date
import secrets

from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.hashers import (
    check_password,
    identify_hasher,
    make_password,
)
from django.core import signing
from django.http import (
    HttpResponse,
    HttpResponseBadRequest,
    HttpResponseNotAllowed,
    HttpResponseNotFound,
    JsonResponse,
)
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from .face_reco import (
    face_attendance,
    process_browser_frames,
    send_leave_status_email,
    send_monthly_report,
    send_password_reset_email,
)
from .forms import (
    CompanyLoginForm,
    CompanyProfileForm,
    CompanyRegistrationForm,
    EmployeeFaceForm,
    EmployeeProfileForm,
    EmployeeRegistrationForm,
    ForgotPasswordForm,
    LeaveRequestForm,
    ResetPasswordForm,
    ShiftRuleForm,
)
from .models import Company, Employee, EmployeeFace, LeaveRequest, ShiftRule
from .record import build_workbook, get_dashboard_analytics, get_record


def home(request):
    return render(request, "home.html")


def privacy_policy(request):
    return render(request, "privacy_policy.html")


def terms_of_service(request):
    return render(request, "terms.html")


def index(request):
    company_id = request.session.get("company_id")
    employee_id = request.session.get("employee_id")
    if not company_id and not employee_id:
        return redirect("home")

    if company_id and send_monthly_report(company_id) == "not_configured":
        messages.warning(
            request,
            "Monthly email is disabled until EMAIL_HOST_USER and "
            "EMAIL_HOST_PASSWORD are configured.",
        )
    analytics = get_dashboard_analytics(
        company_id=company_id,
        employee_id=employee_id if not company_id else None,
    )
    return render(request, "index.html", {"analytics": analytics})


def _parse_iso_date(value):
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _get_filtered_records(request, company_id, employee_id):
    start_date_str = request.GET.get("start_date", "").strip()
    end_date_str = request.GET.get("end_date", "").strip()
    search = request.GET.get("q", "").strip()
    status_filter = request.GET.get("status", "").strip()
    emp_param = request.GET.get("employee", "").strip()

    filter_employee_id = None
    if company_id and emp_param.isdigit():
        filter_employee_id = int(emp_param)

    records = get_record(
        company_id=company_id,
        employee_id=employee_id if not company_id else None,
        start_date=_parse_iso_date(start_date_str),
        end_date=_parse_iso_date(end_date_str),
        search=search,
        status_filter=status_filter,
        filter_employee_id=filter_employee_id,
    )
    filters = {
        "start_date": start_date_str,
        "end_date": end_date_str,
        "q": search,
        "status": status_filter,
        "employee": emp_param,
    }
    return records, filters


def record(request):
    company_id = request.session.get("company_id")
    employee_id = request.session.get("employee_id")
    if not company_id and not employee_id:
        return redirect("home")

    records, filters = _get_filtered_records(request, company_id, employee_id)
    employees = (
        Employee.objects.filter(company_id=company_id).order_by("name")
        if company_id
        else []
    )
    if not records:
        messages.info(request, "No attendance records found.")
    return render(
        request,
        "record.html",
        {
            "records": records,
            "filters": filters,
            "employees": employees,
            "query_string": request.GET.urlencode(),
        },
    )


def export_records(request):
    company_id = request.session.get("company_id")
    employee_id = request.session.get("employee_id")
    if not company_id and not employee_id:
        return redirect("home")

    records, _ = _get_filtered_records(request, company_id, employee_id)
    if company_id:
        filename = f"attendance-company-{company_id}.xlsx"
    else:
        filename = f"attendance-employee-{employee_id}.xlsx"

    response = HttpResponse(
        build_workbook(records),
        content_type=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ),
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def my_face_recognition(request):
    company_id = request.session.get("company_id")
    employee_id = request.session.get("employee_id")
    if not company_id and not employee_id:
        return redirect("home")

    if employee_id:
        employee = Employee.objects.select_related("company").filter(
            pk=employee_id
        ).first()
        if employee is None:
            request.session.flush()
            return redirect("employee_login")
        company_id = employee.company.pk

    camera_index = request.session.get("camera_index", 0)
    result = face_attendance(
        company_id,
        camera_index,
        employee_id=employee_id if not request.session.get("company_id") else None,
    )
    if result == "no_faces":
        messages.error(
            request,
            "No valid employee face is registered for this attendance session.",
        )
    elif result == "camera_unavailable":
        messages.error(request, "The selected camera could not be opened.")
    elif result == "completed":
        messages.success(request, "Attendance camera session completed.")
    return redirect("index")


def add_face(request):
    company_id = request.session.get("company_id")
    if not company_id:
        return redirect("company_login")

    form = EmployeeFaceForm(
        request.POST or None,
        request.FILES or None,
        company_id=company_id,
    )

    if request.method == "POST" and form.is_valid():
        employee = form.cleaned_data["employee"]
        image = form.cleaned_data["face_image"]
        angle_label = form.cleaned_data.get("angle_label") or "primary"
        if angle_label == "primary":
            employee.face_image.save(image.name, image, save=True)
            messages.success(request, f"Face image updated for {employee.name}.")
        else:
            extra_face = EmployeeFace(employee=employee, angle_label=angle_label)
            extra_face.image.save(image.name, image, save=True)
            messages.success(
                request,
                f"Additional {extra_face.get_angle_label_display()} face added for {employee.name}.",
            )
        return redirect("add_face")

    return render(request, "add_face.html", {"form": form})


def std_record(request):
    company_id = request.session.get("company_id")
    if not company_id:
        return redirect("company_login")
    employees = Employee.objects.filter(company_id=company_id).exclude(
        face_image=""
    ).order_by("name")
    return render(request, "show_folder.html", {"employees": employees})


def delete_image(request, employee_id):
    company_id = request.session.get("company_id")
    if not company_id:
        return redirect("company_login")
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])

    employee = Employee.objects.filter(
        pk=employee_id, company_id=company_id
    ).first()
    if employee is None:
        return HttpResponseNotFound("Employee face image not found.")
    if not employee.face_image:
        return HttpResponseNotFound("Employee face image not found.")

    employee.face_image.delete(save=True)
    messages.success(request, f"Face image removed for {employee.name}.")
    return redirect("std_record")


def company_login(request):
    form = CompanyLoginForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        email = form.cleaned_data["email"]
        company = Company.objects.filter(email=email).first()
        password = form.cleaned_data["password"]
        if company is not None:
            try:
                identify_hasher(company.password)
            except ValueError:
                valid_password = secrets.compare_digest(password, company.password)
                if valid_password:
                    company.password = make_password(password)
                    company.save(update_fields=["password"])
            else:
                valid_password = check_password(password, company.password)
        else:
            valid_password = False

        if company is not None and valid_password:
            request.session.flush()
            request.session["company_id"] = company.pk
            request.session["company_email"] = company.email
            return redirect("index")
        messages.error(request, "Invalid email or password.")
    return render(request, "company_login.html", {"form": form})


def employee_login(request):
    companies = Company.objects.all().order_by("name")
    if request.method == "POST":
        company_id = request.POST.get("company")
        email = request.POST.get("email", "").strip()
        password = request.POST.get("password", "")

        if not company_id or not email or not password:
            messages.error(request, "Company, email, and password are required.")
            return render(request, "employee_login.html", {"companies": companies})

        employee = Employee.objects.filter(
            email=email, company_id=company_id
        ).first()
        if employee is None:
            messages.error(request, "Invalid company, email, or password.")
            return render(request, "employee_login.html", {"companies": companies})

        try:
            identify_hasher(employee.password)
        except ValueError:
            valid_password = secrets.compare_digest(password, employee.password)
            if valid_password:
                employee.password = make_password(password)
                employee.save(update_fields=["password"])
        else:
            valid_password = check_password(password, employee.password)

        if valid_password:
            request.session.flush()
            request.session["employee_id"] = employee.pk
            request.session["employee_email"] = employee.email
            return redirect("index")
        messages.error(request, "Invalid company, email, or password.")

    return render(request, "employee_login.html", {"companies": companies})


def employee_register(request):
    company_id = request.session.get("company_id")
    if not company_id:
        return redirect("company_login")

    form = EmployeeRegistrationForm(
        request.POST or None,
        request.FILES or None,
        company_id=company_id,
    )
    if request.method == "POST" and form.is_valid():
        employee = form.save(commit=False)
        employee.company_id = company_id
        employee.password = make_password(form.cleaned_data["password"])
        employee.save()
        messages.success(request, "Employee registered successfully.")
        return redirect("employee_register")
    return render(request, "employee_register.html", {"form": form})


def company_register(request):
    form = CompanyRegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        company = form.save(commit=False)
        company.password = make_password(form.cleaned_data["password"])
        company.save()
        messages.success(request, "Company registered successfully.")
        return redirect("company_login")
    return render(request, "company_register.html", {"form": form})


def company_logout(request):
    logout(request)
    return redirect("home")


def select_camera(request):
    if not (
        request.session.get("company_id") or request.session.get("employee_id")
    ):
        return redirect("home")

    camera_index = request.session.get("camera_index", 0)
    if "cam_index" in request.GET:
        try:
            camera_index = int(request.GET["cam_index"])
        except ValueError:
            return HttpResponseBadRequest("Camera index must be an integer.")
        if camera_index not in range(4):
            return HttpResponseBadRequest("Camera index must be between 0 and 3.")
        request.session["camera_index"] = camera_index

    return render(request, "setting.html", {"selected_camera": camera_index})


def shift_rules(request):
    company_id = request.session.get("company_id")
    if not company_id:
        return redirect("company_login")

    rule, _ = ShiftRule.objects.get_or_create(company_id=company_id)
    form = ShiftRuleForm(request.POST or None, instance=rule)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Shift and late rules updated successfully.")
        return redirect("shift_rules")

    return render(request, "shift_rules.html", {"form": form, "rule": rule})


def leave_list(request):
    company_id = request.session.get("company_id")
    employee_id = request.session.get("employee_id")
    if not company_id and not employee_id:
        return redirect("home")

    status_filter = request.GET.get("status", "").strip()
    form = None

    if company_id:
        leaves = LeaveRequest.objects.select_related("employee").filter(
            employee__company_id=company_id
        )
    else:
        form = LeaveRequestForm(request.POST or None)
        if request.method == "POST" and form.is_valid():
            leave = form.save(commit=False)
            leave.employee_id = employee_id
            leave.save()
            messages.success(request, "Leave request submitted successfully.")
            return redirect("leave_list")
        leaves = LeaveRequest.objects.select_related("employee").filter(
            employee_id=employee_id
        )

    if status_filter in {"pending", "approved", "rejected"}:
        leaves = leaves.filter(status=status_filter)

    return render(
        request,
        "leaves.html",
        {
            "leaves": leaves,
            "form": form,
            "status_filter": status_filter,
            "is_company": bool(company_id),
        },
    )


def leave_action(request, leave_id):
    company_id = request.session.get("company_id")
    if not company_id:
        return redirect("company_login")
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])

    leave = LeaveRequest.objects.select_related("employee").filter(
        pk=leave_id, employee__company_id=company_id
    ).first()
    if leave is None:
        return HttpResponseNotFound("Leave request not found.")

    action = request.POST.get("action", "").strip().lower()
    if action not in {"approved", "rejected"}:
        return HttpResponseBadRequest("Invalid leave action.")

    leave.status = action
    leave.reviewed_at = timezone.now()
    leave.save(update_fields=["status", "reviewed_at"])
    send_leave_status_email(leave)
    messages.success(
        request,
        f"Leave request for {leave.employee.name} marked as {action}.",
    )
    return redirect("leave_list")


def browser_camera(request):
    company_id = request.session.get("company_id")
    employee_id = request.session.get("employee_id")
    if not company_id and not employee_id:
        return redirect("home")
    return render(request, "browser_camera.html")


def _decode_data_url(data_url):
    if not data_url or "," not in data_url:
        return b""
    _, encoded = data_url.split(",", 1)
    try:
        return base64.b64decode(encoded)
    except ValueError:
        return b""


def browser_attendance_api(request):
    company_id = request.session.get("company_id")
    employee_id = request.session.get("employee_id")
    if not company_id and not employee_id:
        return JsonResponse(
            {"ok": False, "status": "unauthorized", "message": "Login required."},
            status=401,
        )
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])

    scoped_employee_id = None
    if not company_id:
        employee = Employee.objects.select_related("company").filter(
            pk=employee_id
        ).first()
        if employee is None:
            return JsonResponse(
                {"ok": False, "status": "unauthorized", "message": "Invalid session."},
                status=401,
            )
        company_id = employee.company_id
        scoped_employee_id = employee.pk

    frame_bytes_list = []
    if request.FILES:
        for key in ("frame_1", "frame_2"):
            uploaded = request.FILES.get(key)
            if uploaded:
                frame_bytes_list.append(uploaded.read())
    else:
        for key in ("frame_1", "frame_2"):
            decoded = _decode_data_url(request.POST.get(key, ""))
            if decoded:
                frame_bytes_list.append(decoded)

    require_liveness = request.POST.get("require_liveness", "true").lower() != "false"
    result = process_browser_frames(
        company_id=company_id,
        frame_bytes_list=frame_bytes_list,
        employee_id=scoped_employee_id,
        require_liveness=require_liveness,
    )
    return JsonResponse(result, status=200 if result.get("ok") else 400)


def delete_extra_face(request, face_id):
    company_id = request.session.get("company_id")
    if not company_id:
        return redirect("company_login")
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])

    extra_face = EmployeeFace.objects.select_related("employee").filter(
        pk=face_id, employee__company_id=company_id
    ).first()
    if extra_face is None:
        return HttpResponseNotFound("Additional face image not found.")

    if extra_face.image:
        extra_face.image.delete(save=False)
    extra_face.delete()
    messages.success(request, "Additional face angle removed.")
    return redirect("std_record")


def profile(request):
    company_id = request.session.get("company_id")
    employee_id = request.session.get("employee_id")
    if not company_id and not employee_id:
        return redirect("home")

    if company_id:
        account = Company.objects.filter(pk=company_id).first()
        form_class = CompanyProfileForm
    else:
        account = Employee.objects.filter(pk=employee_id).first()
        form_class = EmployeeProfileForm

    if account is None:
        request.session.flush()
        return redirect("home")

    form = form_class(request.POST or None, instance=account)
    if request.method == "POST" and form.is_valid():
        updated = form.save(commit=False)
        new_password = form.cleaned_data.get("new_password")
        if new_password:
            updated.password = make_password(new_password)
        updated.save()
        messages.success(request, "Profile updated successfully.")
        return redirect("profile")

    return render(
        request,
        "profile.html",
        {"form": form, "account": account, "is_company": bool(company_id)},
    )


RESET_SIGNER_SALT = "attendance-password-reset"


def forgot_password(request):
    form = ForgotPasswordForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        account_type = form.cleaned_data["account_type"]
        email = form.cleaned_data["email"].strip()

        if account_type == "company":
            account = Company.objects.filter(email=email).first()
            use_tls = account.use_tls if account else True
        else:
            account = Employee.objects.select_related("company").filter(email=email).first()
            use_tls = account.company.use_tls if account else True

        if account is not None:
            token = signing.dumps(
                {"account_type": account_type, "pk": account.pk},
                salt=RESET_SIGNER_SALT,
            )
            reset_url = request.build_absolute_uri(
                reverse("reset_password", args=[token])
            )
            send_password_reset_email(account.email, reset_url, use_tls=use_tls)

        messages.success(
            request,
            "If an account with that email exists, a password reset link has been sent.",
        )
        return redirect("forgot_password")

    return render(request, "forgot_password.html", {"form": form})


def reset_password(request, token):
    try:
        payload = signing.loads(token, salt=RESET_SIGNER_SALT, max_age=1800)
    except signing.SignatureExpired:
        messages.error(request, "This password reset link has expired.")
        return redirect("forgot_password")
    except signing.BadSignature:
        messages.error(request, "Invalid password reset link.")
        return redirect("forgot_password")

    account_type = payload.get("account_type")
    pk = payload.get("pk")
    if account_type == "company":
        account = Company.objects.filter(pk=pk).first()
        login_route = "company_login"
    else:
        account = Employee.objects.filter(pk=pk).first()
        login_route = "employee_login"

    if account is None:
        messages.error(request, "Account no longer exists.")
        return redirect("forgot_password")

    form = ResetPasswordForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        account.password = make_password(form.cleaned_data["new_password"])
        account.save(update_fields=["password"])
        messages.success(request, "Password reset successfully. Please log in.")
        return redirect(login_route)

    return render(request, "reset_password.html", {"form": form})
