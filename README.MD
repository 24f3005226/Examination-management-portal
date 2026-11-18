# Examination Management Portal

## Run locally

Install the requirements and start Flask from the project directory:

```powershell
.\myenv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:SECRET_KEY = "replace-with-a-random-secret"
python app.py
```

Open `http://127.0.0.1:5000` after starting the command. Do not open files
inside `templates/` directly or use VS Code Live Server: those files contain
Jinja expressions and must be rendered by Flask. Sign in at `/login` to reach
the role-specific dashboard.

The local SQLite database is created at `instance/emp.db` on first run. Set
`DATABASE_URL` to use a different SQLAlchemy database URL.

The development database is seeded with an administrator account:

- Email: `admin@emp.local`
- Password: `admin123`

This account is for local demonstration only; do not expose the development
configuration or seeded credentials in a deployed service.

Run the workflow tests with:

```powershell
python -m unittest discover -s tests
```

## Examination workflow

1. Register students and examiners from the home page.
2. Sign in as the administrator to approve examiners, add and activate courses,
   create and publish examinations, configure marking criteria, and manage
   student accounts, slot-creation and booking windows, all slots, and
   unfinished bookings. Administrators can search students, examiners, and
   examinations, reschedule unfinished bookings, and reassign examiners.
3. Examiners can use their dashboard sections to review assigned examinations,
   add marking criteria, schedule slots, update slots before any student books,
   view booked students, and complete evaluations.
4. Students can search examinations, book and cancel slots before the booking
   deadline, view upcoming examinations and booking history, review published
   marks and remarks, and edit their profile.
5. Examiners grade each booking against the criteria, then finalize results to
   publish them to students. Examiners can download examination results as a
   CSV spreadsheet, and students can download a PDF scorecard for each
   published result.
