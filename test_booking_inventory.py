import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta


_test_root = tempfile.TemporaryDirectory(prefix="parkhere-booking-")
os.environ["APP_ENV"] = "production"
os.environ["SMART_PARKING_SECRET"] = "booking-test-secret"
os.environ["PARKNAV_DATABASE"] = os.path.join(_test_root.name, "initial.db")

import app as app_module


class BookingInventoryTests(unittest.TestCase):
    def setUp(self):
        self._database = tempfile.TemporaryDirectory(prefix="parkhere-booking-case-")
        app_module.DATABASE = os.path.join(self._database.name, "parking.db")
        app_module.init_db()
        app_module.app.config["TESTING"] = True
        self.client = app_module.app.test_client()

        response = self.client.post("/api/register", json={
            "name": "Booking Test",
            "email": "booking@example.test",
            "password": "Pass@123",
            "role": "driver",
            "vehicle": "MH12AB1234"
        })
        self.assertEqual(response.status_code, 201)

        conn = app_module.get_db()
        cursor = conn.execute("""
            INSERT INTO parking (
                name, type, address, car_spaces, bike_spaces,
                car_price, bike_price, status
            )
            VALUES ('Test Lot', 'Mall', 'Pune', 1, 1, 5, 3, 'approved')
        """)
        parking_id = cursor.lastrowid
        app_module.ensure_parking_slots(conn, parking_id, 1, 1)
        conn.commit()
        conn.close()
        self.parking_id = parking_id

    def tearDown(self):
        self._database.cleanup()

    def test_platform_has_only_car_owner_and_parking_owner_tabs(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data.count(b'data-view="'), 2)
        self.assertIn(b"Car owner", response.data)
        self.assertIn(b"Parking owner", response.data)
        self.assertNotIn(b"Live console", response.data)
        self.assertNotIn(b"consoleView", response.data)

        live_console = self.client.get("/api/owner/parking/1/live")
        self.assertEqual(live_console.status_code, 404)
        slot_status = self.client.post(
            "/api/owner/slots/1/status",
            json={"status": "blocked"}
        )
        self.assertEqual(slot_status.status_code, 404)

    def test_overlapping_booking_is_rejected_and_cancellation_releases_slot(self):
        start = datetime.now().replace(second=0, microsecond=0) + timedelta(minutes=10)
        end = start + timedelta(hours=2)

        first = self.client.post("/api/bookings", json={
            "parking_id": self.parking_id,
            "vehicle_type": "car",
            "start_time": start.isoformat(),
            "end_time": end.isoformat()
        })
        self.assertEqual(first.status_code, 200)
        first_booking = first.get_json()["booking"]
        booking_id = first_booking["id"]
        self.assertEqual(first_booking["status"], "confirmed")
        self.assertEqual(first_booking["payment_status"], "pending")

        payment = self.client.post(f"/api/bookings/{booking_id}/pay", json={"provider": "demo"})
        self.assertEqual(payment.status_code, 409)

        overlap = self.client.post("/api/bookings", json={
            "parking_id": self.parking_id,
            "vehicle_type": "car",
            "start_time": (start + timedelta(minutes=30)).isoformat(),
            "end_time": (end + timedelta(minutes=30)).isoformat()
        })
        self.assertEqual(overlap.status_code, 409)

        cancelled = self.client.delete(f"/api/bookings/{booking_id}")
        self.assertEqual(cancelled.status_code, 200)

        replacement = self.client.post("/api/bookings", json={
            "parking_id": self.parking_id,
            "vehicle_type": "car",
            "start_time": (start + timedelta(minutes=30)).isoformat(),
            "end_time": (end + timedelta(minutes=30)).isoformat()
        })
        self.assertEqual(replacement.status_code, 200)

    def test_booking_insert_supports_legacy_required_created_at_column(self):
        database = tempfile.TemporaryDirectory(prefix="parkhere-legacy-booking-")
        previous_database = app_module.DATABASE
        previous_is_prod = app_module.IS_PROD

        try:
            app_module.DATABASE = os.path.join(database.name, "parking.db")
            app_module.IS_PROD = True
            legacy_schema = app_module.SCHEMA.replace(
                "created_at TEXT DEFAULT CURRENT_TIMESTAMP,\n"
                "    FOREIGN KEY(user_id) REFERENCES users(id),\n"
                "    FOREIGN KEY(parking_id) REFERENCES parking(id)",
                "created_at TEXT NOT NULL,\n"
                "    FOREIGN KEY(user_id) REFERENCES users(id),\n"
                "    FOREIGN KEY(parking_id) REFERENCES parking(id)",
                1
            )
            conn = sqlite3.connect(app_module.DATABASE)
            conn.executescript(legacy_schema)
            conn.close()
            app_module.init_db()

            registration = self.client.post("/api/register", json={
                "name": "Legacy Booking Driver",
                "email": "legacy-booking-driver@example.test",
                "password": "Pass@123",
                "role": "driver",
                "vehicle": "MH12AB1234"
            })
            self.assertEqual(registration.status_code, 201)

            conn = app_module.get_db()
            cursor = conn.execute("""
                INSERT INTO parking (
                    name, type, address, car_spaces, car_price, status
                )
                VALUES ('Legacy Booking Lot', 'Mall', 'Pune', 1, 5, 'approved')
            """)
            parking_id = cursor.lastrowid
            app_module.ensure_parking_slots(conn, parking_id, 1, 0)
            conn.commit()
            conn.close()

            start = datetime.now().replace(second=0, microsecond=0) + timedelta(minutes=10)
            end = start + timedelta(hours=1)
            created = self.client.post("/api/bookings", json={
                "parking_id": parking_id,
                "vehicle_type": "car",
                "start_time": start.isoformat(),
                "end_time": end.isoformat()
            })
            self.assertEqual(created.status_code, 200)

            conn = app_module.get_db()
            created_at = conn.execute(
                "SELECT created_at FROM bookings WHERE id = ?",
                (created.get_json()["booking"]["id"],)
            ).fetchone()["created_at"]
            conn.close()
            self.assertTrue(created_at)
        finally:
            app_module.DATABASE = previous_database
            app_module.IS_PROD = previous_is_prod
            database.cleanup()

    def test_booking_rate_must_be_below_twelve_per_hour(self):
        start = datetime.now().replace(second=0, microsecond=0) + timedelta(minutes=10)
        end = start + timedelta(hours=1)
        conn = app_module.get_db()
        conn.execute(
            "UPDATE parking SET car_price = 11.99 WHERE id = ?",
            (self.parking_id,)
        )
        conn.commit()
        conn.close()

        accepted = self.client.post("/api/bookings", json={
            "parking_id": self.parking_id,
            "vehicle_type": "car",
            "start_time": start.isoformat(),
            "end_time": end.isoformat()
        })
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(accepted.get_json()["booking"]["amount"], 11.99)

        conn = app_module.get_db()
        conn.execute(
            "UPDATE parking SET car_price = 12 WHERE id = ?",
            (self.parking_id,)
        )
        conn.commit()
        conn.close()

        rejected = self.client.post("/api/bookings", json={
            "parking_id": self.parking_id,
            "vehicle_type": "car",
            "start_time": (end + timedelta(minutes=10)).isoformat(),
            "end_time": (end + timedelta(hours=1)).isoformat()
        })
        self.assertEqual(rejected.status_code, 400)
        self.assertIn("less than ₹12", rejected.get_json()["message"])

    def test_ev_charging_choice_uses_lot_rate_and_requires_charger(self):
        start = datetime.now().replace(second=0, microsecond=0) + timedelta(minutes=10)
        end = start + timedelta(hours=1)
        payload = {
            "parking_id": self.parking_id,
            "vehicle_type": "car",
            "ev_charging": True,
            "start_time": start.isoformat(),
            "end_time": end.isoformat()
        }

        unavailable = self.client.post("/api/bookings", json=payload)
        self.assertEqual(unavailable.status_code, 409)

        conn = app_module.get_db()
        conn.execute(
            "UPDATE parking SET ev_charging = 1, ev_spaces = 1, ev_price = 8 WHERE id = ?",
            (self.parking_id,)
        )
        app_module.sync_ev_charging_slots(conn, self.parking_id, 1, 1)
        conn.commit()
        conn.close()

        booking = self.client.post("/api/bookings", json=payload)
        self.assertEqual(booking.status_code, 200)
        self.assertEqual(booking.get_json()["booking"]["amount"], 8)
        self.assertTrue(booking.get_json()["booking"]["ev_charging"])

    def test_map_inventory_marks_bike_car_and_ev_bays_and_booking_matches(self):
        conn = app_module.get_db()
        conn.execute(
            "UPDATE parking SET car_spaces = 2, ev_charging = 1, ev_spaces = 1 WHERE id = ?",
            (self.parking_id,)
        )
        conn.execute("""
            INSERT INTO parking_slots (
                parking_id, vehicle_type, floor, section, slot_number, slot_type
            )
            VALUES (?, 'car', 'B1', 'A', 'A-02', 'regular')
        """, (self.parking_id,))
        app_module.sync_ev_charging_slots(conn, self.parking_id, 1, 1)
        conn.commit()
        conn.close()

        start = datetime.now().replace(second=0, microsecond=0) + timedelta(minutes=10)
        end = start + timedelta(hours=1)
        inventory = self.client.get(
            f"/api/parking/{self.parking_id}/slots?vehicle_type=all"
            f"&start_time={start.isoformat()}&end_time={end.isoformat()}"
        )
        self.assertEqual(inventory.status_code, 200)
        slots = inventory.get_json()["slots"]
        self.assertEqual({slot["vehicle_type"] for slot in slots}, {"car", "bike"})
        ev_slot = next(slot for slot in slots if slot["slot_type"] == "ev_charging")
        regular_car = next(
            slot for slot in slots
            if slot["vehicle_type"] == "car" and slot["slot_type"] == "regular"
        )

        ev_payload = {
            "parking_id": self.parking_id,
            "vehicle_type": "car",
            "ev_charging": True,
            "start_time": start.isoformat(),
            "end_time": end.isoformat()
        }
        wrong_bay = self.client.post(
            "/api/bookings",
            json={**ev_payload, "slot_id": regular_car["id"]}
        )
        self.assertEqual(wrong_bay.status_code, 409)

        right_bay = self.client.post(
            "/api/bookings",
            json={**ev_payload, "slot_id": ev_slot["id"]}
        )
        self.assertEqual(right_bay.status_code, 200)
        self.assertEqual(right_bay.get_json()["booking"]["spot_number"], ev_slot["slot_number"])

        bike_charging = self.client.post(
            "/api/bookings",
            json={**ev_payload, "vehicle_type": "bike"}
        )
        self.assertEqual(bike_charging.status_code, 400)

    def test_existing_rates_are_brought_below_twelve_and_custom_rates_are_preserved(self):
        database = tempfile.TemporaryDirectory(prefix="parkhere-rate-migration-")
        previous_database = app_module.DATABASE
        previous_is_prod = app_module.IS_PROD

        try:
            app_module.DATABASE = os.path.join(database.name, "parking.db")
            app_module.IS_PROD = True
            conn = sqlite3.connect(app_module.DATABASE)
            conn.executescript(app_module.SCHEMA)
            conn.execute("""
                INSERT INTO parking (
                    name, type, address, car_price, bike_price, ev_price
                )
                VALUES ('Legacy rates', 'Hotel', 'Pune', 35, 12, 14)
            """)
            conn.execute("""
                INSERT INTO parking (
                    name, type, address, car_price, bike_price, ev_price
                )
                VALUES ('Custom rates', 'Hotel', 'Pune', 6, 4, 9.5)
            """)
            conn.execute(
                "INSERT INTO app_migrations (name) VALUES ('parking_rates_under_ten')"
            )
            conn.execute("""
                UPDATE parking SET ev_price = 11.5 WHERE name = 'Custom rates'
            """)
            conn.commit()
            conn.close()

            app_module.init_db()
            conn = app_module.get_db()
            rates = conn.execute("""
                SELECT name, car_price, bike_price, ev_price
                FROM parking ORDER BY name
            """).fetchall()
            conn.close()

            self.assertEqual(
                tuple(rates[0][column] for column in ("car_price", "bike_price", "ev_price")),
                (6.0, 4.0, 11.5)
            )
            self.assertEqual(
                tuple(rates[1][column] for column in ("car_price", "bike_price", "ev_price")),
                (5.0, 3.0, 8.0)
            )
        finally:
            app_module.DATABASE = previous_database
            app_module.IS_PROD = previous_is_prod
            database.cleanup()

    def test_existing_ev_enabled_parking_gets_one_marked_charging_bay(self):
        database = tempfile.TemporaryDirectory(prefix="parkhere-ev-bay-migration-")
        previous_database = app_module.DATABASE
        previous_is_prod = app_module.IS_PROD

        try:
            app_module.DATABASE = os.path.join(database.name, "parking.db")
            app_module.IS_PROD = True
            conn = sqlite3.connect(app_module.DATABASE)
            conn.executescript(app_module.SCHEMA)
            conn.execute("""
                INSERT INTO parking (
                    name, type, address, car_spaces, bike_spaces, ev_charging
                )
                VALUES ('Legacy EV lot', 'Hotel', 'Pune', 2, 1, 1)
            """)
            conn.commit()
            conn.close()

            app_module.init_db()
            conn = app_module.get_db()
            parking = conn.execute(
                "SELECT id, ev_spaces FROM parking WHERE name = 'Legacy EV lot'"
            ).fetchone()
            ev_slots = conn.execute("""
                SELECT vehicle_type FROM parking_slots
                WHERE parking_id = ? AND slot_type = 'ev_charging'
            """, (parking["id"],)).fetchall()
            conn.close()

            self.assertEqual(parking["ev_spaces"], 1)
            self.assertEqual(len(ev_slots), 1)
            self.assertEqual(ev_slots[0]["vehicle_type"], "car")
        finally:
            app_module.DATABASE = previous_database
            app_module.IS_PROD = previous_is_prod
            database.cleanup()

    def test_parking_page_supports_a_detail_deep_link(self):
        response = self.client.get(f"/parking/{self.parking_id}?reserve=1")
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            f'data-parking-id="{self.parking_id}"'.encode(),
            response.data
        )
        self.assertIn(b"parking-detail-page", response.data)

    def test_lot_inventory_shows_time_window_and_booking_uses_selected_bay(self):
        conn = app_module.get_db()
        conn.execute("""
            INSERT INTO parking_slots (
                parking_id, vehicle_type, floor, section, slot_number, slot_type
            )
            VALUES (?, 'car', 'B1', 'A', 'A-02', 'regular')
        """, (self.parking_id,))
        conn.commit()
        conn.close()

        start = datetime.now().replace(second=0, microsecond=0) + timedelta(minutes=10)
        end = start + timedelta(hours=1)
        query = f"start_time={start.isoformat()}&end_time={end.isoformat()}&vehicle_type=car"
        inventory = self.client.get(
            f"/api/parking/{self.parking_id}/slots?{query}"
        )
        self.assertEqual(inventory.status_code, 200)
        slots = inventory.get_json()["slots"]
        self.assertEqual(len(slots), 2)
        self.assertTrue(all(slot["status"] == "available" for slot in slots))

        selected = slots[1]
        booking = self.client.post("/api/bookings", json={
            "parking_id": self.parking_id,
            "slot_id": selected["id"],
            "vehicle_type": "car",
            "start_time": start.isoformat(),
            "end_time": end.isoformat()
        })
        self.assertEqual(booking.status_code, 200)
        self.assertEqual(
            booking.get_json()["booking"]["spot_number"],
            selected["slot_number"]
        )

        occupied_inventory = self.client.get(
            f"/api/parking/{self.parking_id}/slots?{query}"
        ).get_json()["slots"]
        selected_after_booking = next(
            slot for slot in occupied_inventory
            if slot["id"] == selected["id"]
        )
        self.assertEqual(selected_after_booking["status"], "reserved")

        later_start = end + timedelta(minutes=10)
        later_end = later_start + timedelta(hours=1)
        later_query = (
            f"start_time={later_start.isoformat()}&"
            f"end_time={later_end.isoformat()}&vehicle_type=car"
        )
        later_inventory = self.client.get(
            f"/api/parking/{self.parking_id}/slots?{later_query}"
        ).get_json()["slots"]
        selected_later = next(
            slot for slot in later_inventory
            if slot["id"] == selected["id"]
        )
        self.assertEqual(selected_later["status"], "available")

        second_driver = self.client.post("/api/register", json={
            "name": "Second Driver",
            "email": "second-booking@example.test",
            "password": "Pass@123",
            "role": "driver",
            "vehicle": "MH12AB5678"
        })
        self.assertEqual(second_driver.status_code, 201)
        duplicate_bay = self.client.post("/api/bookings", json={
            "parking_id": self.parking_id,
            "slot_id": selected["id"],
            "vehicle_type": "car",
            "start_time": start.isoformat(),
            "end_time": end.isoformat()
        })
        self.assertEqual(duplicate_bay.status_code, 409)

    def test_bike_only_bay_can_be_booked_for_a_bike(self):
        start = datetime.now().replace(second=0, microsecond=0) + timedelta(minutes=10)
        end = start + timedelta(hours=1)
        inventory = self.client.get(
            f"/api/parking/{self.parking_id}/slots?vehicle_type=all"
            f"&start_time={start.isoformat()}&end_time={end.isoformat()}"
        )
        self.assertEqual(inventory.status_code, 200)
        bike_slot = next(
            slot for slot in inventory.get_json()["slots"]
            if slot["vehicle_type"] == "bike"
        )

        booking = self.client.post("/api/bookings", json={
            "parking_id": self.parking_id,
            "slot_id": bike_slot["id"],
            "vehicle_type": "bike",
            "ev_charging": False,
            "start_time": start.isoformat(),
            "end_time": end.isoformat()
        })
        self.assertEqual(booking.status_code, 200)
        self.assertEqual(booking.get_json()["booking"]["vehicle_type"], "bike")
        self.assertEqual(booking.get_json()["booking"]["spot_number"], bike_slot["slot_number"])

    def test_owner_scans_booking_qr_to_start_session_and_settle_actual_time(self):
        start = datetime.now().replace(second=0, microsecond=0) - timedelta(minutes=1)
        end = start + timedelta(hours=2)
        created = self.client.post("/api/bookings", json={
            "parking_id": self.parking_id,
            "vehicle_type": "car",
            "start_time": start.isoformat(),
            "end_time": end.isoformat()
        })
        self.assertEqual(created.status_code, 200)
        booking = created.get_json()["booking"]
        booking_id = booking["id"]

        listed_booking = self.client.get("/api/bookings").get_json()[0]
        access_code = listed_booking["access_code"]
        self.assertGreaterEqual(len(access_code), 40)
        self.assertEqual(listed_booking["id"], booking_id)

        qr = self.client.get(f"/api/bookings/{booking_id}/qr")
        self.assertEqual(qr.status_code, 200)
        self.assertEqual(qr.mimetype, "image/png")
        self.assertTrue(qr.data.startswith(b"\x89PNG\r\n\x1a\n"))

        gate_page = self.client.get(f"/gate/{access_code}")
        self.assertEqual(gate_page.status_code, 200)
        self.assertIn(b"Confirm vehicle entry", gate_page.data)
        gate_details = self.client.get(f"/api/gate/{access_code}").get_json()["booking"]
        self.assertFalse(gate_details["owner_can_scan"])
        driver_scan = self.client.post(
            f"/api/owner/parking/{self.parking_id}/scan",
            json={"access_code": access_code}
        )
        self.assertEqual(driver_scan.status_code, 403)

        owner_client = app_module.app.test_client()
        owner_registration = owner_client.post("/api/register", json={
            "name": "Gate Lot Owner",
            "email": "gate-lot-owner@example.test",
            "password": "Pass@123",
            "role": "owner"
        })
        self.assertEqual(owner_registration.status_code, 201)
        conn = app_module.get_db()
        owner_id = conn.execute(
            "SELECT id FROM users WHERE email = ?",
            ("gate-lot-owner@example.test",)
        ).fetchone()["id"]
        conn.execute(
            "UPDATE parking SET owner_id = ? WHERE id = ?",
            (owner_id, self.parking_id)
        )
        conn.commit()
        conn.close()

        entry = owner_client.post(
            f"/api/owner/parking/{self.parking_id}/scan",
            json={"access_code": access_code}
        )
        self.assertEqual(entry.status_code, 200)
        self.assertEqual(entry.get_json()["status"], "checked_in")

        late_start = end + timedelta(minutes=1)
        late_end = late_start + timedelta(hours=1)
        late_inventory = self.client.get(
            f"/api/parking/{self.parking_id}/slots?vehicle_type=car"
            f"&start_time={late_start.isoformat()}&end_time={late_end.isoformat()}"
        ).get_json()["slots"]
        occupied_slot = next(
            slot for slot in late_inventory
            if slot["slot_number"] == booking["spot_number"]
        )
        self.assertEqual(occupied_slot["status"], "occupied")

        cannot_cancel = self.client.delete(f"/api/bookings/{booking_id}")
        self.assertEqual(cannot_cancel.status_code, 409)

        conn = app_module.get_db()
        conn.execute(
            "UPDATE bookings SET check_in_time = ? WHERE id = ?",
            ((datetime.now() - timedelta(minutes=10)).isoformat(timespec="minutes"), booking_id)
        )
        conn.commit()
        conn.close()

        exit_response = owner_client.post(
            f"/api/owner/parking/{self.parking_id}/scan",
            json={"access_code": access_code}
        )
        self.assertEqual(exit_response.status_code, 200)
        exit_data = exit_response.get_json()
        self.assertEqual(exit_data["status"], "completed")
        self.assertEqual(exit_data["amount"], 5)
        self.assertEqual(exit_data["billed_hours"], 1)
        self.assertEqual(exit_data["payment_status"], "paid")
        self.assertEqual(exit_data["settlement"], "simulated")

        completed_booking = self.client.get("/api/bookings").get_json()[0]
        self.assertEqual(completed_booking["amount"], 5)
        self.assertEqual(completed_booking["payment_status"], "paid")

        completed_pass = self.client.get(f"/api/gate/{access_code}")
        self.assertEqual(
            completed_pass.get_json()["booking"],
            {"status": "completed"}
        )

        duplicate_exit = owner_client.post(
            f"/api/owner/parking/{self.parking_id}/scan",
            json={"access_code": access_code}
        )
        self.assertEqual(duplicate_exit.status_code, 409)

    def test_driver_can_update_profile_and_request_status_only_verification(self):
        profile = self.client.put("/api/me", json={
            "name": "Updated Driver",
            "phone": "+91 98765 43210",
            "vehicle": "MH12AB2008"
        })
        self.assertEqual(profile.status_code, 200)
        self.assertEqual(profile.get_json()["user"]["vehicle"], "MH12AB2008")

        invalid_profile = self.client.put("/api/me", json={
            "name": "Updated Driver",
            "phone": "not-a-phone",
            "vehicle": "MH12AB2008"
        })
        self.assertEqual(invalid_profile.status_code, 400)

        verification = self.client.post("/api/me/verification-request", json={})
        self.assertEqual(verification.status_code, 200)
        self.assertEqual(verification.get_json()["status"], "pending")
        self.assertIn("does not perform government checks", verification.get_json()["message"])

        current_user = self.client.get("/api/me").get_json()["user"]
        self.assertEqual(current_user["phone"], "+91 98765 43210")
        self.assertEqual(current_user["gov_verification_status"], "pending")

    def test_driver_reviews_require_a_booking_and_update_their_single_review(self):
        ineligible_detail = self.client.get(f"/api/parking/{self.parking_id}").get_json()
        self.assertFalse(ineligible_detail["can_review"])
        rejected = self.client.post(
            f"/api/parking/{self.parking_id}/reviews",
            json={"rating": 5, "comment": "Not booked"}
        )
        self.assertEqual(rejected.status_code, 403)

        start = datetime.now().replace(second=0, microsecond=0) + timedelta(minutes=10)
        booking = self.client.post("/api/bookings", json={
            "parking_id": self.parking_id,
            "vehicle_type": "car",
            "start_time": start.isoformat(),
            "end_time": (start + timedelta(hours=1)).isoformat()
        })
        self.assertEqual(booking.status_code, 200)

        saved = self.client.post(
            f"/api/parking/{self.parking_id}/reviews",
            json={"rating": 5, "comment": "Easy entry."}
        )
        self.assertEqual(saved.status_code, 200)
        updated = self.client.post(
            f"/api/parking/{self.parking_id}/reviews",
            json={"rating": 4, "comment": "Updated after my visit."}
        )
        self.assertEqual(updated.status_code, 200)

        detail = self.client.get(f"/api/parking/{self.parking_id}").get_json()
        self.assertTrue(detail["can_review"])
        self.assertEqual(detail["review_count"], 1)
        self.assertEqual(detail["own_review"], {
            "rating": 4,
            "comment": "Updated after my visit."
        })

    def test_sample_reviews_are_separate_from_real_review_ratings(self):
        conn = app_module.get_db()
        conn.execute(
            "UPDATE parking SET name = 'Central Plaza Parking' WHERE id = ?",
            (self.parking_id,)
        )
        conn.commit()
        conn.close()

        detail = self.client.get(f"/api/parking/{self.parking_id}").get_json()
        self.assertEqual(len(detail["sample_reviews"]), 2)
        self.assertEqual(detail["review_count"], 0)
        self.assertEqual(detail["rating"], 0)
        self.assertEqual(detail["reviews"], [])

    def test_owner_analytics_aggregates_booking_windows_and_is_owner_scoped(self):
        owner_client = app_module.app.test_client()
        registration = owner_client.post("/api/register", json={
            "name": "Analytics Owner",
            "email": "analytics-owner@example.test",
            "password": "Pass@123",
            "role": "owner"
        })
        self.assertEqual(registration.status_code, 201)
        created = owner_client.post("/api/owner/parking", json={
            "name": "Analytics Lot",
            "type": "Dedicated parking lot",
            "address": "Pune",
            "car_spaces": 2,
            "bike_spaces": 0,
            "car_price": 5,
            "bike_price": 3,
            "latitude": 18.52,
            "longitude": 73.85
        })
        self.assertEqual(created.status_code, 200)
        lot_id = owner_client.get("/api/owner/parking").get_json()[0]["id"]
        conn = app_module.get_db()
        driver_id = conn.execute(
            "SELECT id FROM users WHERE email = ?",
            ("booking@example.test",)
        ).fetchone()["id"]
        first_start = datetime(2026, 11, 3, 10, 30)
        second_start = datetime(2026, 11, 4, 17, 5)
        conn.executemany("""
            INSERT INTO bookings (
                user_id, parking_id, vehicle, hours, amount, status,
                start_time, end_time, check_in_time, check_out_time
            ) VALUES (?, ?, 'MH12AB1234', 2, 10, ?, ?, ?, ?, ?)
        """, [
            (
                driver_id, lot_id, "confirmed",
                first_start.isoformat(), (first_start + timedelta(hours=1, minutes=45)).isoformat(),
                None, None
            ),
            (
                driver_id, lot_id, "completed",
                second_start.isoformat(), (second_start + timedelta(hours=1, minutes=5)).isoformat(),
                second_start.isoformat(), (second_start + timedelta(hours=1, minutes=5)).isoformat()
            )
        ])
        conn.commit()
        conn.close()

        analytics_response = owner_client.get(f"/api/owner/analytics?parking_id={lot_id}")
        self.assertEqual(analytics_response.status_code, 200)
        analytics = analytics_response.get_json()
        self.assertEqual(analytics["sessions"], 2)
        self.assertEqual(analytics["occupied_booking_hours"], 5)
        self.assertEqual(len(analytics["hours"]), 24)
        self.assertEqual(len(analytics["weekdays"]), 7)
        self.assertEqual(len(analytics["months"]), 12)
        self.assertEqual(analytics["hours"][10]["count"], 1)
        self.assertEqual(analytics["hours"][11]["count"], 1)
        self.assertEqual(analytics["hours"][12]["count"], 1)
        self.assertEqual(analytics["hours"][17]["count"], 1)
        self.assertEqual(analytics["hours"][18]["count"], 1)

        hidden_from_drivers = self.client.get(
            f"/api/parking/analytics?parking_id={lot_id}"
        )
        self.assertEqual(hidden_from_drivers.status_code, 404)
        conn = app_module.get_db()
        conn.execute("UPDATE parking SET status = 'approved' WHERE id = ?", (lot_id,))
        conn.commit()
        conn.close()
        public_analytics = self.client.get(
            f"/api/parking/analytics?parking_id={lot_id}"
        )
        self.assertEqual(public_analytics.status_code, 200)
        public_data = public_analytics.get_json()
        self.assertEqual(public_data["sessions"], 2)
        self.assertEqual(public_data["occupied_booking_hours"], 5)
        self.assertNotIn("user_id", public_data)
        self.assertNotIn("vehicle", public_data)

        unowned_lot = owner_client.get(
            f"/api/owner/analytics?parking_id={self.parking_id}"
        )
        self.assertEqual(unowned_lot.status_code, 404)
        self.assertEqual(
            self.client.get("/api/owner/analytics").status_code,
            403
        )

    def test_owner_dashboard_metrics_and_owned_location_updates(self):
        registration = self.client.post("/api/register", json={
            "name": "Lot Owner",
            "email": "owner-dashboard@example.test",
            "password": "Pass@123",
            "role": "owner"
        })
        self.assertEqual(registration.status_code, 201)

        created = self.client.post("/api/owner/parking", json={
            "name": "Owner Test Lot",
            "type": "Hotel",
            "contact": "Owner contact",
            "address": "Pune",
            "car_spaces": 2,
            "bike_spaces": 1,
            "car_price": 5,
            "bike_price": 3,
            "ev_price": 8,
            "ev_charging": True,
            "ev_spaces": 1,
            "latitude": 18.5204,
            "longitude": 73.8567
        })
        self.assertEqual(created.status_code, 200)

        dashboard = self.client.get("/api/owner/parking")
        self.assertEqual(dashboard.status_code, 200)
        lot = dashboard.get_json()[0]
        self.assertEqual(lot["total_slots"], 3)
        self.assertEqual(lot["available_slots"], 3)
        self.assertEqual(lot["active_bookings"], 0)
        self.assertEqual(lot["status"], "pending")

        updated = self.client.put(
            f"/api/owner/parking/{lot['id']}",
            json={
                "name": "Updated Owner Lot",
                "type": "Hotel",
                "contact": "Updated contact",
                "address": "Updated Pune",
                "car_price": 11.5,
                "bike_price": 4,
                "ev_price": 9,
                "ev_charging": True,
                "ev_spaces": 2,
                "entrance_name": "West Gate",
                "latitude": 18.521,
                "longitude": 73.857
            }
        )
        self.assertEqual(updated.status_code, 200)
        updated_lot = self.client.get("/api/owner/parking").get_json()[0]
        self.assertEqual(updated_lot["name"], "Updated Owner Lot")
        self.assertEqual(updated_lot["car_price"], 11.5)
        self.assertEqual(updated_lot["bike_price"], 4)
        self.assertEqual(updated_lot["ev_price"], 9)
        self.assertEqual(updated_lot["ev_charging"], 1)
        self.assertEqual(updated_lot["ev_spaces"], 2)
        conn = app_module.get_db()
        ev_slot_count = conn.execute(
            "SELECT COUNT(*) FROM parking_slots WHERE parking_id = ? AND slot_type = 'ev_charging'",
            (lot["id"],)
        ).fetchone()[0]
        conn.close()
        self.assertEqual(ev_slot_count, 2)
        self.assertEqual(updated_lot["car_spaces"], 2)
        self.assertEqual(updated_lot["latitude"], 18.521)
        self.assertEqual(updated_lot["longitude"], 73.857)

        invalid_coordinates = self.client.put(
            f"/api/owner/parking/{lot['id']}",
            json={
                "name": "Updated Owner Lot",
                "type": "Hotel",
                "address": "Updated Pune",
                "car_price": 6,
                "bike_price": 4,
                "ev_price": 9,
                "ev_charging": True,
                "latitude": 91,
                "longitude": 73.857
            }
        )
        self.assertEqual(invalid_coordinates.status_code, 400)
        incomplete_coordinates = self.client.put(
            f"/api/owner/parking/{lot['id']}",
            json={
                "name": "Updated Owner Lot",
                "type": "Hotel",
                "address": "Updated Pune",
                "car_price": 6,
                "bike_price": 4,
                "ev_price": 9,
                "ev_charging": True,
                "latitude": 18.521
            }
        )
        self.assertEqual(incomplete_coordinates.status_code, 400)

        too_many_ev_spaces = self.client.put(
            f"/api/owner/parking/{lot['id']}",
            json={
                "name": "Updated Owner Lot",
                "type": "Hotel",
                "address": "Updated Pune",
                "car_price": 6,
                "bike_price": 4,
                "ev_price": 9,
                "ev_charging": True,
                "ev_spaces": 3
            }
        )
        self.assertEqual(too_many_ev_spaces.status_code, 400)

        too_expensive = self.client.put(
            f"/api/owner/parking/{lot['id']}",
            json={
                "name": "Updated Owner Lot",
                "type": "Hotel",
                "address": "Updated Pune",
                "car_price": 12,
                "bike_price": 4,
                "ev_price": 9,
                "ev_charging": True
            }
        )
        self.assertEqual(too_expensive.status_code, 400)

        another_owner = self.client.post("/api/register", json={
            "name": "Another Owner",
            "email": "another-owner@example.test",
            "password": "Pass@123",
            "role": "owner"
        })
        self.assertEqual(another_owner.status_code, 201)
        forbidden = self.client.put(
            f"/api/owner/parking/{lot['id']}",
            json={
                "name": "Unauthorized edit",
                "type": "Hotel",
                "address": "Other place",
                "car_price": 1,
                "bike_price": 1
            }
        )
        self.assertEqual(forbidden.status_code, 404)

    def test_owner_can_submit_with_legacy_parking_schema(self):
        database = tempfile.TemporaryDirectory(prefix="parkhere-legacy-slots-")
        previous_database = app_module.DATABASE
        previous_is_prod = app_module.IS_PROD

        try:
            app_module.DATABASE = os.path.join(database.name, "parking.db")
            app_module.IS_PROD = True
            conn = sqlite3.connect(app_module.DATABASE)
            legacy_schema = app_module.SCHEMA.replace(
                "created_at TEXT DEFAULT CURRENT_TIMESTAMP,\n"
                "    FOREIGN KEY(owner_id) REFERENCES users(id)",
                "created_at TEXT NOT NULL,\n"
                "    FOREIGN KEY(owner_id) REFERENCES users(id)",
                1
            )
            conn.executescript(legacy_schema)
            conn.execute("DROP TABLE parking_slots")
            conn.execute("""
                CREATE TABLE parking_slots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    parking_id INTEGER NOT NULL,
                    vehicle_type TEXT NOT NULL,
                    floor TEXT NOT NULL DEFAULT '',
                    section TEXT NOT NULL DEFAULT '',
                    slot_number TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'available',
                    price_override REAL,
                    last_updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(parking_id, floor, section, slot_number)
                )
            """)
            conn.close()
            app_module.init_db()

            conn = app_module.get_db()
            columns = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(parking_slots)")
            }
            conn.close()
            self.assertIn("slot_type", columns)

            owner = self.client.post("/api/register", json={
                "name": "Legacy Lot Owner",
                "email": "legacy-owner@example.test",
                "password": "Pass@123",
                "role": "owner"
            })
            self.assertEqual(owner.status_code, 201)
            created = self.client.post("/api/owner/parking", json={
                "name": "Legacy Schema Lot",
                "type": "Hotel",
                "address": "Pune",
                "car_spaces": 2,
                "bike_spaces": 1,
                "car_price": 5,
                "bike_price": 3,
                "ev_price": 8,
                "ev_charging": False,
                "ev_spaces": 0,
                "latitude": 18.5204,
                "longitude": 73.8567
            })
            self.assertEqual(created.status_code, 200)

            conn = app_module.get_db()
            created_at = conn.execute(
                "SELECT created_at FROM parking"
            ).fetchone()["created_at"]
            conn.close()
            self.assertTrue(created_at)
        finally:
            app_module.DATABASE = previous_database
            app_module.IS_PROD = previous_is_prod
            database.cleanup()

    def test_owner_registered_parking_is_visible_on_map_before_approval(self):
        registration = self.client.post("/api/register", json={
            "name": "Map Lot Owner",
            "email": "map-owner@example.test",
            "password": "Pass@123",
            "role": "owner"
        })
        self.assertEqual(registration.status_code, 201)

        created = self.client.post("/api/owner/parking", json={
            "name": "Map Test Lot",
            "type": "Dedicated parking lot",
            "address": "Pune",
            "car_spaces": 4,
            "bike_spaces": 2,
            "car_price": 5,
            "bike_price": 3,
            "ev_price": 8,
            "ev_charging": True,
            "ev_spaces": 1,
            "latitude": 18.5204,
            "longitude": 73.8567
        })
        self.assertEqual(created.status_code, 200)

        map_locations = self.client.get("/api/parking/map")
        self.assertEqual(map_locations.status_code, 200)
        map_results = map_locations.get_json()
        self.assertEqual(len(map_results), 1)
        map_lot = map_results[0]
        self.assertEqual(map_lot["name"], "Map Test Lot")
        self.assertEqual(map_lot["address"], "Pune")
        self.assertEqual(map_lot["latitude"], 18.5204)
        self.assertEqual(map_lot["longitude"], 73.8567)
        self.assertEqual(map_lot["status"], "pending")
        public_names = [
            item["name"] for item in self.client.get("/api/parking").get_json()
        ]
        self.assertNotIn("Map Test Lot", public_names)

    def test_owner_map_link_coordinates_make_registration_visible_on_map(self):
        registration = self.client.post("/api/register", json={
            "name": "Map Link Owner",
            "email": "map-link-owner@example.test",
            "password": "Pass@123",
            "role": "owner"
        })
        self.assertEqual(registration.status_code, 201)

        no_location = self.client.post("/api/owner/parking", json={
            "name": "Missing Location Lot",
            "type": "Dedicated parking lot",
            "address": "Pune",
            "car_spaces": 1,
            "bike_spaces": 0
        })
        self.assertEqual(no_location.status_code, 400)
        self.assertIn("GPS coordinates", no_location.get_json()["message"])

        created = self.client.post("/api/owner/parking", json={
            "name": "Map Link Lot",
            "type": "Dedicated parking lot",
            "address": "Pune",
            "car_spaces": 1,
            "bike_spaces": 0,
            "map_url": "https://www.google.com/maps/@18.5204,73.8567,15z"
        })
        self.assertEqual(created.status_code, 200)

        map_results = self.client.get("/api/parking/map").get_json()
        self.assertEqual(len(map_results), 1)
        self.assertEqual(map_results[0]["name"], "Map Link Lot")
        self.assertEqual(map_results[0]["latitude"], 18.5204)
        self.assertEqual(map_results[0]["longitude"], 73.8567)
        self.assertEqual(map_results[0]["status"], "pending")

    def test_development_startup_removes_demo_accounts_and_accepts_both_roles(self):
        database = tempfile.TemporaryDirectory(prefix="parkhere-demo-cleanup-")
        previous_database = app_module.DATABASE
        previous_is_prod = app_module.IS_PROD

        try:
            app_module.DATABASE = os.path.join(database.name, "parking.db")
            conn = sqlite3.connect(app_module.DATABASE)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.executescript(app_module.SCHEMA)
            demo_driver_id = conn.execute("""
                INSERT INTO users (name, email, password, role, vehicle)
                VALUES ('Legacy demo driver', ?, ?, 'driver', 'MH12AB2008')
            """, (
                app_module.LEGACY_DEMO_ACCOUNT_EMAILS[0],
                app_module.hash_password("OldPass123")
            )).lastrowid
            demo_owner_id = conn.execute("""
                INSERT INTO users (name, email, password, role)
                VALUES ('Legacy demo owner', ?, ?, 'owner')
            """, (
                app_module.LEGACY_DEMO_ACCOUNT_EMAILS[-1],
                app_module.hash_password("OldPass123")
            )).lastrowid
            parking_id = conn.execute("""
                INSERT INTO parking (
                    name, type, address, car_spaces, bike_spaces,
                    car_price, bike_price, status, owner_id
                )
                VALUES (
                    'Grand Avenue Hotel Parking', 'Hotel', 'Grand Avenue, Pune',
                    1, 0, 50, 20, 'approved', ?
                )
            """, (demo_owner_id,)).lastrowid
            app_module.ensure_parking_slots(conn, parking_id, 1, 0)
            conn.execute("""
                INSERT INTO bookings (user_id, parking_id, vehicle, hours, amount)
                VALUES (?, ?, 'MH12AB2008', 1, 50)
            """, (demo_driver_id, parking_id))
            conn.execute("""
                INSERT INTO reviews (user_id, parking_id, rating, comment)
                VALUES (?, ?, 5, 'Legacy demo review')
            """, (demo_driver_id, parking_id))
            conn.execute("""
                INSERT INTO password_reset_otps (user_id, otp_hash, expires_at, sent_at)
                VALUES (?, 'legacy-hash', 9999999999, 0)
            """, (demo_driver_id,))
            conn.commit()
            conn.close()

            app_module.IS_PROD = False
            app_module.init_db()
            conn = app_module.get_db()
            demo_users = conn.execute(
                "SELECT COUNT(*) FROM users WHERE lower(email) IN (?, ?)",
                (
                    app_module.LEGACY_DEMO_ACCOUNT_EMAILS[0],
                    app_module.LEGACY_DEMO_ACCOUNT_EMAILS[-1]
                )
            ).fetchone()[0]
            self.assertEqual(demo_users, 0)
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM parking WHERE name = ?",
                    ("Grand Avenue Hotel Parking",)
                ).fetchone()[0],
                0
            )
            for table in ("bookings", "reviews", "password_reset_otps"):
                self.assertEqual(
                    conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0],
                    0
                )
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM parking_slots WHERE parking_id = ?",
                    (parking_id,)
                ).fetchone()[0],
                0
            )
            conn.close()

            client = app_module.app.test_client()
            driver_registration = client.post("/api/register", json={
                "name": "New Car Owner",
                "email": "new-driver@example.test",
                "password": "Pass@123",
                "role": "driver",
                "vehicle": "MH12AB1234"
            })
            self.assertEqual(driver_registration.status_code, 201)
            owner_registration = client.post("/api/register", json={
                "name": "New Parking Owner",
                "email": "new-owner@example.test",
                "password": "Pass@123",
                "role": "owner"
            })
            self.assertEqual(owner_registration.status_code, 201)

            app_module.init_db()
            for email in ("new-driver@example.test", "new-owner@example.test"):
                login = client.post("/api/login", json={
                    "email": email,
                    "password": "Pass@123"
                })
                self.assertEqual(login.status_code, 200)
        finally:
            app_module.DATABASE = previous_database
            app_module.IS_PROD = previous_is_prod
            database.cleanup()


class LegacyUserSchemaTests(unittest.TestCase):
    def test_legacy_user_schema_migrates_and_allows_registration(self):
        database = tempfile.TemporaryDirectory(prefix="parkhere-legacy-users-")
        previous_database = app_module.DATABASE
        previous_is_prod = app_module.IS_PROD

        try:
            app_module.DATABASE = os.path.join(database.name, "parking.db")
            app_module.IS_PROD = True
            conn = sqlite3.connect(app_module.DATABASE)
            conn.execute("""
                CREATE TABLE users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    password TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'driver',
                    vehicle TEXT DEFAULT '',
                    gov_verified INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL
                )
            """)
            conn.commit()
            conn.close()

            app_module.init_db()
            conn = app_module.get_db()
            legacy_demo = conn.execute(
                "SELECT id FROM users WHERE email = ?",
                (app_module.LEGACY_DEMO_ACCOUNT_EMAILS[0],)
            ).fetchone()
            conn.close()
            self.assertIsNone(legacy_demo)

            client = app_module.app.test_client()
            response = client.post("/api/register", json={
                "name": "Legacy Schema Test",
                "email": "legacy-schema@example.test",
                "password": "Pass@123",
                "role": "driver",
                "vehicle": "MH12AB1234"
            })
            self.assertEqual(response.status_code, 201)

            conn = app_module.get_db()
            registered = conn.execute(
                "SELECT created_at FROM users WHERE email = ?",
                ("legacy-schema@example.test",)
            ).fetchone()
            conn.close()
            self.assertTrue(registered["created_at"])
        finally:
            app_module.DATABASE = previous_database
            app_module.IS_PROD = previous_is_prod
            database.cleanup()


if __name__ == "__main__":
    unittest.main()
