"""ParkNav - Smart Parking backend (Flask + SQLite).

Sections: config, database, security, validation, seed data, routes
(auth, parking, bookings, gate, reviews, owner). The JSON API matches the
original app so the existing front end keeps working.
"""
import hashlib
import hmac
import io
import math
import os
import re
import secrets
import smtplib
import sqlite3
import ssl
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from email.message import EmailMessage
from functools import wraps
from urllib.parse import unquote

import qrcode
from flask import Flask, jsonify, render_template, request, send_file, session, url_for

# =========================================================
# CONFIG
# =========================================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE = os.environ.get("PARKNAV_DATABASE", os.path.join(BASE_DIR, "parking.db"))
APP_ENV = os.environ.get("APP_ENV", "development").lower()
IS_PROD = APP_ENV == "production"

app = Flask(__name__)
app.secret_key = os.environ.get("SMART_PARKING_SECRET")
if not app.secret_key:
    if IS_PROD:
        raise RuntimeError("SMART_PARKING_SECRET must be set in production.")
    app.secret_key = "dev-only-secret-change-me"

app.config.update(
    MAX_CONTENT_LENGTH=10 * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=IS_PROD,
)

ACTIVE = "('pending_payment','confirmed','checked_in')"
PBKDF2_ROUNDS = 120_000
HOLD_MINUTES = 10
MAX_HOURLY_RATE = 12
OTP_TTL = 600
OTP_RESEND_SECONDS = 60
OTP_MAX_ATTEMPTS = 5
VEHICLE_RE = re.compile(r"^[A-Z]{2}\d{1,2}[A-Z]{1,3}\d{1,4}$")
EMAIL_RE = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
PHONE_RE = re.compile(r"\+?[0-9][0-9 ()-]{6,19}")


# =========================================================
# DATABASE
# =========================================================
def get_db():
    conn = sqlite3.connect(DATABASE, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


@contextmanager
def db():
    """Open a connection; commit on success, roll back on error, always close."""
    conn = get_db()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'driver',
    vehicle TEXT DEFAULT '',
    phone TEXT DEFAULT '',
    gov_verified INTEGER DEFAULT 0,
    gov_verification_status TEXT NOT NULL DEFAULT 'not_submitted',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS parking (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    type TEXT NOT NULL,
    contact TEXT DEFAULT '',
    address TEXT NOT NULL,
    car_spaces INTEGER DEFAULT 0,
    bike_spaces INTEGER DEFAULT 0,
    car_price REAL DEFAULT 5,
    bike_price REAL DEFAULT 3,
    ev_price REAL DEFAULT 8,
    ev_charging INTEGER NOT NULL DEFAULT 0,
    ev_spaces INTEGER NOT NULL DEFAULT 0,
    map_url TEXT DEFAULT '',
    latitude REAL,
    longitude REAL,
    image_url TEXT DEFAULT '',
    features TEXT DEFAULT '',
    entrance_name TEXT DEFAULT '',
    entrance_instructions TEXT DEFAULT '',
    levels TEXT DEFAULT '',
    parking_layout TEXT DEFAULT '',
    status TEXT DEFAULT 'approved',
    owner_id INTEGER,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(owner_id) REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS parking_slots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    parking_id INTEGER NOT NULL,
    vehicle_type TEXT NOT NULL,
    floor TEXT NOT NULL DEFAULT '',
    section TEXT NOT NULL DEFAULT '',
    slot_number TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'available',
    slot_type TEXT NOT NULL DEFAULT 'regular',
    price_override REAL,
    last_updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(parking_id, floor, section, slot_number),
    FOREIGN KEY(parking_id) REFERENCES parking(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    parking_id INTEGER NOT NULL,
    slot_id INTEGER,
    vehicle TEXT NOT NULL,
    vehicle_type TEXT DEFAULT 'car',
    ev_charging INTEGER NOT NULL DEFAULT 0,
    floor TEXT DEFAULT '',
    section TEXT DEFAULT '',
    spot_number TEXT DEFAULT '',
    hours INTEGER NOT NULL,
    amount REAL NOT NULL,
    status TEXT DEFAULT 'confirmed',
    payment_status TEXT DEFAULT 'pending',
    start_time TEXT,
    end_time TEXT,
    expires_at TEXT,
    check_in_time TEXT,
    check_out_time TEXT,
    access_code TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(user_id) REFERENCES users(id),
    FOREIGN KEY(parking_id) REFERENCES parking(id)
);
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    parking_id INTEGER NOT NULL,
    rating INTEGER NOT NULL,
    comment TEXT DEFAULT '',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(user_id, parking_id),
    FOREIGN KEY(user_id) REFERENCES users(id),
    FOREIGN KEY(parking_id) REFERENCES parking(id)
);
CREATE TABLE IF NOT EXISTS password_reset_otps (
    user_id INTEGER PRIMARY KEY,
    otp_hash TEXT NOT NULL,
    expires_at INTEGER NOT NULL,
    sent_at INTEGER NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_bookings_slot ON bookings(slot_id, status);
CREATE INDEX IF NOT EXISTS idx_bookings_access ON bookings(access_code);
CREATE TABLE IF NOT EXISTS app_migrations (
    name TEXT PRIMARY KEY,
    applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""

# Columns added in later versions: upgrade old databases without data loss.
MIGRATIONS = {
    "users": {"phone": "TEXT DEFAULT ''", "gov_verified": "INTEGER DEFAULT 0",
              "gov_verification_status": "TEXT NOT NULL DEFAULT 'not_submitted'"},
    "parking": {"latitude": "REAL", "longitude": "REAL", "entrance_name": "TEXT DEFAULT ''",
                "entrance_instructions": "TEXT DEFAULT ''", "levels": "TEXT DEFAULT ''",
                "parking_layout": "TEXT DEFAULT ''", "owner_id": "INTEGER",
                "ev_price": "REAL NOT NULL DEFAULT 8",
                "ev_charging": "INTEGER NOT NULL DEFAULT 0",
                "ev_spaces": "INTEGER NOT NULL DEFAULT 0"},
    "parking_slots": {"slot_type": "TEXT NOT NULL DEFAULT 'regular'"},
    "bookings": {"slot_id": "INTEGER", "vehicle_type": "TEXT DEFAULT 'car'",
                 "ev_charging": "INTEGER NOT NULL DEFAULT 0",
                 "start_time": "TEXT", "end_time": "TEXT", "check_in_time": "TEXT",
                 "check_out_time": "TEXT", "access_code": "TEXT",
                 "payment_status": "TEXT DEFAULT 'pending'", "expires_at": "TEXT",
                 "hourly_rate": "REAL"},
}


def init_db():
    with db() as conn:
        conn.executescript(SCHEMA)
        for table, columns in MIGRATIONS.items():
            existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
            for column, definition in columns.items():
                if column not in existing:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        migrate_parking_rates(conn)
        migrate_ev_bay_counts(conn)
        conn.execute("""UPDATE users SET gov_verification_status = 'verified'
                        WHERE gov_verified = 1 AND gov_verification_status = 'not_submitted'""")
        remove_legacy_demo_accounts(conn)
        if not IS_PROD:
            seed_demo_parking(conn)
        for p in conn.execute(
            "SELECT id, car_spaces, bike_spaces, ev_spaces, ev_charging FROM parking"
        ).fetchall():
            ensure_parking_slots(conn, p["id"], p["car_spaces"], p["bike_spaces"])
            sync_ev_charging_slots(conn, p["id"], p["ev_spaces"], p["ev_charging"])


# =========================================================
# SECURITY (passwords, reset codes, email)
# =========================================================
def hash_password(password):
    salt = secrets.token_bytes(16)
    key = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PBKDF2_ROUNDS)
    return f"{salt.hex()}:{key.hex()}"


def verify_password(password, stored):
    try:
        salt_hex, key_hex = stored.split(":")
        key = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), PBKDF2_ROUNDS)
        return hmac.compare_digest(key.hex(), key_hex)
    except (ValueError, AttributeError):
        return False


def hash_otp(user_id, otp):
    return hmac.new(app.secret_key.encode(), f"{user_id}:{otp}".encode(), hashlib.sha256).hexdigest()


def env_flag(name, default):
    return os.environ.get(name, default).lower() in ("1", "true", "yes", "on")


def smtp_settings():
    username = os.environ.get("SMTP_USERNAME", "").strip()
    return {
        "host": os.environ.get("SMTP_HOST", "").strip(),
        "port": int(os.environ.get("SMTP_PORT", "587")),
        "username": username,
        "password": os.environ.get("SMTP_PASSWORD", ""),
        "from_email": os.environ.get("SMTP_FROM_EMAIL", "").strip() or username,
        "use_ssl": env_flag("SMTP_USE_SSL", "false"),
        "use_tls": env_flag("SMTP_USE_TLS", "true"),
    }


def send_reset_email(email, otp):
    cfg = smtp_settings()
    if not cfg["host"] or not cfg["from_email"]:
        raise RuntimeError("SMTP_HOST and SMTP_FROM_EMAIL are required.")

    msg = EmailMessage()
    msg["Subject"] = "Your ParkNav password reset code"
    msg["From"], msg["To"] = cfg["from_email"], email
    msg.set_content(f"Use this code to reset your ParkNav password:\n\n{otp}\n\n"
                    "It expires in 10 minutes. If you did not request it, ignore this email.")
    context = ssl.create_default_context()

    if cfg["use_ssl"]:
        server = smtplib.SMTP_SSL(cfg["host"], cfg["port"], timeout=10, context=context)
    else:
        server = smtplib.SMTP(cfg["host"], cfg["port"], timeout=10)
    with server:
        if not cfg["use_ssl"]:
            server.ehlo()
            if cfg["use_tls"]:
                server.starttls(context=context)
                server.ehlo()
        if cfg["username"]:
            server.login(cfg["username"], cfg["password"])
        server.send_message(msg)


# =========================================================
# VALIDATION & RESPONSE HELPERS
# =========================================================
def fail(message, status=400):
    return jsonify({"ok": False, "message": message}), status


def clean_vehicle(value):
    return str(value or "").upper().replace(" ", "")


def vehicle_is_valid(value):
    return bool(VEHICLE_RE.match(clean_vehicle(value)))


def text(data, key):
    return str(data.get(key, "")).strip()


def require_role(role=None):
    """Reject the request unless a user is logged in (and has `role`, if given)."""
    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if not session.get("user_id"):
                return fail("Login required.", 401)
            if role and session.get("role") != role:
                return fail(f"{role.capitalize()} account required.", 403)
            return view(*args, **kwargs)
        return wrapper
    return decorator


def iso_minutes(moment):
    return moment.isoformat(timespec="minutes")


def parse_booking_window(data):
    try:
        start = datetime.fromisoformat(str(data.get("start_time"))).replace(tzinfo=None)
        end = datetime.fromisoformat(str(data.get("end_time"))).replace(tzinfo=None)
    except (TypeError, ValueError):
        return None, "Start and end time are required."
    if end <= start:
        return None, "End time must be after start time."
    if start < datetime.now() - timedelta(minutes=5):
        return None, "Start time cannot be in the past."
    if (end - start) > timedelta(hours=24):
        return None, "Booking duration cannot exceed 24 hours."
    return (start, end), None


def parse_coordinates(data):
    lat_raw, lng_raw = data.get("latitude"), data.get("longitude")
    if lat_raw in (None, "") and lng_raw in (None, ""):
        map_url = unquote(text(data, "map_url"))
        patterns = (
            r"@(-?\d{1,2}(?:\.\d+)?),\s*(-?\d{1,3}(?:\.\d+)?)",
            r"!3d(-?\d{1,2}(?:\.\d+)?)!4d(-?\d{1,3}(?:\.\d+)?)",
            r"[?&](?:q|query|ll|center|destination|daddr)=[^&]*?"
            r"(-?\d{1,2}(?:\.\d+)?)\s*,\s*(-?\d{1,3}(?:\.\d+)?)",
        )
        coordinates = None
        for pattern in patterns:
            match = re.search(pattern, map_url, re.IGNORECASE)
            if match:
                coordinates = match.groups()
                break
        if not coordinates:
            return None, None, None
        lat_raw, lng_raw = coordinates
    if lat_raw in (None, "") or lng_raw in (None, ""):
        return None, None, "Enter both latitude and longitude."
    try:
        lat, lng = float(lat_raw), float(lng_raw)
    except (TypeError, ValueError):
        return None, None, "Latitude and longitude must be valid numbers."
    if not (math.isfinite(lat) and math.isfinite(lng) and -90 <= lat <= 90 and -180 <= lng <= 180):
        return None, None, "Enter valid GPS coordinates."
    return lat, lng, None


# =========================================================
# SLOT & BOOKING QUERIES
# =========================================================
def expire_pending_bookings(conn):
    """Release unpaid holds whose payment window has passed."""
    conn.execute("""UPDATE bookings SET status = 'expired', payment_status = 'expired'
                    WHERE status = 'pending_payment' AND expires_at IS NOT NULL AND expires_at < ?""",
                 (iso_minutes(datetime.now()),))


def count_free_slots(conn, parking_id, when=None):
    """Bays that are not blocked and have no active booking at `when` (default: now)."""
    moment = iso_minutes(when or datetime.now())
    return conn.execute(f"""
        SELECT COUNT(*) FROM parking_slots ps
        WHERE ps.parking_id = ?
        AND ps.status NOT IN ('maintenance', 'blocked', 'occupied')
        AND NOT EXISTS (
            SELECT 1 FROM bookings b
            WHERE b.slot_id = ps.id AND (
                (b.status = 'checked_in' AND b.check_in_time IS NOT NULL
                 AND b.check_in_time <= ?)
                OR (b.status IN ('pending_payment', 'confirmed')
                    AND b.start_time <= ? AND b.end_time > ?)))
    """, (parking_id, moment, moment, moment)).fetchone()[0]


def ensure_parking_slots(conn, parking_id, car_count, bike_count):
    if conn.execute("SELECT 1 FROM parking_slots WHERE parking_id = ? LIMIT 1", (parking_id,)).fetchone():
        return
    rows = []
    for i in range(max(0, int(car_count or 0))):
        floor, section = f"B{i // 30 + 1}", chr(ord("A") + (i // 10) % 3)
        rows.append((parking_id, "car", floor, section, f"{section}-{i % 10 + 1:02d}"))
    for i in range(max(0, int(bike_count or 0))):
        rows.append((parking_id, "bike", "Ground", "BIKE", f"B-{i + 1:02d}"))
    conn.executemany("""INSERT OR IGNORE INTO parking_slots
                        (parking_id, vehicle_type, floor, section, slot_number) VALUES (?, ?, ?, ?, ?)""", rows)


def sync_ev_charging_slots(conn, parking_id, ev_spaces, ev_charging):
    conn.execute("""
        UPDATE parking_slots SET slot_type = 'regular'
        WHERE parking_id = ? AND vehicle_type = 'car' AND slot_type = 'ev_charging'
    """, (parking_id,))
    if ev_charging and ev_spaces:
        conn.execute("""
            UPDATE parking_slots SET slot_type = 'ev_charging'
            WHERE id IN (
                SELECT id FROM parking_slots
                WHERE parking_id = ? AND vehicle_type = 'car'
                ORDER BY id LIMIT ?
            )
        """, (parking_id, int(ev_spaces)))


# =========================================================
# DEMO DATA (development only)
# =========================================================
DEMO_PARKINGS = [
    dict(name="Central Plaza Parking", type="Dedicated parking lot", contact="Central Plaza",
         address="Main Street, Pune", car_spaces=42, bike_spaces=18, car_price=5, bike_price=3,
         ev_price=8, ev_charging=False,
         features="24x7, CCTV, Covered bays", entrance_name="Main Gate",
         entrance_instructions="Enter from the main gate beside the Plaza entrance.",
         levels="Ground, B1", parking_layout="Ground: A/B. B1: C/D."),
    dict(name="Metro Station Parking", type="Public parking", contact="Metro Parking",
         address="Metro Road, Pune", car_spaces=80, bike_spaces=9, car_price=5, bike_price=3,
         ev_price=8, ev_charging=False,
         features="Near transit, Hourly booking, CCTV", entrance_name="Metro Entry Gate",
         entrance_instructions="Use the entry lane below the metro station bridge.",
         levels="Ground", parking_layout="Cars: A1-A40. Bikes: B1-B40."),
    dict(name="Riverside Mall Parking", type="Commercial building", contact="Riverside Mall",
         address="Riverside, Pune", car_spaces=120, bike_spaces=44, car_price=5, bike_price=3,
         ev_price=8, ev_charging=False,
         features="Indoor, Lift access, Security", entrance_name="Mall Parking Ramp",
         entrance_instructions="Follow the blue signs to the lower-ground ramp.",
         levels="LG, B1, B2, B3", parking_layout="B1: A. B2: B. B3: C."),
    dict(name="Tech Park Visitor Parking", type="Commercial building", contact="Tech Park Security",
         address="Business District, Pune", car_spaces=50, bike_spaces=12, car_price=5, bike_price=3,
         ev_price=8, ev_charging=False,
         features="Fast entry, Well lit, Digital receipt", entrance_name="Visitor Gate 2",
         entrance_instructions="Tell security you have a reserved visitor slot and use Gate 2.",
         levels="Ground, B1", parking_layout="Ground: V1-V20. B1: overflow."),
]

DEMO_REVIEW_EXAMPLES = {
    "Central Plaza Parking": [
        {"name": "Sample driver", "rating": 5, "comment": "Easy to find, and the entry instructions were clear."},
        {"name": "Sample driver", "rating": 4, "comment": "Convenient location with a smooth parking experience."},
    ],
    "Metro Station Parking": [
        {"name": "Sample driver", "rating": 5, "comment": "A handy option for leaving the car near the station."},
        {"name": "Sample driver", "rating": 4, "comment": "The booking made arrival feel straightforward."},
    ],
    "Riverside Mall Parking": [
        {"name": "Sample driver", "rating": 5, "comment": "Plenty of room and close to the mall entrance."},
        {"name": "Sample driver", "rating": 4, "comment": "Good covered parking for a shopping visit."},
    ],
}


def migrate_parking_rates(conn):
    migration_name = "parking_rates_below_twelve"
    if conn.execute(
        "SELECT 1 FROM app_migrations WHERE name = ?",
        (migration_name,)
    ).fetchone():
        return

    conn.execute("""
        UPDATE parking SET car_price = 5
        WHERE car_price IS NULL OR car_price < 0 OR car_price >= ?
    """, (MAX_HOURLY_RATE,))
    conn.execute("""
        UPDATE parking SET bike_price = 3
        WHERE bike_price IS NULL OR bike_price < 0 OR bike_price >= ?
    """, (MAX_HOURLY_RATE,))
    conn.execute("""
        UPDATE parking SET ev_price = 8
        WHERE ev_price IS NULL OR ev_price < 0 OR ev_price >= ?
    """, (MAX_HOURLY_RATE,))
    conn.execute(
        "INSERT INTO app_migrations (name) VALUES (?)",
        (migration_name,)
    )


def migrate_ev_bay_counts(conn):
    migration_name = "parking_ev_bay_count_backfill"
    if conn.execute(
        "SELECT 1 FROM app_migrations WHERE name = ?",
        (migration_name,)
    ).fetchone():
        return

    conn.execute("""
        UPDATE parking SET ev_spaces = 1
        WHERE ev_charging = 1 AND ev_spaces = 0 AND car_spaces > 0
    """)
    conn.execute(
        "INSERT INTO app_migrations (name) VALUES (?)",
        (migration_name,)
    )


LEGACY_DEMO_ACCOUNT_EMAILS = (
    "anushrithopte12@gmail.com",
    "g.palav@rediffmail.com",
    "aarav@example.com",
    "priya@example.com",
    "rohan@example.com",
    "owner@grandavenue.demo",
)


def remove_legacy_demo_accounts(conn):
    migration_name = "remove_legacy_demo_accounts"
    if conn.execute(
        "SELECT 1 FROM app_migrations WHERE name = ?",
        (migration_name,)
    ).fetchone():
        return

    placeholders = ", ".join("?" for _ in LEGACY_DEMO_ACCOUNT_EMAILS)
    demo_users = conn.execute(
        f"SELECT id FROM users WHERE lower(email) IN ({placeholders})",
        LEGACY_DEMO_ACCOUNT_EMAILS
    ).fetchall()
    user_ids = [row["id"] for row in demo_users]

    if user_ids:
        user_placeholders = ", ".join("?" for _ in user_ids)
        owned_parking = conn.execute(
            f"SELECT id FROM parking WHERE owner_id IN ({user_placeholders})",
            user_ids
        ).fetchall()
        parking_ids = [row["id"] for row in owned_parking]

        conn.execute(
            f"DELETE FROM bookings WHERE user_id IN ({user_placeholders})",
            user_ids
        )
        conn.execute(
            f"DELETE FROM reviews WHERE user_id IN ({user_placeholders})",
            user_ids
        )
        conn.execute(
            f"DELETE FROM password_reset_otps WHERE user_id IN ({user_placeholders})",
            user_ids
        )

        if parking_ids:
            parking_placeholders = ", ".join("?" for _ in parking_ids)
            conn.execute(
                f"DELETE FROM bookings WHERE parking_id IN ({parking_placeholders})",
                parking_ids
            )
            conn.execute(
                f"DELETE FROM reviews WHERE parking_id IN ({parking_placeholders})",
                parking_ids
            )
            conn.execute(
                f"DELETE FROM parking_slots WHERE parking_id IN ({parking_placeholders})",
                parking_ids
            )
            conn.execute(
                f"DELETE FROM parking WHERE id IN ({parking_placeholders})",
                parking_ids
            )
        conn.execute(
            f"DELETE FROM users WHERE id IN ({user_placeholders})",
            user_ids
        )

    conn.execute(
        "INSERT INTO app_migrations (name) VALUES (?)",
        (migration_name,)
    )


def seed_demo_parking(conn):
    for demo in DEMO_PARKINGS:
        if conn.execute("SELECT 1 FROM parking WHERE name = ?", (demo["name"],)).fetchone():
            continue
        query = demo["address"].replace(" ", "%20")
        conn.execute("""INSERT INTO parking (name, type, contact, address, car_spaces, bike_spaces,
                        car_price, bike_price, ev_price, ev_charging, map_url, features, entrance_name,
                        entrance_instructions, levels, parking_layout, status, owner_id)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'approved', NULL)""",
                     (demo["name"], demo["type"], demo["contact"], demo["address"],
                      demo["car_spaces"], demo["bike_spaces"], demo["car_price"], demo["bike_price"],
                      demo["ev_price"], int(demo["ev_charging"]),
                      f"https://www.google.com/maps/search/?api=1&query={query}",
                      demo["features"], demo["entrance_name"], demo["entrance_instructions"],
                      demo["levels"], demo["parking_layout"]))
        pid = conn.execute("SELECT id FROM parking WHERE name = ?", (demo["name"],)).fetchone()["id"]
        ensure_parking_slots(conn, pid, demo["car_spaces"], demo["bike_spaces"])


# =========================================================
# PAGES
# =========================================================
@app.get("/")
def home():
    return render_template("index.html")


@app.get("/parking/<int:parking_id>")
def parking_page(parking_id):
    return render_template("index.html", parking_id=parking_id)


@app.get("/gate/<access_code>")
def gate_page(access_code):
    return render_template("gate.html", access_code=access_code)


@app.get("/api/health")
def health():
    return jsonify({"ok": True, "message": "ParkNav backend is running."})


# =========================================================
# AUTH
# =========================================================
def user_payload(row):
    keys = ("id", "name", "email", "role", "vehicle", "phone", "gov_verified", "gov_verification_status")
    return {k: row[k] for k in keys}


def start_session(user):
    session.clear()
    session.update(user_id=user["id"], name=user["name"], role=user["role"], vehicle=user["vehicle"])


@app.post("/api/register")
def register():
    data = request.get_json(silent=True) or {}
    name, email = text(data, "name"), text(data, "email").lower()
    password, role = str(data.get("password", "")), (text(data, "role") or "driver").lower()
    vehicle = clean_vehicle(data.get("vehicle"))

    if not (name and email and password):
        return fail("Name, email and password are required.")
    if not EMAIL_RE.fullmatch(email):
        return fail("Enter a valid email address.")
    if role not in ("driver", "owner"):
        return fail("Invalid account type.")
    if len(password) < 6:
        return fail("Password must contain at least 6 characters.")
    if role == "driver" and not vehicle:
        return fail("Vehicle registration number is required.")
    if role == "driver" and not vehicle_is_valid(vehicle):
        return fail("Enter a valid Indian vehicle registration number.")

    try:
        with db() as conn:
            user_columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(users)")
            }
            if "created_at" in user_columns:
                user_id = conn.execute("""
                    INSERT INTO users (name, email, password, role, vehicle, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (
                    name, email, hash_password(password), role, vehicle,
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                )).lastrowid
            else:
                user_id = conn.execute("""
                    INSERT INTO users (name, email, password, role, vehicle)
                    VALUES (?, ?, ?, ?, ?)
                """, (name, email, hash_password(password), role, vehicle)).lastrowid
            user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    except sqlite3.IntegrityError:
        return fail("An account with this email already exists.", 409)

    start_session(user)
    return jsonify({"ok": True, "message": "Account created.", "user": user_payload(user)}), 201


@app.post("/api/login")
def login():
    data = request.get_json(silent=True) or {}
    email, password = text(data, "email").lower(), str(data.get("password", ""))
    with db() as conn:
        user = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    if not user or not verify_password(password, user["password"]):
        return fail("Incorrect email or password.", 401)
    start_session(user)
    return jsonify({"ok": True, "user": user_payload(user)})


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify({"ok": True})


@app.get("/api/me")
def me():
    if not session.get("user_id"):
        return jsonify({"logged_in": False})
    with db() as conn:
        user = conn.execute("SELECT * FROM users WHERE id = ?", (session["user_id"],)).fetchone()
    if not user:
        session.clear()
        return jsonify({"logged_in": False})
    return jsonify({"logged_in": True, "user": user_payload(user)})


@app.put("/api/me")
@require_role("driver")
def update_profile():
    data = request.get_json(silent=True) or {}
    name, phone, vehicle = text(data, "name"), text(data, "phone"), clean_vehicle(data.get("vehicle"))
    if not name or len(name) > 100:
        return fail("Name is required and must be 100 characters or fewer.")
    if phone and not PHONE_RE.fullmatch(phone):
        return fail("Enter a valid phone number, or leave it blank.")
    if not vehicle_is_valid(vehicle):
        return fail("Enter a valid Indian vehicle registration number.")

    with db() as conn:
        conn.execute("UPDATE users SET name = ?, phone = ?, vehicle = ? WHERE id = ?",
                     (name, phone, vehicle, session["user_id"]))
        user = conn.execute("SELECT * FROM users WHERE id = ?", (session["user_id"],)).fetchone()
    session.update(name=name, vehicle=vehicle)
    return jsonify({"ok": True, "message": "Driver profile saved.", "user": user_payload(user)})


@app.post("/api/me/verification-request")
@require_role("driver")
def request_verification():
    with db() as conn:
        user = conn.execute("SELECT gov_verified FROM users WHERE id = ?", (session["user_id"],)).fetchone()
        if not user:
            return fail("Driver account not found.", 404)
        if user["gov_verified"]:
            return jsonify({"ok": True, "status": "verified",
                            "message": "Your account is already marked as verified."})
        conn.execute("UPDATE users SET gov_verification_status = 'pending' WHERE id = ?",
                     (session["user_id"],))
    return jsonify({"ok": True, "status": "pending",
                    "message": "Verification request recorded. This prototype does not perform government checks."})


RESET_NOTICE = "If an account exists for that email, a reset code has been sent."


@app.post("/api/password-reset/request")
def request_password_reset():
    email = text(request.get_json(silent=True) or {}, "email").lower()
    if not EMAIL_RE.fullmatch(email):
        return fail("Enter a valid email address.")
    cfg = smtp_settings()
    if not cfg["host"] or not cfg["from_email"]:
        return fail("Password reset email is not configured on this server.", 503)

    now, otp = int(time.time()), f"{secrets.randbelow(1_000_000):06d}"
    with db() as conn:
        user = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        if not user:
            return jsonify({"ok": True, "message": RESET_NOTICE})
        user_id = user["id"]
        last = conn.execute("SELECT sent_at FROM password_reset_otps WHERE user_id = ?", (user_id,)).fetchone()
        if last and now - last["sent_at"] < OTP_RESEND_SECONDS:
            return jsonify({"ok": True, "message": RESET_NOTICE})
        conn.execute("""INSERT INTO password_reset_otps (user_id, otp_hash, expires_at, sent_at, attempts)
                        VALUES (?, ?, ?, ?, 0)
                        ON CONFLICT(user_id) DO UPDATE SET otp_hash = excluded.otp_hash,
                            expires_at = excluded.expires_at, sent_at = excluded.sent_at, attempts = 0""",
                     (user_id, hash_otp(user_id, otp), now + OTP_TTL, now))

    try:
        send_reset_email(email, otp)
    except (smtplib.SMTPException, OSError, ValueError, RuntimeError):
        app.logger.exception("Password reset email delivery failed.")
        with db() as conn:
            conn.execute("DELETE FROM password_reset_otps WHERE user_id = ?", (user_id,))
        return fail("The reset email could not be sent. Check the email settings and try again.", 503)
    return jsonify({"ok": True, "message": RESET_NOTICE})


@app.post("/api/password-reset/confirm")
def confirm_password_reset():
    data = request.get_json(silent=True) or {}
    email, otp, new_password = text(data, "email").lower(), text(data, "otp"), str(data.get("new_password", ""))
    if not EMAIL_RE.fullmatch(email):
        return fail("Enter a valid email address.")
    if not re.fullmatch(r"\d{6}", otp):
        return fail("Enter the 6-digit reset code.")
    if len(new_password) < 6:
        return fail("Password must contain at least 6 characters.")

    invalid = "The reset code is invalid or expired."
    with db() as conn:
        user = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        reset = user and conn.execute("SELECT * FROM password_reset_otps WHERE user_id = ?",
                                      (user["id"],)).fetchone()
        if not reset:
            return fail(invalid)
        if reset["expires_at"] <= int(time.time()) or reset["attempts"] >= OTP_MAX_ATTEMPTS:
            conn.execute("DELETE FROM password_reset_otps WHERE user_id = ?", (user["id"],))
            return fail(invalid)
        if not hmac.compare_digest(reset["otp_hash"], hash_otp(user["id"], otp)):
            conn.execute("UPDATE password_reset_otps SET attempts = attempts + 1 WHERE user_id = ?",
                         (user["id"],))
            return fail(invalid)
        conn.execute("UPDATE users SET password = ? WHERE id = ?", (hash_password(new_password), user["id"]))
        conn.execute("DELETE FROM password_reset_otps WHERE user_id = ?", (user["id"],))
    return jsonify({"ok": True, "message": "Password reset successfully. You can now sign in."})


# =========================================================
# PARKING (public)
# =========================================================
RATING_COLUMNS = """
    COALESCE((SELECT AVG(r.rating) FROM reviews r WHERE r.parking_id = p.id), 0) AS rating,
    (SELECT COUNT(*) FROM reviews r WHERE r.parking_id = p.id) AS review_count"""


def summarize_booking_windows(bookings):
    hours = [0] * 24
    weekdays = [0] * 7
    months = [0] * 12
    sessions = 0
    occupied_booking_hours = 0

    for booking in bookings:
        start_value = booking["check_in_time"] or booking["start_time"]
        end_value = booking["check_out_time"] or booking["end_time"]
        try:
            start = datetime.fromisoformat(start_value).replace(tzinfo=None) if start_value else None
            end = datetime.fromisoformat(end_value).replace(tzinfo=None) if end_value else None
        except (TypeError, ValueError):
            app.logger.warning("Skipping booking %s with invalid analytics timestamps", booking["id"])
            continue

        if booking["status"] == "checked_in" and booking["check_in_time"]:
            end = datetime.now()
        if not start or not end or end <= start:
            continue

        sessions += 1
        hour_cursor = start.replace(minute=0, second=0, microsecond=0)
        while hour_cursor < end:
            hours[hour_cursor.hour] += 1
            weekdays[hour_cursor.weekday()] += 1
            months[hour_cursor.month - 1] += 1
            occupied_booking_hours += 1
            hour_cursor += timedelta(hours=1)

    return {
        "sessions": sessions,
        "occupied_booking_hours": occupied_booking_hours,
        "hours": [{"label": f"{hour:02d}:00", "count": count} for hour, count in enumerate(hours)],
        "weekdays": [
            {"label": label, "count": count}
            for label, count in zip(("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"), weekdays)
        ],
        "months": [
            {"label": label, "count": count}
            for label, count in zip(
                ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
                 "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
                months
            )
        ],
    }


@app.get("/api/parking")
def parking_list():
    with db() as conn:
        expire_pending_bookings(conn)
        rows = conn.execute(f"SELECT p.*, {RATING_COLUMNS} FROM parking p "
                            "WHERE p.status = 'approved' ORDER BY p.id DESC").fetchall()
        results = [{**dict(r), "available": count_free_slots(conn, r["id"])} for r in rows]
    return jsonify(results)


@app.get("/api/parking/map")
def parking_map_locations():
    with db() as conn:
        rows = conn.execute("""
            SELECT id, name, address, latitude, longitude, status
            FROM parking
            WHERE status IN ('approved', 'pending')
              AND latitude IS NOT NULL AND longitude IS NOT NULL
            ORDER BY id DESC
        """).fetchall()
    return jsonify([dict(row) for row in rows])


@app.get("/api/parking/analytics")
def public_parking_analytics():
    raw_parking_id = request.args.get("parking_id", "").strip()
    parking_id = None
    if raw_parking_id:
        try:
            parking_id = int(raw_parking_id)
        except ValueError:
            return fail("Parking location must be a valid ID.")

    with db() as conn:
        if parking_id is not None:
            approved_parking = conn.execute(
                "SELECT 1 FROM parking WHERE id = ? AND status = 'approved'",
                (parking_id,)
            ).fetchone()
            if not approved_parking:
                return fail("Parking location not found.", 404)

        query = """
            SELECT b.id, b.status, b.start_time, b.end_time,
                   b.check_in_time, b.check_out_time
            FROM bookings b
            JOIN parking p ON p.id = b.parking_id
            WHERE p.status = 'approved'
              AND b.status IN ('confirmed', 'checked_in', 'completed')
        """
        params = []
        if parking_id is not None:
            query += " AND b.parking_id = ?"
            params.append(parking_id)
        bookings = conn.execute(query, params).fetchall()
    return jsonify(summarize_booking_windows(bookings))


@app.get("/api/parking/<int:parking_id>")
def parking_detail(parking_id):
    with db() as conn:
        expire_pending_bookings(conn)
        row = conn.execute(f"SELECT p.*, {RATING_COLUMNS} FROM parking p "
                           "WHERE p.id = ? AND p.status = 'approved'", (parking_id,)).fetchone()
        if not row:
            return fail("Parking not found.", 404)
        reviews = conn.execute("""SELECT r.id, r.rating, r.comment, r.created_at, u.name
                                  FROM reviews r JOIN users u ON u.id = r.user_id
                                  WHERE r.parking_id = ? ORDER BY r.created_at DESC""",
                               (parking_id,)).fetchall()
        can_review = False
        own_review = None
        if session.get("role") == "driver":
            user_id = session["user_id"]
            can_review = conn.execute("""SELECT 1 FROM bookings
                                         WHERE user_id = ? AND parking_id = ?
                                           AND status IN ('confirmed', 'checked_in', 'completed')
                                         LIMIT 1""", (user_id, parking_id)).fetchone() is not None
            own_review_row = conn.execute(
                "SELECT rating, comment FROM reviews WHERE user_id = ? AND parking_id = ?",
                (user_id, parking_id)
            ).fetchone()
            own_review = dict(own_review_row) if own_review_row else None
        sample_reviews = (
            DEMO_REVIEW_EXAMPLES.get(row["name"], [])
            if row["owner_id"] is None else []
        )
        data = {**dict(row), "available": count_free_slots(conn, parking_id),
                "reviews": [dict(r) for r in reviews],
                "sample_reviews": sample_reviews,
                "can_review": can_review,
                "own_review": own_review}
    return jsonify(data)


@app.get("/api/parking/<int:parking_id>/slots")
def slot_inventory(parking_id):
    vehicle_type = request.args.get("vehicle_type", "car").lower()
    if vehicle_type not in ("car", "bike", "all"):
        return fail("Vehicle type must be car, bike, or all.")

    start_value, end_value = request.args.get("start_time"), request.args.get("end_time")
    if bool(start_value) != bool(end_value):
        return fail("Start and end time are both required.")
    if start_value:
        window, error = parse_booking_window({"start_time": start_value, "end_time": end_value})
        if error:
            return fail(error)
        start, end = window
    else:
        start = datetime.now().replace(second=0, microsecond=0)
        end = start + timedelta(hours=1)
    start_iso, end_iso = iso_minutes(start), iso_minutes(end)

    with db() as conn:
        expire_pending_bookings(conn)
        if not conn.execute("SELECT 1 FROM parking WHERE id = ? AND status = 'approved'",
                            (parking_id,)).fetchone():
            return fail("Parking not found.", 404)
        vehicle_filter = "" if vehicle_type == "all" else "AND ps.vehicle_type = :vt"
        params = {"start": start_iso, "end": end_iso, "pid": parking_id}
        if vehicle_type != "all":
            params["vt"] = vehicle_type
        rows = conn.execute(f"""
            SELECT ps.id, ps.floor, ps.section, ps.slot_number, ps.vehicle_type,
                ps.slot_type,
                CASE
                    WHEN ps.status IN ('maintenance', 'blocked') THEN 'unavailable'
                    WHEN ps.status = 'occupied' OR EXISTS (
                        SELECT 1 FROM bookings b WHERE b.slot_id = ps.id AND b.status = 'checked_in'
                        AND b.check_in_time IS NOT NULL AND b.check_in_time < :end) THEN 'occupied'
                    WHEN EXISTS (
                        SELECT 1 FROM bookings b WHERE b.slot_id = ps.id
                        AND b.status IN ('pending_payment', 'confirmed')
                        AND b.start_time < :end AND b.end_time > :start) THEN 'reserved'
                    ELSE 'available'
                END AS status
            FROM parking_slots ps
            WHERE ps.parking_id = :pid {vehicle_filter}
            ORDER BY ps.floor, ps.section, ps.id
        """, params).fetchall()
    return jsonify({"ok": True, "slots": [dict(r) for r in rows]})


# =========================================================
# BOOKINGS (driver)
# =========================================================
@app.post("/api/bookings")
@require_role("driver")
def create_booking():
    data = request.get_json(silent=True) or {}
    try:
        parking_id = int(data.get("parking_id"))
        hours = int(data.get("hours", 1))
    except (TypeError, ValueError):
        return fail("Invalid parking or duration.")
    if not 1 <= hours <= 24:
        return fail("Booking duration must be between 1 and 24 hours.")

    if data.get("start_time") and data.get("end_time"):
        window, error = parse_booking_window(data)
        if error:
            return fail(error)
        start, end = window
    else:
        start = datetime.now().replace(second=0, microsecond=0)
        end = start + timedelta(hours=hours)

    vehicle_type = str(data.get("vehicle_type", "car")).lower()
    if vehicle_type not in ("car", "bike"):
        return fail("Vehicle type must be car or bike.")
    ev_charging = data.get("ev_charging", False)
    if not isinstance(ev_charging, bool):
        return fail("EV charging selection must be true or false.")
    if ev_charging and vehicle_type != "car":
        return fail("EV charging bays are available for cars only.")

    slot_id = data.get("slot_id")
    if slot_id is not None:
        try:
            slot_id = int(slot_id)
        except (TypeError, ValueError):
            return fail("Invalid parking bay.")
        if slot_id < 1:
            return fail("Invalid parking bay.")

    start_iso, end_iso = iso_minutes(start), iso_minutes(end)
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")  # serialise bookings so a bay cannot be double-booked
        expire_pending_bookings(conn)
        parking = conn.execute("SELECT * FROM parking WHERE id = ? AND status = 'approved'",
                               (parking_id,)).fetchone()
        user = conn.execute("SELECT * FROM users WHERE id = ?", (session["user_id"],)).fetchone()
        if not parking or not user:
            return fail("Parking or driver account not found.", 404)
        if ev_charging and not parking["ev_charging"]:
            return fail("This parking area does not offer EV charging.", 409)
        vehicle = clean_vehicle(user["vehicle"])
        if not vehicle:
            return fail("Your account has no registered vehicle.")

        if conn.execute("""SELECT 1 FROM bookings WHERE user_id = ? AND vehicle = ? AND (
                               (status = 'checked_in' AND check_in_time IS NOT NULL
                                AND check_in_time < ?)
                               OR (status IN ('pending_payment', 'confirmed')
                                   AND start_time < ? AND end_time > ?)
                           ) LIMIT 1""",
                        (user["id"], vehicle, end_iso, end_iso, start_iso)).fetchone():
            return fail("This vehicle already has an overlapping active booking.", 409)

        query = f"""SELECT ps.* FROM parking_slots ps
                    WHERE ps.parking_id = ? AND ps.vehicle_type = ?
                    AND ps.status NOT IN ('maintenance', 'blocked', 'occupied')
                    AND NOT EXISTS (
                        SELECT 1 FROM bookings b WHERE b.slot_id = ps.id AND (
                            (b.status = 'checked_in' AND b.check_in_time IS NOT NULL
                             AND b.check_in_time < ?)
                            OR (b.status IN ('pending_payment', 'confirmed')
                                AND b.start_time < ? AND b.end_time > ?)
                        ))"""
        params = [parking_id, vehicle_type, end_iso, end_iso, start_iso]
        if ev_charging:
            query += " AND ps.slot_type = 'ev_charging'"
        if slot_id is not None:
            query += " AND ps.id = ?"
            params.append(slot_id)
        slot = conn.execute(query + " ORDER BY ps.id LIMIT 1", params).fetchone()
        if not slot:
            return fail("The selected bay is no longer available for this time window."
                        if slot_id is not None else
                        "No matching bay is available for this time window.", 409)

        rate = parking["ev_price"] if ev_charging else (
            parking["bike_price"] if vehicle_type == "bike" else parking["car_price"]
        )
        if slot["price_override"] is not None:
            rate = slot["price_override"]
        if not math.isfinite(float(rate)) or not 0 <= float(rate) < MAX_HOURLY_RATE:
            return fail("Parking rates must be between ₹0 and less than ₹12 per hour.")
        billed_hours = max(1, math.ceil((end - start).total_seconds() / 3600))
        amount = round(float(rate) * billed_hours, 2)
        access_code = secrets.token_urlsafe(32)
        expires_at = None
        created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        booking_id = conn.execute("""
            INSERT INTO bookings (user_id, parking_id, slot_id, vehicle, vehicle_type, ev_charging,
                floor, section, spot_number, hours, amount, hourly_rate, status, payment_status,
                start_time, end_time, expires_at, access_code, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'confirmed', 'pending', ?, ?, ?, ?, ?)""",
            (user["id"], parking_id, slot["id"], vehicle, vehicle_type, int(ev_charging),
             slot["floor"], slot["section"], slot["slot_number"], billed_hours, amount,
             float(rate), start_iso, end_iso, expires_at, access_code, created_at)).lastrowid

    return jsonify({"ok": True,
                    "message": "Booking confirmed. Scan the QR at arrival and exit; "
                               "the final charge is based on actual parking time.",
                    "booking": {"id": booking_id, "parking_id": parking_id, "parking_name": parking["name"],
                                "vehicle": vehicle, "vehicle_type": vehicle_type, "start_time": start_iso,
                                "ev_charging": ev_charging, "end_time": end_iso,
                                "hours": billed_hours, "amount": amount,
                                "estimated_amount": amount,
                                "status": "confirmed", "payment_status": "pending",
                                "floor": slot["floor"],
                                "section": slot["section"], "spot_number": slot["slot_number"],
                                "address": parking["address"], "map_url": parking["map_url"],
                                "entrance_name": parking["entrance_name"],
                                "entrance_instructions": parking["entrance_instructions"]}})


@app.get("/api/bookings")
@require_role("driver")
def list_bookings():
    with db() as conn:
        expire_pending_bookings(conn)
        rows = conn.execute("""
            SELECT b.id, b.parking_id, b.vehicle, b.vehicle_type, b.ev_charging,
                   b.floor, b.section, b.spot_number,
                   b.hours, b.amount, b.status, b.payment_status, b.start_time, b.end_time,
                   b.check_in_time, b.check_out_time, b.created_at,
                   CASE WHEN b.status IN ('confirmed', 'checked_in')
                        THEN b.access_code END AS access_code,
                   p.name AS parking_name, p.address, p.map_url, p.entrance_name,
                   p.entrance_instructions, p.levels, p.parking_layout
            FROM bookings b JOIN parking p ON p.id = b.parking_id
            WHERE b.user_id = ? ORDER BY b.created_at DESC, b.id DESC""", (session["user_id"],)).fetchall()
    return jsonify([dict(r) for r in rows])


def own_booking(conn, booking_id):
    return conn.execute("SELECT * FROM bookings WHERE id = ? AND user_id = ?",
                        (booking_id, session["user_id"])).fetchone()


@app.post("/api/bookings/<int:booking_id>/pay")
@require_role("driver")
def pay_booking(booking_id):
    """Simulated payment: confirms the booking. Replace with a real gateway in production."""
    with db() as conn:
        expire_pending_bookings(conn)
        booking = own_booking(conn, booking_id)
        if not booking:
            return fail("Booking not found.", 404)
        if booking["status"] == "confirmed" and booking["payment_status"] == "paid":
            return jsonify({"ok": True, "message": "Booking is already confirmed.", "booking_id": booking_id})
        if booking["status"] in ("confirmed", "checked_in") and booking["payment_status"] == "pending":
            return fail("The final charge is settled after the owner scans your exit.", 409)
        if booking["status"] == "expired":
            return fail("The payment window has expired.", 409)
        if booking["status"] != "pending_payment":
            return fail("This booking cannot be paid.", 409)
        conn.execute("UPDATE bookings SET status = 'confirmed', payment_status = 'paid' WHERE id = ?",
                     (booking_id,))
    return jsonify({"ok": True, "message": "Payment completed. Your booking pass is ready.",
                    "booking_id": booking_id})


@app.delete("/api/bookings/<int:booking_id>")
@require_role("driver")
def cancel_booking(booking_id):
    with db() as conn:
        booking = own_booking(conn, booking_id)
        if not booking:
            return fail("Booking not found.", 404)
        if booking["status"] not in ("pending_payment", "confirmed"):
            return fail("This booking can no longer be cancelled.", 409)
        conn.execute("UPDATE bookings SET status = 'cancelled' WHERE id = ?", (booking_id,))
    return jsonify({"ok": True, "message": "Booking cancelled and the bay has been released."})


@app.get("/api/bookings/<int:booking_id>/qr")
@require_role("driver")
def booking_qr(booking_id):
    with db() as conn:
        booking = own_booking(conn, booking_id)
    if not booking:
        return fail("Booking not found.", 404)
    if booking["status"] not in ("confirmed", "checked_in") or not booking["access_code"]:
        return fail("This booking has no active gate pass.", 409)

    base = os.environ.get("PARKNAV_PUBLIC_URL", "").strip().rstrip("/") or request.url_root.rstrip("/")
    image = qrcode.make(base + url_for("gate_page", access_code=booking["access_code"]))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    buffer.seek(0)
    response = send_file(buffer, mimetype="image/png", max_age=0)
    response.headers["Cache-Control"] = "private, no-store"
    return response


# =========================================================
# GATE (attendant scan)
# =========================================================
@app.get("/api/gate/<access_code>")
def gate_details(access_code):
    with db() as conn:
        booking = conn.execute("""
            SELECT b.id, b.vehicle, b.floor, b.section, b.spot_number, b.start_time, b.end_time,
                   b.status, p.name AS parking_name, p.address, p.owner_id AS parking_owner_id
            FROM bookings b JOIN parking p ON p.id = b.parking_id
            WHERE b.access_code = ?""", (access_code,)).fetchone()
    if not booking or booking["status"] not in ("confirmed", "checked_in", "completed"):
        return fail("This gate pass is invalid or no longer active.", 404)
    if booking["status"] == "completed":
        return jsonify({"ok": True, "booking": {"status": "completed"}})
    details = dict(booking)
    details["owner_can_scan"] = session.get("user_id") == booking["parking_owner_id"]
    details.pop("parking_owner_id")
    return jsonify({"ok": True, "booking": details})


def load_gate_booking(conn, access_code):
    return conn.execute("""
        SELECT b.*, p.owner_id AS parking_owner_id, p.name AS parking_name, p.address,
               p.car_price, p.bike_price, p.ev_price, ps.price_override
        FROM bookings b
        JOIN parking p ON p.id = b.parking_id
        LEFT JOIN parking_slots ps ON ps.id = b.slot_id
        WHERE b.access_code = ?
    """, (access_code,)).fetchone()


def process_booking_scan(conn, booking, action=None):
    if action is None:
        action = "entry" if booking["status"] == "confirmed" else (
            "exit" if booking["status"] == "checked_in" else ""
        )
    if action == "entry":
        if booking["status"] != "confirmed":
            return None, "This booking is not ready for entry.", 409
        now = datetime.now().replace(second=0, microsecond=0)
        try:
            start = datetime.fromisoformat(booking["start_time"])
            end = datetime.fromisoformat(booking["end_time"])
        except (TypeError, ValueError):
            return None, "This booking has invalid reservation times.", 409
        if now < start:
            return None, "Entry is not available before the reservation starts.", 409
        if now >= end:
            return None, "The reservation window has ended.", 409
        scanned_at = iso_minutes(now)
        conn.execute(
            "UPDATE bookings SET status = 'checked_in', check_in_time = ? WHERE id = ?",
            (scanned_at, booking["id"])
        )
        return {
            "ok": True,
            "status": "checked_in",
            "check_in_time": scanned_at,
            "message": "Session started. Scan the driver's QR again when they leave."
        }, None, 200

    if action != "exit" or booking["status"] != "checked_in":
        return None, "This booking is not currently checked in.", 409
    try:
        check_in = datetime.fromisoformat(booking["check_in_time"])
    except (TypeError, ValueError):
        return None, "This booking has no valid session start time.", 409

    now = datetime.now().replace(second=0, microsecond=0)
    elapsed_seconds = max(0, (now - check_in).total_seconds())
    billed_hours = max(1, math.ceil(elapsed_seconds / 3600))
    hourly_rate = booking["hourly_rate"]
    if hourly_rate is None:
        hourly_rate = (
            booking["ev_price"] if booking["ev_charging"]
            else booking["bike_price"] if booking["vehicle_type"] == "bike"
            else booking["car_price"]
        )
        if booking["price_override"] is not None:
            hourly_rate = booking["price_override"]
    hourly_rate = float(hourly_rate)
    if not math.isfinite(hourly_rate) or not 0 <= hourly_rate < MAX_HOURLY_RATE:
        return None, "The booking has an invalid hourly rate; contact the parking owner.", 409

    final_amount = round(hourly_rate * billed_hours, 2)
    simulated_settlement = booking["payment_status"] == "pending"
    if not simulated_settlement:
        final_amount = float(booking["amount"])
    conn.execute("""
        UPDATE bookings
        SET status = 'completed', check_out_time = ?, hours = ?, amount = ?,
            payment_status = CASE WHEN ? THEN 'paid' ELSE payment_status END
        WHERE id = ?
    """, (iso_minutes(now), billed_hours, final_amount, int(simulated_settlement), booking["id"]))
    elapsed_minutes = math.ceil(elapsed_seconds / 60)
    return {
        "ok": True,
        "status": "completed",
        "check_out_time": iso_minutes(now),
        "elapsed_minutes": elapsed_minutes,
        "billed_hours": billed_hours,
        "amount": final_amount,
        "payment_status": "paid" if simulated_settlement else booking["payment_status"],
        "settlement": "simulated" if simulated_settlement else "prepaid",
        "message": "Session ended. Final charge recorded using the simulated payment flow."
        if simulated_settlement else "Session ended. The existing prepaid amount remains applied."
    }, None, 200


@app.post("/api/owner/parking/<int:parking_id>/scan")
@require_role("owner")
def owner_scan_booking(parking_id):
    data = request.get_json(silent=True) or {}
    access_code = text(data, "access_code")
    if not access_code:
        return fail("Scan a valid ParkNav booking QR.")
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute(
            "SELECT 1 FROM parking WHERE id = ? AND owner_id = ?",
            (parking_id, session["user_id"])
        ).fetchone():
            return fail("Parking location not found.", 404)
        booking = load_gate_booking(conn, access_code)
        if not booking or booking["parking_id"] != parking_id or \
                booking["parking_owner_id"] != session["user_id"]:
            return fail("This QR is not a booking for your parking location.", 404)
        result, error, status = process_booking_scan(conn, booking)
        if error:
            return fail(error, status)
    return jsonify(result)


@app.post("/api/gate/<access_code>")
@require_role("owner")
def gate_scan(access_code):
    action = text(request.get_json(silent=True) or {}, "action").lower()
    if action not in ("entry", "exit"):
        return fail("Choose entry or exit.")
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        booking = load_gate_booking(conn, access_code)
        if not booking:
            return fail("This gate pass is invalid.", 404)
        if booking["parking_owner_id"] != session["user_id"]:
            return fail("This booking does not belong to your parking location.", 404)
        result, error, status = process_booking_scan(conn, booking, action)
        if error:
            return fail(error, status)
    return jsonify(result)


# =========================================================
# REVIEWS
# =========================================================
@app.post("/api/parking/<int:parking_id>/reviews")
@require_role("driver")
def add_review(parking_id):
    data = request.get_json(silent=True) or {}
    try:
        rating = int(data.get("rating"))
    except (TypeError, ValueError):
        return fail("Invalid rating.")
    if not 1 <= rating <= 5:
        return fail("Rating must be between 1 and 5.")
    comment = text(data, "comment")[:1000]

    with db() as conn:
        used = conn.execute("""SELECT 1 FROM bookings WHERE user_id = ? AND parking_id = ?
                               AND status IN ('confirmed', 'checked_in', 'completed') LIMIT 1""",
                            (session["user_id"], parking_id)).fetchone()
        if not used:
            return fail("You can review a parking only after a confirmed booking.", 403)
        conn.execute("""INSERT INTO reviews (user_id, parking_id, rating, comment) VALUES (?, ?, ?, ?)
                        ON CONFLICT(user_id, parking_id)
                        DO UPDATE SET rating = excluded.rating, comment = excluded.comment""",
                     (session["user_id"], parking_id, rating, comment))
    return jsonify({"ok": True, "message": "Review saved."})


# =========================================================
# OWNER
# =========================================================
def parse_owner_parking(data, include_capacity):
    """Validate the owner form. Returns (values, error)."""
    name, ptype, address = text(data, "name"), text(data, "type"), text(data, "address")
    if not (name and ptype and address):
        return None, "Parking name, type and address are required."
    lat, lng, error = parse_coordinates(data)
    if error:
        return None, error
    if include_capacity and lat is None:
        return None, "Enter GPS coordinates or use a Google Maps link that contains coordinates."
    ev_charging = data.get("ev_charging", False)
    if not isinstance(ev_charging, bool):
        return None, "EV charging availability must be true or false."
    try:
        car_price = float(data.get("car_price", 5))
        bike_price = float(data.get("bike_price", 3))
        ev_price = float(data.get("ev_price", 8))
        car_spaces = int(data.get("car_spaces", 0)) if include_capacity else 0
        bike_spaces = int(data.get("bike_spaces", 0)) if include_capacity else 0
        if "ev_spaces" in data:
            ev_spaces = int(data["ev_spaces"])
        elif include_capacity or not ev_charging:
            ev_spaces = 0
        else:
            ev_spaces = None
    except (TypeError, ValueError):
        return None, "Capacity and price fields must contain valid numbers."
    prices = (car_price, bike_price, ev_price)
    if not all(math.isfinite(price) and 0 <= price < MAX_HOURLY_RATE for price in prices):
        return None, "Each hourly rate must be between ₹0 and less than ₹12."
    if min(car_spaces, bike_spaces) < 0:
        return None, "Parking capacity cannot be negative."
    if ev_spaces is not None and ev_spaces < 0:
        return None, "EV charging bay count cannot be negative."
    if ev_charging and ev_spaces == 0:
        return None, "Add at least one EV charging bay when EV charging is available."
    if not ev_charging and ev_spaces:
        return None, "EV charging bays require EV charging availability."
    if include_capacity and ev_spaces is not None and ev_spaces > car_spaces:
        return None, "EV charging bay count cannot exceed car spaces."
    values = {
        "name": name, "type": ptype, "address": address, "contact": text(data, "contact"),
        "car_spaces": car_spaces, "bike_spaces": bike_spaces,
        "car_price": car_price, "bike_price": bike_price, "ev_price": ev_price,
        "ev_charging": int(ev_charging),
        "map_url": text(data, "map_url"), "latitude": lat, "longitude": lng,
        "image_url": text(data, "image_url"), "features": text(data, "features"),
        "entrance_name": text(data, "entrance_name"),
        "entrance_instructions": text(data, "entrance_instructions"),
        "levels": text(data, "levels"), "parking_layout": text(data, "parking_layout"),
    }
    if ev_spaces is not None:
        values["ev_spaces"] = ev_spaces
    return values, None


@app.post("/api/owner/parking")
@require_role("owner")
def owner_add_parking():
    values, error = parse_owner_parking(request.get_json(silent=True) or {}, include_capacity=True)
    if error:
        return fail(error)
    columns = ", ".join(values)
    marks = ", ".join(f":{k}" for k in values)
    created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with db() as conn:
        pid = conn.execute(f"INSERT INTO parking ({columns}, status, owner_id, created_at) "
                           f"VALUES ({marks}, 'pending', :owner_id, :created_at)",
                           {**values, "owner_id": session["user_id"],
                            "created_at": created_at}).lastrowid
        ensure_parking_slots(conn, pid, values["car_spaces"], values["bike_spaces"])
        sync_ev_charging_slots(conn, pid, values["ev_spaces"], values["ev_charging"])
    return jsonify({"ok": True, "message": "Parking submitted for verification."})


@app.put("/api/owner/parking/<int:parking_id>")
@require_role("owner")
def owner_update_parking(parking_id):
    values, error = parse_owner_parking(request.get_json(silent=True) or {}, include_capacity=False)
    if error:
        return fail(error)
    values.pop("car_spaces"), values.pop("bike_spaces")  # bay counts are fixed after creation
    assignments = ", ".join(f"{k} = :{k}" for k in values)
    with db() as conn:
        existing = conn.execute(
            "SELECT car_spaces, ev_spaces FROM parking WHERE id = ? AND owner_id = ?",
            (parking_id, session["user_id"])
        ).fetchone()
        if not existing:
            return fail("Parking location not found.", 404)
        ev_spaces = values.get("ev_spaces", existing["ev_spaces"])
        if ev_spaces > existing["car_spaces"]:
            return fail("EV charging bay count cannot exceed car spaces.")
        if values["ev_charging"] and ev_spaces < 1:
            return fail("Add at least one EV charging bay when EV charging is available.")
        cursor = conn.execute(f"UPDATE parking SET {assignments} WHERE id = :pid AND owner_id = :owner_id",
                              {**values, "pid": parking_id, "owner_id": session["user_id"]})
        if cursor.rowcount == 0:
            return fail("Parking location not found.", 404)
        sync_ev_charging_slots(conn, parking_id, ev_spaces, values["ev_charging"])
    return jsonify({"ok": True, "message": "Parking details updated."})


@app.get("/api/owner/parking")
@require_role("owner")
def owner_parking_list():
    now = iso_minutes(datetime.now())
    with db() as conn:
        expire_pending_bookings(conn)
        rows = conn.execute("SELECT * FROM parking WHERE owner_id = ? ORDER BY created_at DESC, id DESC",
                            (session["user_id"],)).fetchall()
        results = []
        for row in rows:
            active = conn.execute("""SELECT COUNT(*) FROM bookings WHERE parking_id = ?
                                     AND (status = 'checked_in'
                                          OR (status = 'confirmed'
                                              AND start_time <= ? AND end_time > ?))""",
                                  (row["id"], now, now)).fetchone()[0]
            results.append({**dict(row),
                            "total_slots": int(row["car_spaces"] or 0) + int(row["bike_spaces"] or 0),
                            "available_slots": count_free_slots(conn, row["id"]),
                            "active_bookings": active})
    return jsonify(results)


@app.get("/api/owner/analytics")
@require_role("owner")
def owner_parking_analytics():
    raw_parking_id = request.args.get("parking_id", "").strip()
    parking_id = None
    if raw_parking_id:
        try:
            parking_id = int(raw_parking_id)
        except ValueError:
            return fail("Parking location must be a valid ID.")

    with db() as conn:
        if parking_id is not None:
            owns_parking = conn.execute(
                "SELECT 1 FROM parking WHERE id = ? AND owner_id = ?",
                (parking_id, session["user_id"])
            ).fetchone()
            if not owns_parking:
                return fail("Parking location not found.", 404)

        query = """
            SELECT b.id, b.status, b.start_time, b.end_time,
                   b.check_in_time, b.check_out_time
            FROM bookings b
            JOIN parking p ON p.id = b.parking_id
            WHERE p.owner_id = ?
              AND b.status IN ('confirmed', 'checked_in', 'completed')
        """
        params = [session["user_id"]]
        if parking_id is not None:
            query += " AND b.parking_id = ?"
            params.append(parking_id)
        bookings = conn.execute(query, params).fetchall()

    return jsonify(summarize_booking_windows(bookings))


# =========================================================
# RUN
# =========================================================
init_db()  # also runs when Gunicorn imports this module

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5050)), debug=False)
