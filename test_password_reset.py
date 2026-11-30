import os
import smtplib
import tempfile
import unittest
from unittest.mock import patch


_test_root = tempfile.TemporaryDirectory(prefix="parkhere-password-reset-")
os.environ["APP_ENV"] = "production"
os.environ["SMART_PARKING_SECRET"] = "password-reset-test-secret"
os.environ["PARKNAV_DATABASE"] = os.path.join(_test_root.name, "initial.db")

import app as app_module


class PasswordResetTests(unittest.TestCase):
    def setUp(self):
        self._database = tempfile.TemporaryDirectory(
            prefix="parkhere-password-reset-case-"
        )
        app_module.DATABASE = os.path.join(self._database.name, "parking.db")
        app_module.init_db()
        app_module.app.config["TESTING"] = True
        self.client = app_module.app.test_client()

        response = self.client.post("/api/register", json={
            "name": "Reset Test",
            "email": "reset@example.test",
            "password": "OldPass123",
            "role": "driver",
            "vehicle": "MH12AB1234"
        })
        self.assertEqual(response.status_code, 201)

    def tearDown(self):
        self._database.cleanup()

    def smtp_settings(self):
        return patch.dict(os.environ, {
            "SMTP_HOST": "smtp.example.test",
            "SMTP_FROM_EMAIL": "no-reply@example.test",
            "SMTP_USERNAME": "",
            "SMTP_PASSWORD": ""
        })

    def test_code_resets_password_and_is_not_returned_by_api(self):
        sent_codes = []

        with self.smtp_settings(), patch.object(
            app_module,
            "send_password_reset_email",
            side_effect=lambda email, otp: sent_codes.append((email, otp))
        ):
            request_response = self.client.post(
                "/api/password-reset/request",
                json={"email": "reset@example.test"}
            )

        self.assertEqual(request_response.status_code, 200)
        self.assertEqual(len(sent_codes), 1)
        self.assertEqual(sent_codes[0][0], "reset@example.test")
        self.assertNotIn(sent_codes[0][1], request_response.get_data(as_text=True))

        conn = app_module.get_db()
        stored = conn.execute(
            "SELECT otp_hash FROM password_reset_otps"
        ).fetchone()
        conn.close()
        self.assertNotEqual(stored["otp_hash"], sent_codes[0][1])

        reset_response = self.client.post(
            "/api/password-reset/confirm",
            json={
                "email": "reset@example.test",
                "otp": sent_codes[0][1],
                "new_password": "NewPass123"
            }
        )
        self.assertEqual(reset_response.status_code, 200)

        old_login = self.client.post("/api/login", json={
            "email": "reset@example.test",
            "password": "OldPass123"
        })
        new_login = self.client.post("/api/login", json={
            "email": "reset@example.test",
            "password": "NewPass123"
        })
        self.assertEqual(old_login.status_code, 401)
        self.assertEqual(new_login.status_code, 200)

    def test_unknown_email_does_not_send_and_response_does_not_disclose_account(self):
        with self.smtp_settings(), patch.object(
            app_module,
            "send_password_reset_email"
        ) as send_email:
            response = self.client.post(
                "/api/password-reset/request",
                json={"email": "unknown@example.test"}
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn("If an account exists", response.get_json()["message"])
        send_email.assert_not_called()

    def test_five_incorrect_codes_exhaust_the_code(self):
        sent_codes = []

        with self.smtp_settings(), patch.object(
            app_module,
            "send_password_reset_email",
            side_effect=lambda email, otp: sent_codes.append(otp)
        ):
            response = self.client.post(
                "/api/password-reset/request",
                json={"email": "reset@example.test"}
            )

        self.assertEqual(response.status_code, 200)
        wrong_code = "000000" if sent_codes[0] != "000000" else "000001"

        for _ in range(5):
            response = self.client.post(
                "/api/password-reset/confirm",
                json={
                    "email": "reset@example.test",
                    "otp": wrong_code,
                    "new_password": "NewPass123"
                }
            )
            self.assertEqual(response.status_code, 400)

        response = self.client.post(
            "/api/password-reset/confirm",
            json={
                "email": "reset@example.test",
                "otp": sent_codes[0],
                "new_password": "NewPass123"
            }
        )
        self.assertEqual(response.status_code, 400)

    def test_smtp_failure_does_not_leave_a_valid_code(self):
        with self.smtp_settings(), patch.object(
            app_module,
            "send_password_reset_email",
            side_effect=smtplib.SMTPException("test failure")
        ):
            with self.assertLogs(app_module.app.logger, level="ERROR"):
                response = self.client.post(
                    "/api/password-reset/request",
                    json={"email": "reset@example.test"}
                )

        self.assertEqual(response.status_code, 503)
        conn = app_module.get_db()
        stored = conn.execute(
            "SELECT COUNT(*) AS count FROM password_reset_otps"
        ).fetchone()
        conn.close()
        self.assertEqual(stored["count"], 0)


if __name__ == "__main__":
    unittest.main()
