from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path
import tempfile
from unittest.mock import patch

import numpy as np
from django.contrib.auth.hashers import check_password, make_password
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook
from PIL import Image

from .face_reco import (
    _load_known_faces,
    face_attendance,
    mark_attendance,
    send_monthly_report,
    verify_liveness,
)
from .models import AttendanceRecord, Company, Employee, EmployeeFace, LeaveRequest, ShiftRule


def image_upload(name="employee.png"):
    image = Image.new("RGB", (32, 32), color="white")
    output = BytesIO()
    image.save(output, format="PNG")
    return SimpleUploadedFile(name, output.getvalue(), content_type="image/png")


@override_settings(ALLOWED_HOSTS=["testserver"])
class AttendanceWorkflowTests(TestCase):
    def create_company(self, email="company@example.com"):
        return Company.objects.create(
            name="Test Company",
            email=email,
            password=make_password("company-password"),
            smtp_email="attendance@example.com",
        )

    def create_employee(self, company, employee_id="EMP-1", name="Test Employee"):
        return Employee.objects.create(
            company=company,
            employee_id=employee_id,
            name=name,
            email=f"{employee_id.lower()}@example.com",
            password=make_password("employee-password-123"),
        )

    def login_company_session(self, company):
        session = self.client.session
        session["company_id"] = company.pk
        session["company_email"] = company.email
        session.save()

    def test_company_registration_and_login(self):
        response = self.client.post(
            reverse("company_register"),
            {
                "name": "Test Company",
                "email": "company@example.com",
                "password": "test-company-password-123",
                "smtp_email": "attendance@example.com",
                "use_tls": "on",
            },
        )
        self.assertRedirects(response, reverse("company_login"))
        self.assertTrue(Company.objects.filter(email="company@example.com").exists())

        response = self.client.post(
            reverse("company_login"),
            {"email": "company@example.com", "password": "test-company-password-123"},
        )
        self.assertRedirects(response, reverse("index"))
        self.assertIn("company_id", self.client.session)

    def test_company_login_clears_previous_employee_session(self):
        company = self.create_company()
        employee = self.create_employee(company)
        session = self.client.session
        session["employee_id"] = employee.pk
        session.save()

        response = self.client.post(
            reverse("company_login"),
            {"email": company.email, "password": "company-password"},
        )

        self.assertRedirects(response, reverse("index"))
        self.assertEqual(self.client.session["company_id"], company.pk)
        self.assertNotIn("employee_id", self.client.session)

    def test_company_register_alias_and_public_pages_render(self):
        for path in (
            reverse("home"),
            reverse("privacy_policy"),
            reverse("terms"),
            reverse("company_login"),
            reverse("company_register"),
            reverse("register"),
            reverse("employee_login"),
        ):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200)

    def test_employee_registration_requires_and_saves_a_face(self):
        company = self.create_company()
        self.login_company_session(company)
        form_data = {
            "company": company.pk,
            "employee_id": "EMP-1",
            "name": "Test Employee",
            "email": "employee@example.com",
            "password": "employee-password-123",
        }

        with tempfile.TemporaryDirectory() as media_dir:
            with override_settings(MEDIA_ROOT=media_dir):
                with patch("Attendance_app.forms.has_one_face", return_value=True):
                    response = self.client.post(
                        reverse("employee_register"),
                        {**form_data, "face_image": image_upload()},
                    )

        self.assertRedirects(response, reverse("employee_register"))
        employee = Employee.objects.get(email="employee@example.com")
        self.assertNotEqual(employee.password, form_data["password"])
        self.assertTrue(check_password(form_data["password"], employee.password))
        self.assertTrue(employee.face_image)

    def test_employee_registration_rejects_image_without_one_face(self):
        company = self.create_company()
        self.login_company_session(company)

        with tempfile.TemporaryDirectory() as media_dir:
            with override_settings(MEDIA_ROOT=media_dir):
                with patch("Attendance_app.forms.has_one_face", return_value=False):
                    response = self.client.post(
                        reverse("employee_register"),
                        {
                            "company": company.pk,
                            "employee_id": "EMP-1",
                            "name": "Test Employee",
                            "email": "employee@example.com",
                            "password": "employee-password-123",
                            "face_image": image_upload(),
                        },
                    )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(Employee.objects.filter(email="employee@example.com").exists())

    def test_employee_login_and_legacy_password_upgrade(self):
        company = self.create_company()
        employee = Employee.objects.create(
            company=company,
            employee_id="EMP-LEGACY",
            name="Legacy Employee",
            email="legacy@example.com",
            password="legacy-password",
        )

        response = self.client.post(
            reverse("employee_login"),
            {
                "company": company.pk,
                "email": employee.email,
                "password": "legacy-password",
            },
        )

        self.assertRedirects(response, reverse("index"))
        employee.refresh_from_db()
        self.assertTrue(check_password("legacy-password", employee.password))
        self.assertEqual(self.client.session["employee_id"], employee.pk)

    def test_protected_pages_require_a_session(self):
        protected_paths = [
            reverse("record"),
            reverse("export_records"),
            reverse("select_camera"),
            reverse("add_face"),
            reverse("std_record"),
            reverse("employee_register"),
            reverse("face_recognition"),
            reverse("delete_image", args=[1]),
        ]
        for path in protected_paths:
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 302)

    def test_camera_selection_is_saved_and_validated(self):
        company = self.create_company()
        self.login_company_session(company)

        response = self.client.get(reverse("select_camera"), {"cam_index": "2"})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'value="2" selected')
        self.assertEqual(self.client.session["camera_index"], 2)
        self.assertEqual(
            self.client.get(reverse("select_camera"), {"cam_index": "9"}).status_code,
            400,
        )

    def test_company_camera_only_loads_its_employees_faces(self):
        company = self.create_company()
        other_company = self.create_company("other@example.com")
        employees = [
            self.create_employee(company, "EMP-1"),
            self.create_employee(company, "EMP-2", "Second Employee"),
            self.create_employee(other_company, "OTHER-1", "Other Employee"),
        ]
        with tempfile.TemporaryDirectory() as media_dir:
            with override_settings(MEDIA_ROOT=media_dir):
                for employee in employees:
                    employee.face_image.save(
                        f"{employee.employee_id}.png", image_upload(), save=True
                    )

                with (
                    patch(
                        "Attendance_app.face_reco.face_recognition.load_image_file",
                        return_value=np.zeros((32, 32, 3)),
                    ) as load_image,
                    patch(
                        "Attendance_app.face_reco.face_recognition.face_encodings",
                        return_value=[np.zeros(128)],
                    ),
                    patch("Attendance_app.face_reco.cv2.VideoCapture") as capture,
                ):
                    capture.return_value.isOpened.return_value = False
                    result = face_attendance(company.pk, camera_index=2)

                self.assertEqual(result, "camera_unavailable")
                self.assertEqual(load_image.call_count, 2)
                capture.assert_called_once_with(2)

    def test_camera_recognition_marks_check_in_then_check_out(self):
        company = self.create_company()
        employee = self.create_employee(company)
        frame = np.zeros((20, 20, 3), dtype=np.uint8)

        with tempfile.TemporaryDirectory() as media_dir:
            with override_settings(MEDIA_ROOT=media_dir):
                employee.face_image.save(
                    "employee.png", image_upload(), save=True
                )
                with (
                    patch(
                        "Attendance_app.face_reco.face_recognition.load_image_file",
                        return_value=frame,
                    ),
                    patch(
                        "Attendance_app.face_reco.face_recognition.face_encodings",
                    ) as face_encoder,
                    patch(
                        "Attendance_app.face_reco.face_recognition.face_locations",
                        return_value=[(0, 10, 10, 0)],
                    ),
                    patch(
                        "Attendance_app.face_reco.face_recognition.face_distance",
                        return_value=np.array([0.3]),
                    ),
                    patch("Attendance_app.face_reco.cv2.VideoCapture") as capture,
                    patch("Attendance_app.face_reco.cv2.imshow"),
                    patch(
                        "Attendance_app.face_reco.cv2.waitKey",
                        return_value=ord("q"),
                    ),
                    patch("Attendance_app.face_reco.cv2.destroyAllWindows"),
                    patch("Attendance_app.face_reco.voice"),
                    patch(
                        "Attendance_app.face_reco.send_attendance_email",
                        return_value=True,
                    ) as send_email,
                ):
                    capture.return_value.isOpened.return_value = True
                    face_encoder.side_effect = [
                        [np.zeros(128)],
                        [np.zeros(128)],
                    ]
                    capture.return_value.read.side_effect = [(True, frame)]
                    self.assertEqual(
                        face_attendance(company.pk, camera_index=0),
                        "completed",
                    )
                    self.assertIsNone(
                        AttendanceRecord.objects.get(employee=employee).check_out
                    )

                    face_encoder.side_effect = [
                        [np.zeros(128)],
                        [np.zeros(128)],
                    ]
                    capture.return_value.read.side_effect = [(True, frame)]
                    self.assertEqual(
                        face_attendance(company.pk, camera_index=0),
                        "completed",
                    )

                record = AttendanceRecord.objects.get(employee=employee)
                self.assertIsNotNone(record.check_out)
                send_email.assert_called_once_with(employee, record)

    def test_face_attendance_uses_selected_camera_and_employee_scope(self):
        company = self.create_company()
        employee = self.create_employee(company)
        self.login_company_session(company)
        session = self.client.session
        session["camera_index"] = 2
        session.save()

        with patch(
            "Attendance_app.views.face_attendance", return_value="completed"
        ) as attendance:
            response = self.client.get(reverse("face_recognition"))

        self.assertEqual(response.status_code, 302)
        attendance.assert_called_once_with(company.pk, 2, employee_id=None)

        self.client.post(
            reverse("employee_login"),
            {
                "company": company.pk,
                "email": employee.email,
                "password": "employee-password-123",
            },
        )
        self.client.get(reverse("select_camera"), {"cam_index": "1"})
        with patch(
            "Attendance_app.views.face_attendance", return_value="completed"
        ) as attendance:
            self.client.get(reverse("face_recognition"))
        attendance.assert_called_once_with(company.pk, 1, employee_id=employee.pk)

    def test_attendance_check_in_check_out_and_one_record_per_day(self):
        company = self.create_company()
        employee = self.create_employee(company)
        check_in = timezone.make_aware(datetime(2026, 11, 25, 9, 0))
        check_out = check_in + timedelta(hours=8)

        record, status = mark_attendance(employee, check_in)
        self.assertEqual(status, "checked_in")
        self.assertIsNone(record.check_out)

        record, status = mark_attendance(employee, check_out)
        self.assertEqual(status, "checked_out")
        self.assertEqual(record.check_out, check_out)

        _, status = mark_attendance(employee, check_out + timedelta(hours=1))
        self.assertEqual(status, "already_complete")
        self.assertEqual(AttendanceRecord.objects.filter(employee=employee).count(), 1)

    def test_record_page_and_excel_export_are_company_scoped(self):
        company = self.create_company()
        other_company = self.create_company("other@example.com")
        employee = self.create_employee(company)
        other_employee = self.create_employee(
            other_company, "OTHER-1", "Other Employee"
        )
        check_in = timezone.make_aware(datetime(2026, 11, 25, 9, 0))
        mark_attendance(employee, check_in)
        mark_attendance(other_employee, check_in)
        self.login_company_session(company)

        response = self.client.get(reverse("record"))
        self.assertContains(response, "Test Employee")
        self.assertNotContains(response, "Other Employee")

        response = self.client.get(reverse("export_records"))
        self.assertEqual(response.status_code, 200)
        workbook = load_workbook(BytesIO(response.content), read_only=True)
        worksheet = workbook.active
        if worksheet is None:
            self.fail("Export workbook does not contain an active worksheet.")
        rows = list(worksheet.values)
        self.assertEqual(
            rows[0],
            ("Employee ID", "Name", "Date", "In Time", "Out Time", "Duration"),
        )
        self.assertEqual(rows[1][1], "Test Employee")
        self.assertEqual(len(rows), 2)

    def test_employee_can_only_view_own_records(self):
        company = self.create_company()
        employee = self.create_employee(company)
        other_employee = self.create_employee(company, "EMP-2", "Other Employee")
        check_in = timezone.make_aware(datetime(2026, 11, 25, 9, 0))
        mark_attendance(employee, check_in)
        mark_attendance(other_employee, check_in)
        session = self.client.session
        session["employee_id"] = employee.pk
        session.save()

        response = self.client.get(reverse("record"))

        self.assertContains(response, "Test Employee")
        self.assertNotContains(response, "Other Employee")

    def test_face_image_update_and_delete_are_company_scoped(self):
        company = self.create_company()
        other_company = self.create_company("other@example.com")
        employee = self.create_employee(company)
        other_employee = self.create_employee(
            other_company, "OTHER-1", "Other Employee"
        )
        self.login_company_session(company)

        with tempfile.TemporaryDirectory() as media_dir:
            with override_settings(MEDIA_ROOT=media_dir):
                with patch("Attendance_app.forms.has_one_face", return_value=True):
                    response = self.client.post(
                        reverse("add_face"),
                        {"employee": employee.pk, "face_image": image_upload()},
                    )
                self.assertRedirects(response, reverse("add_face"))
                employee.refresh_from_db()
                saved_path = Path(employee.face_image.path)
                self.assertTrue(saved_path.is_file())

                response = self.client.post(
                    reverse("delete_image", args=[other_employee.pk])
                )
                self.assertEqual(response.status_code, 404)
                self.assertTrue(saved_path.is_file())

                response = self.client.post(
                    reverse("delete_image", args=[employee.pk])
                )
                self.assertRedirects(response, reverse("std_record"))
                employee.refresh_from_db()
                self.assertFalse(employee.face_image)
                self.assertFalse(saved_path.exists())

    def test_monthly_report_attaches_only_company_workbook_and_logs_success(self):
        company = self.create_company()
        employee = self.create_employee(company)
        check_in = timezone.make_aware(datetime(2026, 10, 15, 9, 0))
        mark_attendance(employee, check_in)
        mark_attendance(employee, check_in + timedelta(hours=8))

        with tempfile.TemporaryDirectory() as temp_dir:
            other_company = self.create_company("other@example.com")
            other_employee = self.create_employee(
                other_company, "OTHER-1", "Other Employee"
            )
            mark_attendance(
                other_employee,
                timezone.make_aware(datetime(2026, 10, 15, 9, 0)),
            )
            with (
                override_settings(
                    BASE_DIR=Path(temp_dir),
                    EMAIL_HOST_USER="sender@example.com",
                    EMAIL_HOST_PASSWORD="configured",
                ),
                patch(
                    "Attendance_app.face_reco.timezone.localdate",
                    return_value=date(2026, 11, 2),
                ),
                patch("Attendance_app.face_reco.EmailMessage") as email_class,
            ):
                email_class.return_value.send.return_value = 1
                result = send_monthly_report(company.pk)
                self.assertEqual(result, "sent")
                email_class.return_value.attach.assert_called_once()
                attachment = email_class.return_value.attach.call_args.args[1]
                workbook = load_workbook(BytesIO(attachment), read_only=True)
                worksheet = workbook.active
                if worksheet is None:
                    self.fail("Monthly report does not contain an active worksheet.")
                report_rows = list(
                    worksheet.values
                )
                self.assertEqual(len(report_rows), 2)
                self.assertNotIn("Other Employee", str(report_rows))
                email_class.return_value.send.assert_called_once_with(
                    fail_silently=False
                )
                self.assertEqual(
                    send_monthly_report(company.pk),
                    "already_sent",
                )

    def test_shift_rules_and_late_half_full_day_evaluation(self):
        company = self.create_company()
        employee = self.create_employee(company)
        self.login_company_session(company)

        response = self.client.post(
            reverse("shift_rules"),
            {
                "shift_start": "09:00",
                "grace_minutes": 10,
                "half_day_hours": "4.00",
                "full_day_hours": "8.00",
            },
        )
        self.assertRedirects(response, reverse("shift_rules"))
        rule = ShiftRule.objects.get(company=company)
        self.assertEqual(rule.grace_minutes, 10)

        # On-time full day (09:05 -> 17:15 = 8h 10m)
        in_1 = timezone.make_aware(datetime(2026, 11, 20, 9, 5))
        mark_attendance(employee, in_1)
        mark_attendance(employee, in_1 + timedelta(hours=8, minutes=10))

        # Late half day (09:25 -> 14:00 = 4h 35m)
        in_2 = timezone.make_aware(datetime(2026, 11, 21, 9, 25))
        mark_attendance(employee, in_2)
        mark_attendance(employee, in_2 + timedelta(hours=4, minutes=35))

        response = self.client.get(reverse("record"), {"status": "Late"})
        self.assertContains(response, "2026-11-21")
        self.assertNotContains(response, "2026-11-20")

        response = self.client.get(
            reverse("record"),
            {"start_date": "2026-11-20", "end_date": "2026-11-20"},
        )
        self.assertContains(response, "Full Day")
        self.assertNotContains(response, "2026-11-21")

    def test_dashboard_analytics_renders_metrics(self):
        company = self.create_company()
        employee = self.create_employee(company)
        today_dt = timezone.make_aware(
            datetime.combine(timezone.localdate(), datetime.min.time().replace(hour=9, minute=0))
        )
        mark_attendance(employee, today_dt)
        self.login_company_session(company)

        response = self.client.get(reverse("index"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Attendance Dashboard")
        self.assertContains(response, "Last 7 Days Check-Ins")

    def test_leave_request_workflow_and_company_scoping(self):
        company = self.create_company()
        other_company = self.create_company("other@example.com")
        employee = self.create_employee(company)

        # Employee submits a leave request
        session = self.client.session
        session["employee_id"] = employee.pk
        session.save()

        response = self.client.post(
            reverse("leave_list"),
            {
                "leave_type": "casual",
                "start_date": "2026-12-01",
                "end_date": "2026-12-02",
                "reason": "Family function",
            },
        )
        self.assertRedirects(response, reverse("leave_list"))
        leave = LeaveRequest.objects.get(employee=employee)
        self.assertEqual(leave.status, "pending")

        # Other company cannot approve/reject it
        self.login_company_session(other_company)
        response = self.client.post(
            reverse("leave_action", args=[leave.pk]),
            {"action": "approved"},
        )
        self.assertEqual(response.status_code, 404)

        # Owning company approves it
        self.login_company_session(company)
        response = self.client.post(
            reverse("leave_action", args=[leave.pk]),
            {"action": "approved"},
        )
        self.assertRedirects(response, reverse("leave_list"))
        leave.refresh_from_db()
        self.assertEqual(leave.status, "approved")
        self.assertIsNotNone(leave.reviewed_at)

    def test_multiple_face_angles_upload_load_and_delete(self):
        company = self.create_company()
        other_company = self.create_company("other@example.com")
        employee = self.create_employee(company)
        self.login_company_session(company)

        with tempfile.TemporaryDirectory() as media_dir:
            with override_settings(MEDIA_ROOT=media_dir):
                with patch("Attendance_app.forms.has_one_face", return_value=True):
                    response = self.client.post(
                        reverse("add_face"),
                        {
                            "employee": employee.pk,
                            "angle_label": "left",
                            "face_image": image_upload("left.png"),
                        },
                    )
                self.assertRedirects(response, reverse("add_face"))
                extra = EmployeeFace.objects.get(employee=employee, angle_label="left")

                with (
                    patch(
                        "Attendance_app.face_reco.face_recognition.load_image_file",
                        return_value=np.zeros((32, 32, 3)),
                    ),
                    patch(
                        "Attendance_app.face_reco.face_recognition.face_encodings",
                        return_value=[np.zeros(128)],
                    ),
                ):
                    encodings, known_employees = _load_known_faces(company.pk)
                    self.assertEqual(len(encodings), 1)
                    self.assertEqual(known_employees[0].pk, employee.pk)

                # Other company cannot delete
                self.login_company_session(other_company)
                self.assertEqual(
                    self.client.post(
                        reverse("delete_extra_face", args=[extra.pk])
                    ).status_code,
                    404,
                )

                # Owning company can delete
                self.login_company_session(company)
                response = self.client.post(
                    reverse("delete_extra_face", args=[extra.pk])
                )
                self.assertRedirects(response, reverse("std_record"))
                self.assertFalse(EmployeeFace.objects.filter(pk=extra.pk).exists())

    def test_liveness_verification_rejects_static_and_accepts_blink(self):
        static_frame = np.zeros((32, 32, 3), dtype=np.uint8)
        self.assertFalse(verify_liveness([static_frame, static_frame]))

        frame_a = np.zeros((32, 32, 3), dtype=np.uint8)
        frame_b = np.full((32, 32, 3), 20, dtype=np.uint8)
        open_eye = [(0, 5), (2, 0), (4, 0), (6, 5), (4, 10), (2, 10)]
        closed_eye = [(0, 5), (2, 4), (4, 4), (6, 5), (4, 6), (2, 6)]
        with patch(
            "Attendance_app.face_reco.face_recognition.face_landmarks",
            side_effect=[
                [{"left_eye": open_eye, "right_eye": open_eye, "nose_tip": [(3, 3)]}],
                [{"left_eye": closed_eye, "right_eye": closed_eye, "nose_tip": [(3, 3)]}],
            ],
        ):
            self.assertTrue(verify_liveness([frame_a, frame_b]))

    def test_browser_attendance_api_marks_attendance(self):
        company = self.create_company()
        employee = self.create_employee(company)
        self.login_company_session(company)

        with tempfile.TemporaryDirectory() as media_dir:
            with override_settings(MEDIA_ROOT=media_dir):
                employee.face_image.save("emp.png", image_upload(), save=True)
                with (
                    patch(
                        "Attendance_app.face_reco.face_recognition.load_image_file",
                        return_value=np.zeros((32, 32, 3), dtype=np.uint8),
                    ),
                    patch(
                        "Attendance_app.face_reco.face_recognition.face_encodings",
                        return_value=[np.zeros(128)],
                    ),
                    patch(
                        "Attendance_app.face_reco.face_recognition.face_locations",
                        return_value=[(0, 10, 10, 0)],
                    ),
                    patch(
                        "Attendance_app.face_reco.face_recognition.face_distance",
                        return_value=np.array([0.25]),
                    ),
                    patch("Attendance_app.face_reco.verify_liveness", return_value=False),
                ):
                    fail_resp = self.client.post(
                        reverse("browser_attendance_api"),
                        {
                            "frame_1": image_upload("f1.png"),
                            "frame_2": image_upload("f2.png"),
                        },
                    )
                    self.assertEqual(fail_resp.status_code, 400)
                    self.assertEqual(fail_resp.json()["status"], "liveness_failed")

                with (
                    patch(
                        "Attendance_app.face_reco.face_recognition.load_image_file",
                        return_value=np.zeros((32, 32, 3), dtype=np.uint8),
                    ),
                    patch(
                        "Attendance_app.face_reco.face_recognition.face_encodings",
                        return_value=[np.zeros(128)],
                    ),
                    patch(
                        "Attendance_app.face_reco.face_recognition.face_locations",
                        return_value=[(0, 10, 10, 0)],
                    ),
                    patch(
                        "Attendance_app.face_reco.face_recognition.face_distance",
                        return_value=np.array([0.25]),
                    ),
                    patch("Attendance_app.face_reco.verify_liveness", return_value=True),
                ):
                    ok_resp = self.client.post(
                        reverse("browser_attendance_api"),
                        {
                            "frame_1": image_upload("f1.png"),
                            "frame_2": image_upload("f2.png"),
                        },
                    )
                    self.assertEqual(ok_resp.status_code, 200)
                    self.assertEqual(ok_resp.json()["status"], "checked_in")
                    self.assertTrue(
                        AttendanceRecord.objects.filter(employee=employee).exists()
                    )

    def test_profile_edit_and_password_update(self):
        company = self.create_company()
        employee = self.create_employee(company)

        self.login_company_session(company)
        response = self.client.post(
            reverse("profile"),
            {
                "name": "Updated Company",
                "email": company.email,
                "smtp_email": "new-smtp@example.com",
                "use_tls": "on",
                "new_password": "new-company-pass-123",
                "confirm_password": "new-company-pass-123",
            },
        )
        self.assertRedirects(response, reverse("profile"))
        company.refresh_from_db()
        self.assertEqual(company.name, "Updated Company")
        self.assertTrue(check_password("new-company-pass-123", company.password))

        self.client.post(
            reverse("employee_login"),
            {
                "company": company.pk,
                "email": employee.email,
                "password": "employee-password-123",
            },
        )
        response = self.client.post(
            reverse("profile"),
            {
                "name": "Updated Employee",
                "email": employee.email,
                "new_password": "",
                "confirm_password": "",
            },
        )
        self.assertRedirects(response, reverse("profile"))
        employee.refresh_from_db()
        self.assertEqual(employee.name, "Updated Employee")

    def test_forgot_and_reset_password_flow(self):
        company = self.create_company()
        employee = self.create_employee(company)

        with patch(
            "Attendance_app.views.send_password_reset_email", return_value=True
        ) as send_reset:
            response = self.client.post(
                reverse("forgot_password"),
                {"account_type": "employee", "email": employee.email},
            )
        self.assertRedirects(response, reverse("forgot_password"))
        send_reset.assert_called_once()
        reset_url = send_reset.call_args.args[1]
        token = reset_url.rstrip("/").split("/")[-1]

        response = self.client.post(
            reverse("reset_password", args=[token]),
            {
                "new_password": "reset-emp-password-123",
                "confirm_password": "reset-emp-password-123",
            },
        )
        self.assertRedirects(response, reverse("employee_login"))
        employee.refresh_from_db()
        self.assertTrue(check_password("reset-emp-password-123", employee.password))

    def test_leave_action_triggers_email_notification(self):
        company = self.create_company()
        employee = self.create_employee(company)
        leave = LeaveRequest.objects.create(
            employee=employee,
            leave_type="sick",
            start_date=date(2026, 12, 5),
            end_date=date(2026, 12, 5),
            reason="Fever",
        )
        self.login_company_session(company)

        with patch(
            "Attendance_app.views.send_leave_status_email", return_value=True
        ) as send_leave_email:
            response = self.client.post(
                reverse("leave_action", args=[leave.pk]),
                {"action": "approved"},
            )
        self.assertRedirects(response, reverse("leave_list"))
        send_leave_email.assert_called_once()

    def test_rest_api_auth_dashboard_records_leaves_and_shift_rules(self):
        company = self.create_company()
        employee = self.create_employee(company)
        check_in = timezone.make_aware(datetime(2026, 11, 26, 9, 5))
        mark_attendance(employee, check_in)

        # Unauthenticated request is rejected
        self.assertEqual(self.client.get(reverse("api_dashboard")).status_code, 401)

        # Employee login via API returns token
        emp_login = self.client.post(
            reverse("api_login"),
            {
                "account_type": "employee",
                "company_id": company.pk,
                "email": employee.email,
                "password": "employee-password-123",
            },
            content_type="application/json",
        )
        self.assertEqual(emp_login.status_code, 200)
        emp_token = emp_login.json()["token"]

        # Employee creates leave via token header
        leave_resp = self.client.post(
            reverse("api_leaves"),
            {
                "leave_type": "casual",
                "start_date": "2026-12-10",
                "end_date": "2026-12-11",
                "reason": "Travel",
            },
            content_type="application/json",
            HTTP_X_API_TOKEN=emp_token,
        )
        self.assertEqual(leave_resp.status_code, 201)
        leave_id = leave_resp.json()["id"]

        # Company login via API
        comp_login = self.client.post(
            reverse("api_login"),
            {
                "account_type": "company",
                "email": company.email,
                "password": "company-password",
            },
            content_type="application/json",
        )
        self.assertEqual(comp_login.status_code, 200)

        # Company fetches dashboard, records, employees, updates shift rules, approves leave
        self.assertEqual(self.client.get(reverse("api_dashboard")).status_code, 200)
        rec_resp = self.client.get(reverse("api_records"))
        self.assertEqual(rec_resp.status_code, 200)
        self.assertEqual(rec_resp.json()["count"], 1)

        emp_list = self.client.get(reverse("api_employees"))
        self.assertEqual(emp_list.status_code, 200)
        self.assertEqual(emp_list.json()["count"], 1)

        rule_resp = self.client.patch(
            reverse("api_shift_rules"),
            {"grace_minutes": 20},
            content_type="application/json",
        )
        self.assertEqual(rule_resp.status_code, 200)
        self.assertEqual(rule_resp.json()["grace_minutes"], 20)

        with patch("Attendance_app.api.send_leave_status_email", return_value=True):
            action_resp = self.client.post(
                reverse("api_leave_action", args=[leave_id]),
                {"action": "approved"},
                content_type="application/json",
            )
        self.assertEqual(action_resp.status_code, 200)
        self.assertEqual(action_resp.json()["status"], "approved")
