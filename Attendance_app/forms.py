from io import BytesIO

from django import forms
import face_recognition

from .models import Company, Employee, EmployeeFace, LeaveRequest, ShiftRule


def has_one_face(image_file):
    image_file.seek(0)
    image = face_recognition.load_image_file(BytesIO(image_file.read()))
    image_file.seek(0)
    return len(face_recognition.face_encodings(image)) == 1


class CompanyLoginForm(forms.Form):
    email = forms.EmailField()
    password = forms.CharField(widget=forms.PasswordInput)


class EmployeeRegistrationForm(forms.ModelForm):
    password = forms.CharField(widget=forms.PasswordInput)
    face_image = forms.ImageField()

    def __init__(self, *args, company_id=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["company"] = forms.ModelChoiceField(
            queryset=Company.objects.filter(pk=company_id),
            initial=company_id,
            disabled=True,
        )

    class Meta:
        model = Employee
        fields = ["company", "employee_id", "name", "email", "password", "face_image"]

    def clean_face_image(self):
        image_file = self.cleaned_data["face_image"]
        if not has_one_face(image_file):
            raise forms.ValidationError(
                "Upload an image containing exactly one clear face."
            )
        return image_file


class EmployeeFaceForm(forms.Form):
    employee = forms.ModelChoiceField(queryset=Employee.objects.none())
    angle_label = forms.ChoiceField(
        choices=[("primary", "Primary Face")] + EmployeeFace.ANGLE_CHOICES,
        initial="primary",
        required=False,
    )
    face_image = forms.ImageField()

    def __init__(self, *args, company_id=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["employee"] = forms.ModelChoiceField(
            queryset=Employee.objects.filter(company_id=company_id).order_by("name")
        )

    def clean_face_image(self):
        image_file = self.cleaned_data["face_image"]
        if not has_one_face(image_file):
            raise forms.ValidationError(
                "Upload an image containing exactly one clear face."
            )
        return image_file


class CompanyRegistrationForm(forms.ModelForm):
    password = forms.CharField(widget=forms.PasswordInput)

    class Meta:
        model = Company
        fields = ["name", "email", "password", "smtp_email", "use_tls"]


class ShiftRuleForm(forms.ModelForm):
    class Meta:
        model = ShiftRule
        fields = ["shift_start", "grace_minutes", "half_day_hours", "full_day_hours"]
        widgets = {
            "shift_start": forms.TimeInput(attrs={"type": "time"}),
        }

    def clean(self):
        cleaned = super().clean()
        half_day = cleaned.get("half_day_hours")
        full_day = cleaned.get("full_day_hours")
        if half_day is not None and full_day is not None and full_day < half_day:
            raise forms.ValidationError(
                "Full-day hours must be greater than or equal to half-day hours."
            )
        return cleaned


class LeaveRequestForm(forms.ModelForm):
    class Meta:
        model = LeaveRequest
        fields = ["leave_type", "start_date", "end_date", "reason"]
        widgets = {
            "start_date": forms.DateInput(attrs={"type": "date"}),
            "end_date": forms.DateInput(attrs={"type": "date"}),
            "reason": forms.Textarea(attrs={"rows": 3}),
        }

    def clean(self):
        cleaned = super().clean()
        start_date = cleaned.get("start_date")
        end_date = cleaned.get("end_date")
        if start_date and end_date and end_date < start_date:
            raise forms.ValidationError(
                "End date cannot be earlier than start date."
            )
        return cleaned


class _PasswordConfirmMixin:
    def clean(self):
        cleaned = super().clean()
        new_password = cleaned.get("new_password")
        confirm_password = cleaned.get("confirm_password")
        if new_password or confirm_password:
            if new_password != confirm_password:
                raise forms.ValidationError("New passwords do not match.")
        return cleaned


class CompanyProfileForm(_PasswordConfirmMixin, forms.ModelForm):
    new_password = forms.CharField(
        widget=forms.PasswordInput, required=False, label="New Password (optional)"
    )
    confirm_password = forms.CharField(
        widget=forms.PasswordInput, required=False, label="Confirm New Password"
    )

    class Meta:
        model = Company
        fields = ["name", "email", "smtp_email", "use_tls"]


class EmployeeProfileForm(_PasswordConfirmMixin, forms.ModelForm):
    new_password = forms.CharField(
        widget=forms.PasswordInput, required=False, label="New Password (optional)"
    )
    confirm_password = forms.CharField(
        widget=forms.PasswordInput, required=False, label="Confirm New Password"
    )

    class Meta:
        model = Employee
        fields = ["name", "email"]


class ForgotPasswordForm(forms.Form):
    ACCOUNT_TYPES = [
        ("employee", "Employee"),
        ("company", "Company"),
    ]
    account_type = forms.ChoiceField(choices=ACCOUNT_TYPES, initial="employee")
    email = forms.EmailField()


class ResetPasswordForm(_PasswordConfirmMixin, forms.Form):
    new_password = forms.CharField(widget=forms.PasswordInput, label="New Password")
    confirm_password = forms.CharField(
        widget=forms.PasswordInput, label="Confirm Password"
    )
