# from django.contrib import admin
# from . import models
 
# from django.contrib import admin
# from .models import Company, Employee

# admin.site.register(Company)
# admin.site.register(Employee)

from django.contrib import admin
from .models import AttendanceRecord, Company, Employee, EmployeeFace, LeaveRequest, ShiftRule

admin.site.register(Company)
admin.site.register(Employee)
admin.site.register(EmployeeFace)
admin.site.register(AttendanceRecord)
admin.site.register(ShiftRule)
admin.site.register(LeaveRequest)
