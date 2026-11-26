import logging
import smtplib
from datetime import timedelta
from io import BytesIO
from pathlib import Path

import cv2
import face_recognition
import numpy as np
from PIL import Image
import pyttsx3 as pyt
from django.conf import settings
from django.core.mail import EmailMessage, get_connection
from django.db import transaction
from django.utils import timezone

from .models import AttendanceRecord, Company, Employee
from .record import build_workbook, get_record

logger = logging.getLogger(__name__)


def _email_connection(company):
    return get_connection(
        host=settings.EMAIL_HOST,
        port=settings.EMAIL_PORT,
        username=settings.EMAIL_HOST_USER,
        password=settings.EMAIL_HOST_PASSWORD,
        use_tls=company.use_tls,
        timeout=10,
    )


def voice(text):
    engine = pyt.init()
    engine.setProperty("rate", 125)
    engine.setProperty("volume", 1)
    for voice_option in engine.getProperty("voices"):
        if "Zira" in voice_option.name:
            engine.setProperty("voice", voice_option.id)
            break
    engine.say(text)
    engine.runAndWait()


def mark_attendance(employee, at=None):
    at = at or timezone.now()
    attendance_date = timezone.localdate(at)

    with transaction.atomic():
        record, created = AttendanceRecord.objects.select_for_update().get_or_create(
            employee=employee,
            attendance_date=attendance_date,
            defaults={"check_in": at},
        )
        if created:
            return record, "checked_in"
        if record.check_out is None:
            record.check_out = at
            record.save(update_fields=["check_out"])
            return record, "checked_out"
        return record, "already_complete"


def send_attendance_email(employee, record):
    if not settings.EMAIL_HOST_USER or not settings.EMAIL_HOST_PASSWORD:
        logger.warning(
            "Attendance email not sent: configure EMAIL_HOST_USER and "
            "EMAIL_HOST_PASSWORD."
        )
        return False
    if record.check_out is None:
        raise ValueError("Cannot send attendance email before check-out.")

    check_in = timezone.localtime(record.check_in)
    check_out = timezone.localtime(record.check_out)
    duration_minutes = int((check_out - check_in).total_seconds() // 60)
    duration = f"{duration_minutes // 60:02}:{duration_minutes % 60:02}"
    message = (
        f"Attendance details for {employee.name}\n"
        f"Date: {record.attendance_date}\n"
        f"In Time: {check_in:%H:%M:%S}\n"
        f"Out Time: {check_out:%H:%M:%S}\n"
        f"Duration: {duration}"
    )

    email = EmailMessage(
        subject=f"Attendance Recorded for {employee.name}",
        body=message,
        from_email=settings.EMAIL_HOST_USER,
        to=[employee.company.smtp_email],
        connection=_email_connection(employee.company),
    )
    try:
        sent = email.send(fail_silently=False)
    except (OSError, smtplib.SMTPException):
        logger.exception("Could not send attendance email for employee %s", employee.pk)
        return False
    if sent != 1:
        logger.error("Attendance email was not accepted for employee %s", employee.pk)
        return False
    return True


def _send_configured_email(subject, body, to_emails, use_tls=True):
    if not settings.EMAIL_HOST_USER or not settings.EMAIL_HOST_PASSWORD:
        return False
    connection = get_connection(
        host=settings.EMAIL_HOST,
        port=settings.EMAIL_PORT,
        username=settings.EMAIL_HOST_USER,
        password=settings.EMAIL_HOST_PASSWORD,
        use_tls=use_tls,
        timeout=10,
    )
    email = EmailMessage(
        subject=subject,
        body=body,
        from_email=settings.EMAIL_HOST_USER,
        to=to_emails,
        connection=connection,
    )
    try:
        return email.send(fail_silently=False) == 1
    except (OSError, smtplib.SMTPException):
        logger.exception("Could not send email '%s'", subject)
        return False


def send_leave_status_email(leave_request):
    employee = leave_request.employee
    subject = f"Leave Request {leave_request.status.title()} - {employee.company.name}"
    body = (
        f"Hello {employee.name},\n\n"
        f"Your {leave_request.get_leave_type_display()} request "
        f"({leave_request.start_date} to {leave_request.end_date}) "
        f"has been {leave_request.status}.\n\n"
        f"Reason: {leave_request.reason}"
    )
    return _send_configured_email(
        subject=subject,
        body=body,
        to_emails=[employee.email],
        use_tls=employee.company.use_tls,
    )


def send_password_reset_email(recipient_email, reset_url, use_tls=True):
    subject = "Password Reset Request - FaceDesk"
    body = (
        "You requested a password reset for your FaceDesk account.\n\n"
        f"Click the link below to reset your password (valid for 30 minutes):\n"
        f"{reset_url}\n\n"
        "If you did not request this, please ignore this email."
    )
    return _send_configured_email(
        subject=subject,
        body=body,
        to_emails=[recipient_email],
        use_tls=use_tls,
    )


def send_monthly_report(company_id):
    today = timezone.localdate()
    if today.day > 3:
        return "not_due"

    company = Company.objects.get(pk=company_id)
    previous_month = today.replace(day=1) - timedelta(days=1)
    report_key = f"{company.pk}:{previous_month:%Y-%m}"
    log_path = Path(settings.BASE_DIR) / "logs" / "report_sent.log"
    if (
        log_path.exists()
        and report_key in log_path.read_text(encoding="utf-8").splitlines()
    ):
        return "already_sent"

    rows = get_record(
        company_id=company.pk,
        year=previous_month.year,
        month=previous_month.month,
    )
    if not rows:
        return "no_records"
    if not settings.EMAIL_HOST_USER or not settings.EMAIL_HOST_PASSWORD:
        logger.warning(
            "Monthly report not sent for company %s: configure EMAIL_HOST_USER "
            "and EMAIL_HOST_PASSWORD.",
            company.pk,
        )
        return "not_configured"

    email = EmailMessage(
        subject=f"Attendance Report - {previous_month:%B %Y}",
        body=f"Attached is the attendance report for {company.name}.",
        from_email=settings.EMAIL_HOST_USER,
        to=[company.smtp_email],
        connection=_email_connection(company),
    )
    email.attach(
        f"attendance-{company.pk}-{previous_month:%Y-%m}.xlsx",
        build_workbook(rows),
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    try:
        sent = email.send(fail_silently=False)
    except (OSError, smtplib.SMTPException):
        logger.exception("Could not send monthly report for company %s", company.pk)
        return "email_failed"
    if sent != 1:
        logger.error("Monthly report was not accepted for company %s", company.pk)
        return "email_failed"

    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as log_file:
        log_file.write(report_key + "\n")
    return "sent"


def _load_known_faces(company_id, employee_id=None):
    """Load primary and extra angle face encodings for employees in scope."""
    employees = Employee.objects.filter(company_id=company_id).prefetch_related(
        "extra_faces"
    )
    if employee_id is not None:
        employees = employees.filter(pk=employee_id)

    known_face_encodings = []
    known_employees = []
    for employee in employees:
        image_paths = []
        if employee.face_image:
            image_paths.append(employee.face_image.path)
        for extra in employee.extra_faces.all():
            if extra.image:
                image_paths.append(extra.image.path)

        for path in image_paths:
            try:
                image = face_recognition.load_image_file(path)
            except (OSError, ValueError):
                logger.exception(
                    "Could not read face image for employee %s", employee.pk
                )
                continue
            encodings = face_recognition.face_encodings(image)
            if encodings:
                known_face_encodings.append(encodings[0])
                known_employees.append(employee)

    return known_face_encodings, known_employees


def _eye_aspect_ratio(eye_points):
    """Compute Eye Aspect Ratio (EAR) from 6-point eye landmarks."""
    if len(eye_points) < 6:
        return 0.3
    pts = np.asarray(eye_points, dtype=np.float32)
    vertical_1 = np.linalg.norm(pts[1] - pts[5])
    vertical_2 = np.linalg.norm(pts[2] - pts[4])
    horizontal = np.linalg.norm(pts[0] - pts[3])
    if horizontal == 0:
        return 0.3
    return float((vertical_1 + vertical_2) / (2.0 * horizontal))


def verify_liveness(rgb_frames):
    """
    Basic anti-spoofing check across 2+ consecutive frames:
    requires a detectable face with either an eye blink / EAR shift
    or natural head/pixel motion (rejects static photos).
    """
    if len(rgb_frames) < 2:
        return False

    frame_a, frame_b = rgb_frames[0], rgb_frames[-1]
    if frame_a.shape == frame_b.shape:
        mean_diff = float(
            np.mean(np.abs(frame_a.astype(np.float32) - frame_b.astype(np.float32)))
        )
        if mean_diff < 1.0:
            return False

    landmarks_a = face_recognition.face_landmarks(frame_a)
    landmarks_b = face_recognition.face_landmarks(frame_b)
    if not landmarks_a or not landmarks_b:
        return False

    la, lb = landmarks_a[0], landmarks_b[0]
    ear_a = (
        _eye_aspect_ratio(la.get("left_eye", []))
        + _eye_aspect_ratio(la.get("right_eye", []))
    ) / 2.0
    ear_b = (
        _eye_aspect_ratio(lb.get("left_eye", []))
        + _eye_aspect_ratio(lb.get("right_eye", []))
    ) / 2.0

    if abs(ear_a - ear_b) >= 0.03 or min(ear_a, ear_b) < 0.21:
        return True

    nose_a = np.mean(np.asarray(la.get("nose_tip", [[0, 0]])), axis=0)
    nose_b = np.mean(np.asarray(lb.get("nose_tip", [[0, 0]])), axis=0)
    return float(np.linalg.norm(nose_a - nose_b)) >= 1.2


def process_browser_frames(
    company_id, frame_bytes_list, employee_id=None, require_liveness=True
):
    """Decode WebRTC browser frames, verify liveness, and mark attendance."""
    known_face_encodings, known_employees = _load_known_faces(
        company_id, employee_id=employee_id
    )
    if not known_face_encodings:
        return {
            "ok": False,
            "status": "no_faces",
            "message": "No registered employee face found for this account.",
        }

    rgb_frames = []
    for raw in frame_bytes_list:
        if not raw:
            continue
        image = Image.open(BytesIO(raw)).convert("RGB")
        rgb_frames.append(np.array(image))

    if not rgb_frames:
        return {
            "ok": False,
            "status": "invalid_frame",
            "message": "No valid camera frame received.",
        }

    if require_liveness and not verify_liveness(rgb_frames):
        return {
            "ok": False,
            "status": "liveness_failed",
            "message": "Liveness check failed. Please blink or move slightly.",
        }

    target_frame = rgb_frames[-1]
    face_locations = face_recognition.face_locations(target_frame)
    face_encodings = face_recognition.face_encodings(target_frame, face_locations)
    if not face_encodings:
        return {
            "ok": False,
            "status": "no_face_detected",
            "message": "No face detected in the camera frame.",
        }

    distances = face_recognition.face_distance(
        known_face_encodings, face_encodings[0]
    )
    best_match_index = int(np.argmin(distances))
    if distances[best_match_index] >= 0.5:
        return {
            "ok": False,
            "status": "not_recognized",
            "message": "Face not recognized.",
        }

    employee = known_employees[best_match_index]
    record, status = mark_attendance(employee)
    if status == "checked_out":
        send_attendance_email(employee, record)

    status_messages = {
        "checked_in": f"Check-in marked for {employee.name}.",
        "checked_out": f"Check-out marked for {employee.name}.",
        "already_complete": f"Attendance already completed today for {employee.name}.",
    }
    return {
        "ok": True,
        "status": status,
        "employee_id": employee.employee_id,
        "employee_name": employee.name,
        "message": status_messages.get(status, "Attendance processed."),
    }


def face_attendance(company_id, camera_index=0, employee_id=None):
    known_face_encodings, known_employees = _load_known_faces(
        company_id, employee_id=employee_id
    )

    if not known_face_encodings:
        return "no_faces"

    video_capture = cv2.VideoCapture(camera_index)
    if not video_capture.isOpened():
        video_capture.release()
        return "camera_unavailable"

    marked_employee_ids = set()
    try:
        while True:
            ret, frame = video_capture.read()
            if not ret:
                break

            small_frame = cv2.resize(frame, (0, 0), fx=0.5, fy=0.5)
            rgb_small_frame = cv2.cvtColor(small_frame, cv2.COLOR_BGR2RGB)
            face_locations = face_recognition.face_locations(rgb_small_frame)
            face_encodings = face_recognition.face_encodings(
                rgb_small_frame, face_locations
            )

            for face_encoding, face_location in zip(face_encodings, face_locations):
                distances = face_recognition.face_distance(
                    known_face_encodings, face_encoding
                )
                best_match_index = int(np.argmin(distances))
                if distances[best_match_index] >= 0.5:
                    continue

                employee = known_employees[best_match_index]
                if employee.pk in marked_employee_ids:
                    continue
                marked_employee_ids.add(employee.pk)

                record, status = mark_attendance(employee)
                if status == "checked_in":
                    voice(f"{employee.name} check-in marked")
                elif status == "checked_out":
                    voice(f"{employee.name} check-out marked")
                    send_attendance_email(employee, record)

                top, right, bottom, left = face_location
                center = ((left + right) * 2 // 2, (top + bottom) * 2 // 2)
                radius = min(right - left, bottom - top)
                cv2.circle(frame, center, radius, (0, 255, 0), 2)
                cv2.putText(
                    frame,
                    employee.name,
                    (left * 2, bottom * 2 + 20),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    1,
                    (255, 255, 255),
                    2,
                )

            cv2.imshow("Attendance", frame)
            if cv2.waitKey(2) & 0xFF in (ord("q"), ord("Q")):
                break
    finally:
        video_capture.release()
        cv2.destroyAllWindows()

    return "completed"
