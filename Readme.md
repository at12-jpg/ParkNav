# ParkNav

Python + HTML/CSS/JavaScript desktop application.

## Technology

- Python
- Flask
- SQLite
- HTML
- CSS
- JavaScript
- pywebview
- PyInstaller

## Project Structure

Smart-Parking-Python-App/

    app.py
    desktop.py
    requirements.txt
    run_app.bat
    build_exe.bat
    Dockerfile
    compose.yaml
    README.md

    templates/
        index.html

    static/
        style.css
        app.js


## Run the application

Install Python 3.11 or newer.

Then double-click:

run_app.bat

The application will open in a desktop window.

## Container deployment

The included Docker Compose setup runs ParkNav with Gunicorn and stores SQLite
data in a persistent Docker volume. It is intended for a single app instance.
For public access, place it behind an HTTPS reverse proxy; the app marks session
cookies secure in production.

In PowerShell, create a secret once and keep it in a secure place:

    $env:SMART_PARKING_SECRET = (python -c "import secrets; print(secrets.token_urlsafe(48))")
    docker compose up --build -d

Open `http://127.0.0.1:5050` for local testing. Keep using the same secret when
restarting the container so existing login sessions remain valid. User
registrations and parking submissions are saved when their forms are submitted.
Owner submissions remain pending verification and are not shown in public
parking search until approved.

To enable password-reset email, configure `SMTP_HOST`, `SMTP_PORT`,
`SMTP_USERNAME`, `SMTP_PASSWORD`, and `SMTP_FROM_EMAIL` in the deployment
environment. SMTP uses STARTTLS by default; set `SMTP_USE_SSL=true` for an
SMTP-over-SSL provider such as one using port 465. Never commit mail passwords
or provider app-passwords to source control. Password reset codes expire after
10 minutes, can be attempted at most five times, and are stored only as hashes.
Without SMTP settings, the app reports that reset email is unavailable and
does not pretend a code was sent.

## Booking QR gate pass

Confirmed bookings show a QR code. From an approved location card in the owner
dashboard, the owner scans it on arrival to start the session and scans the same
QR at departure to stop it. The final amount uses the saved hourly rate, rounds
up to each started hour, and has a one-hour minimum. Booking is not charged
upfront; the exit scan records a simulated settlement because this prototype
does not connect to a real payment gateway or gate hardware. Camera QR scanning
uses the browser's Barcode Detection API where available; owners can paste the
QR link or access code as a fallback.

The desktop app listens only on this computer by default. To scan the QR from a
phone on the same trusted Wi-Fi, set `PARKNAV_HOST=0.0.0.0` and
`PARKNAV_PUBLIC_URL=http://<this-computer-lan-ip>:5050` before starting
`run_app.bat`, and allow the app through the private-network firewall if asked.
For a deployed site, set `PARKNAV_PUBLIC_URL` to its HTTPS base URL.

For a Render web service using the Dockerfile, the container binds Gunicorn to
Render's `PORT` environment variable (falling back to 5050 for local use). For a
Render Python service, use `pip install -r requirements.txt` as the build
command and `gunicorn --bind 0.0.0.0:$PORT --workers 1 --threads 4 app:app` as
the start command. Set `APP_ENV=production` and `SMART_PARKING_SECRET` in the
service environment.

The Docker volume preserves data when the container is replaced, but it is not
a backup. Back up the volume regularly. For multiple app instances or larger
production workloads, migrate to a managed PostgreSQL database before scaling.

## Development Data

Development mode seeds public sample parking locations for browsing. Demo
accounts and demo bookings are not created. Some built-in sample locations show
clearly labeled illustrative reviews; they are not customer submissions and do
not affect verified ratings. Register a Car owner or Parking owner account
through the app.

Drivers can enable **Find parking near me** to show their live location and
nearby registered parking on the map. The browser uses the live coordinates
locally; ParkNav does not send or save the driver's location. Parking owners
must provide the lot's latitude and longitude in decimal degrees, either
directly or in a Google Maps URL, for it to appear on the map. New locations
appear as pending approval; only approved locations can be booked. Distances
are straight-line estimates; use the
directions link for a driving route.

Drivers with a confirmed booking at a location can submit or update one review
for it. Drivers can view aggregated booking-demand charts for approved lots;
owners see the same patterns scoped to their own locations, alongside a private
map of their portfolio. These charts group occupied booking hours by hour of
day, weekday, and month, use actual check-in/out when available, and do not
include driver details or synthetic booking activity.

The password-reset flow sends a six-digit code, not a clickable link. To receive
the code, configure the SMTP environment variables described above before
starting the app. Do not put SMTP passwords or provider app-passwords in source
files.


## Features

- Car owner registration
- Car owner login
- Vehicle registration number
- Basic vehicle-number format validation
- Parking owner registration
- Parking area details
- Google Maps URL
- Parking verification status
- Parking search
- Consent-based live driver location and nearest-parking sorting
- Parking details and reserve flows open in dedicated tabs
- Parking filtering
- Parking sorting
- Parking details
- Parking availability
- Per-location car, bike, and optional EV charging rates below ₹12 per hour
- Interactive floor and section bay map with time-window availability
- Bay map distinguishes car, bike, and owner-designated EV charging spaces
- Driver selection of a specific bay before booking
- Parking pricing
- Booking
- Booking history
- Reviews
- Booking-verified driver reviews and labeled sample review examples
- Aggregated parking-demand charts for drivers and owners
- Owner parking submission
- Parking owner portfolio dashboard
- Owner-only location map and booking-demand insights
- Live nearby parking map
- SQLite database
- Desktop application window


## Build Windows EXE

Run:

build_exe.bat

The executable will be created at:

dist\SmartParking\SmartParking.exe


## Important Production Note

The government verification field in this version is a workflow placeholder.

It does not connect to an actual government database.

For a production system, connect the driver verification system to an authorized vehicle/KYC provider.

The production system should also include:

- HTTPS
- Secure session cookies
- PostgreSQL/MySQL
- CAPTCHA
- Rate limiting
- Bot detection
- Secure document storage
- Admin verification
- Payment gateway
- Audit logging
- Official vehicle verification
- Identity verification
- File validation
- Malware scanning
- Production authentication