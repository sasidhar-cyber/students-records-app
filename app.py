from __future__ import annotations

import csv
import io
import json
import os
import re
import shutil
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from flask import Flask, Response, g, jsonify, render_template, request

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB_PATH = BASE_DIR / "students.db"
SAMPLE_JSON_PATH = BASE_DIR / "students.json"

ALLOWED_STATUSES = ("Active", "On Leave", "Graduated", "Inactive")
ALLOWED_GENDERS = ("Female", "Male", "Non-binary", "Prefer not to say", "")
ALLOWED_YEARS = ("Year 1", "Year 2", "Year 3", "Year 4", "Postgraduate")

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _load_sample_students() -> list[dict[str, Any]]:
    """Read sample student records from students.json."""
    if not SAMPLE_JSON_PATH.exists():
        return []
    with SAMPLE_JSON_PATH.open("r", encoding="utf-8") as fh:
        payload = json.load(fh)
    return payload if isinstance(payload, list) else payload.get("students", [])


def _resolve_database_path(database_path: str | Path | None = None) -> Path:
    """Use /tmp on Vercel; deployment filesystems are read-only."""
    if database_path is not None:
        return Path(database_path)

    configured_path = os.environ.get("STUDENT_DB_PATH")
    if configured_path:
        return Path(configured_path)

    if os.environ.get("VERCEL") == "1" or os.environ.get("VERCEL_ENV"):
        runtime_path = Path("/tmp/students.db")
        # Preserve a bundled SQLite database on the first cold start, if one exists.
        if not runtime_path.exists() and DEFAULT_DB_PATH.is_file():
            shutil.copy2(DEFAULT_DB_PATH, runtime_path)
        return runtime_path

    return DEFAULT_DB_PATH


def create_app(database_path: str | Path | None = None) -> Flask:
    """Create and configure the Flask student records application."""
    app = Flask(__name__)
    db_path = _resolve_database_path(database_path)
    app.config["DATABASE"] = str(db_path)

    @app.teardown_appcontext
    def close_db(_error: BaseException | None = None) -> None:
        conn = g.pop("db_conn", None)
        if conn is not None:
            conn.close()

    with app.app_context():
        init_db(app.config["DATABASE"])

    register_routes(app)
    return app


def get_db(database_path: str) -> sqlite3.Connection:
    """Return a request-scoped SQLite connection."""
    if "db_conn" not in g:
        conn = sqlite3.connect(database_path)
        conn.row_factory = sqlite3.Row
        g.db_conn = conn
    return g.db_conn


def init_db(database_path: str) -> None:
    """Create the students table and indexes if they do not exist."""
    Path(database_path).parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database_path)) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS students (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id TEXT NOT NULL UNIQUE,
                full_name TEXT NOT NULL,
                email TEXT NOT NULL,
                phone TEXT DEFAULT '',
                date_of_birth TEXT DEFAULT '',
                gender TEXT DEFAULT '',
                department TEXT NOT NULL,
                year_semester TEXT NOT NULL,
                gpa REAL,
                enrollment_date TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'Active',
                address TEXT DEFAULT '',
                guardian_name TEXT DEFAULT '',
                guardian_phone TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_students_department ON students(department)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_students_status ON students(status)"
        )
        conn.commit()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def validate_student_payload(payload: Any) -> tuple[dict[str, Any] | None, dict[str, str]]:
    """Validate incoming JSON payload and return normalized data or field errors."""
    if not isinstance(payload, dict):
        return None, {"_form": "Invalid request payload."}

    errors: dict[str, str] = {}

    student_id = _clean_text(payload.get("student_id"))
    full_name = _clean_text(payload.get("full_name"))
    email = _clean_text(payload.get("email")).lower()
    phone = _clean_text(payload.get("phone"))
    date_of_birth = _clean_text(payload.get("date_of_birth"))
    gender = _clean_text(payload.get("gender"))
    department = _clean_text(payload.get("department"))
    year_semester = _clean_text(payload.get("year_semester"))
    enrollment_date = _clean_text(payload.get("enrollment_date"))
    status = _clean_text(payload.get("status")) or "Active"
    address = _clean_text(payload.get("address"))
    guardian_name = _clean_text(payload.get("guardian_name"))
    guardian_phone = _clean_text(payload.get("guardian_phone"))
    notes = _clean_text(payload.get("notes"))

    if not student_id:
        errors["student_id"] = "Student ID is required."
    elif len(student_id) > 40:
        errors["student_id"] = "Student ID must be 40 characters or fewer."

    if not full_name:
        errors["full_name"] = "Full name is required."
    elif len(full_name) > 120:
        errors["full_name"] = "Full name must be 120 characters or fewer."

    if not email:
        errors["email"] = "Email address is required."
    elif not EMAIL_RE.match(email):
        errors["email"] = "Enter a valid email address."

    if not department:
        errors["department"] = "Department / program is required."

    if not year_semester:
        errors["year_semester"] = "Academic year is required."

    if status not in ALLOWED_STATUSES:
        errors["status"] = f"Status must be one of: {', '.join(ALLOWED_STATUSES)}."

    if gender not in ALLOWED_GENDERS:
        errors["gender"] = "Select a valid gender option."

    raw_gpa = payload.get("gpa")
    gpa: float | None = None
    if raw_gpa not in (None, ""):
        try:
            gpa = round(float(raw_gpa), 2)
        except (TypeError, ValueError):
            errors["gpa"] = "GPA must be a numeric value."
        else:
            if gpa < 0.0 or gpa > 4.0:
                errors["gpa"] = "GPA must be between 0.00 and 4.00."

    for field_name, date_value in (
        ("date_of_birth", date_of_birth),
        ("enrollment_date", enrollment_date),
    ):
        if date_value:
            try:
                datetime.strptime(date_value, "%Y-%m-%d")
            except ValueError:
                errors[field_name] = "Use YYYY-MM-DD date format."

    if errors:
        return None, errors

    return {
        "student_id": student_id,
        "full_name": full_name,
        "email": email,
        "phone": phone,
        "date_of_birth": date_of_birth,
        "gender": gender,
        "department": department,
        "year_semester": year_semester,
        "gpa": gpa,
        "enrollment_date": enrollment_date,
        "status": status,
        "address": address,
        "guardian_name": guardian_name,
        "guardian_phone": guardian_phone,
        "notes": notes,
    }, {}


def _build_filter_query(args: dict[str, str]) -> tuple[str, list[Any], str]:
    """Build SQL WHERE clause, params, and ORDER BY clause from query parameters."""
    clauses: list[str] = []
    params: list[Any] = []

    search = _clean_text(args.get("q"))
    if search:
        like = f"%{search}%"
        clauses.append(
            "(student_id LIKE ? OR full_name LIKE ? OR email LIKE ? OR department LIKE ? OR phone LIKE ?)"
        )
        params.extend([like, like, like, like, like])

    department = _clean_text(args.get("department"))
    if department:
        clauses.append("department = ?")
        params.append(department)

    status = _clean_text(args.get("status"))
    if status:
        clauses.append("status = ?")
        params.append(status)

    year = _clean_text(args.get("year"))
    if year:
        clauses.append("year_semester = ?")
        params.append(year)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    sort_map = {
        "updated_at": "updated_at",
        "full_name": "LOWER(full_name)",
        "student_id": "LOWER(student_id)",
        "gpa": "COALESCE(gpa, -1)",
        "department": "LOWER(department)",
    }
    sort_col = sort_map.get(args.get("sort", ""), "updated_at")
    order = "ASC" if args.get("order", "desc").lower() == "asc" else "DESC"
    order_sql = f"ORDER BY {sort_col} {order}, id DESC"
    return where_sql, params, order_sql


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {key: row[key] for key in row.keys()}


def _safe_csv_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@"):
        return f"'{text}"
    return text


_STUDENT_FIELDS = (
    "student_id",
    "full_name",
    "email",
    "phone",
    "date_of_birth",
    "gender",
    "department",
    "year_semester",
    "gpa",
    "enrollment_date",
    "status",
    "address",
    "guardian_name",
    "guardian_phone",
    "notes",
)


def _insert_student_row(
    db: sqlite3.Connection,
    data: dict[str, Any],
    now: str,
    *,
    ignore_duplicates: bool = False,
) -> sqlite3.Cursor:
    verb = "INSERT OR IGNORE INTO" if ignore_duplicates else "INSERT INTO"
    values = tuple(data[field] for field in _STUDENT_FIELDS) + (now, now)
    return db.execute(
        f"""
        {verb} students (
            student_id, full_name, email, phone, date_of_birth, gender,
            department, year_semester, gpa, enrollment_date, status,
            address, guardian_name, guardian_phone, notes, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        values,
    )


def _import_student_records(
    db: sqlite3.Connection, records: list[Any]
) -> dict[str, Any]:
    """Validate and insert a list of student dicts, skipping duplicate Student IDs."""
    now = _utc_now_iso()
    inserted = 0
    skipped = 0
    invalid: list[dict[str, Any]] = []

    for idx, item in enumerate(records):
        data, errors = validate_student_payload(item)
        if errors or data is None:
            invalid.append({"index": idx, "fields": errors})
            continue
        cursor = _insert_student_row(db, data, now, ignore_duplicates=True)
        if cursor.rowcount > 0:
            inserted += 1
        else:
            skipped += 1

    db.commit()
    return {"inserted": inserted, "skipped": skipped, "invalid": invalid}


def register_routes(app: Flask) -> None:
    """Register web page and JSON API routes on the Flask app."""

    @app.route("/")
    def index() -> str:
        return render_template("index.html")

    @app.route("/api/students", methods=["GET"])
    def list_students() -> Response:
        db = get_db(app.config["DATABASE"])
        where_sql, params, order_sql = _build_filter_query(request.args)

        rows = db.execute(
            f"SELECT * FROM students {where_sql} {order_sql}", params
        ).fetchall()

        stats_row = db.execute(
            """
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN status = 'Active' THEN 1 ELSE 0 END) AS active_count,
                COUNT(DISTINCT department) AS departments_count,
                AVG(gpa) AS avg_gpa
            FROM students
            """
        ).fetchone()

        dept_rows = db.execute(
            "SELECT DISTINCT department FROM students ORDER BY LOWER(department) ASC"
        ).fetchall()

        return jsonify(
            {
                "students": [_row_to_dict(row) for row in rows],
                "departments": [row["department"] for row in dept_rows],
                "stats": {
                    "total": stats_row["total"] or 0,
                    "active": stats_row["active_count"] or 0,
                    "departments": stats_row["departments_count"] or 0,
                    "avg_gpa": (
                        round(float(stats_row["avg_gpa"]), 2)
                        if stats_row["avg_gpa"] is not None
                        else None
                    ),
                },
            }
        )

    @app.route("/api/students", methods=["POST"])
    def create_student() -> tuple[Response, int]:
        payload = request.get_json(silent=True)
        data, errors = validate_student_payload(payload)
        if errors or data is None:
            return jsonify({"error": "Validation failed.", "fields": errors}), 400

        db = get_db(app.config["DATABASE"])
        now = _utc_now_iso()
        try:
            cursor = _insert_student_row(db, data, now, ignore_duplicates=False)
            db.commit()
        except sqlite3.IntegrityError:
            return (
                jsonify(
                    {
                        "error": "A student with this Student ID already exists.",
                        "fields": {"student_id": "This Student ID is already registered."},
                    }
                ),
                409,
            )

        row = db.execute(
            "SELECT * FROM students WHERE id = ?", (cursor.lastrowid,)
        ).fetchone()
        return jsonify({"student": _row_to_dict(row)}), 201

    @app.route("/api/students/<int:record_id>", methods=["PUT"])
    def update_student(record_id: int) -> tuple[Response, int]:
        db = get_db(app.config["DATABASE"])
        existing = db.execute(
            "SELECT id FROM students WHERE id = ?", (record_id,)
        ).fetchone()
        if existing is None:
            return jsonify({"error": "Student record not found."}), 404

        payload = request.get_json(silent=True)
        data, errors = validate_student_payload(payload)
        if errors or data is None:
            return jsonify({"error": "Validation failed.", "fields": errors}), 400

        now = _utc_now_iso()
        try:
            db.execute(
                """
                UPDATE students SET
                    student_id = ?, full_name = ?, email = ?, phone = ?,
                    date_of_birth = ?, gender = ?, department = ?, year_semester = ?,
                    gpa = ?, enrollment_date = ?, status = ?, address = ?,
                    guardian_name = ?, guardian_phone = ?, notes = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    data["student_id"],
                    data["full_name"],
                    data["email"],
                    data["phone"],
                    data["date_of_birth"],
                    data["gender"],
                    data["department"],
                    data["year_semester"],
                    data["gpa"],
                    data["enrollment_date"],
                    data["status"],
                    data["address"],
                    data["guardian_name"],
                    data["guardian_phone"],
                    data["notes"],
                    now,
                    record_id,
                ),
            )
            db.commit()
        except sqlite3.IntegrityError:
            return (
                jsonify(
                    {
                        "error": "Another student already uses this Student ID.",
                        "fields": {"student_id": "This Student ID belongs to another student."},
                    }
                ),
                409,
            )

        row = db.execute("SELECT * FROM students WHERE id = ?", (record_id,)).fetchone()
        return jsonify({"student": _row_to_dict(row)}), 200

    @app.route("/api/students/<int:record_id>", methods=["DELETE"])
    def delete_student(record_id: int) -> tuple[Response, int]:
        db = get_db(app.config["DATABASE"])
        cursor = db.execute("DELETE FROM students WHERE id = ?", (record_id,))
        db.commit()
        if cursor.rowcount == 0:
            return jsonify({"error": "Student record not found."}), 404
        return jsonify({"deleted": record_id}), 200

    @app.route("/api/students/import-sample", methods=["POST"])
    def import_sample_students() -> tuple[Response, int]:
        db = get_db(app.config["DATABASE"])
        summary = _import_student_records(db, _load_sample_students())
        return jsonify({"inserted": summary["inserted"]}), 201

    @app.route("/api/students/import-json", methods=["POST"])
    def import_students_json() -> tuple[Response, int]:
        raw_payload: Any = None
        if "file" in request.files:
            uploaded = request.files["file"]
            try:
                raw_payload = json.loads(uploaded.read().decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return jsonify({"error": "Invalid UTF-8 JSON file."}), 400
        else:
            raw_payload = request.get_json(silent=True)

        if isinstance(raw_payload, dict) and isinstance(raw_payload.get("students"), list):
            records = raw_payload["students"]
        elif isinstance(raw_payload, list):
            records = raw_payload
        else:
            return (
                jsonify(
                    {
                        "error": "JSON must be an array of student objects or an object with a 'students' array."
                    }
                ),
                400,
            )

        db = get_db(app.config["DATABASE"])
        summary = _import_student_records(db, records)
        if summary["inserted"] == 0 and summary["skipped"] == 0 and summary["invalid"]:
            return (
                jsonify(
                    {
                        "error": "No valid student records found in JSON.",
                        **summary,
                    }
                ),
                400,
            )
        return jsonify(summary), 201

    @app.route("/api/students/export", methods=["GET"])
    def export_students_csv() -> Response:
        db = get_db(app.config["DATABASE"])
        where_sql, params, order_sql = _build_filter_query(request.args)
        rows = db.execute(
            f"SELECT * FROM students {where_sql} {order_sql}", params
        ).fetchall()

        columns = [*_STUDENT_FIELDS, "updated_at"]

        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(columns)
        for row in rows:
            writer.writerow([_safe_csv_cell(row[col]) for col in columns])

        return Response(
            buffer.getvalue(),
            mimetype="text/csv",
            headers={
                "Content-Disposition": 'attachment; filename="student_records.csv"'
            },
        )

    @app.route("/api/students/export-json", methods=["GET"])
    def export_students_json() -> Response:
        db = get_db(app.config["DATABASE"])
        where_sql, params, order_sql = _build_filter_query(request.args)
        rows = db.execute(
            f"SELECT * FROM students {where_sql} {order_sql}", params
        ).fetchall()

        records = [
            {field: row[field] for field in _STUDENT_FIELDS} for row in rows
        ]
        return Response(
            json.dumps(records, indent=2),
            mimetype="application/json",
            headers={
                "Content-Disposition": 'attachment; filename="student_records.json"'
            },
        )


# Vercel and other WSGI hosts import this module-level Flask application.
app = create_app()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, debug=False)
