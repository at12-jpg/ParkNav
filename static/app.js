/* =========================================================
   PARKNAV - FRONTEND APPLICATION
   Smart parking, simple navigation.
   ========================================================= */

"use strict";

/* =========================================================
   GLOBAL STATE
   ========================================================= */

let currentUser = null;
let currentParking = null;
let currentView = "driverView";
let parkingData = [];
let myBookings = [];
let ownerParking = [];
let driverProfileCollapsed = false;
let parkingSlots = [];
let selectedParkingSlotId = null;
let activeParkingSection = null;
let parkingSlotsRequestId = 0;
let driverLocation = null;
let locationWatchId = null;
let locationWatchGeneration = 0;
let parkingMapLocations = [];
let driverMap = null;
let driverMapMarkers = null;
let parkingMapLoadGeneration = 0;
let driverMapHasCenteredOnLocation = false;
let ownerPortfolioMap = null;
let ownerPortfolioMarkers = null;
let ownerAnalyticsRequestId = 0;
let driverAnalyticsRequestId = 0;
let ownerQrScanParkingId = null;
let ownerQrCameraStream = null;
let ownerQrDetector = null;
let ownerQrScanTimer = null;
let ownerQrHasDetection = false;
let ownerQrMissingSince = null;


/* =========================================================
   HELPERS
   ========================================================= */

function $(id) {
    return document.getElementById(id);
}

function showMessage(element, message, type = "info") {
    if (!element) return;

    element.textContent = message;
    element.className = `message ${type}`;
    element.style.display = "block";
}

function hideMessage(element) {
    if (!element) return;

    element.textContent = "";
    element.style.display = "none";
}

function escapeHTML(value) {
    return String(value ?? "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#039;");
}

function formatCurrency(value) {
    const amount = Number(value || 0);

    return new Intl.NumberFormat("en-IN", {
        style: "currency",
        currency: "INR",
        maximumFractionDigits: 2
    }).format(amount);
}

function getParkingPrice(parking) {
    if ($("driverCharging")?.value === "yes") {
        return parking.ev_price ?? 8;
    }

    const vehicleType = $("driverType") && $("driverType").value === "bike"
        ? "bike"
        : "car";

    return parking[`${vehicleType}_price`] ??
        parking.price_per_hour ??
        parking.price ??
        0;
}

function formatDate(value) {
    if (!value) return "-";

    const date = new Date(value);

    if (Number.isNaN(date.getTime())) {
        return value;
    }

    return date.toLocaleString("en-IN", {
        dateStyle: "medium",
        timeStyle: "short"
    });
}

function normalizeVehicle(value) {
    return String(value || "")
        .trim()
        .toUpperCase()
        .replace(/\s+/g, "");
}

function vehicleIsValid(value) {
    const vehicle = normalizeVehicle(value);

    /*
     * Supports common Indian registration formats such as:
     * MH12AB1234
     * DL01CA1234
     * KA01A1234
     * TN38AB1234
     */
    return /^[A-Z]{2}[0-9]{1,2}[A-Z]{1,3}[0-9]{3,4}$/.test(vehicle);
}

function debounce(fn, delay = 300) {
    let timer;

    return function (...args) {
        clearTimeout(timer);

        timer = setTimeout(() => {
            fn.apply(this, args);
        }, delay);
    };
}


/* =========================================================
   API HELPER
   ========================================================= */

async function api(url, options = {}) {
    try {
        const response = await fetch(url, {
            credentials: "same-origin",
            ...options,
            headers: {
                "Content-Type": "application/json",
                ...(options.headers || {})
            }
        });

        let data = {};

        try {
            data = await response.json();
        } catch (error) {
            const contentType = response.headers.get("content-type") || "unknown content type";
            const responseKind = contentType.includes("text/html")
                ? "an HTML page"
                : "a non-JSON response";

            console.error("API endpoint returned a non-JSON response.", {
                url,
                status: response.status,
                contentType
            });

            data = {
                ok: false,
                message: `Server returned ${responseKind} (HTTP ${response.status}) instead of JSON. Check the Render deployment and server logs.`
            };
        }

        return {
            response,
            data
        };

    } catch (error) {
        console.error("API request failed:", error);

        return {
            response: {
                ok: false,
                status: 0
            },
            data: {
                ok: false,
                message: "Unable to connect to ParkNav server."
            }
        };
    }
}


/* =========================================================
   VIEW MANAGEMENT
   ========================================================= */

function hideAllViews() {
    document.querySelectorAll(".view").forEach(view => {
        view.classList.remove("active");
        view.style.display = "none";
    });
}

function showView(viewId) {
    if (viewId !== "ownerView" && ownerQrCameraStream) {
        stopOwnerQrCamera();
    }

    hideAllViews();

    const view = $(viewId);

    if (!view) {
        console.warn(`View not found: ${viewId}`);
        return;
    }

    view.classList.remove("hidden");
    view.classList.add("active");
    view.style.display = "block";

    currentView = viewId;
    document.querySelectorAll(".nav-btn[data-view]").forEach(button => {
        button.classList.toggle("active", button.dataset.view === viewId);
    });

    window.scrollTo({
        top: 0,
        behavior: "smooth"
    });

    if (viewId === "driverView") {
        loadBookings();
        loadParking();
        loadParkingMap();
        renderDriverProfile();
    }

    if (viewId === "ownerView") {
        loadOwnerParking();
    }
}


/* =========================================================
   AUTH UI
   ========================================================= */

function updateAuthButton() {
    const authButton = $("authButton");
    const logoutButton = $("logoutButton");

    if (!authButton) return;

    if (currentUser) {
        authButton.textContent = currentUser.name
            ? `Hi, ${currentUser.name}`
            : "Account";

        authButton.classList.add("logged-in");
    } else {
        authButton.textContent = "Login / Register";
        authButton.classList.remove("logged-in");
    }

    if (logoutButton) {
        logoutButton.classList.toggle("hidden", !currentUser);
    }

    const ownerNav = $("ownerNav");

    if (ownerNav) {
        ownerNav.style.display =
            currentUser && currentUser.role === "owner"
                ? ""
                : "none";
    }

    const driverNav = $("driverNav");

    if (driverNav) {
        driverNav.style.display =
            currentUser && currentUser.role === "driver"
                ? ""
                : "none";
    }
}

function openAuth() {
    const authModal = $("authModal");

    if (!authModal) return;

    authModal.classList.remove("hidden");
    authModal.classList.add("open");
    authModal.style.display = "grid";

    showLoginForm();
}

function closeAuth() {
    const authModal = $("authModal");

    if (!authModal) return;

    authModal.classList.remove("open");
    authModal.classList.add("hidden");
    authModal.style.display = "none";

    const message = $("authMessage");

    if (message) {
        hideMessage(message);
    }
}

function showLoginForm() {
    const loginForm = $("loginForm");
    const registerForm = $("registerForm");
    const recoveryLink = $("authRecoveryLink");

    if (loginForm) {
        loginForm.classList.remove("hidden");
        loginForm.style.display = "grid";
    }

    if (registerForm) {
        registerForm.classList.add("hidden");
        registerForm.style.display = "none";
    }

    if (recoveryLink) {
        recoveryLink.classList.remove("hidden");
    }

    [
        $("passwordResetRequestForm"),
        $("passwordResetConfirmForm")
    ].forEach(form => {
        if (!form) return;
        form.classList.add("hidden");
        form.style.display = "none";
    });

    const loginTab = $("loginTab");
    const registerTab = $("registerTab");

    if (loginTab) {
        loginTab.classList.add("active");
    }

    if (registerTab) {
        registerTab.classList.remove("active");
    }

    hideMessage($("authMessage"));
}

function showRegisterForm() {
    const loginForm = $("loginForm");
    const registerForm = $("registerForm");
    const recoveryLink = $("authRecoveryLink");

    if (loginForm) {
        loginForm.classList.add("hidden");
        loginForm.style.display = "none";
    }

    if (registerForm) {
        registerForm.classList.remove("hidden");
        registerForm.style.display = "grid";
    }

    if (recoveryLink) {
        recoveryLink.classList.remove("hidden");
    }

    [
        $("passwordResetRequestForm"),
        $("passwordResetConfirmForm")
    ].forEach(form => {
        if (!form) return;
        form.classList.add("hidden");
        form.style.display = "none";
    });

    const loginTab = $("loginTab");
    const registerTab = $("registerTab");

    if (loginTab) {
        loginTab.classList.remove("active");
    }

    if (registerTab) {
        registerTab.classList.add("active");
    }

    hideMessage($("authMessage"));
}

function showPasswordResetRequestForm() {
    const recoveryLink = $("authRecoveryLink");

    if (recoveryLink) {
        recoveryLink.classList.add("hidden");
    }

    [
        $("loginForm"),
        $("registerForm"),
        $("passwordResetConfirmForm")
    ].forEach(form => {
        if (!form) return;
        form.classList.add("hidden");
        form.style.display = "none";
    });

    const form = $("passwordResetRequestForm");

    if (form) {
        form.classList.remove("hidden");
        form.style.display = "grid";
    }

    hideMessage($("authMessage"));
}

function showPasswordResetConfirmForm(email) {
    const recoveryLink = $("authRecoveryLink");

    if (recoveryLink) {
        recoveryLink.classList.add("hidden");
    }

    [
        $("loginForm"),
        $("registerForm"),
        $("passwordResetRequestForm")
    ].forEach(form => {
        if (!form) return;
        form.classList.add("hidden");
        form.style.display = "none";
    });

    const emailInput = $("resetConfirmEmail");

    if (emailInput) {
        emailInput.value = email;
    }

    const form = $("passwordResetConfirmForm");

    if (form) {
        form.classList.remove("hidden");
        form.style.display = "grid";
    }

    hideMessage($("authMessage"));
}


/* =========================================================
   CURRENT USER
   ========================================================= */

async function loadCurrentUser() {
    const result = await api("/api/me");

    if (result.response.ok && result.data.user) {
        currentUser = result.data.user;
    } else {
        currentUser = null;
    }

    updateAuthButton();

    return currentUser;
}


function renderDriverProfile() {
    const form = $("driverProfileForm");
    const editButton = $("editDriverProfile");
    const signedOut = $("driverProfileSignedOut");
    const verificationPanel = $("driverVerificationPanel");
    const verificationButton = $("requestDriverVerification");
    const isDriver = currentUser && currentUser.role === "driver";

    if (!form || !editButton || !signedOut || !verificationPanel || !verificationButton) return;

    form.classList.toggle("hidden", !isDriver || driverProfileCollapsed);
    editButton.classList.toggle("hidden", !isDriver || !driverProfileCollapsed);
    signedOut.classList.toggle("hidden", Boolean(isDriver));
    verificationPanel.classList.toggle("hidden", !isDriver);

    if (!isDriver) {
        verificationButton.classList.add("hidden");
        return;
    }

    $("profileName").value = currentUser.name || "";
    $("profileEmail").value = currentUser.email || "";
    $("profilePhone").value = currentUser.phone || "";
    $("profileVehicle").value = currentUser.vehicle || "";

    const status = currentUser.gov_verification_status ||
        (currentUser.gov_verified ? "verified" : "not_submitted");
    const statusText = {
        not_submitted: "Not submitted",
        pending: "Request recorded — no reviewer is configured",
        verified: "Marked verified"
    };
    $("driverVerificationStatus").textContent =
        statusText[status] || "Not submitted";
    verificationButton.classList.toggle("hidden", status !== "not_submitted");
}


function setupDriverProfile() {
    const form = $("driverProfileForm");
    const editButton = $("editDriverProfile");
    const verificationButton = $("requestDriverVerification");
    const message = $("driverProfileMessage");

    if (editButton) {
        editButton.addEventListener("click", () => {
            driverProfileCollapsed = false;
            hideMessage(message);
            renderDriverProfile();
        });
    }

    if (form) {
        form.addEventListener("submit", async event => {
            event.preventDefault();
            hideMessage(message);

            const result = await api("/api/me", {
                method: "PUT",
                body: JSON.stringify({
                    name: $("profileName").value.trim(),
                    phone: $("profilePhone").value.trim(),
                    vehicle: normalizeVehicle($("profileVehicle").value)
                })
            });

            if (!result.response.ok) {
                showMessage(
                    message,
                    result.data.message || "Unable to save driver details.",
                    "error"
                );
                return;
            }

            currentUser = { ...currentUser, ...result.data.user };
            driverProfileCollapsed = true;
            renderDriverProfile();
            showMessage(message, "Driver details saved successfully.", "success");
        });
    }

    if (verificationButton) {
        verificationButton.addEventListener("click", async () => {
            hideMessage(message);
            const result = await api("/api/me/verification-request", {
                method: "POST",
                body: JSON.stringify({})
            });

            if (!result.response.ok) {
                showMessage(
                    message,
                    result.data.message || "Unable to submit verification request.",
                    "error"
                );
                return;
            }

            currentUser.gov_verification_status = result.data.status;
            currentUser.gov_verified = result.data.status === "verified" ? 1 : 0;
            renderDriverProfile();
            showMessage(message, result.data.message, "success");
        });
    }
}


/* =========================================================
   LOGOUT
   ========================================================= */

async function logout() {
    stopNearbyLocationTracking();

    const result = await api("/api/logout", {
        method: "POST"
    });

    if (!result.response.ok) {
        console.error("Logout request failed:", result.data);
        alert(result.data.message || "Unable to log out. Please try again.");
        return;
    }

    currentUser = null;
    myBookings = [];
    driverProfileCollapsed = false;

    updateAuthButton();

    showView("driverView");
}


/* =========================================================
   REGISTRATION
   ========================================================= */

function setupRegistrationRole() {
    const roleSelect = $("registerRole");

    if (!roleSelect) return;

    const updateVehicleVisibility = () => {
        const vehicleGroup = $("vehicleField");

        if (!vehicleGroup) return;

        if (roleSelect.value === "driver") {
            vehicleGroup.classList.remove("hidden");
            vehicleGroup.style.display = "";
        } else {
            vehicleGroup.classList.add("hidden");
            vehicleGroup.style.display = "none";
        }
    };

    roleSelect.addEventListener("change", updateVehicleVisibility);

    updateVehicleVisibility();
}


/* =========================================================
   REGISTER
   ========================================================= */

function setupRegistration() {
    const registerForm = $("registerForm");

    if (!registerForm) {
        console.warn("registerForm not found.");
        return;
    }

    registerForm.addEventListener("submit", async event => {
        event.preventDefault();

        /*
         * Prevent accidental double submissions.
         */
        if (registerForm.dataset.submitting === "true") {
            return;
        }

        registerForm.dataset.submitting = "true";

        const submitButton =
            registerForm.querySelector('button[type="submit"]');

        if (submitButton) {
            submitButton.disabled = true;

            submitButton.dataset.originalText =
                submitButton.textContent;

            submitButton.textContent = "Creating account...";
        }

        try {
            const role = $("registerRole")
                ? $("registerRole").value
                : "driver";

            const name = $("registerName")
                ? $("registerName").value.trim()
                : "";

            const email = $("registerEmail")
                ? $("registerEmail").value.trim().toLowerCase()
                : "";

            const password = $("registerPassword")
                ? $("registerPassword").value
                : "";

            const vehicle =
                role === "driver" && $("registerVehicle")
                    ? normalizeVehicle($("registerVehicle").value)
                    : "";

            const messageElement = $("authMessage");

            hideMessage(messageElement);

            if (!name) {
                showMessage(
                    messageElement,
                    "Please enter your name.",
                    "error"
                );
                return;
            }

            if (!email) {
                showMessage(
                    messageElement,
                    "Please enter your email address.",
                    "error"
                );
                return;
            }

            /*
             * Basic email validation.
             */
            const emailPattern =
                /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

            if (!emailPattern.test(email)) {
                showMessage(
                    messageElement,
                    "Please enter a valid email address.",
                    "error"
                );
                return;
            }

            if (password.length < 6) {
                showMessage(
                    messageElement,
                    "Password must contain at least 6 characters.",
                    "error"
                );
                return;
            }

            if (
                role !== "driver" &&
                role !== "owner"
            ) {
                showMessage(
                    messageElement,
                    "Please select a valid account type.",
                    "error"
                );
                return;
            }

            if (role === "driver") {
                if (!vehicle) {
                    showMessage(
                        messageElement,
                        "Vehicle registration number is required.",
                        "error"
                    );
                    return;
                }

                if (!vehicleIsValid(vehicle)) {
                    showMessage(
                        messageElement,
                        "Enter a valid Indian vehicle registration number.",
                        "error"
                    );
                    return;
                }
            }

            const payload = {
                name,
                email,
                password,
                role,
                vehicle
            };

            console.log(
                "ParkNav registration request:",
                {
                    name,
                    email,
                    role,
                    vehicle
                }
            );

            const result = await api("/api/register", {
                method: "POST",
                body: JSON.stringify(payload)
            });

            console.log(
                "ParkNav registration response:",
                result.response.status,
                result.data
            );

            if (!result.response.ok) {
                showMessage(
                    messageElement,
                    result.data.message ||
                    "Registration failed. Please try again.",
                    "error"
                );

                return;
            }

            if (!result.data.user) {
                showMessage(
                    messageElement,
                    "Account was created, but ParkNav did not return the user session.",
                    "error"
                );

                return;
            }

            currentUser = result.data.user;

            updateAuthButton();

            closeAuth();

            alert("Account created successfully.");

            if (currentUser.role === "owner") {
                showView("ownerView");
                await loadOwnerParking();
            } else {
                showView("driverView");
                await loadBookings();
            }

        } catch (error) {
            console.error("Registration error:", error);

            showMessage(
                $("authMessage"),
                "Something went wrong while creating your account. Please try again.",
                "error"
            );

        } finally {
            registerForm.dataset.submitting = "false";

            if (submitButton) {
                submitButton.disabled = false;

                submitButton.textContent =
                    submitButton.dataset.originalText ||
                    "Create account";
            }
        }
    });
}


/* =========================================================
   LOGIN
   ========================================================= */

function setupLogin() {
    const loginForm = $("loginForm");

    if (!loginForm) {
        console.warn("loginForm not found.");
        return;
    }

    loginForm.addEventListener("submit", async event => {
        event.preventDefault();

        if (loginForm.dataset.submitting === "true") {
            return;
        }

        loginForm.dataset.submitting = "true";

        const submitButton =
            loginForm.querySelector('button[type="submit"]');

        if (submitButton) {
            submitButton.disabled = true;

            submitButton.dataset.originalText =
                submitButton.textContent;

            submitButton.textContent = "Signing in...";
        }

        try {
            const email = $("loginEmail")
                ? $("loginEmail").value.trim().toLowerCase()
                : "";

            const password = $("loginPassword")
                ? $("loginPassword").value
                : "";

            const messageElement = $("authMessage");

            hideMessage(messageElement);

            if (!email || !password) {
                showMessage(
                    messageElement,
                    "Please enter your email and password.",
                    "error"
                );
                return;
            }

            const result = await api("/api/login", {
                method: "POST",
                body: JSON.stringify({
                    email,
                    password
                })
            });

            if (!result.response.ok) {
                showMessage(
                    messageElement,
                    result.data.message ||
                    "Login failed. Please check your credentials.",
                    "error"
                );

                return;
            }

            if (!result.data.user) {
                showMessage(
                    messageElement,
                    "Login succeeded, but no user session was returned.",
                    "error"
                );

                return;
            }

            currentUser = result.data.user;

            updateAuthButton();

            closeAuth();

            if (currentUser.role === "owner") {
                showView("ownerView");
                await loadOwnerParking();
            } else {
                showView("driverView");
                await loadBookings();
            }

        } catch (error) {
            console.error("Login error:", error);

            showMessage(
                $("authMessage"),
                "Unable to sign in right now. Please try again.",
                "error"
            );

        } finally {
            loginForm.dataset.submitting = "false";

            if (submitButton) {
                submitButton.disabled = false;

                submitButton.textContent =
                    submitButton.dataset.originalText ||
                    "Login";
            }
        }
    });
}


/* =========================================================
   PASSWORD RESET
   ========================================================= */

function setupPasswordReset() {
    const forgotButton = $("forgotPasswordButton");
    const requestForm = $("passwordResetRequestForm");
    const confirmForm = $("passwordResetConfirmForm");

    if (forgotButton) {
        forgotButton.addEventListener("click", () => {
            const loginEmail = $("loginEmail");
            const registerEmail = $("registerEmail");
            const resetEmail = $("resetEmail");

            if (resetEmail) {
                resetEmail.value = (
                    loginEmail && loginEmail.value.trim()
                        ? loginEmail.value
                        : registerEmail
                            ? registerEmail.value
                            : ""
                ).trim();
            }

            showPasswordResetRequestForm();
        });
    }

    if (requestForm) {
        requestForm.addEventListener("submit", async event => {
            event.preventDefault();

            const email = $("resetEmail")
                ? $("resetEmail").value.trim().toLowerCase()
                : "";
            const messageElement = $("authMessage");

            if (!email) {
                showMessage(messageElement, "Enter your email address.", "error");
                return;
            }

            const submitButton = requestForm.querySelector('button[type="submit"]');

            if (submitButton) submitButton.disabled = true;

            const result = await api("/api/password-reset/request", {
                method: "POST",
                body: JSON.stringify({ email })
            });

            if (!result.response.ok) {
                showMessage(
                    messageElement,
                    result.data.message || "Unable to send a reset code.",
                    "error"
                );
            } else {
                showPasswordResetConfirmForm(email);
                showMessage(
                    messageElement,
                    "If an account exists for that email, a reset code has been sent.",
                    "success"
                );
            }

            if (submitButton) submitButton.disabled = false;
        });
    }

    if (confirmForm) {
        confirmForm.addEventListener("submit", async event => {
            event.preventDefault();

            const email = $("resetConfirmEmail")
                ? $("resetConfirmEmail").value.trim().toLowerCase()
                : "";
            const otp = $("resetOtp")
                ? $("resetOtp").value.trim()
                : "";
            const newPassword = $("resetNewPassword")
                ? $("resetNewPassword").value
                : "";
            const messageElement = $("authMessage");

            if (!/^\d{6}$/.test(otp)) {
                showMessage(messageElement, "Enter the 6-digit reset code.", "error");
                return;
            }

            if (newPassword.length < 6) {
                showMessage(
                    messageElement,
                    "Password must contain at least 6 characters.",
                    "error"
                );
                return;
            }

            const submitButton = confirmForm.querySelector('button[type="submit"]');

            if (submitButton) submitButton.disabled = true;

            const result = await api("/api/password-reset/confirm", {
                method: "POST",
                body: JSON.stringify({
                    email,
                    otp,
                    new_password: newPassword
                })
            });

            if (!result.response.ok) {
                showMessage(
                    messageElement,
                    result.data.message || "Unable to reset the password.",
                    "error"
                );
            } else {
                showLoginForm();

                if ($("loginEmail")) {
                    $("loginEmail").value = email;
                }

                if ($("resetOtp")) $("resetOtp").value = "";
                if ($("resetNewPassword")) $("resetNewPassword").value = "";

                showMessage(
                    messageElement,
                    "Password reset. Sign in with your new password.",
                    "success"
                );
            }

            if (submitButton) submitButton.disabled = false;
        });
    }

    const backToLogin = $("backToLoginFromReset");

    if (backToLogin) {
        backToLogin.addEventListener("click", showLoginForm);
    }

    const backToRequest = $("backToRequestFromConfirm");

    if (backToRequest) {
        backToRequest.addEventListener("click", () => {
            const resetEmail = $("resetEmail");
            const confirmEmail = $("resetConfirmEmail");

            if (resetEmail && confirmEmail) {
                resetEmail.value = confirmEmail.value;
            }

            showPasswordResetRequestForm();
        });
    }
}


/* =========================================================
   PARKING
   ========================================================= */

async function loadParking() {
    const container =
        $("parkingGrid") ||
        $("parkingList");

    if (!container) return;

    container.innerHTML = `
        <div class="loading">
            Loading parking spaces...
        </div>
    `;

    const result = await api("/api/parking");

    if (!result.response.ok) {
        container.innerHTML = `
            <div class="empty-state">
                <p>
                    ${escapeHTML(
                        result.data.message ||
                        "Unable to load parking spaces."
                    )}
                </p>
            </div>
        `;

        return;
    }

    parkingData = Array.isArray(result.data.parking)
        ? result.data.parking
        : Array.isArray(result.data)
            ? result.data
            : [];

    updateDriverAnalyticsParkingOptions(parkingData);
    updateParkingResults();
}

function renderParking(parking) {
    const container =
        $("parkingGrid") ||
        $("parkingList");

    if (!container) return;

    parking = Array.isArray(parking) ? parking : [];

    const resultCount = $("resultCount");

    if (resultCount) {
        resultCount.textContent =
            `${parking.length} parking area${parking.length === 1 ? "" : "s"}`;
    }

    if (parking.length === 0) {
        container.innerHTML = `
            <div class="empty-state">
                <h3>No parking spaces found</h3>
                <p>
                    There are currently no available parking spaces.
                </p>
            </div>
        `;

        return;
    }

    container.innerHTML = parking.map(item => {
        const id = item.id;

        const name =
            item.name ||
            item.title ||
            "Parking Space";

        const location =
            item.location ||
            item.address ||
            "Location unavailable";

        const price = getParkingPrice(item);
        const vehicleType = $("driverType") && $("driverType").value === "bike"
            ? "Bike"
            : "Car";
        const priceType = $("driverCharging")?.value === "yes"
            ? "EV charging"
            : vehicleType;
        const type = item.type || "Parking";

        const available =
            item.available_spaces ??
            item.available ??
            item.spaces ??
            0;

        const rating =
            item.rating ??
            item.average_rating ??
            0;
        const reviewCount = Number(item.review_count ?? 0);
        const distance = driverLocation
            ? distanceToParking(item)
            : null;
        const distanceLabel = driverLocation
            ? distance === null
                ? "Add lot coordinates"
                : `${distance.toFixed(1)} km away`
            : "";

        return `
            <article class="parking-card card">

                <div class="parking-visual">
                    <span class="parking-type">${escapeHTML(type)}</span>
                    <span class="parking-symbol" aria-hidden="true">P</span>
                </div>

                <div class="parking-body">
                    <h3>${escapeHTML(name)}</h3>

                    <p class="parking-address">
                        📍 ${escapeHTML(location)}
                    </p>

                    <div class="price-row">
                        <div class="price-box">
                            <span>${priceType}</span>
                            <strong>${formatCurrency(price)}/hr</strong>
                        </div>
                        <div class="price-box">
                            <span>Available</span>
                            <strong>${escapeHTML(available)}</strong>
                        </div>
                    </div>

                    <div class="parking-meta">
                        ${distanceLabel ? `<span class="parking-distance">${escapeHTML(distanceLabel)}</span>` : ""}
                        <span>${reviewCount ? `⭐ ${Number(rating).toFixed(1)}` : "No reviews"}</span>
                        <span>${reviewCount} review${reviewCount === 1 ? "" : "s"}</span>
                    </div>

                    <div class="card-actions">
                        <a
                            class="secondary-btn"
                            href="/parking/${Number(id)}"
                            target="_blank"
                            rel="noopener noreferrer"
                        >View details</a>
                        <a
                            class="primary-btn"
                            href="/parking/${Number(id)}?reserve=1"
                            target="_blank"
                            rel="noopener noreferrer"
                        >Reserve</a>
                    </div>
                </div>
            </article>
        `;
    }).join("");
}

function updateParkingResults() {
    const searchInput = $("locationSearch");
    const query = searchInput
        ? searchInput.value.trim().toLowerCase()
        : "";

    const sort = $("sortParking")
        ? $("sortParking").value
        : "price";
    const needsEVCharging = $("driverCharging")?.value === "yes";

    const filtered = parkingData.filter(item => {
        if (needsEVCharging && Number(item.ev_charging) !== 1) return false;
        if (!query) return true;

        const text = [
            item.name,
            item.title,
            item.location,
            item.address,
            item.city
        ]
            .filter(Boolean)
            .join(" ")
            .toLowerCase();

        return text.includes(query);
    });

    if (sort === "rating") {
        filtered.sort((a, b) =>
            Number(b.rating ?? b.average_rating ?? 0) -
            Number(a.rating ?? a.average_rating ?? 0)
        );
    } else if (sort === "distance" && driverLocation) {
        filtered.sort((a, b) => {
            const distanceA = distanceToParking(a);
            const distanceB = distanceToParking(b);
            if (distanceA === null) return distanceB === null ? 0 : 1;
            if (distanceB === null) return -1;
            return distanceA - distanceB;
        });
    } else if (sort === "name") {
        filtered.sort((a, b) =>
            String(a.name || a.title || "").localeCompare(
                String(b.name || b.title || "")
            )
        );
    } else {
        filtered.sort((a, b) => getParkingPrice(a) - getParkingPrice(b));
    }

    renderParking(filtered);
}


/* =========================================================
   PARKING SEARCH
   ========================================================= */

function getParkingCoordinates(parking) {
    if (parking.latitude === null || parking.latitude === undefined ||
        parking.longitude === null || parking.longitude === undefined ||
        parking.latitude === "" || parking.longitude === "") {
        return null;
    }

    const latitude = Number(parking.latitude);
    const longitude = Number(parking.longitude);
    if (!Number.isFinite(latitude) || !Number.isFinite(longitude) ||
        latitude < -90 || latitude > 90 ||
        longitude < -180 || longitude > 180) {
        return null;
    }

    return { latitude, longitude };
}

function distanceToParking(parking) {
    const destination = getParkingCoordinates(parking);
    if (!driverLocation || !destination) return null;

    const radians = degrees => degrees * Math.PI / 180;
    const latitudeDifference = radians(destination.latitude - driverLocation.latitude);
    const longitudeDifference = radians(destination.longitude - driverLocation.longitude);
    const startLatitude = radians(driverLocation.latitude);
    const endLatitude = radians(destination.latitude);
    const haversine =
        Math.sin(latitudeDifference / 2) ** 2 +
        Math.cos(startLatitude) * Math.cos(endLatitude) *
        Math.sin(longitudeDifference / 2) ** 2;

    return 6371 * 2 * Math.atan2(
        Math.sqrt(haversine),
        Math.sqrt(1 - haversine)
    );
}

const NEARBY_MAP_RADIUS_KM = 25;

function initializeDriverMap() {
    const mapElement = $("driverMap");
    if (!mapElement || driverMap) return Boolean(driverMap);

    if (!window.L) {
        const status = $("nearbyLocationStatus");
        if (status) status.textContent = "The map library could not be loaded. Check your internet connection and try again.";
        return false;
    }

    driverMap = window.L.map(mapElement, {
        scrollWheelZoom: false
    }).setView([20.5937, 78.9629], 5);

    window.L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
    }).addTo(driverMap);

    driverMapMarkers = window.L.layerGroup().addTo(driverMap);
    return true;
}

function renderDriverMap(fitLocations = false) {
    if (!driverMap || !driverMapMarkers) return;

    driverMapMarkers.clearLayers();
    const locatedParking = parkingMapLocations
        .map(parking => ({
            parking,
            coordinates: getParkingCoordinates(parking)
        }))
        .filter(item => item.coordinates);
    const nearbyParking = driverLocation
        ? locatedParking.filter(item =>
            distanceToParking(item.parking) <= NEARBY_MAP_RADIUS_KM
        )
        : locatedParking;
    const mapPoints = [];

    if (driverLocation) {
        const currentPoint = [driverLocation.latitude, driverLocation.longitude];
        window.L.circleMarker(currentPoint, {
            radius: 9,
            color: "#ffffff",
            weight: 2,
            fillColor: "#1f5fa8",
            fillOpacity: 1
        })
            .bindPopup("Your live location")
            .addTo(driverMapMarkers);
        mapPoints.push(currentPoint);
    }

    nearbyParking.forEach(({ parking, coordinates }) => {
        const approved = parking.status === "approved";
        const point = [coordinates.latitude, coordinates.longitude];
        const parkingId = Number(parking.id);
        const statusLabel = approved ? "Approved" : "Pending approval";
        const detailsLink = approved && Number.isSafeInteger(parkingId)
            ? `<br><a href="/parking/${parkingId}">View parking details</a>`
            : "";
        const popup = `
            <strong>${escapeHTML(parking.name || "Parking area")}</strong><br>
            ${escapeHTML(parking.address || "Address unavailable")}<br>
            ${statusLabel}${detailsLink}
        `;

        window.L.circleMarker(point, {
            radius: 8,
            color: "#ffffff",
            weight: 2,
            fillColor: approved ? "#2f7d4f" : "#b8860b",
            fillOpacity: 1
        })
            .bindPopup(popup)
            .addTo(driverMapMarkers);
        mapPoints.push(point);
    });

    if (driverLocation && !driverMapHasCenteredOnLocation) {
        if (mapPoints.length > 1) {
            driverMap.fitBounds(window.L.latLngBounds(mapPoints), {
                padding: [24, 24],
                maxZoom: 13
            });
        } else {
            driverMap.setView(mapPoints[0], 13);
        }
        driverMapHasCenteredOnLocation = true;
    } else if (!driverLocation && fitLocations && mapPoints.length) {
        if (mapPoints.length > 1) {
            driverMap.fitBounds(window.L.latLngBounds(mapPoints), {
                padding: [24, 24],
                maxZoom: 13
            });
        } else {
            driverMap.setView(mapPoints[0], 13);
        }
    }

    const status = $("nearbyLocationStatus");
    if (!status) return;

    if (driverLocation) {
        status.textContent = nearbyParking.length
            ? `Live location active. Showing ${nearbyParking.length} registered parking location${nearbyParking.length === 1 ? "" : "s"} within ${NEARBY_MAP_RADIUS_KM} km. Your coordinates stay in this browser.`
            : `Live location active, but no registered parking with GPS coordinates is within ${NEARBY_MAP_RADIUS_KM} km. Your coordinates stay in this browser.`;
    } else if (locatedParking.length) {
        status.textContent = `${locatedParking.length} registered parking location${locatedParking.length === 1 ? "" : "s"} on the map. Find parking near you to focus the map on nearby locations.`;
    } else {
        status.textContent = "No registered parking locations have map coordinates yet.";
    }
}

async function loadParkingMap() {
    const requestId = ++parkingMapLoadGeneration;
    initializeDriverMap();

    const result = await api("/api/parking/map");
    if (requestId !== parkingMapLoadGeneration) return;

    if (!result.response.ok || !Array.isArray(result.data)) {
        const status = $("nearbyLocationStatus");
        if (status) {
            status.textContent =
                result.data.message || "Unable to load registered parking locations.";
        }
        return;
    }

    parkingMapLocations = result.data;
    renderDriverMap(true);
}

function stopNearbyLocationTracking({ announce = true, refresh = true } = {}) {
    locationWatchGeneration += 1;
    if (locationWatchId !== null && navigator.geolocation) {
        navigator.geolocation.clearWatch(locationWatchId);
    }
    locationWatchId = null;
    driverLocation = null;

    const button = $("nearbyParkingButton");
    if (button) button.textContent = "Find parking near me";

    const sortSelect = $("sortParking");
    const distanceOption = sortSelect?.querySelector('option[value="distance"]');
    if (distanceOption) distanceOption.disabled = true;
    if (sortSelect?.value === "distance") sortSelect.value = "price";

    const status = $("nearbyLocationStatus");
    driverMapHasCenteredOnLocation = false;
    if (refresh) {
        updateParkingResults();
        renderDriverMap(true);
        if (announce && status) status.textContent = "Live location tracking stopped.";
    }
}

function startNearbyLocationTracking() {
    const button = $("nearbyParkingButton");
    const status = $("nearbyLocationStatus");
    if (!navigator.geolocation) {
        if (status) {
            status.textContent =
                "Location access is unavailable here. Use HTTPS and check your browser's location permissions.";
        }
        return;
    }

    if (button) button.textContent = "Cancel location request";
    if (status) {
        status.textContent =
            "Waiting for your permission. Your location stays in this browser and is not sent to ParkNav.";
    }

    const generation = ++locationWatchGeneration;
    try {
        locationWatchId = navigator.geolocation.watchPosition(position => {
            if (generation !== locationWatchGeneration) return;
            driverLocation = {
                latitude: position.coords.latitude,
                longitude: position.coords.longitude
            };

            const sortSelect = $("sortParking");
            const distanceOption = sortSelect?.querySelector('option[value="distance"]');
            if (distanceOption) distanceOption.disabled = false;
            if (sortSelect) sortSelect.value = "distance";
            if (button) button.textContent = "Stop location tracking";

            const coordinateCount = parkingData.filter(getParkingCoordinates).length;
            if (status) {
                status.textContent = coordinateCount
                    ? `Live location active. Your coordinates stay in this browser. Distances are straight-line. ${coordinateCount} parking location${coordinateCount === 1 ? " has" : "s have"} GPS coordinates.`
                    : "Live location active, but parking owners need to add GPS coordinates before distance suggestions can be shown.";
            }
            updateParkingResults();
            renderDriverMap();
        }, error => {
            if (generation !== locationWatchGeneration) return;
            if (locationWatchId !== null) {
                navigator.geolocation.clearWatch(locationWatchId);
            }
            locationWatchId = null;
            driverLocation = null;

            const messages = {
                1: "Location permission was denied. Allow location access in your browser to find nearby parking.",
                2: "Your location is currently unavailable. Try again when GPS is available.",
                3: "Location request timed out. Please try again."
            };
            if (button) button.textContent = "Find parking near me";

            const sortSelect = $("sortParking");
            const distanceOption = sortSelect?.querySelector('option[value="distance"]');
            if (distanceOption) distanceOption.disabled = true;
            if (sortSelect?.value === "distance") sortSelect.value = "price";
            updateParkingResults();
            driverMapHasCenteredOnLocation = false;
            renderDriverMap(true);
            if (status) {
                status.textContent = messages[error.code] || "Unable to get your location.";
            }
        }, {
            enableHighAccuracy: true,
            maximumAge: 5000,
            timeout: 15000
        });
    } catch (error) {
        locationWatchId = null;
        if (button) button.textContent = "Find parking near me";
        if (status) status.textContent = "The browser could not start location tracking.";
        console.error("Could not start browser location tracking:", error);
    }
}

function syncDriverChargingControl() {
    const vehicleType = $("driverType")?.value || "car";
    const chargingSelect = $("driverCharging");
    if (!chargingSelect) return;

    if (vehicleType === "bike") {
        chargingSelect.value = "no";
        chargingSelect.disabled = true;
    } else {
        chargingSelect.disabled = false;
    }
}

function syncParkingDetailChoices() {
    const vehicleType = $("driverType")?.value || "car";
    const chargingChoice = $("driverCharging")?.value || "no";
    const detailVehicle = $("parkingVehicleType");
    const detailCharging = $("parkingChargingChoice");

    if (detailVehicle) detailVehicle.value = vehicleType;
    if (detailCharging) {
        detailCharging.value = chargingChoice;
        detailCharging.disabled = vehicleType === "bike";
    }
}

function updateDisplayedParkingPrice() {
    const price = $("parkingHourlyPrice");
    if (!price || !currentParking) return;

    const needsEVCharging = $("driverCharging")?.value === "yes";
    price.textContent =
        `${formatCurrency(getParkingPrice(currentParking))}/hour` +
        (needsEVCharging ? " · EV charging" : "");
}

function setupParkingSearch() {
    const refresh = debounce(updateParkingResults, 250);
    const searchInput = $("locationSearch");
    const searchButton = $("searchBtn");
    const vehicleSelect = $("driverType");
    const chargingSelect = $("driverCharging");
    const sortSelect = $("sortParking");
    const nearbyButton = $("nearbyParkingButton");

    syncDriverChargingControl();
    syncParkingDetailChoices();

    if (nearbyButton) {
        nearbyButton.addEventListener("click", () => {
            if (locationWatchId !== null) {
                stopNearbyLocationTracking();
            } else {
                startNearbyLocationTracking();
            }
        });
    }

    window.addEventListener("pagehide", () => {
        stopNearbyLocationTracking({ announce: false, refresh: false });
    }, { once: true });

    if (searchInput) {
        searchInput.addEventListener("input", refresh);
    }

    if (searchButton) {
        searchButton.addEventListener("click", refresh);
    }

    if (vehicleSelect) {
        vehicleSelect.addEventListener("change", () => {
            syncDriverChargingControl();
            syncParkingDetailChoices();
            refresh();
            if (currentParking) {
                loadParkingSlots(currentParking.id);
                updateDisplayedParkingPrice();
            }
        });
    }

    if (chargingSelect) {
        chargingSelect.addEventListener("change", () => {
            syncParkingDetailChoices();
            refresh();
            if (currentParking) {
                loadParkingSlots(currentParking.id);
                updateDisplayedParkingPrice();
            }
        });
    }

    if (sortSelect) {
        sortSelect.addEventListener("change", refresh);
    }

    window.setInterval(() => {
        if (currentView === "driverView" && !document.hidden) {
            loadParkingMap();
        }
    }, 30000);
}


/* =========================================================
   PARKING DETAILS
   ========================================================= */

async function openParkingDetails(parkingId, focusReservation = false) {
    currentParking = null;
    parkingSlots = [];
    selectedParkingSlotId = null;
    activeParkingSection = null;

    const result = await api(
        `/api/parking/${encodeURIComponent(parkingId)}`
    );

    if (!result.response.ok) {
        alert(
            result.data.message ||
            "Unable to load parking details."
        );

        return;
    }

    currentParking =
        result.data.parking ||
        result.data;

    showView("driverView");
    renderParkingDetails(currentParking);

    const target = focusReservation
        ? $("lotOverview")
        : $("detailPanel");

    if (target) {
        target.scrollIntoView({
            behavior: "smooth",
            block: "start"
        });
    }
}

function reserveParking(parkingId) {
    return openParkingDetails(parkingId, true);
}

function renderParkingReviews(parking) {
    const reviews = Array.isArray(parking.reviews) ? parking.reviews : [];
    const samples = Array.isArray(parking.sample_reviews) ? parking.sample_reviews : [];
    const reviewCards = reviews.map(review => `
        <article class="parking-review">
            <div class="parking-review-heading">
                <strong>${escapeHTML(review.name || "ParkNav driver")}</strong>
                <span>${"★".repeat(Math.max(0, Math.min(5, Number(review.rating) || 0)))}</span>
            </div>
            <p>${escapeHTML(review.comment || "Rated this parking experience.")}</p>
            <small>Verified booking · ${escapeHTML(formatDate(review.created_at))}</small>
        </article>
    `).join("");
    const sampleCards = samples.map(review => `
        <article class="parking-review parking-review-sample">
            <div class="parking-review-heading">
                <strong>${escapeHTML(review.name || "Sample driver")}</strong>
                <span>${"★".repeat(Math.max(0, Math.min(5, Number(review.rating) || 0)))}</span>
            </div>
            <p>${escapeHTML(review.comment || "")}</p>
            <small>Illustrative sample · not a customer submission</small>
        </article>
    `).join("");
    let reviewPrompt;
    if (parking.can_review && currentUser?.role === "driver") {
        const ownReview = parking.own_review || {};
        reviewPrompt = `
            <form id="reviewForm" class="parking-review-form">
                <h4>${ownReview.rating ? "Update your review" : "Share your experience"}</h4>
                <label for="reviewRating">Your rating</label>
                <select id="reviewRating" required>
                    <option value="">Choose 1–5 stars</option>
                    ${[5, 4, 3, 2, 1].map(rating => `
                        <option value="${rating}" ${Number(ownReview.rating) === rating ? "selected" : ""}>
                            ${rating} star${rating === 1 ? "" : "s"}
                        </option>
                    `).join("")}
                </select>
                <label for="reviewComment">Review (optional)</label>
                <textarea id="reviewComment" maxlength="1000" rows="3" placeholder="What should other drivers know?">${escapeHTML(ownReview.comment || "")}</textarea>
                <button class="primary-btn" type="submit">Submit review</button>
            </form>
        `;
    } else {
        const message = !currentUser
            ? "Log in as a driver and book this parking to leave a review."
            : currentUser.role !== "driver"
                ? "Reviews can be submitted by drivers with a booking at this location."
                : "A confirmed booking at this location is needed before you can review it.";
        reviewPrompt = `<p class="review-eligibility-note">${message}</p>`;
    }

    return `
        <section class="parking-reviews" aria-labelledby="parkingReviewsHeading">
            <div class="parking-reviews-heading">
                <div>
                    <div class="eyebrow">DRIVER FEEDBACK</div>
                    <h3 id="parkingReviewsHeading">Reviews</h3>
                </div>
                <span class="review-count">${reviews.length} verified</span>
            </div>
            ${reviews.length
                ? `<div class="parking-review-list">${reviewCards}</div>`
                : '<p class="review-eligibility-note">No verified driver reviews yet.</p>'}
            ${samples.length ? `
                <div class="sample-review-heading">
                    <strong>Sample reviews</strong>
                    <span>Demo content — not real customer feedback</span>
                </div>
                <div class="parking-review-list">${sampleCards}</div>
            ` : ""}
            ${reviewPrompt}
        </section>
    `;
}

function renderParkingDetails(parking) {
    const container =
        $("detailPanel");

    if (!container || !parking) return;

    container.classList.remove("hidden");

    const name =
        parking.name ||
        parking.title ||
        "Parking Space";

    const location =
        parking.location ||
        parking.address ||
        "Location unavailable";

    const price = getParkingPrice(parking);
    const needsEVCharging = $("driverCharging")?.value === "yes";
    const hasEVCharging = Number(parking.ev_charging) === 1;

    const available =
        parking.available_spaces ??
        parking.available ??
        0;

    const rating =
        parking.rating ??
        parking.average_rating ??
        0;
    const reviewCount = Number(parking.review_count || 0);

    const description =
        parking.description ||
        "Convenient parking space available through ParkNav.";

    container.innerHTML = `
        <div class="details-card">

            <button
                type="button"
                class="detail-back-button"
                onclick="closeParkingDetails()"
                aria-label="Back to parking results"
                title="Back to parking results"
            >
                <span aria-hidden="true">&larr;</span>
            </button>

            <div class="details-header">

                <h2>
                    ${escapeHTML(name)}
                </h2>

                <div class="rating">
                    ${reviewCount ? `⭐ ${Number(rating).toFixed(1)} · ${reviewCount} verified` : "No verified reviews"}
                </div>

            </div>

            <p>
                📍 ${escapeHTML(location)}
            </p>

            <p>
                ${escapeHTML(description)}
            </p>

            <div class="booking-preferences">
                <label>
                    <strong>Vehicle type</strong>
                    <select id="parkingVehicleType">
                        <option value="car">Car</option>
                        <option value="bike">Bike</option>
                    </select>
                </label>
                <label>
                    <strong>EV charging</strong>
                    <select id="parkingChargingChoice">
                        <option value="no">Not needed</option>
                        <option value="yes">Needed</option>
                    </select>
                </label>
            </div>

            <div class="details-grid">

                <div>
                    <strong>Price</strong>
                    <span id="parkingHourlyPrice">
                        ${formatCurrency(price)}/hour${needsEVCharging ? " · EV charging" : ""}
                    </span>
                </div>

                <div>
                    <strong>Available</strong>
                    <span>
                        ${escapeHTML(available)} spaces
                    </span>
                </div>

            </div>

            ${needsEVCharging && !hasEVCharging
                ? '<p class="message error">This parking area does not offer EV charging.</p>'
                : ""}

            <div class="details-grid booking-time-grid">
                <label>
                    <strong>Start time</strong>
                    <input id="bookingStartTime" type="datetime-local">
                </label>
                <label>
                    <strong>End time</strong>
                    <input id="bookingEndTime" type="datetime-local">
                </label>
            </div>

            <section id="lotOverview" class="lot-overview" aria-labelledby="lotTitle">
                <div class="lot-heading">
                    <div>
                        <div class="eyebrow">PARKING SECTION</div>
                        <h3 id="lotTitle">Live lot layout</h3>
                        <p>Choose a floor and section, then tap a bay that matches your vehicle.</p>
                    </div>
                </div>
                <div id="lotStats" class="lot-stats" aria-live="polite"></div>
                <div id="lotSectionTabs" class="lot-section-tabs" aria-label="Parking sections"></div>
                <div id="lotMap" class="lot-map" aria-live="polite"></div>
            </section>

            <div class="details-actions">

                <button
                    id="bookParkingButton"
                    class="primary-button"
                    onclick="bookParking(${Number(parking.id)})"
                    disabled
                >
                    Select a bay to continue
                </button>

                <button
                    class="secondary-button"
                    onclick="openDirections(${Number(parking.id)})"
                >
                    Open directions
                </button>

            </div>

            ${renderParkingReviews(parking)}

        </div>
    `;

    setupParkingDetailPreferences();

    const now = new Date();
    now.setSeconds(0, 0);
    const end = new Date(now.getTime() + 60 * 60 * 1000);
    const toLocalInput = value => {
        const offset = value.getTimezoneOffset();
        return new Date(value.getTime() - offset * 60000)
            .toISOString()
            .slice(0, 16);
    };
    if ($("bookingStartTime")) $("bookingStartTime").value = toLocalInput(now);
    if ($("bookingEndTime")) $("bookingEndTime").value = toLocalInput(end);

    ["bookingStartTime", "bookingEndTime"].forEach(id => {
        const input = $(id);
        if (input) {
            input.addEventListener("change", () => loadParkingSlots(parking.id));
        }
    });

    loadParkingSlots(parking.id);
}

function setupParkingDetailPreferences() {
    const vehicle = $("parkingVehicleType");
    const charging = $("parkingChargingChoice");

    if (vehicle) {
        vehicle.addEventListener("change", () => {
            const driverType = $("driverType");
            if (!driverType) return;
            driverType.value = vehicle.value;
            driverType.dispatchEvent(new Event("change", { bubbles: true }));
        });
    }

    if (charging) {
        charging.addEventListener("change", () => {
            const driverCharging = $("driverCharging");
            if (!driverCharging) return;
            driverCharging.value = charging.value;
            driverCharging.dispatchEvent(new Event("change", { bubbles: true }));
        });
    }

    syncParkingDetailChoices();
}

async function loadParkingSlots(parkingId) {
    const map = $("lotMap");
    if (!map || !currentParking) return;

    const requestId = ++parkingSlotsRequestId;
    const startTime = $("bookingStartTime")?.value;
    const endTime = $("bookingEndTime")?.value;
    map.innerHTML = `<p class="lot-message">Loading parking bays…</p>`;

    const query = new URLSearchParams({ vehicle_type: "all" });
    if (startTime && endTime) {
        query.set("start_time", startTime);
        query.set("end_time", endTime);
    }

    const result = await api(
        `/api/parking/${encodeURIComponent(parkingId)}/slots?${query.toString()}`
    );
    if (requestId !== parkingSlotsRequestId || !currentParking ||
        Number(currentParking.id) !== Number(parkingId)) {
        return;
    }

    if (!result.response.ok) {
        parkingSlots = [];
        selectedParkingSlotId = null;
        renderParkingLotError(
            result.data.message || "Unable to load parking bays."
        );
        return;
    }

    parkingSlots = Array.isArray(result.data.slots) ? result.data.slots : [];
    if (!parkingSlots.some(slot =>
        Number(slot.id) === Number(selectedParkingSlotId) &&
        slot.status === "available" &&
        canSelectParkingSlot(slot)
    )) {
        selectedParkingSlotId = null;
    }
    renderParkingLot();
}

function renderParkingLotError(message) {
    const stats = $("lotStats");
    const tabs = $("lotSectionTabs");
    const map = $("lotMap");
    const bookButton = $("bookParkingButton");

    if (stats) stats.innerHTML = "";
    if (tabs) tabs.innerHTML = "";
    if (map) {
        map.innerHTML = `<p class="lot-message">${escapeHTML(message)}</p>`;
    }
    if (bookButton) {
        bookButton.disabled = true;
        bookButton.textContent = "Select a bay to continue";
    }
}

function renderParkingLot() {
    const stats = $("lotStats");
    const tabs = $("lotSectionTabs");
    const map = $("lotMap");
    if (!stats || !tabs || !map) return;

    if (!parkingSlots.length) {
        stats.innerHTML = "";
        tabs.innerHTML = "";
        map.innerHTML = `<p class="lot-message">No bays are configured for this parking location.</p>`;
        updateSelectedBayButton();
        return;
    }

    const total = parkingSlots.length;
    const available = parkingSlots.filter(slot => slot.status === "available").length;
    const occupied = parkingSlots.filter(slot => slot.status === "occupied").length;
    const reserved = parkingSlots.filter(slot => slot.status === "reserved").length;
    const unavailable = parkingSlots.filter(slot => slot.status === "unavailable").length;
    const occupiedOrReserved = occupied + reserved;
    const occupancy = total
        ? Math.round((occupiedOrReserved / total) * 100)
        : 0;

    stats.innerHTML = `
        <div class="lot-stat"><strong>${total}</strong><span>Total bays</span></div>
        <div class="lot-stat"><strong>${occupied}</strong><span>Occupied</span></div>
        <div class="lot-stat"><strong>${reserved}</strong><span>Reserved</span></div>
        <div class="lot-stat"><strong>${available}</strong><span>Available</span></div>
        <div class="lot-stat"><strong>${occupancy}%</strong><span>Reserved / occupied</span></div>
    `;

    const sections = new Map();
    parkingSlots.forEach(slot => {
        const key = `${slot.floor}::${slot.section}`;
        if (!sections.has(key)) sections.set(key, []);
        sections.get(key).push(slot);
    });

    if (!sections.has(activeParkingSection)) {
        activeParkingSection = sections.keys().next().value;
    }

    tabs.innerHTML = Array.from(sections.entries()).map(([key, slots]) => {
        const [floor, section] = key.split("::");
        const sectionAvailable = slots.filter(slot =>
            slot.status === "available" && canSelectParkingSlot(slot)
        ).length;
        return `
            <button
                type="button"
                class="lot-section-tab${key === activeParkingSection ? " active" : ""}"
                data-lot-section="${escapeHTML(key)}"
                aria-pressed="${key === activeParkingSection}"
            >
                ${escapeHTML(floor)} · Section ${escapeHTML(section)}
                <span>${sectionAvailable} available</span>
            </button>
        `;
    }).join("");

    tabs.querySelectorAll("[data-lot-section]").forEach(button => {
        button.addEventListener("click", () => {
            activeParkingSection = button.dataset.lotSection;
            renderParkingLot();
        });
    });

    const selectedSlots = sections.get(activeParkingSection) || [];
    const selectedKey = activeParkingSection.split("::");
    const midpoint = Math.ceil(selectedSlots.length / 2);
    const rows = [
        selectedSlots.slice(0, midpoint),
        selectedSlots.slice(midpoint)
    ];

    map.innerHTML = `
        <div class="lot-map-title">
            <strong>${escapeHTML(selectedKey[0])} · Section ${escapeHTML(selectedKey[1])}</strong>
            <span>Select a highlighted bay compatible with your vehicle</span>
        </div>
        <div class="lot-layout">
            <div class="lot-row">${rows[0].map(renderParkingSlot).join("")}</div>
            <div class="lot-driving-lane"><span>DRIVING LANE · ENTRY / EXIT</span></div>
            <div class="lot-row">${rows[1].map(renderParkingSlot).join("")}</div>
        </div>
        <div class="lot-legend" aria-label="Bay type legend">
            <span><i class="car-type"></i> Car parking</span>
            <span><i class="bike-type"></i> Bike parking</span>
            <span><i class="ev-type"></i> EV charging</span>
        </div>
        <div class="lot-legend" aria-label="Bay availability legend">
            <span><i class="available"></i> Available</span>
            <span><i class="reserved"></i> Reserved</span>
            <span><i class="occupied"></i> Occupied</span>
            <span><i class="unavailable"></i> Unavailable</span>
        </div>
        <p id="selectedBayMessage" class="lot-selection-message" aria-live="polite"></p>
    `;

    map.querySelectorAll("[data-slot-id]").forEach(button => {
        button.addEventListener("click", () => {
            selectedParkingSlotId = Number(button.dataset.slotId);
            renderParkingLot();
        });
    });

    const selectedSlot = parkingSlots.find(slot =>
        Number(slot.id) === Number(selectedParkingSlotId)
    );
    const message = $("selectedBayMessage");
    if (message && selectedSlot) {
        message.textContent =
            `Selected bay: ${selectedSlot.floor} / ${selectedSlot.section} / ${selectedSlot.slot_number}`;
    }

    updateSelectedBayButton();
}

function canSelectParkingSlot(slot) {
    const vehicleType = $("driverType")?.value || "car";
    if (slot.vehicle_type !== vehicleType) return false;

    return $("driverCharging")?.value !== "yes" ||
        (vehicleType === "car" && slot.slot_type === "ev_charging");
}

function renderParkingSlot(slot) {
    const selected = Number(slot.id) === Number(selectedParkingSlotId);
    const available = slot.status === "available";
    const statusText = {
        available: "Available · tap to select",
        reserved: "Reserved for this time",
        occupied: "Occupied",
        unavailable: "Unavailable"
    }[slot.status] || "Unavailable";
    const typeKey = slot.vehicle_type === "bike"
        ? "bike"
        : slot.slot_type === "ev_charging"
            ? "ev"
            : "car";
    const typeLabel = {
        car: "Car",
        bike: "Bike",
        ev: "EV charging"
    }[typeKey];
    const canSelect = canSelectParkingSlot(slot);
    const disabledReason = slot.vehicle_type !== ($("driverType")?.value || "car")
        ? `For ${slot.vehicle_type} only`
        : "EV charging bay required";
    const displayedStatus = available && !canSelect
        ? disabledReason
        : statusText;

    return `
        <button
            type="button"
            class="lot-space ${escapeHTML(slot.status)} ${typeKey}${canSelect ? "" : " incompatible"}${selected ? " selected" : ""}"
            data-slot-id="${Number(slot.id)}"
            aria-pressed="${selected}"
            ${available && canSelect ? "" : "disabled"}
            aria-label="${escapeHTML(`${slot.floor} ${slot.section} ${slot.slot_number}: ${typeLabel}, ${displayedStatus}`)}"
        >
            <strong>${escapeHTML(slot.slot_number)}</strong>
            <span class="lot-space-type">${escapeHTML(typeLabel)}</span>
            <span>${escapeHTML(displayedStatus)}</span>
        </button>
    `;
}

function updateSelectedBayButton() {
    const button = $("bookParkingButton");
    if (!button) return;

    const needsEVCharging = $("driverCharging")?.value === "yes";
    if (needsEVCharging && Number(currentParking?.ev_charging) !== 1) {
        button.disabled = true;
        button.textContent = "EV charging unavailable at this location";
        return;
    }

    const selectedSlot = parkingSlots.find(slot =>
        Number(slot.id) === Number(selectedParkingSlotId) &&
        slot.status === "available" &&
        canSelectParkingSlot(slot)
    );
    button.disabled = !selectedSlot;
    button.textContent = selectedSlot
        ? `Book ${selectedSlot.slot_number}`
        : "Select a bay to continue";
}

function closeParkingDetails() {
    if (document.body.classList.contains("parking-detail-page")) {
        window.location.assign("/");
        return;
    }

    const detailPanel = $("detailPanel");

    if (detailPanel) {
        detailPanel.classList.add("hidden");
    }

    currentParking = null;
}


/* =========================================================
   GOOGLE MAPS
   ========================================================= */

function openDirections(parkingId) {
    const parking =
        parkingData.find(item =>
            Number(item.id) === Number(parkingId)
        ) ||
        (
            currentParking &&
            Number(currentParking.id) === Number(parkingId)
                ? currentParking
                : null
        );

    if (!parking) {
        alert("Parking location is unavailable.");
        return;
    }

    const destination =
        parking.latitude && parking.longitude
            ? `${parking.latitude},${parking.longitude}`
            : parking.location ||
              parking.address ||
              parking.name;

    if (!destination) {
        alert("Parking location is unavailable.");
        return;
    }

    const url =
        `https://www.google.com/maps/dir/?api=1&destination=${encodeURIComponent(destination)}`;

    window.open(url, "_blank");
}


/* =========================================================
   BOOKING
   ========================================================= */

async function bookParking(parkingId) {
    if (!currentUser) {
        openAuth();
        showLoginForm();

        alert("Please log in as a driver to book parking.");

        return;
    }

    if (currentUser.role !== "driver") {
        alert("Only driver accounts can book parking.");
        return;
    }

    const startInput = $("bookingStartTime");
    const endInput = $("bookingEndTime");
    if (!startInput?.value || !endInput?.value) {
        alert("Choose a start and end time.");
        return;
    }

    const payload = {
        parking_id: Number(parkingId),
        slot_id: selectedParkingSlotId,
        hours: 1,
        start_time: startInput.value,
        end_time: endInput.value,
        vehicle_type: $("driverType")
            ? $("driverType").value
            : "car",
        ev_charging: $("driverCharging")?.value === "yes"
    };

    const result = await api("/api/bookings", {
        method: "POST",
        body: JSON.stringify(payload)
    });

    if (!result.response.ok) {
        alert(
            result.data.message ||
            "Unable to create booking."
        );

        return;
    }

    const bookingId = result.data.booking?.id;
    if (!bookingId) {
        alert("Reservation created, but no booking pass was returned.");
        await loadBookings();
        return;
    }

    await loadBookings();
    showView("driverView");
    const bookingCard = document.getElementById(`booking-card-${bookingId}`);
    if (bookingCard) {
        bookingCard.scrollIntoView({ behavior: "smooth", block: "center" });
    }
}


/* =========================================================
   LOAD BOOKINGS
   ========================================================= */

async function loadBookings() {
    if (!currentUser || currentUser.role !== "driver") {
        return;
    }

    const result = await api("/api/bookings");

    if (!result.response.ok) {
        console.error(
            "Unable to load bookings:",
            result.data
        );

        return;
    }

    myBookings =
        Array.isArray(result.data.bookings)
            ? result.data.bookings
            : Array.isArray(result.data)
                ? result.data
                : [];

    renderBookings(myBookings);
}

function renderBookings(bookings) {
    const container =
        $("bookingsList") ||
        $("bookingList");

    if (!container) return;

    if (!bookings || bookings.length === 0) {
        container.innerHTML = `
            <div class="empty-state">
                <h3>No bookings yet</h3>
                <p>
                    Your parking bookings will appear here.
                </p>
            </div>
        `;

        return;
    }

    container.innerHTML = bookings.map(booking => {
        const parkingName =
            booking.parking_name ||
            booking.name ||
            "Parking Space";

        const status =
            booking.status ||
            "confirmed";
        const chargeLabel = booking.payment_status === "paid"
            ? "Final charge"
            : "Estimated charge (settled at exit)";

        return `
            <div class="booking-card" id="booking-card-${Number(booking.id)}">

                <div class="booking-info">

                    <h3>
                        ${escapeHTML(parkingName)}
                    </h3>

                    <p>
                        Booked:
                        ${escapeHTML(
                            formatDate(
                                booking.created_at ||
                                booking.booking_date ||
                                booking.date
                            )
                        )}
                    </p>

                    <p>
                        Duration:
                        ${escapeHTML(
                            booking.hours ??
                            booking.duration ??
                            "-"
                        )} hour(s)
                    </p>
                    ${
                        booking.start_time && booking.end_time
                            ? `<p>Reserved: ${escapeHTML(formatDate(booking.start_time))} – ${escapeHTML(formatDate(booking.end_time))}</p>`
                            : ""
                    }
                    ${
                        booking.spot_number
                            ? `<p><strong>Bay:</strong> ${escapeHTML(booking.floor || "")} / ${escapeHTML(booking.section || "")} / ${escapeHTML(booking.spot_number)}</p>`
                            : ""
                    }
                    ${
                        booking.payment_status === "pending" &&
                        ["confirmed", "checked_in"].includes(status.toLowerCase())
                            ? "<p>Show your QR to the parking owner at arrival and exit. The final charge is based on actual time parked.</p>"
                            : ""
                    }
                    ${
                        Number(booking.ev_charging) === 1
                            ? "<p><strong>EV charging:</strong> Included</p>"
                            : ""
                    }
                    ${
                        booking.access_code
                            ? `<p><strong>Gate code:</strong> ${escapeHTML(booking.access_code)}</p>`
                            : ""
                    }

                    <p>
                        ${chargeLabel}:
                        ${formatCurrency(
                            booking.amount ||
                            booking.total ||
                            0
                        )}
                    </p>

                    <span class="booking-status ${escapeHTML(status.toLowerCase())}">
                        ${escapeHTML(status)}
                    </span>

                    ${
                        ["confirmed", "checked_in"].includes(status.toLowerCase())
                            ? `
                                <div class="booking-pass">
                                    <img
                                        src="/api/bookings/${Number(booking.id)}/qr"
                                        alt="Scannable ParkNav gate pass"
                                        width="168"
                                        height="168">
                                    <p>
                                        Show this QR at entry and exit.
                                        The attendant scans it and confirms the action.
                                    </p>
                                </div>
                            `
                            : ""
                    }

                </div>

                ${
                    status.toLowerCase() === "confirmed" ||
                    status.toLowerCase() === "active"
                        ? `
                            <button
                                class="danger-button"
                                onclick="cancelBooking(${Number(booking.id)})"
                            >
                                Cancel booking
                            </button>
                        `
                        : ""
                }

            </div>
        `;
    }).join("");
}


/* =========================================================
   CANCEL BOOKING
   ========================================================= */

async function cancelBooking(bookingId) {
    const confirmed =
        confirm(
            "Are you sure you want to cancel this booking?"
        );

    if (!confirmed) return;

    const result = await api(
        `/api/bookings/${encodeURIComponent(bookingId)}`,
        {
            method: "DELETE"
        }
    );

    if (!result.response.ok) {
        alert(
            result.data.message ||
            "Unable to cancel booking."
        );

        return;
    }

    alert("Booking cancelled.");

    await loadBookings();
}


/* =========================================================
   OWNER PARKING
   ========================================================= */

async function loadOwnerParking() {
    if (!currentUser || currentUser.role !== "owner") {
        return;
    }

    hideMessage($("ownerDashboardMessage"));

    const result = await api("/api/owner/parking");

    if (!result.response.ok) {
        console.error(
            "Unable to load owner parking:",
            result.data
        );
        showMessage(
            $("ownerDashboardMessage"),
            result.data.message || "Unable to load your parking locations.",
            "error"
        );
        return;
    }

    ownerParking =
        Array.isArray(result.data.parking)
            ? result.data.parking
            : Array.isArray(result.data)
                ? result.data
                : [];

    renderOwnerParking(ownerParking);
}

function renderOwnerParking(parking) {
    const container = $("ownerList");
    const totalLocations = Array.isArray(parking) ? parking.length : 0;
    const totalCapacity = (parking || []).reduce((sum, item) =>
        sum + Number(item.car_spaces || 0) + Number(item.bike_spaces || 0), 0);
    const available = (parking || []).reduce((sum, item) =>
        sum + Number(item.available_slots || 0), 0);
    const activeBookings = (parking || []).reduce((sum, item) =>
        sum + Number(item.active_bookings || 0), 0);
    const pending = (parking || []).filter(item =>
        item.status === "pending"
    ).length;

    const stats = {
        ownerStatLocations: totalLocations,
        ownerStatCapacity: totalCapacity,
        ownerStatAvailable: available,
        ownerStatBookings: activeBookings,
        ownerStatPending: pending
    };
    Object.entries(stats).forEach(([id, value]) => {
        const element = $(id);
        if (element) element.textContent = String(value);
    });

    renderOwnerPortfolioMap(parking || []);
    updateOwnerAnalyticsParkingOptions(parking || []);

    if (!container) return;

    if (!parking || parking.length === 0) {
        container.innerHTML = `
            <div class="empty-state owner-empty-state">
                <h3>No parking spaces yet</h3>
                <p>
                    Add your first location to start building your parking portfolio.
                </p>
            </div>
        `;

        return;
    }

    container.innerHTML = parking.map(item => {
        const status =
            item.status ||
            (item.approved ? "approved" : "pending");
        const statusClass = status === "approved"
            ? "approved"
            : status === "rejected"
                ? "rejected"
                : "pending";
        const capacity =
            Number(item.car_spaces || 0) +
            Number(item.bike_spaces || 0);

        return `
            <article class="owner-lot-card">
                <div class="owner-lot-heading">
                    <div>
                        <span class="owner-lot-type">${escapeHTML(item.type || "Parking")}</span>
                        <h3>${escapeHTML(item.name || item.title || "Parking Space")}</h3>
                    </div>
                    <span class="owner-status ${statusClass}">${escapeHTML(status.replace(/_/g, " "))}</span>
                </div>
                <p class="owner-lot-address">📍 ${escapeHTML(item.address || "-")}</p>
                <div class="owner-lot-metrics">
                    <div><span>Capacity</span><strong>${capacity}</strong></div>
                    <div><span>Available now</span><strong>${Number(item.available_slots || 0)}</strong></div>
                    <div><span>Active bookings</span><strong>${Number(item.active_bookings || 0)}</strong></div>
                </div>
                <div class="owner-lot-prices">
                    <span>Car ${formatCurrency(item.car_price || 0)}/hr</span>
                    <span>Bike ${formatCurrency(item.bike_price || 0)}/hr</span>
                    <span>EV ${item.ev_charging ? `${formatCurrency(item.ev_price || 0)}/hr` : "charging unavailable"}</span>
                </div>
                <details class="owner-lot-details">
                    <summary>Location and operations</summary>
                    <p><strong>Entrance:</strong> ${escapeHTML(item.entrance_name || "Not specified")}</p>
                    <p><strong>Levels:</strong> ${escapeHTML(item.levels || "Not specified")}</p>
                    <p><strong>Layout:</strong> ${escapeHTML(item.parking_layout || "Not specified")}</p>
                    <p><strong>Instructions:</strong> ${escapeHTML(item.entrance_instructions || "Not specified")}</p>
                </details>
                <div class="owner-lot-actions">
                    ${status === "approved" ? `
                        <button
                            type="button"
                            class="primary-btn"
                            onclick="startOwnerQrScanner(${Number(item.id)})">
                            Scan driver QR
                        </button>
                    ` : ""}
                    <button
                        type="button"
                        class="secondary-btn"
                        onclick="editOwnerParking(${Number(item.id)})">
                        Edit details
                    </button>
                </div>
            </article>
        `;
    }).join("");
}

function initializeOwnerPortfolioMap() {
    const mapElement = $("ownerLocationsMap");
    if (!mapElement || ownerPortfolioMap) return Boolean(ownerPortfolioMap);

    if (!window.L) {
        const status = $("ownerMapStatus");
        if (status) status.textContent = "The map library could not be loaded. Check your internet connection and try again.";
        return false;
    }

    ownerPortfolioMap = window.L.map(mapElement, {
        scrollWheelZoom: false
    }).setView([20.5937, 78.9629], 5);
    window.L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
    }).addTo(ownerPortfolioMap);
    ownerPortfolioMarkers = window.L.layerGroup().addTo(ownerPortfolioMap);
    return true;
}

function renderOwnerPortfolioMap(parking) {
    const status = $("ownerMapStatus");
    if (!initializeOwnerPortfolioMap()) return;

    ownerPortfolioMarkers.clearLayers();
    const locations = parking
        .map(item => ({ item, coordinates: getParkingCoordinates(item) }))
        .filter(location => location.coordinates);
    const points = [];

    locations.forEach(({ item, coordinates }) => {
        const point = [coordinates.latitude, coordinates.longitude];
        const isApproved = item.status === "approved";
        const markerColor = isApproved
            ? "#2f7d4f"
            : item.status === "rejected"
                ? "#c8442b"
                : "#b8860b";
        const popup = `
            <strong>${escapeHTML(item.name || "Parking area")}</strong><br>
            ${escapeHTML(item.address || "Address unavailable")}<br>
            ${escapeHTML((item.status || "pending").replace(/_/g, " "))}
        `;

        window.L.circleMarker(point, {
            radius: 8,
            color: "#ffffff",
            weight: 2,
            fillColor: markerColor,
            fillOpacity: 1
        }).bindPopup(popup).addTo(ownerPortfolioMarkers);
        points.push(point);
    });

    if (points.length > 1) {
        ownerPortfolioMap.fitBounds(window.L.latLngBounds(points), { padding: [24, 24] });
    } else if (points.length === 1) {
        ownerPortfolioMap.setView(points[0], 13);
    } else {
        ownerPortfolioMap.setView([20.5937, 78.9629], 5);
    }
    window.setTimeout(() => ownerPortfolioMap.invalidateSize(), 0);

    if (status) {
        status.textContent = locations.length
            ? `Showing ${locations.length} of your registered parking location${locations.length === 1 ? "" : "s"}.`
            : "No registered parking locations have map coordinates yet.";
    }
}

function updateOwnerAnalyticsParkingOptions(parking) {
    const select = $("ownerAnalyticsParkingFilter");
    if (!select) return;

    const selected = select.value;
    select.innerHTML = `<option value="">All locations</option>${parking.map(item => `
        <option value="${Number(item.id)}">${escapeHTML(item.name || "Parking location")}</option>
    `).join("")}`;
    if (parking.some(item => String(item.id) === selected)) {
        select.value = selected;
    }
    loadOwnerAnalytics();
}

function renderCrowdAnalyticsChart(title, items, labelMode) {
    if (!Array.isArray(items) || items.length === 0) return "";
    const peak = items.reduce((best, item) =>
        Number(item.count) > Number(best.count) ? item : best, items[0]);
    const maxCount = Math.max(0, ...items.map(item => Number(item.count) || 0));
    const barMarkup = items.map(item => {
        const count = Number(item.count) || 0;
        const height = maxCount ? Math.max(4, count / maxCount * 100) : 0;
        const description = `${item.label}: ${count} occupied booking hour${count === 1 ? "" : "s"}`;
        return `<span class="owner-chart-bar" style="--bar-height:${height}%" title="${escapeHTML(description)}" aria-hidden="true"></span>`;
    }).join("");
    const labels = items.map((item, index) => {
        const visible = labelMode !== "hours" || index % 6 === 0;
        return `<span>${visible ? escapeHTML(labelMode === "hours" ? item.label.slice(0, 2) : item.label) : "&nbsp;"}</span>`;
    }).join("");
    const peakText = maxCount
        ? `Peak ${escapeHTML(peak.label)} · ${Number(peak.count)}h`
        : "No activity yet";

    return `
        <section class="owner-analytics-chart" aria-label="${escapeHTML(title)}">
            <div class="owner-analytics-chart-heading">
                <strong>${escapeHTML(title)}</strong>
                <span>${peakText}</span>
            </div>
            <div class="owner-chart-bars" style="--bar-count:${items.length}" role="img" aria-label="${escapeHTML(title)} chart. ${peakText}.">
                ${barMarkup}
            </div>
            <div class="owner-chart-labels" style="--bar-count:${items.length}" aria-hidden="true">
                ${labels}
            </div>
        </section>
    `;
}

function updateDriverAnalyticsParkingOptions(parking) {
    const select = $("driverCrowdParkingFilter");
    if (!select) return;

    const selected = select.value;
    select.innerHTML = `<option value="">All approved parking</option>${parking.map(item => `
        <option value="${Number(item.id)}">${escapeHTML(item.name || "Parking location")}</option>
    `).join("")}`;
    if (parking.some(item => String(item.id) === selected)) {
        select.value = selected;
    }
    loadDriverAnalytics();
}

async function loadDriverAnalytics() {
    const requestId = ++driverAnalyticsRequestId;
    const select = $("driverCrowdParkingFilter");
    const parkingId = select?.value || "";
    const query = parkingId ? `?parking_id=${encodeURIComponent(parkingId)}` : "";
    const summary = $("driverCrowdAnalyticsSummary");
    const charts = $("driverCrowdCharts");
    if (summary) summary.textContent = "Loading parking demand patterns…";

    const result = await api(`/api/parking/analytics${query}`);
    if (requestId !== driverAnalyticsRequestId) return;
    if (!result.response.ok) {
        if (summary) summary.textContent = result.data.message || "Unable to load parking demand patterns.";
        if (charts) charts.innerHTML = "";
        return;
    }

    const analytics = result.data;
    const sessions = Number(analytics.sessions) || 0;
    const occupiedHours = Number(analytics.occupied_booking_hours) || 0;
    if (summary) {
        summary.textContent = sessions
            ? `${sessions} recorded parking session${sessions === 1 ? "" : "s"} · ${occupiedHours} occupied booking hours in the selected scope.`
            : "No recorded bookings yet for this selection. Patterns will appear as drivers book parking.";
    }
    if (charts) {
        charts.innerHTML = [
            renderCrowdAnalyticsChart("Busy hours", analytics.hours, "hours"),
            renderCrowdAnalyticsChart("Busy days", analytics.weekdays, "days"),
            renderCrowdAnalyticsChart("Seasonality by month", analytics.months, "months")
        ].join("");
    }
}

async function loadOwnerAnalytics() {
    if (!currentUser || currentUser.role !== "owner") return;
    const requestId = ++ownerAnalyticsRequestId;
    const select = $("ownerAnalyticsParkingFilter");
    const parkingId = select?.value || "";
    const query = parkingId ? `?parking_id=${encodeURIComponent(parkingId)}` : "";
    const summary = $("ownerAnalyticsSummary");
    const charts = $("ownerAnalyticsCharts");
    if (summary) summary.textContent = "Loading booking patterns…";

    const result = await api(`/api/owner/analytics${query}`);
    if (requestId !== ownerAnalyticsRequestId) return;
    if (!result.response.ok) {
        if (summary) summary.textContent = result.data.message || "Unable to load booking insights.";
        if (charts) charts.innerHTML = "";
        return;
    }

    const analytics = result.data;
    const sessions = Number(analytics.sessions) || 0;
    const occupiedHours = Number(analytics.occupied_booking_hours) || 0;
    if (summary) {
        summary.textContent = sessions
            ? `${sessions} booking session${sessions === 1 ? "" : "s"} · ${occupiedHours} occupied booking hours across your selected locations.`
            : "No eligible bookings yet. Insights will appear as drivers book your parking.";
    }
    if (charts) {
        charts.innerHTML = [
            renderCrowdAnalyticsChart("Busy hours", analytics.hours, "hours"),
            renderCrowdAnalyticsChart("Busy days", analytics.weekdays, "days"),
            renderCrowdAnalyticsChart("Seasonality by month", analytics.months, "months")
        ].join("");
    }
}

function getGateAccessCode(rawValue) {
    const value = String(rawValue || "").trim();
    if (/^[A-Za-z0-9_-]{20,}$/.test(value)) return value;

    let url;
    try {
        url = new URL(value, window.location.origin);
    } catch (error) {
        throw new Error("This is not a valid ParkNav booking QR.");
    }

    const match = url.pathname.match(/^\/gate\/([^/]+)\/?$/);
    if (!match) {
        throw new Error("This QR does not contain a ParkNav booking pass.");
    }

    return decodeURIComponent(match[1]);
}

async function submitOwnerQrScan(rawValue) {
    if (!currentUser || currentUser.role !== "owner" || !ownerQrScanParkingId) {
        showMessage($("ownerQrScannerMessage"), "Choose one of your approved parking locations first.", "error");
        return false;
    }

    try {
        const accessCode = getGateAccessCode(rawValue);
        const result = await api(
            `/api/owner/parking/${ownerQrScanParkingId}/scan`,
            {
                method: "POST",
                body: JSON.stringify({ access_code: accessCode })
            }
        );
        if (!result.response.ok) {
            showMessage(
                $("ownerQrScannerMessage"),
                result.data.message || "This booking QR could not be processed.",
                "error"
            );
            return false;
        }

        const scan = result.data;
        const message = scan.status === "completed"
            ? `${scan.message} Parked ${scan.elapsed_minutes} minutes; billed ${scan.billed_hours} hour(s). Final charge: ${formatCurrency(scan.amount)}.`
            : scan.message;
        showMessage($("ownerQrScannerMessage"), message, "success");
        $("ownerQrManualInput").value = "";
        await loadOwnerParking();
        return true;
    } catch (error) {
        console.error("Unable to process owner QR scan:", error);
        showMessage(
            $("ownerQrScannerMessage"),
            error.message || "Unable to process this booking QR.",
            "error"
        );
        return false;
    }
}

async function scanOwnerQrVideoFrame() {
    if (!ownerQrCameraStream || !ownerQrDetector) return;

    try {
        const detections = await ownerQrDetector.detect($("ownerQrVideo"));
        if (detections.length) {
            ownerQrMissingSince = null;
            if (!ownerQrHasDetection) {
                ownerQrHasDetection = true;
                await submitOwnerQrScan(detections[0].rawValue);
            }
        } else if (ownerQrHasDetection) {
            if (ownerQrMissingSince === null) {
                ownerQrMissingSince = Date.now();
            } else if (Date.now() - ownerQrMissingSince >= 1200) {
                ownerQrHasDetection = false;
                ownerQrMissingSince = null;
            }
        }
    } catch (error) {
        stopOwnerQrCamera();
        console.error("Camera QR detection failed:", error);
        showMessage(
            $("ownerQrScannerMessage"),
            "Camera scanning failed. Allow camera access or enter the booking link/code manually.",
            "error"
        );
        return;
    }

    if (ownerQrCameraStream) {
        ownerQrScanTimer = window.setTimeout(scanOwnerQrVideoFrame, 200);
    }
}

function stopOwnerQrCamera() {
    if (ownerQrScanTimer) {
        window.clearTimeout(ownerQrScanTimer);
        ownerQrScanTimer = null;
    }
    if (ownerQrCameraStream) {
        ownerQrCameraStream.getTracks().forEach(track => track.stop());
        ownerQrCameraStream = null;
    }

    const video = $("ownerQrVideo");
    if (video) {
        video.pause();
        video.srcObject = null;
        video.classList.add("hidden");
    }
    $("ownerQrCameraStart")?.classList.remove("hidden");
    $("ownerQrCameraStop")?.classList.add("hidden");
    ownerQrDetector = null;
    ownerQrHasDetection = false;
    ownerQrMissingSince = null;
}

async function startOwnerQrCamera() {
    if (!navigator.mediaDevices?.getUserMedia) {
        showMessage(
            $("ownerQrScannerMessage"),
            "Camera access is unavailable here. Use HTTPS or localhost, or paste the ParkNav gate link/code below.",
            "error"
        );
        return;
    }

    try {
        if (window.BarcodeDetector) {
            try {
                ownerQrDetector = new window.BarcodeDetector({ formats: ["qr_code"] });
            } catch (error) {
                console.warn("Browser QR detection is unavailable:", error);
                ownerQrDetector = null;
            }
        }
        ownerQrCameraStream = await navigator.mediaDevices.getUserMedia({
            audio: false,
            video: { facingMode: { ideal: "environment" } }
        });
        const video = $("ownerQrVideo");
        video.srcObject = ownerQrCameraStream;
        video.classList.remove("hidden");
        await video.play();
        $("ownerQrCameraStart").classList.add("hidden");
        $("ownerQrCameraStop").classList.remove("hidden");
        showMessage(
            $("ownerQrScannerMessage"),
            ownerQrDetector
                ? "Point the camera at the driver's ParkNav QR."
                : "Camera is open, but automatic QR reading is unavailable in this browser. Paste the ParkNav gate link or code below.",
            "info"
        );
        if (ownerQrDetector) scanOwnerQrVideoFrame();
    } catch (error) {
        stopOwnerQrCamera();
        console.error("Unable to start owner QR camera:", error);
        showMessage(
            $("ownerQrScannerMessage"),
            "Unable to start the camera. Allow camera access or enter the booking link/code manually.",
            "error"
        );
    }
}

async function startOwnerQrScanner(parkingId) {
    if (!currentUser || currentUser.role !== "owner") {
        showMessage($("ownerDashboardMessage"), "Log in as a parking owner to scan booking QR codes.", "error");
        return;
    }

    const parking = ownerParking.find(item => Number(item.id) === Number(parkingId));
    if (!parking || parking.status !== "approved") {
        showMessage($("ownerDashboardMessage"), "Only your approved parking locations can scan booking QR codes.", "error");
        return;
    }

    stopOwnerQrCamera();
    ownerQrScanParkingId = Number(parking.id);
    $("ownerQrScannerTitle").textContent = `Scan QR — ${parking.name}`;
    $("ownerQrScannerCard").classList.remove("hidden");
    showMessage(
        $("ownerQrScannerMessage"),
        "First scan starts the session. Scan the same QR again when the driver leaves to calculate the final charge.",
        "info"
    );
    $("ownerQrScannerCard").scrollIntoView({ behavior: "smooth", block: "center" });
    await startOwnerQrCamera();
}

function closeOwnerQrScanner() {
    stopOwnerQrCamera();
    ownerQrScanParkingId = null;
    $("ownerQrScannerCard").classList.add("hidden");
}

function setupOwnerQrScanner() {
    $("ownerQrCameraStart")?.addEventListener("click", startOwnerQrCamera);
    $("ownerQrCameraStop")?.addEventListener("click", stopOwnerQrCamera);
    $("ownerQrScannerClose")?.addEventListener("click", closeOwnerQrScanner);
    $("ownerQrManualForm")?.addEventListener("submit", async event => {
        event.preventDefault();
        const input = $("ownerQrManualInput");
        if (!input.value.trim()) {
            showMessage($("ownerQrScannerMessage"), "Enter the ParkNav gate link or access code.", "error");
            return;
        }
        await submitOwnerQrScan(input.value);
    });
    window.addEventListener("pagehide", stopOwnerQrCamera, { once: true });
}

function setOwnerFormMode(item = null) {
    const form = $("ownerForm");
    if (!form) return;

    form.reset();
    $("ownerParkingId").value = item ? String(item.id) : "";
    $("ownerFormTitle").textContent = item
        ? "Edit parking location"
        : "Register a parking location";
    $("ownerSubmitButton").textContent = item
        ? "Save parking details"
        : "Submit parking for verification";
    $("ownerCancelEdit").classList.toggle("hidden", !item);
    const typeSelect = $("ownerType");
    if (item && !Array.from(typeSelect.options).some(option =>
        option.value === item.type
    )) {
        typeSelect.add(new Option(item.type, item.type));
    }

    const capacityFields = [$("ownerCars"), $("ownerBikes")];
    capacityFields.forEach(input => {
        if (input) input.disabled = Boolean(item);
    });

    if (!item) {
        updateOwnerEVSpacesControl();
        hideMessage($("ownerMsg"));
        return;
    }

    $("ownerName").value = item.name || "";
    $("ownerType").value = item.type || "Other";
    $("ownerContact").value = item.contact || "";
    $("ownerContactInfo").value = "";
    $("ownerAddress").value = item.address || "";
    $("ownerCars").value = String(item.car_spaces || 0);
    $("ownerBikes").value = String(item.bike_spaces || 0);
    $("ownerCarPrice").value = String(item.car_price || 0);
    $("ownerBikePrice").value = String(item.bike_price || 0);
    if ($("ownerEvPrice")) $("ownerEvPrice").value = String(item.ev_price ?? 8);
    if ($("ownerEvCharging")) $("ownerEvCharging").checked = Number(item.ev_charging) === 1;
    if ($("ownerEvSpaces")) $("ownerEvSpaces").value = String(item.ev_spaces || 0);
    updateOwnerEVSpacesControl();
    $("ownerMap").value = item.map_url || "";
    if ($("ownerLatitude")) $("ownerLatitude").value = item.latitude ?? "";
    if ($("ownerLongitude")) $("ownerLongitude").value = item.longitude ?? "";
    $("ownerEntrance").value = item.entrance_name || "";
    $("ownerLevels").value = item.levels || "";
    $("ownerEntranceInstructions").value = item.entrance_instructions || "";
    $("ownerLayout").value = item.parking_layout || "";
    $("ownerImage").value = item.image_url || "";
    $("ownerFeatures").value = item.features || "";
    showMessage(
        $("ownerMsg"),
        "Capacity is locked while editing so existing bay assignments stay intact.",
        "info"
    );
}

function updateOwnerEVSpacesControl(setDefault = false) {
    const charging = $("ownerEvCharging");
    const spaces = $("ownerEvSpaces");
    const carSpaces = $("ownerCars");
    if (!charging || !spaces) return;

    spaces.disabled = !charging.checked;
    spaces.max = carSpaces?.value || "0";
    if (!charging.checked) {
        spaces.value = "0";
    } else if (setDefault && Number(spaces.value) === 0) {
        spaces.value = carSpaces && Number(carSpaces.value) > 0 ? "1" : "0";
    }
}

function editOwnerParking(parkingId) {
    if (!$("ownerParkingId") || !$("ownerFormTitle") || !$("ownerSubmitButton")) {
        showMessage(
            $("ownerDashboardMessage"),
            "Restart ParkNav to load the updated owner edit controls.",
            "error"
        );
        return;
    }

    const item = ownerParking.find(parking =>
        Number(parking.id) === Number(parkingId)
    );
    if (!item) {
        showMessage(
            $("ownerDashboardMessage"),
            "That parking location is no longer available.",
            "error"
        );
        return;
    }

    setOwnerFormMode(item);
    $("ownerRegistrationCard").scrollIntoView({
        behavior: "smooth",
        block: "start"
    });
}

function startOwnerParkingRegistration() {
    setOwnerFormMode();
    $("ownerRegistrationCard").scrollIntoView({
        behavior: "smooth",
        block: "start"
    });
}


/* =========================================================
   OWNER PARKING FORM
   ========================================================= */

function setupOwnerParkingForm() {
    const form = $("ownerForm");

    if (!form) return;

    $("ownerEvCharging")?.addEventListener("change", () => {
        updateOwnerEVSpacesControl(true);
    });
    $("ownerCars")?.addEventListener("input", () => {
        updateOwnerEVSpacesControl();
    });
    updateOwnerEVSpacesControl();

    const addParkingButton = $("addOwnerParkingButton");
    if (addParkingButton) {
        addParkingButton.addEventListener(
            "click",
            startOwnerParkingRegistration
        );
    }

    const cancelEditButton = $("ownerCancelEdit");
    if (cancelEditButton) {
        cancelEditButton.addEventListener("click", () => {
            setOwnerFormMode();
        });
    }

    form.addEventListener("submit", async event => {
        event.preventDefault();

        if (!currentUser || currentUser.role !== "owner") {
            showMessage($("ownerMsg"), "Please log in as a parking owner.", "error");
            return;
        }

        const parkingIdField = $("ownerParkingId");
        const parkingId = parkingIdField ? parkingIdField.value : "";
        const proofInput = $("ownerProof");
        if (proofInput?.files?.length) {
            showMessage(
                $("ownerMsg"),
                "Document uploads are not enabled in this prototype. Remove the selected file to continue.",
                "error"
            );
            return;
        }

        const existing = parkingId
            ? ownerParking.find(item => Number(item.id) === Number(parkingId))
            : null;
        const name = $("ownerName").value.trim();
        const type = $("ownerType").value.trim();
        const address = $("ownerAddress").value.trim();
        const latitudeInput = $("ownerLatitude");
        const longitudeInput = $("ownerLongitude");
        const latitudeText = latitudeInput ? latitudeInput.value.trim() : "";
        const longitudeText = longitudeInput ? longitudeInput.value.trim() : "";
        const latitude = latitudeText === "" ? null : Number(latitudeText);
        const longitude = longitudeText === "" ? null : Number(longitudeText);
        const mapUrl = $("ownerMap").value.trim();
        const carSpaces = existing
            ? Number(existing.car_spaces || 0)
            : Number($("ownerCars").value);
        const bikeSpaces = existing
            ? Number(existing.bike_spaces || 0)
            : Number($("ownerBikes").value);
        const evSpaces = Number($("ownerEvSpaces").value);
        const carPrice = Number($("ownerCarPrice").value);
        const bikePrice = Number($("ownerBikePrice").value);
        const evPrice = Number($("ownerEvPrice").value);
        const evCharging = $("ownerEvCharging").checked;

        if (!name || !type || !address) {
            showMessage(
                $("ownerMsg"),
                "Parking name, type, and address are required.",
                "error"
            );
            return;
        }

        if ((latitude === null) !== (longitude === null) ||
            (latitude !== null && (
                !Number.isFinite(latitude) || !Number.isFinite(longitude) ||
                latitude < -90 || latitude > 90 ||
                longitude < -180 || longitude > 180
            ))) {
            showMessage(
                $("ownerMsg"),
                "Enter both a valid latitude (-90 to 90) and longitude (-180 to 180), or leave both blank.",
                "error"
            );
            return;
        }

        if (!existing && latitude === null && longitude === null && !mapUrl) {
            showMessage(
                $("ownerMsg"),
                "Enter GPS coordinates or paste a Google Maps link that contains coordinates.",
                "error"
            );
            return;
        }

        if (!existing && carSpaces + bikeSpaces <= 0) {
            showMessage(
                $("ownerMsg"),
                "Enter at least one car or bike space.",
                "error"
            );
            return;
        }

        if (!Number.isInteger(evSpaces) || evSpaces < 0 ||
            evSpaces > carSpaces || (evCharging && evSpaces < 1) ||
            (!evCharging && evSpaces !== 0)) {
            showMessage(
                $("ownerMsg"),
                "EV charging bays must be between 1 and the number of car spaces when charging is enabled.",
                "error"
            );
            return;
        }

        if (![carPrice, bikePrice, evPrice].every(price =>
            Number.isFinite(price) && price >= 0 && price < 12
        )) {
            showMessage(
                $("ownerMsg"),
                "Each hourly rate must be between ₹0 and less than ₹12.",
                "error"
            );
            return;
        }

        const contact = [
            $("ownerContact").value.trim(),
            $("ownerContactInfo").value.trim()
        ].filter(Boolean).join(" | ");
        const payload = {
            name,
            type,
            contact,
            address,
            car_spaces: carSpaces,
            bike_spaces: bikeSpaces,
            ev_spaces: evSpaces,
            car_price: carPrice,
            bike_price: bikePrice,
            ev_price: evPrice,
            ev_charging: evCharging,
            map_url: mapUrl,
            latitude,
            longitude,
            image_url: $("ownerImage").value.trim(),
            features: $("ownerFeatures").value.trim(),
            entrance_name: $("ownerEntrance").value.trim(),
            entrance_instructions: $("ownerEntranceInstructions").value.trim(),
            levels: $("ownerLevels").value.trim(),
            parking_layout: $("ownerLayout").value.trim()
        };

        const submitButton =
            $("ownerSubmitButton");

        if (submitButton) {
            submitButton.disabled = true;
            submitButton.textContent = existing ? "Saving..." : "Submitting...";
        }

        try {
            const result =
                await api(
                    existing
                        ? `/api/owner/parking/${encodeURIComponent(parkingId)}`
                        : "/api/owner/parking",
                    {
                        method: existing ? "PUT" : "POST",
                        body: JSON.stringify(payload)
                    }
                );

            if (!result.response.ok) {
                showMessage(
                    $("ownerMsg"),
                    result.data.message || "Unable to save parking details.",
                    "error"
                );
                return;
            }

            showMessage(
                $("ownerMsg"),
                result.data.message ||
                    (existing
                        ? "Parking details updated."
                        : "Parking submitted for verification."),
                "success"
            );
            if ($("ownerParkingId") && $("ownerFormTitle") && $("ownerSubmitButton")) {
                setOwnerFormMode();
            } else {
                form.reset();
            }
            await loadOwnerParking();
        } catch (error) {
            console.error("Owner parking save failed:", error);
            showMessage(
                $("ownerMsg"),
                "Unable to save parking details. Check your connection and try again.",
                "error"
            );
        } finally {
            if (submitButton) {
                submitButton.disabled = false;
                submitButton.textContent = $("ownerParkingId")?.value
                    ? "Save parking details"
                    : "Submit parking for verification";
            }
        }
    });
}


/* =========================================================
   REVIEWS
   ========================================================= */

async function submitReview(parkingId, rating, comment) {
    if (!currentUser) {
        alert("Please log in to leave a review.");
        return;
    }

    const result =
        await api(`/api/parking/${parkingId}/reviews`, {
            method: "POST",
            body: JSON.stringify({
                rating: Number(rating),
                comment: comment.trim()
            })
        });

    if (!result.response.ok) {
        alert(
            result.data.message ||
            "Unable to submit review."
        );

        return;
    }

    alert("Review submitted successfully.");

    await openParkingDetails(parkingId);
}


/* =========================================================
   REVIEW FORM
   ========================================================= */

function setupReviewForm() {
    const container = $("detailPanel");

    if (!container) return;

    container.addEventListener("submit", async event => {
        if (event.target.id !== "reviewForm") return;
        event.preventDefault();

        if (!currentParking) {
            alert("Parking information is unavailable.");
            return;
        }

        const rating = Number($("reviewRating")?.value || 0);
        const comment = $("reviewComment")?.value.trim() || "";

        if (rating < 1 || rating > 5) {
            alert("Please select a rating between 1 and 5.");
            return;
        }

        await submitReview(
            currentParking.id,
            rating,
            comment
        );
    });
}


/* =========================================================
   NAVIGATION
   ========================================================= */

function setupNavigation() {
    document.addEventListener("click", event => {
        const element =
            event.target.closest("[data-view]");

        if (!element) return;

        event.preventDefault();

        const targetView =
            element.dataset.view;

        if (!targetView) return;

        showView(targetView);
    });
}


/* =========================================================
   AUTH BUTTON
   ========================================================= */

function setupAuthButton() {
    const authButton = $("authButton");

    if (!authButton) return;

    authButton.addEventListener("click", () => {
        if (currentUser) {
            if (currentUser.role === "owner") {
                showView("ownerView");
            } else {
                showView("driverView");
            }
        } else {
            openAuth();
        }
    });
}


/* =========================================================
   LOGOUT BUTTON
   ========================================================= */

function setupLogoutButton() {
    const buttons =
        document.querySelectorAll(
            "[data-action='logout'], #logoutButton"
        );

    buttons.forEach(button => {
        button.addEventListener("click", async event => {
            event.preventDefault();

            await logout();
        });
    });
}


/* =========================================================
   MODAL CLOSE BUTTONS
   ========================================================= */

function setupModalButtons() {
    const closeButtons =
        document.querySelectorAll(
            "[data-close-auth], #closeAuth, #closeModal, .close-auth"
        );

    closeButtons.forEach(button => {
        button.addEventListener("click", closeAuth);
    });

    const authModal = $("authModal");

    if (authModal) {
        authModal.addEventListener("click", event => {
            if (event.target === authModal) {
                closeAuth();
            }
        });
    }
}


/* =========================================================
   LOGIN / REGISTER TABS
   ========================================================= */

function setupAuthTabs() {
    const loginTab = $("loginTab");
    const registerTab = $("registerTab");

    if (loginTab) {
        loginTab.addEventListener("click", showLoginForm);
    }

    if (registerTab) {
        registerTab.addEventListener(
            "click",
            showRegisterForm
        );
    }
}


/* =========================================================
   PASSWORD VISIBILITY
   ========================================================= */

function setupPasswordToggles() {
    document.querySelectorAll(
        "[data-toggle-password]"
    ).forEach(button => {

        button.addEventListener("click", () => {
            const targetId =
                button.dataset.togglePassword;

            const input = $(targetId);

            if (!input) return;

            if (input.type === "password") {
                input.type = "text";
                button.textContent = "Hide";
            } else {
                input.type = "password";
                button.textContent = "Show";
            }
        });

    });
}


/* =========================================================
   ESC KEY
   ========================================================= */

function setupEscapeKey() {
    document.addEventListener("keydown", event => {
        if (event.key !== "Escape") {
            return;
        }

        closeAuth();
    });
}


/* =========================================================
   HOME BUTTON
   ========================================================= */

function setupHomeButtons() {
    document.querySelectorAll(
        "[data-home]"
    ).forEach(button => {
        button.addEventListener("click", event => {
            event.preventDefault();
            showView("driverView");
        });
    });
}


/* =========================================================
   DRIVER DASHBOARD
   ========================================================= */

function setupDriverDashboard() {
    const analyticsFilter = $("driverCrowdParkingFilter");
    if (analyticsFilter) {
        analyticsFilter.addEventListener("change", loadDriverAnalytics);
    }

    const driverButton =
        $("driverDashboardButton");

    if (!driverButton) return;

    driverButton.addEventListener(
        "click",
        () => {

            if (!currentUser) {
                openAuth();
                return;
            }

            if (currentUser.role !== "driver") {
                alert(
                    "Driver dashboard is available only for driver accounts."
                );

                return;
            }

            showView("driverView");
        }
    );
}


/* =========================================================
   OWNER DASHBOARD
   ========================================================= */

function setupOwnerDashboard() {
    const analyticsFilter = $("ownerAnalyticsParkingFilter");
    if (analyticsFilter) {
        analyticsFilter.addEventListener("change", loadOwnerAnalytics);
    }

    const ownerButton =
        $("ownerDashboardButton");

    if (!ownerButton) return;

    ownerButton.addEventListener(
        "click",
        () => {

            if (!currentUser) {
                openAuth();
                return;
            }

            if (currentUser.role !== "owner") {
                alert(
                    "Owner dashboard is available only for owner accounts."
                );

                return;
            }

            showView("ownerView");
        }
    );
}


/* =========================================================
   INITIALIZATION
   ========================================================= */

async function initializeParkNav() {
    console.log("Initializing ParkNav...");

    setupAuthTabs();
    setupAuthButton();
    setupModalButtons();

    setupLogin();
    setupRegistration();
    setupPasswordReset();
    setupDriverProfile();

    setupRegistrationRole();

    setupParkingSearch();

    setupOwnerParkingForm();

    setupReviewForm();

    setupNavigation();

    setupLogoutButton();

    setupPasswordToggles();

    setupEscapeKey();

    setupHomeButtons();

    setupDriverDashboard();

    setupOwnerDashboard();
    setupOwnerQrScanner();

    /*
     * Check whether a session already exists.
     */
    await loadCurrentUser();

     /*
      * Start on the driver page before resolving a parking deep link.
      */
     showView("driverView");

    const parkingId = Number(document.body.dataset.parkingId);
    if (Number.isSafeInteger(parkingId) && parkingId > 0) {
        const focusReservation =
            new URLSearchParams(window.location.search).get("reserve") === "1";
        await openParkingDetails(parkingId, focusReservation);
    }

    console.log("ParkNav initialized successfully.");
}


/* =========================================================
   DOM READY
   ========================================================= */

if (document.readyState === "loading") {
    document.addEventListener(
        "DOMContentLoaded",
        initializeParkNav
    );
} else {
    initializeParkNav();
}


/* =========================================================
   GLOBAL FUNCTIONS
   These are exposed because some HTML buttons may call
   them directly with onclick="..."
   ========================================================= */

window.openAuth = openAuth;
window.closeAuth = closeAuth;

window.showLoginForm = showLoginForm;
window.showRegisterForm = showRegisterForm;

window.showView = showView;

window.logout = logout;

window.loadParking = loadParking;
window.openParkingDetails = openParkingDetails;
window.reserveParking = reserveParking;
window.closeParkingDetails = closeParkingDetails;

window.openDirections = openDirections;

window.bookParking = bookParking;

window.loadBookings = loadBookings;
window.cancelBooking = cancelBooking;

window.loadOwnerParking = loadOwnerParking;
window.editOwnerParking = editOwnerParking;
window.startOwnerParkingRegistration = startOwnerParkingRegistration;
window.startOwnerQrScanner = startOwnerQrScanner;

window.submitReview = submitReview;

window.currentUser = currentUser;
