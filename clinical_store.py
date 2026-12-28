"""Build the local warehouse from the four Synthea CSV extracts."""

import csv
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sqlite3
import tempfile
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime
from pathlib import Path


FIELDS = {
    "patients": {"Id", "BIRTHDATE", "DEATHDATE"},
    "conditions": {"PATIENT", "START", "STOP", "CODE"},
    "medications": {"PATIENT", "START", "STOP", "CODE", "DESCRIPTION"},
    "observations": {"PATIENT", "DATE", "CODE", "VALUE", "UNITS", "TYPE"},
}
DATABASE_NAME = "warehouse.sqlite3"
HBA1C = "4548-4"
SYNTHEA_OBSERVATION_CODES = {"QALY", "DALY", "QOLS"}
BRAND_INGREDIENTS = {
    "1359133": "ethinyl estradiol / norethindrone / ferrous fumarate",
    "1367439": "etonogestrel / ethinyl estradiol",
    "1605257": "levonorgestrel", "1856546": "levonorgestrel", "807283": "levonorgestrel",
    "1946840": "abemaciclib", "205532": "dornase alfa",
    "748856": "drospirenone / ethinyl estradiol",
    "748879": "levonorgestrel / ethinyl estradiol",
    "748962": "norethindrone", "749762": "levonorgestrel / ethinyl estradiol",
    "749785": "norgestimate / ethinyl estradiol", "749882": "norethindrone / mestranol",
    "751905": "norgestimate / ethinyl estradiol", "757594": "norethindrone",
    "831533": "norethindrone", "978950": "estradiol valerate / dienogest",
    "856980": "acetaminophen / hydrocodone",
}

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE patients (patient_id TEXT PRIMARY KEY, birth_date TEXT, death_date TEXT);
CREATE TABLE conditions (
    patient_id TEXT REFERENCES patients, start_date TEXT, stop_date TEXT, diagnosis_code TEXT
);
CREATE TABLE medications (
    patient_id TEXT REFERENCES patients, start_date TEXT, stop_date TEXT,
    drug_code TEXT, drug_name TEXT
);
CREATE TABLE observations (
    patient_id TEXT REFERENCES patients, lab_date TEXT, lab_code TEXT, lab_value REAL,
    unit TEXT, value_type TEXT
);
CREATE TABLE audit (source TEXT, source_row INTEGER, reason TEXT);
CREATE TABLE metadata (name TEXT PRIMARY KEY, value TEXT);
"""


class BadRow(ValueError):
    """A validation failure with a code safe for the audit log."""


def csv_records(folder, source):
    with (folder / f"{source}.csv").open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        if not FIELDS[source].issubset(reader.fieldnames or ()):
            raise ValueError(f"{source}.csv is missing required columns")
        for number, row in enumerate(reader, 2):
            yield number, row


def calendar_date(value, optional=False):
    value = value.strip()
    if not value:
        if optional:
            return None
        raise BadRow("missing_date")
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[T ].+)?", value):
            raise ValueError
        day = date.fromisoformat(value[:10])
        if len(value) > 10:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        return day.isoformat()
    except ValueError as error:
        raise BadRow("invalid_date") from error


def catalog_code(value, source):
    value = value.strip()
    if source == "observations" and value in SYNTHEA_OBSERVATION_CODES:
        return value
    if not re.fullmatch(r"[0-9]{1,18}(?:-[0-9]{1,8})?", value):
        raise BadRow("missing_or_invalid_code")
    return value


def group_drug(code, description):
    if code == "860975":
        return "metformin"
    if code in BRAND_INGREDIENTS:
        return BRAND_INGREDIENTS[code]
    text = " ".join(description.lower().split())
    if re.search(r"\bmetformin\b", text):
        return "metformin"
    text = re.sub(r"\[[^\]]*\]", "", text).strip()
    ingredients = []
    for part in re.split(r"\s+/\s+", text):
        part = re.sub(r"^(?:abuse-deterrent |nda\d+ |\d+\.?\d*\s*(?:hr|ml|actuat)\s+)+", "", part)
        part = re.split(r"\s+\d+(?:\.\d+)?\s*(?:mg|ml|unt|mcg|g\b|%)", part, maxsplit=1)[0]
        part = re.sub(r"\s+(?:transdermal patch|macrocrystals|hydrochloride|hydrocholoride)$", "", part)
        part = re.sub(r"[^a-z0-9 -]", "", part).strip()
        if part:
            ingredients.append(part)
    return " / ".join(ingredients) if ingredients else f"rxnorm {code}"


def reference_units(folder):
    seen = defaultdict(Counter)
    for _, row in csv_records(folder, "observations"):
        if row.get("TYPE") == "numeric" and row.get("CODE") and row.get("UNITS") is not None:
            seen[row["CODE"].strip()][row["UNITS"].strip()] += 1
    result = {code: min(counts, key=lambda unit: (-counts[unit], unit)) for code, counts in seen.items()}
    result[HBA1C] = "%"
    return result


def normalize(source, row, patient_id, units):
    if source == "patients":
        birth = calendar_date(row["BIRTHDATE"])
        death = calendar_date(row["DEATHDATE"], optional=True)
        if death and death < birth:
            raise BadRow("reversed_dates")
        return patient_id, birth, death
    code = catalog_code(row["CODE"], source)
    if source in {"conditions", "medications"}:
        start = calendar_date(row["START"])
        stop = calendar_date(row["STOP"], optional=True)
        if stop and stop < start:
            raise BadRow("reversed_dates")
        result = (patient_id, start, stop, code)
        if source == "medications":
            return (*result, group_drug(code, row["DESCRIPTION"]))
        return result
    day = calendar_date(row["DATE"])
    unit = row["UNITS"].strip()
    kind = row["TYPE"].strip().lower()
    if kind == "text" and code != HBA1C:
        if not row["VALUE"].strip():
            raise BadRow("missing_lab_value")
        return patient_id, day, code, None, "", kind
    if kind != "numeric":
        raise BadRow("invalid_lab_type")
    try:
        value = float(row["VALUE"])
    except ValueError as error:
        raise BadRow("missing_or_invalid_lab_value") from error
    if not math.isfinite(value):
        raise BadRow("missing_or_invalid_lab_value")
    if unit != units.get(code, unit):
        raise BadRow("unit_mismatch")
    return patient_id, day, code, value, unit, kind


def private_key(state_dir):
    path = state_dir / "patient-id.key"
    try:
        with path.open("xb") as stream:
            stream.write(secrets.token_bytes(32))
    except FileExistsError:
        pass
    key = path.read_bytes()
    if len(key) != 32:
        raise ValueError("Invalid local patient ID key")
    return key


def load_tables(database, folder, key):
    database.executescript(SCHEMA)
    units = reference_units(folder)
    patient_ids = {}
    receipt = {}
    inserts = {"patients": "?,?,?", "conditions": "?,?,?,?", "medications": "?,?,?,?,?",
               "observations": "?,?,?,?,?,?"}
    for source, placeholders in inserts.items():
        stats = Counter()
        reasons = Counter()
        accepted, rejected = [], []
        seen = set()
        date_field = {"patients": "BIRTHDATE", "conditions": "START",
                      "medications": "START", "observations": "DATE"}[source]
        for line, row in csv_records(folder, source):
            stats["input"] += 1
            try:
                if None in row or None in row.values():
                    raise BadRow("invalid_column_count")
                original = row["Id" if source == "patients" else "PATIENT"].strip()
                if not original:
                    raise BadRow("missing_patient_id")
                if source == "patients":
                    patient_id = hmac.digest(key, original.encode(), "sha256")[:16].hex()
                elif original in patient_ids:
                    patient_id = patient_ids[original]
                else:
                    raise BadRow("unknown_patient")
                record = normalize(source, row, patient_id, units)
                if source == "patients" and original in patient_ids:
                    raise BadRow("duplicate_patient_id")
                # Use all original fields for exact-duplicate detection. The digest is transient.
                signature = hashlib.blake2b(repr(tuple(row.values())).encode(), digest_size=16).digest()
                if signature in seen:
                    raise BadRow("duplicate_row")
                seen.add(signature)
                if source == "patients":
                    patient_ids[original] = patient_id
                accepted.append(record)
                stats["accepted"] += 1
                stats["timestamps_to_dates"] += len(row[date_field].strip()) > 10
                if source != "observations":
                    optional = "DEATHDATE" if source == "patients" else "STOP"
                    stats["optional_dates_blank"] += not row[optional].strip()
                if source == "medications":
                    stats["drug_names_standardized"] += record[-1] != row["DESCRIPTION"].strip()
                if source == "observations":
                    stats["numeric_values_parsed"] += record[-1] == "numeric"
                    stats["text_values_omitted"] += record[-1] == "text"
            except BadRow as error:
                reason = str(error)
                stats["rejected"] += 1
                reasons[reason] += 1
                rejected.append((source, line, reason))
            if len(accepted) + len(rejected) >= 5000:
                database.executemany(f"INSERT INTO {source} VALUES ({placeholders})", accepted)
                database.executemany("INSERT INTO audit VALUES (?,?,?)", rejected)
                accepted.clear()
                rejected.clear()
        database.executemany(f"INSERT INTO {source} VALUES ({placeholders})", accepted)
        database.executemany("INSERT INTO audit VALUES (?,?,?)", rejected)
        receipt[source] = {"input": 0, "accepted": 0, "rejected": 0, **stats, "reasons": dict(reasons)}
    database.executescript("""
        CREATE INDEX diagnosis_lookup ON conditions (diagnosis_code, patient_id);
        CREATE INDEX drug_lookup ON medications (drug_name, patient_id, start_date);
        CREATE INDEX lab_lookup ON observations (lab_code, patient_id, lab_date, lab_value);
    """)
    database.executemany("INSERT INTO metadata VALUES (?, ?)", (
        ("receipt", json.dumps(receipt)), ("units", json.dumps(units)), ("schema_version", "1"),
    ))
    database.commit()
    return receipt


def build_warehouse(folder, state_dir):
    for source in FIELDS:
        if not (folder / f"{source}.csv").is_file():
            raise ValueError(f"Missing {source}.csv in the selected data folder")
    state_dir.mkdir(parents=True, exist_ok=True)
    key = private_key(state_dir)
    file = tempfile.NamedTemporaryFile(prefix="warehouse-", suffix=".sqlite3", dir=state_dir, delete=False)
    temporary = Path(file.name)
    file.close()
    try:
        with closing(sqlite3.connect(temporary)) as database:
            receipt = load_tables(database, folder, key)
        temporary.replace(state_dir / DATABASE_NAME)
        return receipt
    finally:
        temporary.unlink(missing_ok=True)


def open_warehouse(state_dir):
    uri = (state_dir / DATABASE_NAME).resolve().as_uri()
    return sqlite3.connect(f"{uri}?mode=ro", uri=True)
