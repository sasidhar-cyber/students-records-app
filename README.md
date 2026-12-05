# ScholarVault — Student Records Website

A web application built with Flask and SQLite for recording, searching, filtering, editing, and exporting student details.

## Features

- **Full Student Profiles**: Student ID, full name, email, phone, date of birth, gender, department/program, academic year, GPA (0.00–4.00), enrollment date, status (`Active`, `On Leave`, `Graduated`, `Inactive`), guardian/emergency contact, address, and notes.
- **Dashboard Summary**: Live totals for registered students, active enrollments, distinct departments, and average GPA.
- **Instant Search & Filtering**: Search across ID, name, email, phone, or department; filter by department, academic year, or status; sort by update time, name, ID, GPA, or department.
- **Detail Drawer & Modal Forms**: View full student profiles in a slide-over drawer, add/edit via a validated modal form, and confirm deletions cleanly.
- **JSON & CSV Import/Export**: Import student records from a `.json` file (like the included `students.json`), export filtered or full records to `student_records.json` or `student_records.csv`, or load sample records with one click.

## Running Locally

```bash
python app.py
```

Then open <http://127.0.0.1:5000> in your browser. Data is stored locally in `students.db`.

## Running Tests

```bash
python -m unittest discover -s tests -v
```
