import csv
import os
import unittest
from datetime import date, datetime, timedelta
from io import StringIO

os.environ["DATABASE_URL"] = "sqlite:///:memory:"

from app import app, create_admin, db  # noqa: E402
from models import Booking, Course, Examination, ExaminationSlot, User  # noqa: E402


class ExaminationWorkflowTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True)
        with app.app_context():
            db.drop_all()
            db.create_all()
            create_admin()

    def tearDown(self):
        with app.app_context():
            db.session.remove()
            db.engine.dispose()

    def register(self, role, name, email):
        client = app.test_client()
        response = client.post(
            f"/register?role={role}",
            data={
                "name": name,
                "email": email,
                "contact_details": "555-0100",
                "department": "Computing",
                "password": "valid-password-123",
            },
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        return client

    def login(self, client, email):
        return client.post(
            "/login",
            data={"email": email, "password": "valid-password-123"},
        )

    def test_admin_dashboard_is_rendered_by_flask(self):
        admin = app.test_client()
        response = admin.post(
            "/login",
            data={"email": "admin@emp.local", "password": "admin123"},
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Welcome, Administrator", response.data)
        self.assertNotIn(b"{{", response.data)
        self.assertNotIn(b"{%", response.data)
        section_pages = {
            "courses": b"Course catalogue",
            "examiners": b"Examiner approvals",
            "students": b"No students have registered.",
            "examinations": b"Create an examination",
            "rubrics": b"Manage Examination Rubrics",
            "slots": b"No examination slots have been scheduled.",
            "bookings": b"No bookings have been made.",
        }
        for section, page_content in section_pages.items():
            path = f"/admin/sections/{section}"
            self.assertIn(f'href="{path}"'.encode(), response.data)
            section_response = admin.get(path)
            self.assertEqual(section_response.status_code, 200)
            self.assertIn(page_content, section_response.data)
            self.assertNotIn(b"Welcome, Administrator", section_response.data)

    def test_viva_booking_grading_and_spreadsheet_export(self):
        student = self.register("Student", "Test Student", "student@example.test")
        examiner = self.register("Examiner", "Test Examiner", "examiner@example.test")
        replacement_examiner = self.register(
            "Examiner", "Replacement Examiner", "replacement@example.test"
        )
        self.assertIn(b"awaiting administrator approval", examiner.post(
            "/login",
            data={
                "email": "examiner@example.test",
                "password": "valid-password-123",
            },
            follow_redirects=True,
        ).data)

        admin = app.test_client()
        admin.post("/login", data={"email": "admin@emp.local", "password": "admin123"})
        with app.app_context():
            examiner_id = User.query.filter_by(email="examiner@example.test").one().id
            replacement_examiner_id = User.query.filter_by(
                email="replacement@example.test"
            ).one().id
            student_id = User.query.filter_by(email="student@example.test").one().id
        admin.post(
            f"/admin/students/{student_id}/status", data={"decision": "deactivate"}
        )
        with app.app_context():
            self.assertFalse(db.session.get(User, student_id).is_active)
        admin.post(
            f"/admin/students/{student_id}/status", data={"decision": "activate"}
        )
        response = admin.post(
            f"/admin/examiners/{examiner_id}/approval",
            data={"decision": "approve"},
        )
        self.assertEqual(response.status_code, 302)
        admin.post(
            f"/admin/examiners/{replacement_examiner_id}/approval",
            data={"decision": "approve"},
        )
        response = admin.post(
            "/admin/courses",
            data={"course_code": "cs101", "course_name": "Computer Science"},
        )
        self.assertEqual(response.status_code, 302)
        with app.app_context():
            course = Course.query.one()
            course_id = course.id
        admin.post(
            f"/admin/courses/{course_id}/status", data={"status": "Inactive"}
        )
        with app.app_context():
            self.assertEqual(db.session.get(Course, course_id).status, "Inactive")
        admin.post(
            f"/admin/courses/{course_id}/status", data={"status": "Active"}
        )
        admin.post(
            "/admin/examinations",
            data={
                "name": "Viva One",
                "course_id": course_id,
                "examiner_id": examiner_id,
                "examination_type": "Viva",
                "duration": "20",
                "maximum_marks": "10",
            },
        )
        with app.app_context():
            examination_id = Examination.query.one().id
        self.assertIn(
            b"Test Student",
            admin.get("/admin/sections/students?q=student%40example.test").data,
        )
        self.assertIn(
            b"Replacement Examiner",
            admin.get("/admin/sections/examiners?q=Replacement").data,
        )
        self.assertIn(
            b"Viva One",
            admin.get("/admin/sections/examinations?q=CS101").data,
        )
        response = admin.get("/admin/sections/examinations")
        self.assertIn(b"Create an examination", response.data)
        self.assertNotIn(b"Add marking criterion", response.data)
        self.assertIn(b"Close examiner slot creation", response.data)
        self.assertIn(b"Close student slot booking", response.data)
        self.assertIn(b"Change examiner assignment", response.data)
        response = admin.post(
            "/admin/rubrics",
            data={
                "examination_id": examination_id,
                "criterion_name": "Technical knowledge",
                "maximum_marks": "10",
                "weightage": "100",
                "description": "Evaluate subject knowledge",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, "/admin/sections/rubrics")
        response = admin.get("/admin/sections/rubrics?q=cs101")
        self.assertIn(b"Technical knowledge", response.data)
        self.assertIn(b"Evaluate subject knowledge", response.data)
        self.assertIn(b"100.0%", response.data)
        self.assertNotIn(b"Technical knowledge", admin.get(
            "/admin/sections/examinations"
        ).data)
        self.assertNotIn(
            b"Technical knowledge",
            admin.get("/admin/sections/rubrics?q=not-a-match").data,
        )
        admin.post(
            f"/admin/examinations/{examination_id}/status",
            data={"status": "Draft"},
        )
        with app.app_context():
            self.assertEqual(
                db.session.get(Examination, examination_id).status, "Draft"
            )
        admin.post(
            f"/admin/examinations/{examination_id}/status",
            data={"status": "Active"},
        )
        self.login(examiner, "examiner@example.test")
        slot_date = (date.today() + timedelta(days=2)).isoformat()
        admin.post(
            f"/admin/examinations/{examination_id}/schedule",
            data={"window": "slot_creation", "decision": "close"},
        )
        self.assertIn(
            b"administrator has currently closed slot creation",
            examiner.get("/examiner/dashboard?section=slots").data,
        )
        response = examiner.post(
            "/examiner/slots",
            data={
                "examination_id": examination_id,
                "date": slot_date,
                "start_time": "10:00",
                "end_time": "10:20",
                "maximum_student_capacity": "1",
            },
            follow_redirects=True,
        )
        self.assertIn(b"slot creation is currently closed", response.data)
        admin.post(
            f"/admin/examinations/{examination_id}/schedule",
            data={"window": "slot_creation", "decision": "open"},
        )
        response = examiner.post(
            "/examiner/slots",
            data={
                "examination_id": examination_id,
                "date": slot_date,
                "start_time": "10:00",
                "end_time": "10:20",
                "maximum_student_capacity": "1",
            },
        )
        self.assertEqual(response.status_code, 302)
        response = examiner.post(
            f"/examiner/examinations/{examination_id}/slots",
            data={
                "date": slot_date,
                "start_time": "10:10",
                "end_time": "10:30",
                "maximum_student_capacity": "1",
            },
            follow_redirects=True,
        )
        self.assertIn(b"overlaps another slot", response.data)
        with app.app_context():
            slot = ExaminationSlot.query.one()
            slot_id = slot.id
            booking_count = Booking.query.count()
            self.assertEqual(slot.available_seats, 1)
            self.assertEqual(booking_count, 0)

        response = examiner.post(
            f"/examiner/slots/{slot_id}/update",
            data={
                "date": slot_date,
                "start_time": "10:02",
                "end_time": "10:22",
                "maximum_student_capacity": "1",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Examination slot updated.", response.data)
        with app.app_context():
            slot = db.session.get(ExaminationSlot, slot_id)
            self.assertEqual(slot.start_time.isoformat(), "10:02:00")

        admin.post(
            f"/admin/examinations/{examination_id}/schedule",
            data={"window": "slot_booking", "decision": "close"},
        )
        self.login(student, "student@example.test")
        closed_student_page = student.get("/student/dashboard")
        self.assertIn(b"Student slot booking is currently closed", closed_student_page.data)
        self.assertNotIn(b"Book this slot", closed_student_page.data)
        response = student.post(
            f"/student/slots/{slot_id}/book", follow_redirects=True
        )
        self.assertIn(b"Student slot booking is currently closed", response.data)
        with app.app_context():
            self.assertEqual(Booking.query.count(), 0)
        admin.post(
            f"/admin/examinations/{examination_id}/schedule",
            data={"window": "slot_booking", "decision": "open"},
        )
        deadline = datetime.now() + timedelta(days=4)
        admin.post(
            f"/admin/examinations/{examination_id}/schedule",
            data={
                "window": "slot_booking",
                "decision": "deadline",
                "deadline": deadline.strftime("%Y-%m-%dT%H:%M"),
            },
        )
        self.assertIn(
            b"Booking deadline:",
            admin.get("/admin/sections/examinations").data,
        )
        student_search = student.get("/student/dashboard?q=Viva")
        self.assertIn(b"Viva One", student_search.data)
        self.assertIn(b"Search examinations", student_search.data)
        profile_response = student.post(
            "/student/profile",
            data={
                "name": "Test Student",
                "email": "STUDENT@example.test",
                "contact_details": "555-0199",
                "department": "Computing",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Profile updated.", profile_response.data)
        with app.app_context():
            student_profile = User.query.filter_by(role="Student").one()
            self.assertEqual(student_profile.email, "student@example.test")
            self.assertEqual(student_profile.contact_details, "555-0199")

        admin.post(f"/admin/slots/{slot_id}/status", data={"decision": "close"})
        response = student.post(
            f"/student/slots/{slot_id}/book", follow_redirects=True
        )
        self.assertIn(b"slot is not open", response.data)
        with app.app_context():
            self.assertEqual(Booking.query.count(), 0)
        admin.post(f"/admin/slots/{slot_id}/status", data={"decision": "open"})
        student.post(f"/student/slots/{slot_id}/book")
        with app.app_context():
            booking = Booking.query.one()
            booking_id = booking.id
            self.assertEqual(ExaminationSlot.query.one().available_seats, 0)
        response = student.post(
            f"/student/bookings/{booking_id}/cancel", follow_redirects=True
        )
        self.assertIn(b"Booking cancelled.", response.data)
        student.post(f"/student/slots/{slot_id}/book")
        admin.post(
            f"/admin/examinations/{examination_id}/schedule",
            data={"window": "slot_booking", "decision": "close"},
        )
        response = student.post(
            f"/student/bookings/{booking_id}/cancel", follow_redirects=True
        )
        self.assertIn(b"can no longer be cancelled after the booking deadline", response.data)
        with app.app_context():
            self.assertEqual(db.session.get(Booking, booking_id).status, "Booked")
        admin.post(
            f"/admin/examinations/{examination_id}/schedule",
            data={"window": "slot_booking", "decision": "open"},
        )
        response = examiner.post(
            f"/examiner/slots/{slot_id}/update",
            data={
                "date": slot_date,
                "start_time": "10:30",
                "end_time": "10:50",
                "maximum_student_capacity": "2",
            },
            follow_redirects=True,
        )
        self.assertIn(b"cannot be changed after a student has booked it", response.data)
        with app.app_context():
            slot = db.session.get(ExaminationSlot, slot_id)
            self.assertEqual(slot.start_time.isoformat(), "10:02:00")
            self.assertEqual(slot.maximum_student_capacity, 1)

        second_slot_date = (date.today() + timedelta(days=3)).isoformat()
        examiner.post(
            "/examiner/slots",
            data={
                "examination_id": examination_id,
                "date": second_slot_date,
                "start_time": "11:00",
                "end_time": "11:20",
                "maximum_student_capacity": "1",
            },
        )
        with app.app_context():
            second_slot = ExaminationSlot.query.filter_by(
                date=date.fromisoformat(second_slot_date)
            ).one()
            second_slot_id = second_slot.id
        self.assertIn(
            b"Reschedule booking",
            admin.get("/admin/sections/bookings").data,
        )
        response = admin.post(
            f"/admin/bookings/{booking_id}/reschedule",
            data={"slot_id": second_slot_id},
            follow_redirects=True,
        )
        self.assertIn(b"Examination booking rescheduled.", response.data)
        with app.app_context():
            booking = db.session.get(Booking, booking_id)
            self.assertEqual(booking.slot_id, second_slot_id)
            self.assertEqual(db.session.get(ExaminationSlot, slot_id).available_seats, 1)
            self.assertEqual(db.session.get(ExaminationSlot, second_slot_id).status, "Full")
        slot_id = second_slot_id

        overview = examiner.get("/examiner/dashboard?section=overview")
        for label in (
            b"Assigned examinations",
            b"Created examination slots",
            b"Students booked",
            b"Pending evaluations",
        ):
            self.assertIn(label, overview.data)
        self.assertIn(
            b"Save marks and remarks",
            examiner.get("/examiner/dashboard?section=evaluations").data,
        )
        self.assertIn(
            b"Booked Students",
            examiner.get("/examiner/dashboard?section=students").data,
        )

        admin.post(f"/admin/bookings/{booking_id}/cancel")
        with app.app_context():
            self.assertEqual(
                db.session.get(Booking, booking_id).status, "Cancelled"
            )
            self.assertEqual(
                db.session.get(ExaminationSlot, slot_id).available_seats, 1
            )
        student.post(f"/student/slots/{slot_id}/book")
        student.post(f"/student/bookings/{booking_id}/cancel")
        student.post(f"/student/slots/{slot_id}/book")
        with app.app_context():
            self.assertEqual(Booking.query.count(), 1)
            self.assertEqual(Booking.query.one().status, "Booked")

        response = examiner.post(
            f"/examiner/bookings/{booking_id}/evaluate",
            data={"marks_1": "11", "feedback": "Invalid score"},
            follow_redirects=True,
        )
        self.assertIn(b"within each criterion", response.data)
        with app.app_context():
            self.assertIsNone(db.session.get(Booking, booking_id).final_marks)

        examiner.post(
            f"/examiner/bookings/{booking_id}/evaluate",
            data={"marks_1": "8.5", "feedback": "Good work"},
        )
        response = student.get("/student/dashboard")
        self.assertIn(b"awaiting publication", response.data)
        self.assertNotIn(b"8.5 / 10", response.data)
        self.assertEqual(
            student.get(
                f"/student/bookings/{booking_id}/scorecard.pdf"
            ).status_code,
            302,
        )

        response = examiner.post(
            f"/examiner/bookings/{booking_id}/finalize",
            follow_redirects=True,
        )
        self.assertIn(b"result published", response.data)
        self.assertNotIn(
            b"Delete criterion",
            admin.get("/admin/sections/rubrics").data,
        )
        response = student.get("/student/dashboard")
        self.assertIn(b"8.5 / 10", response.data)
        self.assertIn(b"Good work", response.data)
        self.assertIn(b"Download scorecard (PDF)", response.data)

        response = student.get(
            f"/student/bookings/{booking_id}/scorecard.pdf"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "application/pdf")
        self.assertTrue(response.data.startswith(b"%PDF-"))

        response = examiner.get(
            f"/examiner/examinations/{examination_id}/results.csv"
        )
        self.assertEqual(response.status_code, 200)
        rows = list(
            csv.reader(StringIO(response.get_data(as_text=True).lstrip("\ufeff")))
        )
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][0], "Test Student")
        self.assertEqual(rows[1][7], "8.5")
        self.assertEqual(
            student.post(
                f"/examiner/bookings/{booking_id}/evaluate",
                data={"marks_1": "1"},
            ).status_code,
            403,
        )
        self.assertEqual(
            student.post(
                f"/examiner/bookings/{booking_id}/finalize"
            ).status_code,
            403,
        )
        response = admin.post(
            f"/admin/examinations/{examination_id}/examiner",
            data={"examiner_id": replacement_examiner_id},
            follow_redirects=True,
        )
        self.assertIn(b"Examination examiner reassigned.", response.data)
        with app.app_context():
            examination = db.session.get(Examination, examination_id)
            self.assertEqual(examination.examiner_id, replacement_examiner_id)
            self.assertTrue(
                all(slot.examiner_id == replacement_examiner_id for slot in examination.slots)
            )

    def test_student_cannot_use_admin_or_examiner_actions(self):
        student = self.register("Student", "Test Student", "student@example.test")
        self.login(student, "student@example.test")
        self.assertEqual(student.get("/examiner/dashboard").status_code, 403)
        self.assertEqual(
            student.get("/admin/sections/courses").status_code, 403
        )
        self.assertEqual(
            student.post(
                "/admin/courses",
                data={"course_code": "cs101", "course_name": "Computer Science"},
            ).status_code,
            403,
        )


if __name__ == "__main__":
    unittest.main()
