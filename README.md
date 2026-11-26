# FaceDesk Attendance Management System

FaceDesk is a Django-based attendance management system with face recognition, company and employee portals, shift rules, leave approval, REST APIs, browser-camera attendance, and Excel record exports.

## Features

- Company and employee registration/login
- Employee face registration and face-recognition check-in/check-out
- Browser-camera attendance support
- Daily attendance records and analytics
- Shift timing, grace period, and half/full-day rules
- Employee leave requests and company approval workflow
- Password reset and email notifications
- REST APIs with signed authentication tokens
- Attendance export to Excel
- Django admin panel

## Tech Stack

- Python 3.10+
- Django 5
- Django REST Framework
- OpenCV and `face_recognition`
- PostgreSQL or SQLite
- HTML, CSS, and JavaScript

## Quick Start

### 1. Clone the repository

```bash
git clone https://github.com/AyushPatel9165/Attendance-Management-System.git
cd Attendance-Management-System
```

### 2. Create and activate a virtual environment

**Windows**

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

**Linux/macOS**

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

The Windows environment also requires CMake and a working C++ build toolchain for `dlib` if it is not already available as a wheel.

### 3. Configure environment variables

Copy `.env.example` to `.env` and update it for your environment.

```text
DJANGO_DEBUG=true
DJANGO_SECRET_KEY=replace-with-a-long-random-secret-key
DJANGO_ALLOWED_HOSTS=127.0.0.1,localhost
DJANGO_DATABASE_ENGINE=sqlite3
EMAIL_HOST=smtp.gmail.com
EMAIL_PORT=587
EMAIL_USE_TLS=true
EMAIL_HOST_USER=your-email@gmail.com
EMAIL_HOST_PASSWORD=your-app-password
```

Do not commit real secrets or app passwords.

### 4. Prepare the database

```bash
python manage.py migrate
python manage.py createsuperuser
```

The default local database is `attendance_local.sqlite3`.

### 5. Run the development server

```bash
python manage.py runserver
```

Open `http://127.0.0.1:8000/`.

## PostgreSQL Setup

Set `DJANGO_DATABASE_ENGINE=postgresql` and provide PostgreSQL values:

```text
PGDATABASE=attendance_db
PGUSER=postgres
PGPASSWORD=your-password
PGHOST=127.0.0.1
PGPORT=5432
```

Then run migrations:

```bash
python manage.py migrate
```

## Main Routes

| Route | Purpose |
| --- | --- |
| `/` | Main landing page |
| `/company/register/` | Company registration |
| `/company/login/` | Company login |
| `/employee/register/` | Employee registration |
| `/employee/login/` | Employee login |
| `/add_face/` | Register employee face |
| `/browser-camera/` | Browser-camera attendance |
| `/record/` | Attendance records |
| `/leaves/` | Leave management |
| `/shift-rules/` | Shift rules |
| `/admin/` | Django admin |

## REST API

Login and obtain a signed API token:

```http
POST /api/v1/auth/login/
Content-Type: application/json

{
  "account_type": "employee",
  "email": "employee@example.com",
  "password": "password",
  "company_id": 1
}
```

Send the token with API requests:

```http
Authorization: Bearer <token>
```

Available endpoints include dashboard, attendance records, employees, leaves, leave actions, and shift rules.

## Tests

```bash
python manage.py test
python manage.py check
```

## Project Structure

```text
Attendance_app/       Django application, models, views, APIs, and face recognition
Attendance_page/      Django project settings and URLs
templates/            HTML templates
static/               CSS and images
migrations/           Database migrations
faces/                Uploaded employee face images (ignored by Git)
logs/                 Application logs (ignored by Git)
```

## Security

- Keep `.env`, database files, face images, logs, and uploaded media out of version control.
- Set a strong `DJANGO_SECRET_KEY` in production.
- Set `DJANGO_DEBUG=false`.
- Restrict `DJANGO_ALLOWED_HOSTS`.
- Use environment-specific database credentials and an email app password.

## Contributing

1. Create a feature branch.
2. Make and test your changes.
3. Run `python manage.py check` and `python manage.py test`.
4. Open a pull request with a clear summary and screenshots for UI changes.

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE).
