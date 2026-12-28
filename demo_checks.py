"""Reproduce validation, query boundaries, and privacy on a tiny synthetic fixture."""

import csv
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from clinical_store import load_tables
from research import count_patients, public_count


FIXTURE = {
    "patients": [
        ("Id", "BIRTHDATE", "DEATHDATE", "FIRST"),
        ("practice-a", "2007-04-10", "", "Practice Name"),
        ("practice-b", "2007-04-11", "", "Practice Name"),
        ("practice-c", "1990-01-01", "", "Practice Name"),
        ("practice-d", "1990-01-01", "", "Practice Name"),
        ("practice-e", "1990-01-01", "", "Practice Name"),
    ],
    "conditions": [
        ("PATIENT", "START", "STOP", "CODE"),
        ("practice-a", "2025-04-20", "", "44054006"),
        ("practice-a", "2025-04-20", "", "44054006"),
        ("practice-b", "2025-01-01", "", "44054006"),
        ("practice-c", "2025-01-01", "", "44054006"),
        ("practice-d", "2025-01-01", "", "44054006"),
        ("practice-e", "2025-01-01", "", "46635009"),
        ("unknown-practice-id", "2025-04-01", "", "44054006"),
    ],
    "medications": [
        ("PATIENT", "START", "STOP", "CODE", "DESCRIPTION"),
        ("practice-a", "2025-04-10T09:00:00Z", "2025-04-11", "860975", "Metformin 500 MG"),
        *((f"practice-{letter}", "2025-04-10T09:00:00Z", "", "860975", "Metformin 500 MG")
          for letter in "bcde"),
        ("practice-b", "2025-04-20", "", "860975", "Metformin 500 MG"),
    ],
    "observations": [
        ("PATIENT", "DATE", "CODE", "VALUE", "UNITS", "TYPE"),
        ("practice-a", "2025-04-12", "4548-4", "6.2", "%", "numeric"),
        ("practice-a", "2025-04-15", "4548-4", "6.4", "%", "numeric"),
        ("practice-b", "2025-04-22", "4548-4", "6.3", "%", "numeric"),
        ("practice-c", "2025-04-10T17:00:00Z", "4548-4", "6.1", "%", "numeric"),
        ("practice-d", "2025-04-12", "4548-4", "5.7", "%", "numeric"),
        ("practice-e", "2025-04-12", "4548-4", "6.8", "%", "numeric"),
        ("practice-a", "2025-04-12", "4548-4", "6.2", "mg/dL", "numeric"),
        ("practice-a", "2025-02-30", "4548-4", "6.2", "%", "numeric"),
    ],
}


def private_ids_linked(db):
    original_ids = {row[0] for row in FIXTURE["patients"][1:]}
    stored_ids = {row[0] for row in db.execute("SELECT patient_id FROM patients")}
    if len(stored_ids) != len(original_ids) or not stored_ids.isdisjoint(original_ids):
        return False

    # Each lookup identifies a specific fixture record for A without using its stored ID.
    patient_a_lookups = (
        "SELECT patient_id FROM patients WHERE birth_date = '2007-04-10'",
        "SELECT patient_id FROM conditions WHERE start_date = '2025-04-20'",
        "SELECT patient_id FROM medications WHERE stop_date = '2025-04-11'",
        "SELECT patient_id FROM observations WHERE lab_date = '2025-04-15'",
    )
    matches = [db.execute(statement).fetchall() for statement in patient_a_lookups]
    patient = matches[0]
    return (len(patient) == 1 and all(rows == patient for rows in matches)
            and db.execute("PRAGMA foreign_key_check").fetchone() is None)


def demo_checks():
    with tempfile.TemporaryDirectory() as directory, closing(sqlite3.connect(":memory:")) as db:
        folder = Path(directory)
        for table, rows in FIXTURE.items():
            with (folder / f"{table}.csv").open("w", newline="", encoding="utf-8") as stream:
                csv.writer(stream).writerows(rows)
        # The fixture is disposable. The production build uses its own random, local key.
        load_tables(db, folder, b"synthetic fixture only")
        audited = set(db.execute("SELECT source, reason FROM audit"))
        protected = public_count(db, {})
        return [
            check("Wrong HbA1c unit", "mg/dL for a percent lab", "unit_mismatch",
                  ("observations", "unit_mismatch") in audited),
            check("Impossible date", "30 February in an observation", "invalid_date",
                  ("observations", "invalid_date") in audited),
            check("Unknown patient", "Diagnosis references a missing patient", "unknown_patient",
                  ("conditions", "unknown_patient") in audited),
            check("Small cohort", "Research question on a five-patient fixture", "Count suppressed",
                  protected.get("status") == "suppressed" and "count" not in protected),
            check("Exact duplicate", "Identical diagnosis repeated", "duplicate_row",
                  ("conditions", "duplicate_row") in audited),
            check("Boundary rules", "Same day, exact threshold, first prescription, unique patient",
                  "Expected fixture result confirmed", count_patients(db, {"threshold": 5.7}) == 1),
            check("Private IDs", "Find synthetic patient A in all four tables",
                  "Original ID replaced and new ID matches across all four tables",
                  private_ids_linked(db)),
        ]


def check(label, input_description, result, passed):
    return {"label": label, "input": input_description,
            "result": result if passed else "Unexpected response", "passed": passed}
