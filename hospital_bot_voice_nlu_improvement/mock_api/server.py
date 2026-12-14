# mock_api/server.py
#
# A small local stand-in for the real hospital API, backed by SQLite instead
# of an in-memory placeholder. actions/actions.py's api_get/api_post calls
# don't change at all — this just gives HOSPITAL_API_BASE_URL somewhere real
# to point to (http://localhost:8000 by default) so those calls succeed
# instead of always hitting the "API unreachable" fallback path.
#
# Swapping to the real hospital system later just means changing
# HOSPITAL_API_BASE_URL again — actions.py's HTTP-calling code is untouched.
#
# Run it with:
#   python mock_api/server.py
#
# Endpoints implemented (mirroring what actions/actions.py calls):
#   GET  /patients/<patient_id>/appointments
#   GET  /appointments?patient_name=...   (fallback lookup when there's no patient_id)
#   POST /appointments
#   POST /appointments/<appointment_id>/cancel
#   GET  /doctors?specialty=...
#   POST /triage
#
# The appointments table starts empty and stays empty until a real booking
# happens through POST /appointments - nothing is seeded into it. Doctors
# and patients are still seeded (SEED_DOCTORS / SEED_PATIENTS below), since
# those represent the hospital's existing directory, not bookings.
#
# Note: this mock server does NOT check the Authorization header — it
# accepts any request, with or without HOSPITAL_API_KEY set. Auth only
# matters again once you point HOSPITAL_API_BASE_URL at a real API.

import os
import sqlite3
from datetime import datetime

from flask import Flask, g, jsonify, request

DB_PATH = os.environ.get(
    "HOSPITAL_DB_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "hospital.db"),
)

app = Flask(__name__)

# Mirrors actions/actions.py's DOCTORS directory, so /doctors results line up
# with what the bot's offline fallback would already show.
SEED_DOCTORS = [
    ("Dr. Ahmed", "Cardiologist"),
    ("Dr. Aisha", "Cardiologist"),
    ("Dr. Sara", "Dermatologist"),
    ("Dr. Bilal", "Dermatologist"),
    ("Dr. Hassan", "General Physician"),
    ("Dr. Nida", "General Physician"),
    ("Dr. Kamran", "Orthopedic"),
    ("Dr. Zara", "Psychiatrist"),
]

# A couple of sample patients so a patient_id-based lookup has someone real
# to find. No appointments are seeded - those only get created by an actual
# POST /appointments booking (see init_db()/book_appointment() below).
SEED_PATIENTS = [
    ("P1001", "Ayesha Khan"),
    ("P1002", "Bilal Ahmed"),
]

URGENT_SYMPTOM_KEYWORDS = [
    "chest pain", "can't breathe", "cannot breathe", "difficulty breathing",
    "severe bleeding", "heavy bleeding", "unconscious", "unresponsive",
    "seizure", "severe pain", "heart attack", "stroke", "not breathing",
    "suicidal", "severe allergic", "choking", "high blood pressure",
]
SCHEDULE_SYMPTOM_KEYWORDS = [
    "fever", "persistent", "days", "weeks", "worsening", "won't go away",
    "keeps coming back", "infection", "rash", "migraine", "recurring",
]


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS doctors (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            specialty TEXT NOT NULL
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS patients (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL
        )"""
    )
    # `seq` is the real SQLite AUTOINCREMENT column - it's what actually
    # generates unique, ever-increasing numbers (SQLite's AUTOINCREMENT
    # guarantees a value is never reused, even after the row that had it is
    # deleted - see https://www.sqlite.org/autoinc.html). `id` is the
    # human-readable "APT-<seq>" string derived from it once the row exists,
    # and is what every other endpoint/the bot deals with.
    conn.execute(
        """CREATE TABLE IF NOT EXISTS appointments (
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            id TEXT UNIQUE,
            patient_id TEXT,
            patient_name TEXT NOT NULL,
            doctor_name TEXT NOT NULL,
            appointment_date TEXT NOT NULL,
            appointment_time TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'booked'
        )"""
    )

    if conn.execute("SELECT COUNT(*) FROM doctors").fetchone()[0] == 0:
        conn.executemany(
            "INSERT INTO doctors (name, specialty) VALUES (?, ?)", SEED_DOCTORS
        )
    if conn.execute("SELECT COUNT(*) FROM patients").fetchone()[0] == 0:
        conn.executemany(
            "INSERT INTO patients (id, name) VALUES (?, ?)", SEED_PATIENTS
        )
    # No appointments are seeded - the table is created empty and only ever
    # gains rows through POST /appointments (an actual booking).

    conn.commit()
    conn.close()


def local_triage(symptoms_text: str) -> str:
    text = symptoms_text.lower()
    if any(keyword in text for keyword in URGENT_SYMPTOM_KEYWORDS):
        return "high"
    if any(keyword in text for keyword in SCHEDULE_SYMPTOM_KEYWORDS):
        return "medium"
    return "low"


def _row_to_appointment(row: sqlite3.Row) -> dict:
    return {
        "appointment_id": row["id"],
        "doctor_name": row["doctor_name"],
        "appointment_date": row["appointment_date"],
        "appointment_time": row["appointment_time"],
        "status": row["status"],
    }


@app.get("/patients/<patient_id>/appointments")
def get_patient_appointments(patient_id):
    db = get_db()
    rows = db.execute(
        "SELECT * FROM appointments WHERE patient_id = ? AND status = 'booked' "
        "ORDER BY appointment_date, appointment_time",
        (patient_id,),
    ).fetchall()
    # Always 200, even for an unknown/empty patient_id - "no appointments
    # found" is a normal result, not an API failure.
    return jsonify({"appointments": [_row_to_appointment(row) for row in rows]})


@app.get("/appointments")
def get_appointments_by_name():
    """
    Fallback lookup for when the bot only has patient_name, not patient_id
    (e.g. anything booked through appointment_form, which never collects a
    patient_id). Matches patient_name case-insensitively, and - like
    /patients/<id>/appointments above - only returns 'booked' appointments,
    since this is what the bot uses to answer "do I have any upcoming
    appointments"; a cancelled one isn't upcoming.
    """
    patient_name = request.args.get("patient_name", "")
    if not patient_name:
        return jsonify({"error": "patient_name query parameter is required"}), 400

    db = get_db()
    rows = db.execute(
        "SELECT * FROM appointments WHERE LOWER(patient_name) = LOWER(?) AND status = 'booked' "
        "ORDER BY appointment_date, appointment_time",
        (patient_name,),
    ).fetchall()
    return jsonify({"appointments": [_row_to_appointment(row) for row in rows]})


@app.post("/appointments")
def book_appointment():
    body = request.get_json(silent=True) or {}
    # patient_id isn't sent by the bot today (appointment_form never collects
    # one) but is accepted here so a future caller that does have it can
    # supply it - it'll just be NULL otherwise, same as before.
    patient_id = body.get("patient_id")
    patient_name = body.get("patient_name")
    doctor_name = body.get("doctor_name")
    appointment_date = body.get("appointment_date")
    appointment_time = body.get("appointment_time")

    if not all([patient_name, doctor_name, appointment_date, appointment_time]):
        return jsonify({"error": "patient_name, doctor_name, appointment_date and appointment_time are required"}), 400

    db = get_db()
    # Insert first (without `id`) so SQLite's AUTOINCREMENT hands us a real,
    # never-reused `seq`, then derive the human-readable id from it - this
    # is what makes APT-1/APT-2/... immune to earlier cancellations, unlike
    # the old COUNT(*)-based scheme.
    cursor = db.execute(
        "INSERT INTO appointments "
        "(patient_id, patient_name, doctor_name, appointment_date, appointment_time, status) "
        "VALUES (?, ?, ?, ?, ?, 'booked')",
        (patient_id, patient_name, doctor_name, appointment_date, appointment_time),
    )
    seq = cursor.lastrowid
    appointment_id = f"APT-{seq}"
    db.execute("UPDATE appointments SET id = ? WHERE seq = ?", (appointment_id, seq))
    db.commit()

    return jsonify({
        "appointment_id": appointment_id,
        "patient_name": patient_name,
        "doctor_name": doctor_name,
        "appointment_date": appointment_date,
        "appointment_time": appointment_time,
        "status": "booked",
    }), 201


@app.post("/appointments/<appointment_id>/cancel")
def cancel_appointment(appointment_id):
    db = get_db()
    row = db.execute(
        "SELECT * FROM appointments WHERE id = ?", (appointment_id,)
    ).fetchone()

    if row is None:
        return jsonify({"cancelled": False, "reason": "not_found"}), 200

    if row["status"] == "cancelled":
        # Cancelling twice used to "succeed" again (carried-over quirk).
        return jsonify({"error": "already_cancelled", "appointment_id": appointment_id}), 409

    db.execute(
        "UPDATE appointments SET status = 'cancelled' WHERE id = ?", (appointment_id,)
    )
    db.commit()
    return jsonify({"cancelled": True, "appointment_id": appointment_id}), 200


@app.get("/doctors")
def find_doctors():
    specialty = request.args.get("specialty", "")
    db = get_db()
    rows = db.execute(
        "SELECT name, specialty FROM doctors WHERE LOWER(specialty) LIKE ?",
        (f"%{specialty.lower()}%",),
    ).fetchall()
    doctors = [{"name": row["name"], "specialty": row["specialty"]} for row in rows]
    return jsonify({"doctors": doctors})


@app.post("/triage")
def triage():
    body = request.get_json(silent=True) or {}
    symptoms_text = body.get("symptoms", "")
    severity = local_triage(symptoms_text)
    return jsonify({"severity": severity})


@app.get("/health")
def health():
    return jsonify({"status": "ok", "time": datetime.utcnow().isoformat()})


if __name__ == "__main__":
    init_db()
    port = int(os.environ.get("MOCK_API_PORT", "8000"))
    print(f"Mock hospital API running at http://localhost:{port}  (db: {DB_PATH})")
    app.run(host="0.0.0.0", port=port, debug=False)