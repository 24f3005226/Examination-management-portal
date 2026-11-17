import csv
import os
import unittest
from datetime import date, timedelta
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
        response = admin.get("/admin/sections/examinations")
        self.assertIn(b"Create an examination", response.data)
        self.assertIn(b"Add marking criterion", response.data)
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

        response = admin.post(
            f"/examiner/examinations/{examination_id}/rubrics",
            data={"criterion_name": "Technical knowledge", "maximum_marks": "10"},
        )
        self.assertEqual(response.status_code, 302)
        response = admin.get("/admin/sections/examinations")
        self.assertIn(b"Technical knowledge", response.data)
        self.login(examiner, "examiner@example.test")
        slot_date = (date.today() + timedelta(days=2)).isoformat()
        examiner.post(
            f"/examiner/examinations/{examination_id}/slots",
            data={
                "date": slot_date,
                "start_time": "10:00",
                "end_time": "10:20",
                "maximum_student_capacity": "1",
            },
        )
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

        admin.post(f"/admin/slots/{slot_id}/status", data={"decision": "close"})
        self.login(student, "student@example.test")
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
        admin.post(f"/admin/bookings/{booking_id}/cancel")
        with app.app_context():
            self.assertEqual(
                db.session.get(Booking, booking_id).status, "Cancelled"
            )
            self.assertEqual(ExaminationSlot.query.one().available_seats, 1)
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
            admin.get("/admin/sections/examinations").data,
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
