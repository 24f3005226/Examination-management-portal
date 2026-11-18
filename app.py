import csv
from html import escape
import io
import os
import re
from datetime import date, datetime, time, timezone
from functools import wraps
from math import isfinite

from flask import (
    Flask,
    Response,
    abort,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)  # type: ignore[reportMissingImports]
from flask_login import (  # type: ignore[reportMissingImports]
    LoginManager,
    current_user,
    login_required,
    login_user,
    logout_user,
)
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy import or_, update
from sqlalchemy.exc import IntegrityError

from models import (
    Booking,
    Course,
    db,
    Examination,
    ExaminationRubric,
    ExaminationSlot,
    ExaminerProfile,
    Evaluation,
    User,
)


app = Flask(__name__)


@app.route("/")
def home():
    return render_template("index.html")


app.config['SECRET_KEY'] = os.environ.get("SECRET_KEY", "emp-development-secret")
app.config['SQLALCHEMY_DATABASE_URI'] = os.environ.get(
    "DATABASE_URL", "sqlite:///emp.db"
)
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db.init_app(app)

login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = "login"


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


def is_schedule_window_open(start, end):
    now = datetime.now()
    return (start is None or start <= now) and (end is None or now <= end)


@app.route("/register", methods=["GET", "POST"])
def register():
    role = request.values.get("role", "Student").strip().title()
    if role not in {"Student", "Examiner"}:
        flash("Choose a valid account type.", "error")
        return redirect(url_for("home"))

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        contact_details = request.form.get("contact_details", "").strip()
        department = request.form.get("department", "").strip()
        password = request.form.get("password", "")

        if not all((name, email, contact_details, department, password)):
            flash("Please complete every field.", "error")
        elif not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            flash("Enter a valid email address.", "error")
        elif len(password) < 8:
            flash("Password must be at least 8 characters long.", "error")
        elif User.query.filter_by(email=email).first():
            flash("An account with that email already exists.", "error")
        else:
            user = User(
                name=name,
                email=email,
                role=role,
                contact_details=contact_details,
                department=department,
                is_active=True,
                is_approved=(role == "Student"),
            )
            user.set_password(password)
            db.session.add(user)

            if role == "Examiner":
                db.session.add(
                    ExaminerProfile(
                        user=user,
                        name=name,
                        contact_details=contact_details,
                        department=department,
                        status="Pending",
                    )
                )

            db.session.commit()
            if role == "Student":
                flash("Registration complete. You can now log in.", "success")
            else:
                flash("Registration complete. Your account is waiting for approval.", "success")
            return redirect(url_for("login"))

    return render_template("register.html", role=role)


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = User.query.filter_by(email=email).first()

        if user and user.check_password(password):
            if user.role == "Examiner" and not user.is_approved:
                flash(
                    "Your examiner account is awaiting administrator approval. "
                    "Sign in as the administrator to approve it first.",
                    "error",
                )
            elif user.is_active and user.is_approved:
                login_user(user)
                flash("You are logged in.", "success")
                if user.role == "Admin":
                    return redirect(url_for("admin_dashboard"))
                if user.role == "Examiner":
                    return redirect(url_for("examiner_dashboard"))
                return redirect(url_for("student_dashboard"))
            else:
                flash(
                    "Unable to log in. Check your details or account status.",
                    "error",
                )
        else:
            flash(
                "Unable to log in. Check your details or account status.",
                "error",
            )

    return render_template("login.html")


@app.route("/admin/dashboard")
@login_required
def admin_dashboard():
    if current_user.role != "Admin":
        flash("You are not authorized to view the admin dashboard.", "error")
        return redirect(url_for("home"))

    return render_template(
        "admin_dashboard.html",
        page_title="Admin Dashboard",
        active_section="dashboard",
        total_courses=Course.query.count(),
        total_examinations=Examination.query.count(),
        total_examiners=User.query.filter_by(role="Examiner").count(),
        total_students=User.query.filter_by(role="Student").count(),
        total_slots=ExaminationSlot.query.count(),
        total_bookings=Booking.query.count(),
    )


@app.route("/admin/sections/<string:section>")
@login_required
def admin_section(section):
    if current_user.role != "Admin":
        abort(403)

    section_titles = {
        "courses": "Courses",
        "examiners": "Examiners",
        "students": "Students",
        "examinations": "Examinations",
        "rubrics": "Manage Examination Rubrics",
        "slots": "Examination Slots",
        "bookings": "Bookings",
    }
    if section not in section_titles:
        abort(404)

    context = {
        "page_title": section_titles[section],
        "active_section": section,
    }
    if section == "courses":
        context["courses"] = Course.query.order_by(Course.course_code).all()
    elif section == "examiners":
        search = request.args.get("q", "").strip()
        context["search"] = search
        examiners_query = User.query.filter_by(role="Examiner")
        if search:
            examiners_query = examiners_query.filter(
                or_(
                    User.name.ilike(f"%{search}%"),
                    User.email.ilike(f"%{search}%"),
                    User.department.ilike(f"%{search}%"),
                )
            )
        context["examiners"] = examiners_query.order_by(User.name).all()
        context["pending_examiners"] = [
            examiner
            for examiner in context["examiners"]
            if not examiner.is_approved
        ]
    elif section == "students":
        search = request.args.get("q", "").strip()
        context["search"] = search
        students_query = User.query.filter_by(role="Student")
        if search:
            students_query = students_query.filter(
                or_(
                    User.name.ilike(f"%{search}%"),
                    User.email.ilike(f"%{search}%"),
                    User.department.ilike(f"%{search}%"),
                )
            )
        context["students"] = students_query.order_by(User.name).all()
    elif section == "examinations":
        context["courses"] = Course.query.order_by(Course.course_code).all()
        context["examiners"] = User.query.filter_by(
            role="Examiner", is_approved=True, is_active=True
        ).order_by(User.name).all()
        now = datetime.now()
        search = request.args.get("q", "").strip()
        context["search"] = search
        examinations_query = Examination.query.join(
            Examination.course
        ).join(Examination.assigned_examiner)
        if search:
            examinations_query = examinations_query.filter(
                or_(
                    Examination.name.ilike(f"%{search}%"),
                    Course.course_code.ilike(f"%{search}%"),
                    Course.course_name.ilike(f"%{search}%"),
                    User.name.ilike(f"%{search}%"),
                    User.email.ilike(f"%{search}%"),
                )
            )
        context["examinations"] = examinations_query.order_by(
            Examination.id.desc()
        ).all()
        context["schedule_states"] = {
            examination.id: {
                "slot_creation_open": is_schedule_window_open(
                    examination.slot_creation_start,
                    examination.slot_creation_end,
                ),
                "slot_booking_open": is_schedule_window_open(
                    examination.slot_booking_start,
                    examination.slot_booking_end,
                ),
                "booking_deadline": (
                    examination.slot_booking_end
                    if examination.slot_booking_end
                    and examination.slot_booking_end > now
                    else None
                ),
            }
            for examination in context["examinations"]
        }
    elif section == "rubrics":
        context["examinations"] = Examination.query.order_by(
            Examination.name, Examination.id
        ).all()
        search = request.args.get("q", "").strip()
        context["rubric_search"] = search
        rubrics_query = ExaminationRubric.query.join(
            Examination
        ).join(Course)
        if search:
            filters = [
                Course.course_code.ilike(f"%{search}%"),
                Examination.name.ilike(f"%{search}%"),
            ]
            if search.isdigit():
                filters.append(ExaminationRubric.id == int(search))
            rubrics_query = rubrics_query.filter(or_(*filters))
        context["rubrics"] = rubrics_query.order_by(
            ExaminationRubric.id.desc()
        ).all()
    elif section == "slots":
        context["slots"] = ExaminationSlot.query.order_by(
            ExaminationSlot.date, ExaminationSlot.start_time
        ).all()
    elif section == "bookings":
        context["bookings"] = Booking.query.order_by(
            Booking.booking_date.desc()
        ).all()
        now = datetime.now()
        context["available_reschedule_slots"] = [
            slot
            for slot in ExaminationSlot.query.filter_by(
                status="Available"
            ).filter(ExaminationSlot.available_seats > 0).all()
            if slot.date > now.date()
            or (slot.date == now.date() and slot.start_time > now.time())
        ]

    return render_template("admin_dashboard.html", **context)


def roles_required(*roles):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if current_user.role not in roles:
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator


def assigned_examination(examination_id):
    examination = db.get_or_404(Examination, examination_id)
    if examination.examiner_id != current_user.id:
        abort(403)
    return examination


@app.route("/admin/courses", methods=["POST"])
@roles_required("Admin")
def create_course():
    course_code = request.form.get("course_code", "").strip().upper()
    course_name = request.form.get("course_name", "").strip()
    description = request.form.get("description", "").strip()

    if not course_code or not course_name:
        flash("Course code and course name are required.", "error")
    elif Course.query.filter_by(course_code=course_code).first():
        flash("A course with that code already exists.", "error")
    else:
        db.session.add(
            Course(
                course_code=course_code,
                course_name=course_name,
                description=description,
            )
        )
        db.session.commit()
        flash("Course created.", "success")
    return redirect(url_for("admin_section", section="courses"))


@app.route("/admin/courses/<int:course_id>/status", methods=["POST"])
@roles_required("Admin")
def set_course_status(course_id):
    course = db.get_or_404(Course, course_id)
    status = request.form.get("status")
    if status not in {"Active", "Inactive"}:
        abort(400)
    course.status = status
    db.session.commit()
    flash(f"Course {status.lower()}.", "success")
    return redirect(url_for("admin_section", section="courses"))


@app.route("/admin/examiners/<int:examiner_id>/approval", methods=["POST"])
@roles_required("Admin")
def approve_examiner(examiner_id):
    examiner = db.get_or_404(User, examiner_id)
    if examiner.role != "Examiner":
        abort(404)

    approved = request.form.get("decision") == "approve"
    examiner.is_approved = approved
    examiner.is_active = approved
    if examiner.examiner_profile:
        examiner.examiner_profile.status = "Approved" if approved else "Rejected"
    db.session.commit()
    flash(
        "Examiner approved." if approved else "Examiner application rejected.",
        "success",
    )
    return redirect(url_for("admin_section", section="examiners"))


@app.route("/admin/students/<int:student_id>/status", methods=["POST"])
@roles_required("Admin")
def set_student_status(student_id):
    student = db.get_or_404(User, student_id)
    if student.role != "Student":
        abort(404)
    decision = request.form.get("decision")
    if decision not in {"activate", "deactivate"}:
        abort(400)
    student.is_active = decision == "activate"
    db.session.commit()
    flash(
        "Student account activated."
        if student.is_active
        else "Student account deactivated.",
        "success",
    )
    return redirect(url_for("admin_section", section="students"))


@app.route("/admin/examinations", methods=["POST"])
@roles_required("Admin")
def create_examination():
    name = request.form.get("name", "").strip()
    examination_type = request.form.get("examination_type", "").strip()
    try:
        course_id = int(request.form.get("course_id", ""))
        examiner_id = int(request.form.get("examiner_id", ""))
        duration = int(request.form.get("duration", ""))
        maximum_marks = float(request.form.get("maximum_marks", ""))
    except ValueError:
        flash("Enter valid course, examiner, duration, and marks values.", "error")
        return redirect(url_for("admin_section", section="examinations"))

    course = db.session.get(Course, course_id)
    examiner = db.session.get(User, examiner_id)
    if (
        not name
        or not examination_type
        or not course
        or course.status != "Active"
        or not examiner
        or examiner.role != "Examiner"
        or not examiner.is_active
        or not examiner.is_approved
        or duration <= 0
        or not isfinite(maximum_marks)
        or maximum_marks <= 0
    ):
        flash("Provide valid exam details and select an approved examiner.", "error")
    else:
        db.session.add(
            Examination(
                course=course,
                assigned_examiner=examiner,
                name=name,
                examination_type=examination_type,
                duration=duration,
                maximum_marks=maximum_marks,
                status="Active",
            )
        )
        db.session.commit()
        flash("Examination created and assigned.", "success")
    return redirect(url_for("admin_section", section="examinations"))


@app.route("/admin/examinations/<int:examination_id>/status", methods=["POST"])
@roles_required("Admin")
def set_examination_status(examination_id):
    examination = db.get_or_404(Examination, examination_id)
    status = request.form.get("status")
    if status not in {"Active", "Draft"}:
        abort(400)
    if (
        status == "Active"
        and (
            examination.course.status != "Active"
            or not examination.assigned_examiner.is_active
            or not examination.assigned_examiner.is_approved
        )
    ):
        flash("Activate the course and assigned examiner before publishing.", "error")
    else:
        examination.status = status
        db.session.commit()
        flash(f"Examination moved to {status.lower()}.", "success")
    return redirect(url_for("admin_section", section="examinations"))


@app.route(
    "/admin/examinations/<int:examination_id>/examiner",
    methods=["POST"],
)
@roles_required("Admin")
def reassign_examiner(examination_id):
    examination = db.get_or_404(Examination, examination_id)
    try:
        examiner_id = int(request.form.get("examiner_id", ""))
    except ValueError:
        flash("Select a valid examiner.", "error")
        return redirect(url_for("admin_section", section="examinations"))

    examiner = db.session.get(User, examiner_id)
    if not examiner or examiner.role != "Examiner":
        flash("Select a valid examiner.", "error")
    elif examiner.id == examination.examiner_id:
        flash("That examiner is already assigned.", "error")
    elif not examiner.is_active or not examiner.is_approved:
        flash("The examiner must be active and approved.", "error")
    else:
        assigned_slots = examination.slots
        has_schedule_conflict = any(
            ExaminationSlot.query.filter(
                ExaminationSlot.examiner_id == examiner.id,
                ExaminationSlot.examination_id != examination.id,
                ExaminationSlot.date == slot.date,
                ExaminationSlot.start_time < slot.end_time,
                ExaminationSlot.end_time > slot.start_time,
            ).first()
            for slot in assigned_slots
        )
        if has_schedule_conflict:
            flash(
                "The examiner already has an overlapping slot in that time.",
                "error",
            )
        else:
            examination.examiner_id = examiner.id
            for slot in assigned_slots:
                slot.examiner_id = examiner.id
            db.session.commit()
            flash("Examination examiner reassigned.", "success")
    return redirect(url_for("admin_section", section="examinations"))


@app.route(
    "/admin/examinations/<int:examination_id>/schedule",
    methods=["POST"],
)
@roles_required("Admin")
def set_examination_schedule(examination_id):
    examination = db.get_or_404(Examination, examination_id)
    window = request.form.get("window")
    decision = request.form.get("decision")
    if window not in {"slot_creation", "slot_booking"}:
        abort(400)
    if decision == "deadline":
        if window != "slot_booking":
            abort(400)
        try:
            deadline = datetime.fromisoformat(request.form.get("deadline", ""))
        except ValueError:
            flash("Enter a valid booking deadline.", "error")
            return redirect(url_for("admin_section", section="examinations"))
        if deadline.tzinfo is not None or deadline <= datetime.now():
            flash("The booking deadline must be in the future.", "error")
            return redirect(url_for("admin_section", section="examinations"))
        examination.slot_booking_start = None
        examination.slot_booking_end = deadline
        db.session.commit()
        flash("Student booking deadline updated.", "success")
        return redirect(url_for("admin_section", section="examinations"))
    if decision not in {"open", "close"}:
        abort(400)

    start_attribute = (
        "slot_creation_start" if window == "slot_creation" else "slot_booking_start"
    )
    end_attribute = (
        "slot_creation_end" if window == "slot_creation" else "slot_booking_end"
    )
    if decision == "open":
        setattr(examination, start_attribute, None)
        setattr(examination, end_attribute, None)
    else:
        setattr(examination, start_attribute, None)
        setattr(examination, end_attribute, datetime.now())

    db.session.commit()
    activity = (
        "Examiner slot creation"
        if window == "slot_creation"
        else "Student slot booking"
    )
    flash(f"{activity} {'opened' if decision == 'open' else 'closed'}.", "success")
    return redirect(url_for("admin_section", section="examinations"))


@app.route("/student/dashboard")
@roles_required("Student")
def student_dashboard():
    now = datetime.now()
    search = request.args.get("q", "").strip()
    examinations_query = Examination.query.join(Course).join(
        Examination.assigned_examiner
    ).filter(
        Examination.status == "Active", Course.status == "Active"
    )
    if search:
        examinations_query = examinations_query.filter(
            or_(
                Examination.name.ilike(f"%{search}%"),
                Examination.examination_type.ilike(f"%{search}%"),
                Course.course_code.ilike(f"%{search}%"),
                Course.course_name.ilike(f"%{search}%"),
                User.name.ilike(f"%{search}%"),
            )
        )
    examinations = (
        examinations_query
        .order_by(Examination.id.desc())
        .all()
    )
    bookings = (
        Booking.query.filter_by(student_id=current_user.id)
        .order_by(Booking.booking_date.desc())
        .all()
    )
    booked_examination_ids = {
        booking.slot.examination_id for booking in bookings
    }
    return render_template(
        "student_dashboard.html",
        examinations=examinations,
        bookings=bookings,
        upcoming_bookings=[
            booking
            for booking in bookings
            if booking.status in {"Booked", "Evaluated"}
            and (
                booking.slot.date > now.date()
                or (
                    booking.slot.date == now.date()
                    and booking.slot.start_time > now.time()
                )
            )
        ],
        search_query=search,
        booked_examination_ids=booked_examination_ids,
        booking_windows_open={
            examination.id: is_schedule_window_open(
                examination.slot_booking_start,
                examination.slot_booking_end,
            )
            for examination in examinations
        },
        today=now.date(),
        now_time=now.time(),
    )


@app.route("/student/profile", methods=["POST"])
@roles_required("Student")
def update_student_profile():
    name = request.form.get("name", "").strip()
    email = request.form.get("email", "").strip().lower()
    contact_details = request.form.get("contact_details", "").strip()
    department = request.form.get("department", "").strip()

    if not all((name, email, contact_details, department)):
        flash("Complete every profile field.", "error")
    elif (
        len(name) > 120
        or len(email) > 120
        or len(contact_details) > 255
        or len(department) > 120
    ):
        flash("One or more profile fields are too long.", "error")
    elif not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        flash("Enter a valid email address.", "error")
    elif User.query.filter(User.email == email, User.id != current_user.id).first():
        flash("An account with that email already exists.", "error")
    else:
        current_user.name = name
        current_user.email = email
        current_user.contact_details = contact_details
        current_user.department = department
        try:
            db.session.commit()
            flash("Profile updated.", "success")
        except IntegrityError:
            db.session.rollback()
            flash("An account with that email already exists.", "error")
    return redirect(url_for("student_dashboard", _anchor="profile"))


@app.route("/student/slots/<int:slot_id>/book", methods=["POST"])
@roles_required("Student")
def book_slot(slot_id):
    slot = db.get_or_404(ExaminationSlot, slot_id)
    examination = slot.examination
    now = datetime.now()
    if examination.status != "Active" or examination.course.status != "Active":
        flash("This examination is not open for booking.", "error")
        return redirect(url_for("student_dashboard"))
    if not is_schedule_window_open(
        examination.slot_booking_start, examination.slot_booking_end
    ):
        flash("Student slot booking is currently closed.", "error")
        return redirect(url_for("student_dashboard"))
    if (
        slot.date < now.date()
        or (slot.date == now.date() and slot.start_time <= now.time())
        or slot.available_seats < 1
        or slot.status != "Available"
    ):
        flash("This slot is not open, has passed, or has no available seats.", "error")
        return redirect(url_for("student_dashboard"))
    if Booking.query.join(ExaminationSlot).filter(
        Booking.student_id == current_user.id,
        ExaminationSlot.examination_id == examination.id,
        Booking.status != "Cancelled",
    ).first():
        flash("You already have a booking for this examination.", "error")
        return redirect(url_for("student_dashboard"))
    cancelled_booking = Booking.query.filter_by(
        student_id=current_user.id,
        slot_id=slot.id,
        status="Cancelled",
    ).first()

    try:
        result = db.session.execute(
            update(ExaminationSlot)
            .where(
                ExaminationSlot.id == slot.id,
                ExaminationSlot.available_seats > 0,
                ExaminationSlot.status == "Available",
            )
            .values(available_seats=ExaminationSlot.available_seats - 1)
        )
        if result.rowcount != 1:
            db.session.rollback()
            flash("This slot has just become full. Choose another slot.", "error")
            return redirect(url_for("student_dashboard"))
        if slot.available_seats == 1:
            slot.status = "Full"
        if cancelled_booking:
            cancelled_booking.status = "Booked"
            cancelled_booking.booking_date = datetime.now(timezone.utc).replace(
                tzinfo=None
            )
        else:
            db.session.add(Booking(student_id=current_user.id, slot_id=slot.id))
        db.session.commit()
        flash("Your viva slot is booked.", "success")
    except IntegrityError:
        db.session.rollback()
        flash("The booking could not be saved. Please choose another slot.", "error")
    return redirect(url_for("student_dashboard"))


@app.route("/student/bookings/<int:booking_id>/cancel", methods=["POST"])
@roles_required("Student")
def cancel_booking(booking_id):
    booking = db.get_or_404(Booking, booking_id)
    if booking.student_id != current_user.id:
        abort(403)
    if booking.status != "Booked":
        flash("Only active bookings can be cancelled.", "error")
    elif booking.final_marks is not None:
        flash("A completed viva booking cannot be cancelled.", "error")
    elif not is_schedule_window_open(
        booking.slot.examination.slot_booking_start,
        booking.slot.examination.slot_booking_end,
    ):
        flash("This booking can no longer be cancelled after the booking deadline.", "error")
    else:
        booking.status = "Cancelled"
        booking.slot.available_seats = min(
            booking.slot.maximum_student_capacity,
            booking.slot.available_seats + 1,
        )
        if booking.slot.status != "Closed":
            booking.slot.status = (
                "Available"
                if booking.slot.available_seats > 0
                else "Full"
            )
        db.session.commit()
        flash("Booking cancelled.", "success")
    return redirect(url_for("student_dashboard"))


@app.route("/admin/bookings/<int:booking_id>/cancel", methods=["POST"])
@roles_required("Admin")
def admin_cancel_booking(booking_id):
    booking = db.get_or_404(Booking, booking_id)
    if booking.status != "Booked" or booking.final_marks is not None:
        flash("Only unfinished bookings can be cancelled.", "error")
    else:
        slot = booking.slot
        booking.status = "Cancelled"
        slot.available_seats = min(
            slot.maximum_student_capacity, slot.available_seats + 1
        )
        if slot.status != "Closed":
            slot.status = (
                "Available" if slot.available_seats > 0 else "Full"
            )
        db.session.commit()
        flash("Booking cancelled.", "success")
    return redirect(url_for("admin_section", section="bookings"))


@app.route(
    "/admin/bookings/<int:booking_id>/reschedule",
    methods=["POST"],
)
@roles_required("Admin")
def reschedule_booking(booking_id):
    booking = db.get_or_404(Booking, booking_id)
    if booking.status != "Booked" or booking.final_marks is not None:
        flash("Only unfinished active bookings can be rescheduled.", "error")
        return redirect(url_for("admin_section", section="bookings"))

    try:
        target_slot_id = int(request.form.get("slot_id", ""))
    except ValueError:
        flash("Select a valid examination slot.", "error")
        return redirect(url_for("admin_section", section="bookings"))

    target_slot = db.session.get(ExaminationSlot, target_slot_id)
    now = datetime.now()
    if (
        not target_slot
        or target_slot.id == booking.slot_id
        or target_slot.examination_id != booking.slot.examination_id
        or target_slot.status != "Available"
        or target_slot.available_seats < 1
        or target_slot.date < now.date()
        or (
            target_slot.date == now.date()
            and target_slot.start_time <= now.time()
        )
    ):
        flash("Select an available future slot for the same examination.", "error")
        return redirect(url_for("admin_section", section="bookings"))

    another_active_booking = Booking.query.join(ExaminationSlot).filter(
        Booking.student_id == booking.student_id,
        Booking.id != booking.id,
        Booking.status != "Cancelled",
        ExaminationSlot.examination_id == target_slot.examination_id,
    ).first()
    if another_active_booking:
        flash("This student already has an active booking for the examination.", "error")
        return redirect(url_for("admin_section", section="bookings"))

    result = db.session.execute(
        update(ExaminationSlot)
        .where(
            ExaminationSlot.id == target_slot.id,
            ExaminationSlot.status == "Available",
            ExaminationSlot.available_seats > 0,
        )
        .values(available_seats=ExaminationSlot.available_seats - 1)
    )
    if result.rowcount != 1:
        db.session.rollback()
        flash("That slot is no longer available.", "error")
        return redirect(url_for("admin_section", section="bookings"))

    db.session.refresh(target_slot)
    if target_slot.available_seats == 0:
        target_slot.status = "Full"

    original_slot = booking.slot
    cancelled_target_booking = Booking.query.filter_by(
        student_id=booking.student_id,
        slot_id=target_slot.id,
        status="Cancelled",
    ).first()
    if cancelled_target_booking:
        booking.status = "Cancelled"
        cancelled_target_booking.status = "Booked"
        cancelled_target_booking.booking_date = now
    else:
        booking.slot = target_slot
        booking.booking_date = now

    original_slot.available_seats = min(
        original_slot.maximum_student_capacity,
        original_slot.available_seats + 1,
    )
    if original_slot.status != "Closed":
        original_slot.status = (
            "Available" if original_slot.available_seats > 0 else "Full"
        )
    db.session.commit()
    flash("Examination booking rescheduled.", "success")
    return redirect(url_for("admin_section", section="bookings"))


@app.route("/student/bookings/<int:booking_id>/scorecard.pdf")
@roles_required("Student")
def download_scorecard(booking_id):
    booking = db.get_or_404(Booking, booking_id)
    if booking.student_id != current_user.id:
        abort(403)
    if booking.status != "Completed" or booking.final_marks is None:
        flash("This scorecard is not available until results are published.", "error")
        return redirect(url_for("student_dashboard"))

    examination = booking.slot.examination
    styles = getSampleStyleSheet()
    pdf = io.BytesIO()
    document = SimpleDocTemplate(
        pdf,
        pagesize=A4,
        rightMargin=20 * mm,
        leftMargin=20 * mm,
        topMargin=20 * mm,
        bottomMargin=20 * mm,
    )
    story = [
        Paragraph("Examination Scorecard", styles["Title"]),
        Spacer(1, 8 * mm),
        Paragraph(f"<b>Student:</b> {escape(booking.student.name)}", styles["BodyText"]),
        Paragraph(f"<b>Course:</b> {escape(examination.course.course_code)} — {escape(examination.course.course_name)}", styles["BodyText"]),
        Paragraph(f"<b>Examination:</b> {escape(examination.name)}", styles["BodyText"]),
        Paragraph(
            f"<b>Date and time:</b> {booking.slot.date.strftime('%d %b %Y')} "
            f"{booking.slot.start_time.strftime('%H:%M')}",
            styles["BodyText"],
        ),
        Spacer(1, 5 * mm),
    ]
    evaluation_rows = [["Criterion", "Marks", "Maximum marks", "Remarks"]]
    for evaluation in sorted(
        booking.evaluations, key=lambda item: item.rubric.criterion_name.lower()
    ):
        evaluation_rows.append(
            [
                Paragraph(escape(evaluation.rubric.criterion_name), styles["BodyText"]),
                f"{evaluation.marks:g}",
                f"{evaluation.rubric.maximum_marks:g}",
                Paragraph(escape(evaluation.remarks or ""), styles["BodyText"]),
            ]
        )
    table = Table(evaluation_rows, repeatRows=1, colWidths=[55 * mm, 22 * mm, 32 * mm, 55 * mm])
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e4eaf4")),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd2dc")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("PADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    story.extend(
        [
            table,
            Spacer(1, 5 * mm),
            Paragraph(
                f"<b>Final marks:</b> {booking.final_marks:g} / "
                f"{examination.maximum_marks:g}",
                styles["Heading2"],
            ),
        ]
    )
    if booking.feedback:
        story.extend(
            [
                Spacer(1, 3 * mm),
                Paragraph("<b>Feedback</b>", styles["Heading3"]),
                Paragraph(escape(booking.feedback), styles["BodyText"]),
            ]
        )
    document.build(story)
    response = Response(pdf.getvalue(), mimetype="application/pdf")
    response.headers["Content-Disposition"] = (
        f'attachment; filename="scorecard-{booking.id}.pdf"'
    )
    return response


@app.route("/examiner/dashboard")
@roles_required("Examiner")
def examiner_dashboard():
    section = request.args.get("section", "overview")
    sections = {"overview", "examinations", "slots", "students", "evaluations"}
    if section not in sections:
        abort(404)

    examinations = (
        Examination.query.filter_by(examiner_id=current_user.id)
        .order_by(Examination.id.desc())
        .all()
    )
    slots = ExaminationSlot.query.filter_by(
        examiner_id=current_user.id
    ).order_by(ExaminationSlot.date, ExaminationSlot.start_time).all()
    bookings = (
        Booking.query.join(ExaminationSlot)
        .filter(ExaminationSlot.examiner_id == current_user.id)
        .order_by(Booking.booking_date.desc())
        .all()
    )
    active_bookings = [
        booking for booking in bookings if booking.status != "Cancelled"
    ]
    return render_template(
        "examiner_dashboard.html",
        examinations=examinations,
        slot_creation_examinations=[
            examination
            for examination in examinations
            if is_schedule_window_open(
                examination.slot_creation_start,
                examination.slot_creation_end,
            )
        ],
        slots=slots,
        bookings=bookings,
        active_bookings=active_bookings,
        active_section=section,
        today=date.today(),
        total_students_booked=len(
            {booking.student_id for booking in active_bookings}
        ),
        pending_evaluations=sum(
            booking.status == "Booked" for booking in bookings
        ),
    )


@app.route(
    "/examiner/examinations/<int:examination_id>/slots", methods=["POST"]
)
@app.route(
    "/examiner/slots",
    defaults={"examination_id": None},
    methods=["POST"],
)
@roles_required("Examiner")
def create_slot(examination_id):
    if examination_id is None:
        try:
            examination_id = int(request.form.get("examination_id", ""))
        except ValueError:
            flash("Select a valid examination.", "error")
            return redirect(url_for("examiner_dashboard", section="slots"))
    examination = assigned_examination(examination_id)
    if not is_schedule_window_open(
        examination.slot_creation_start, examination.slot_creation_end
    ):
        flash("Examiner slot creation is currently closed.", "error")
        return redirect(url_for("examiner_dashboard", section="slots"))
    try:
        slot_date = date.fromisoformat(request.form.get("date", ""))
        start_time = time.fromisoformat(request.form.get("start_time", ""))
        end_time = time.fromisoformat(request.form.get("end_time", ""))
        capacity = int(request.form.get("maximum_student_capacity", ""))
    except ValueError:
        flash("Enter a valid date, time range, and seat capacity.", "error")
        return redirect(url_for("examiner_dashboard", section="slots"))

    now = datetime.now()
    if (
        slot_date < now.date()
        or (slot_date == now.date() and start_time <= now.time())
        or start_time >= end_time
        or capacity < 1
    ):
        flash("Choose a future date, valid time range, and positive capacity.", "error")
    elif ExaminationSlot.query.filter(
        ExaminationSlot.date == slot_date,
        ExaminationSlot.examiner_id == current_user.id,
        ExaminationSlot.start_time < end_time,
        ExaminationSlot.end_time > start_time,
    ).first():
        flash("This time overlaps another slot on your schedule.", "error")
    else:
        db.session.add(
            ExaminationSlot(
                examination=examination,
                examiner_id=current_user.id,
                date=slot_date,
                start_time=start_time,
                end_time=end_time,
                maximum_student_capacity=capacity,
                available_seats=capacity,
                status="Available",
            )
        )
        db.session.commit()
        flash("Examination slot added.", "success")
    return redirect(url_for("examiner_dashboard", section="slots"))


@app.route("/examiner/slots/<int:slot_id>/update", methods=["POST"])
@roles_required("Examiner")
def update_slot(slot_id):
    slot = db.get_or_404(ExaminationSlot, slot_id)
    assigned_examination(slot.examination_id)

    if slot.bookings:
        flash("A slot cannot be changed after a student has booked it.", "error")
        return redirect(url_for("examiner_dashboard", section="slots"))

    try:
        slot_date = date.fromisoformat(request.form.get("date", ""))
        start_time = time.fromisoformat(request.form.get("start_time", ""))
        end_time = time.fromisoformat(request.form.get("end_time", ""))
        capacity = int(request.form.get("maximum_student_capacity", ""))
    except ValueError:
        flash("Enter a valid date, time range, and seat capacity.", "error")
        return redirect(url_for("examiner_dashboard", section="slots"))

    now = datetime.now()
    if (
        slot_date < now.date()
        or (slot_date == now.date() and start_time <= now.time())
        or start_time >= end_time
        or capacity < 1
    ):
        flash("Choose a future date, valid time range, and positive capacity.", "error")
    elif ExaminationSlot.query.filter(
        ExaminationSlot.id != slot.id,
        ExaminationSlot.date == slot_date,
        ExaminationSlot.examiner_id == current_user.id,
        ExaminationSlot.start_time < end_time,
        ExaminationSlot.end_time > start_time,
    ).first():
        flash("This time overlaps another slot on your schedule.", "error")
    else:
        slot.date = slot_date
        slot.start_time = start_time
        slot.end_time = end_time
        slot.maximum_student_capacity = capacity
        slot.available_seats = capacity
        if slot.status == "Full":
            slot.status = "Available"
        db.session.commit()
        flash("Examination slot updated.", "success")
    return redirect(url_for("examiner_dashboard", section="slots"))


@app.route("/admin/slots/<int:slot_id>/status", methods=["POST"])
@roles_required("Admin")
def set_slot_status(slot_id):
    slot = db.get_or_404(ExaminationSlot, slot_id)
    decision = request.form.get("decision")
    if decision == "close":
        slot.status = "Closed"
    elif decision == "open":
        if slot.date < date.today():
            flash("A past examination slot cannot be reopened.", "error")
            return redirect(url_for("admin_section", section="slots"))
        slot.status = "Available" if slot.available_seats > 0 else "Full"
    else:
        abort(400)
    db.session.commit()
    flash(
        "Slot closed." if decision == "close" else "Slot reopened.",
        "success",
    )
    return redirect(url_for("admin_section", section="slots"))


@app.route(
    "/examiner/examinations/<int:examination_id>/rubrics", methods=["POST"]
)
@app.route(
    "/admin/rubrics",
    defaults={"examination_id": None},
    methods=["POST"],
)
@roles_required("Admin", "Examiner")
def create_rubric(examination_id):
    if examination_id is None:
        if current_user.role != "Admin":
            abort(403)
        try:
            examination_id = int(request.form.get("examination_id", ""))
        except ValueError:
            flash("Select a valid examination.", "error")
            return redirect(url_for("admin_section", section="rubrics"))

    examination = (
        db.get_or_404(Examination, examination_id)
        if current_user.role == "Admin"
        else assigned_examination(examination_id)
    )

    def redirect_to_dashboard():
        if current_user.role == "Admin":
            return redirect(url_for("admin_section", section="rubrics"))
        return redirect(url_for("examiner_dashboard", section="examinations"))

    criterion_name = request.form.get("criterion_name", "").strip()
    description = request.form.get("description", "").strip()
    try:
        maximum_marks = float(request.form.get("maximum_marks", ""))
        weightage_text = request.form.get("weightage", "").strip()
        weightage = float(weightage_text) if weightage_text else None
    except ValueError:
        flash("Enter valid marks and weightage values.", "error")
        return redirect_to_dashboard()

    if (
        not criterion_name
        or not isfinite(maximum_marks)
        or maximum_marks <= 0
        or sum(rubric.maximum_marks for rubric in examination.rubrics)
        + maximum_marks
        > examination.maximum_marks
        or (
            weightage is not None
            and (not isfinite(weightage) or not 0 <= weightage <= 100)
        )
    ):
        flash("Provide a criterion and valid marks/weightage values.", "error")
    else:
        db.session.add(
            ExaminationRubric(
                examination=examination,
                criterion_name=criterion_name,
                maximum_marks=maximum_marks,
                weightage=weightage,
                description=description,
            )
        )
        db.session.commit()
        flash("Viva criterion added.", "success")
    return redirect_to_dashboard()


@app.route("/admin/rubrics/<int:rubric_id>/delete", methods=["POST"])
@roles_required("Admin")
def delete_rubric(rubric_id):
    rubric = db.get_or_404(ExaminationRubric, rubric_id)
    if rubric.evaluations:
        flash("A criterion used in an evaluation cannot be deleted.", "error")
    else:
        db.session.delete(rubric)
        db.session.commit()
        flash("Marking criterion deleted.", "success")
    return redirect(url_for("admin_section", section="rubrics"))


@app.route("/examiner/bookings/<int:booking_id>/evaluate", methods=["POST"])
@roles_required("Examiner")
def evaluate_booking(booking_id):
    booking = db.get_or_404(Booking, booking_id)
    examination = assigned_examination(booking.slot.examination_id)
    rubrics = examination.rubrics
    try:
        marks_by_rubric = {
            rubric.id: float(request.form.get(f"marks_{rubric.id}", ""))
            for rubric in rubrics
        }
    except ValueError:
        flash("Enter marks for every criterion.", "error")
        return redirect(url_for("examiner_dashboard", section="evaluations"))

    if not rubrics:
        flash("Add at least one viva criterion before grading.", "error")
    elif booking.status == "Cancelled":
        flash("Cancelled bookings cannot be graded.", "error")
    elif any(
        not isfinite(marks)
        or marks < 0
        or marks
        > next(
            rubric.maximum_marks
            for rubric in rubrics
            if rubric.id == rubric_id
        )
        for rubric_id, marks in marks_by_rubric.items()
    ):
        flash("Marks must be within each criterion's maximum.", "error")
    else:
        remarks = request.form.get("feedback", "").strip()
        for rubric in rubrics:
            evaluation = Evaluation.query.filter_by(
                booking_id=booking.id, rubric_id=rubric.id
            ).first()
            if evaluation:
                evaluation.marks = marks_by_rubric[rubric.id]
                evaluation.remarks = remarks
            else:
                db.session.add(
                    Evaluation(
                        booking=booking,
                        rubric=rubric,
                        marks=marks_by_rubric[rubric.id],
                        remarks=remarks,
                    )
                )
        booking.final_marks = sum(marks_by_rubric.values())
        booking.feedback = remarks
        booking.status = "Evaluated"
        db.session.commit()
        flash("Evaluation saved. Finalize it to publish the result.", "success")
    return redirect(url_for("examiner_dashboard", section="evaluations"))


@app.route("/examiner/bookings/<int:booking_id>/finalize", methods=["POST"])
@roles_required("Examiner")
def finalize_evaluation(booking_id):
    booking = db.get_or_404(Booking, booking_id)
    assigned_examination(booking.slot.examination_id)
    if booking.status != "Evaluated" or booking.final_marks is None:
        flash("Save an evaluation before publishing the result.", "error")
    else:
        booking.status = "Completed"
        db.session.commit()
        flash("Evaluation finalized and result published.", "success")
    return redirect(url_for("examiner_dashboard"))


@app.route(
    "/examiner/examinations/<int:examination_id>/results.csv", methods=["GET"]
)
@roles_required("Examiner")
def export_results(examination_id):
    examination = assigned_examination(examination_id)
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(
        [
            "Student",
            "Email",
            "Course",
            "Examination",
            "Viva date",
            "Start time",
            "Status",
            "Final marks",
            "Maximum marks",
            "Feedback",
        ]
    )
    bookings = (
        Booking.query.join(ExaminationSlot)
        .filter(ExaminationSlot.examination_id == examination.id)
        .order_by(ExaminationSlot.date, ExaminationSlot.start_time)
        .all()
    )
    for booking in bookings:
        slot = booking.slot
        writer.writerow(
            [
                booking.student.name,
                booking.student.email,
                examination.course.course_code,
                examination.name,
                slot.date.isoformat(),
                slot.start_time.strftime("%H:%M"),
                booking.status,
                "" if booking.final_marks is None else booking.final_marks,
                examination.maximum_marks,
                booking.feedback or "",
            ]
        )
    response = Response(
        "\ufeff" + output.getvalue(), mimetype="text/csv; charset=utf-8"
    )
    response.headers["Content-Disposition"] = (
        f'attachment; filename="examination-{examination.id}-results.csv"'
    )
    return response


@app.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    flash("You have been logged out.", "success")
    return redirect(url_for("home"))


def create_admin():
    admin = User.query.filter_by(role="Admin").first()

    if not admin:
        admin = User(
            name="Administrator",
            email="admin@emp.local",
            role="Admin",
            is_active=True,
            is_approved=True
        )
        admin.set_password("admin123")
        db.session.add(admin)
        db.session.commit()


with app.app_context():
    db.create_all()
    create_admin()


if __name__ == "__main__":
    app.run(debug=True)