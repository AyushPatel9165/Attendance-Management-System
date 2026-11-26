from datetime import time
from decimal import Decimal

from django.db import models


class Company(models.Model):
    name = models.CharField(max_length=100)
    email = models.EmailField(unique=True)
    password = models.CharField(max_length=128)
    smtp_email = models.EmailField()
    use_tls = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class ShiftRule(models.Model):
    company = models.OneToOneField(
        Company, on_delete=models.CASCADE, related_name="shift_rule"
    )
    shift_start = models.TimeField(default=time(9, 30))
    grace_minutes = models.PositiveIntegerField(default=15)
    half_day_hours = models.DecimalField(
        max_digits=4, decimal_places=2, default=Decimal("4.00")
    )
    full_day_hours = models.DecimalField(
        max_digits=4, decimal_places=2, default=Decimal("8.00")
    )

    def __str__(self):
        return f"ShiftRule({self.company.name}: {self.shift_start})"



class Employee(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE)
    employee_id = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=100)
    email = models.EmailField(unique=True)
    password = models.CharField(max_length=128)
    face_image = models.ImageField(
        upload_to="employee_faces/", null=True, blank=True
    )

    def __str__(self):
        return f"{self.employee_id} - {self.name} ({self.company.name})"


class EmployeeFace(models.Model):
    ANGLE_CHOICES = [
        ("front", "Front"),
        ("left", "Left Profile"),
        ("right", "Right Profile"),
        ("alt", "With Glasses / Alternate"),
    ]

    employee = models.ForeignKey(
        Employee, on_delete=models.CASCADE, related_name="extra_faces"
    )
    angle_label = models.CharField(
        max_length=20, choices=ANGLE_CHOICES, default="front"
    )
    image = models.ImageField(upload_to="employee_faces/angles/")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.employee.name} ({self.get_angle_label_display()})"


class AttendanceRecord(models.Model):
    employee = models.ForeignKey(
        Employee, on_delete=models.CASCADE, related_name="attendance_records"
    )
    attendance_date = models.DateField()
    check_in = models.DateTimeField()
    check_out = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-attendance_date", "-check_in")
        constraints = [
            models.UniqueConstraint(
                fields=("employee", "attendance_date"),
                name="uniq_attendance_employee_date",
            )
        ]

    def __str__(self):
        return f"{self.employee} - {self.attendance_date}"


class LeaveRequest(models.Model):
    LEAVE_TYPE_CHOICES = [
        ("casual", "Casual Leave"),
        ("sick", "Sick Leave"),
        ("earned", "Earned Leave"),
        ("unpaid", "Unpaid Leave"),
    ]
    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("approved", "Approved"),
        ("rejected", "Rejected"),
    ]

    employee = models.ForeignKey(
        Employee, on_delete=models.CASCADE, related_name="leave_requests"
    )
    leave_type = models.CharField(
        max_length=20, choices=LEAVE_TYPE_CHOICES, default="casual"
    )
    start_date = models.DateField()
    end_date = models.DateField()
    reason = models.TextField()
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default="pending"
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.employee.name} ({self.start_date} to {self.end_date}) - {self.status}"
