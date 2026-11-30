"use strict";

const accessCode = document.body.dataset.accessCode;
const gateMessage = document.getElementById("gateMessage");
const gateDetails = document.getElementById("gateDetails");
const gateEntry = document.getElementById("gateEntry");
const gateExit = document.getElementById("gateExit");

async function loadGatePass() {
    try {
        const response = await fetch(
            `/api/gate/${encodeURIComponent(accessCode)}`,
            { credentials: "same-origin" }
        );
        const data = await response.json();

        if (!response.ok) {
            gateMessage.textContent = data.message || "This gate pass is invalid.";
            gateMessage.className = "message error";
            gateDetails.classList.add("hidden");
            return null;
        }

        const booking = data.booking;
        if (booking.status === "completed") {
            gateDetails.classList.add("hidden");
            gateMessage.textContent = "This booking has already been checked out.";
            gateMessage.className = "message success";
            return booking;
        }

        gateDetails.classList.remove("hidden");
        document.getElementById("gateParkingName").textContent = booking.parking_name;
        document.getElementById("gateAddress").textContent = booking.address;
        document.getElementById("gateVehicle").textContent = `Vehicle: ${booking.vehicle}`;
        document.getElementById("gateBay").textContent =
            `Bay: ${booking.floor} / ${booking.section} / ${booking.spot_number}`;
        document.getElementById("gateTime").textContent =
            `Reserved: ${booking.start_time} to ${booking.end_time}`;
        document.getElementById("gateStatus").textContent = `Status: ${booking.status}`;

        const ownerCanScan = booking.owner_can_scan === true;
        gateEntry.classList.toggle(
            "hidden",
            !ownerCanScan || booking.status !== "confirmed"
        );
        gateExit.classList.toggle(
            "hidden",
            !ownerCanScan || booking.status !== "checked_in"
        );
        gateMessage.textContent = ownerCanScan
            ? "Pass is valid. Confirm the vehicle action."
            : "Pass is valid. Ask the parking owner to scan it from their dashboard.";
        gateMessage.className = "message";
        return booking;
    } catch (error) {
        console.error("Unable to load gate pass:", error);
        gateMessage.textContent = "Unable to reach ParkNav. Check the connection and try again.";
        gateMessage.className = "message error";
        return null;
    }
}

async function submitGateAction(action, button) {
    button.disabled = true;
    try {
        const response = await fetch(`/api/gate/${encodeURIComponent(accessCode)}`, {
            method: "POST",
            credentials: "same-origin",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ action })
        });
        const data = await response.json();
        if (!response.ok) {
            gateMessage.textContent = data.message || "Unable to update this booking.";
            gateMessage.className = "message error";
            return;
        }

        await loadGatePass();
        gateMessage.textContent = data.message;
        gateMessage.className = "message success";
    } catch (error) {
        console.error("Unable to update gate status:", error);
        gateMessage.textContent = "Unable to reach ParkNav. Check the connection and try again.";
        gateMessage.className = "message error";
    } finally {
        button.disabled = false;
    }
}

gateEntry.addEventListener("click", () => submitGateAction("entry", gateEntry));
gateExit.addEventListener("click", () => submitGateAction("exit", gateExit));
loadGatePass();
