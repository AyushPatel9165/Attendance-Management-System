from django.urls import path
from . import api, views
from django.conf.urls.static import static
from django.conf import settings

urlpatterns = [
    path('', views.index, name='index'),
    path('my_face_recognition/', views.my_face_recognition, name='face_recognition'),
    path('record/', views.record, name='record'),
    path('record/export/', views.export_records, name='export_records'),
    path('add_face/', views.add_face, name='add_face'),
    path('std_record/', views.std_record, name='std_record'),
    path('delete_image/<int:employee_id>/', views.delete_image, name='delete_image'),
    path('company/login/', views.company_login, name='company_login'),
    path('employee/login/', views.employee_login, name='employee_login'),
    path('home', views.home, name='home'),
    path('privacy-policy/', views.privacy_policy, name='privacy_policy'),
    path('terms/', views.terms_of_service, name='terms'),
    path('employee/register/', views.employee_register, name='employee_register'),
    path('company/register/', views.company_register, name='company_register'),
    path('register/', views.company_register, name='register'),
    path('company/logout/', views.company_logout, name='company_logout'),
    path('select_camera/', views.select_camera, name='select_camera'),
    path('shift-rules/', views.shift_rules, name='shift_rules'),
    path('leaves/', views.leave_list, name='leave_list'),
    path('leaves/<int:leave_id>/action/', views.leave_action, name='leave_action'),
    path('browser-camera/', views.browser_camera, name='browser_camera'),
    path('api/browser-attendance/', views.browser_attendance_api, name='browser_attendance_api'),
    path('delete_extra_face/<int:face_id>/', views.delete_extra_face, name='delete_extra_face'),
    path('profile/', views.profile, name='profile'),
    path('forgot-password/', views.forgot_password, name='forgot_password'),
    path('reset-password/<str:token>/', views.reset_password, name='reset_password'),
    path('api/v1/auth/login/', api.api_login, name='api_login'),
    path('api/v1/dashboard/', api.api_dashboard, name='api_dashboard'),
    path('api/v1/records/', api.api_records, name='api_records'),
    path('api/v1/employees/', api.api_employees, name='api_employees'),
    path('api/v1/leaves/', api.api_leaves, name='api_leaves'),
    path('api/v1/leaves/<int:leave_id>/action/', api.api_leave_action, name='api_leave_action'),
    path('api/v1/shift-rules/', api.api_shift_rules, name='api_shift_rules'),

] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
