"""Validate research filters and return an aggregate response."""

import json
import math
import re
from pathlib import Path

from clinical_store import HBA1C


MIN_COUNT = 10
SQL_FILE = Path(__file__).with_name("cohort.sql")
FILTERS = {"mode", "diagnosis", "drug", "lab", "threshold", "age", "days"}


def read_metadata(database, name):
    (value,) = database.execute("SELECT value FROM metadata WHERE name = ?", (name,)).fetchone()
    return json.loads(value)


def text_filter(filters, name, pattern):
    value = filters.get(name)
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError(f"Invalid {name} filter")
    return value.lower()


def number_filter(filters, name, minimum, maximum, number_type):
    value = filters.get(name)
    if value is None:
        return None
    if type(value) not in number_type or not minimum <= value <= maximum or not math.isfinite(value):
        raise ValueError(f"Invalid {name} filter")
    return value


def query_parameters(filters):
    if not isinstance(filters, dict) or set(filters) - FILTERS:
        raise ValueError("Only the listed research filters are allowed")
    mode = filters.get("mode", "cohort")
    if mode not in ("cohort", "general"):
        raise ValueError("Choose cohort or general mode")
    parameters = {
        "diagnosis": text_filter(filters, "diagnosis", r"[0-9]{1,18}"),
        "drug": text_filter(filters, "drug", r"[a-zA-Z0-9 /-]{1,100}"),
        "lab": text_filter(filters, "lab", r"[0-9]{1,18}(?:-[0-9]{1,8})?|QALY|DALY|QOLS"),
        "threshold": number_filter(filters, "threshold", -1_000_000, 1_000_000, (int, float)),
        "age": number_filter(filters, "age", 0, 130, (int,)),
        "days": number_filter(filters, "days", 1, 36500, (int,)),
    }
    if parameters["lab"]:
        parameters["lab"] = parameters["lab"].upper()
    if mode == "general":
        if parameters["age"] is not None or parameters["days"] is not None:
            raise ValueError("Use cohort mode for age at treatment or a post-treatment window")
        if not any(parameters[name] for name in ("diagnosis", "drug", "lab")):
            raise ValueError("Choose at least one diagnosis, drug, or lab filter")
        if (parameters["lab"] is None) != (parameters["threshold"] is None):
            raise ValueError("A lab code and threshold must be supplied together")
    elif parameters["lab"] not in (None, HBA1C) and parameters["threshold"] is None:
        raise ValueError("Enter a threshold when changing the lab code")
    return mode, parameters


def count_patients(database, filters):
    mode, params = query_parameters(filters)
    lab = params["lab"] or (HBA1C if mode == "cohort" else None)
    units = read_metadata(database, "units")
    if lab is not None and lab not in units:
        raise ValueError("No supported numeric unit for that lab code")
    params["unit"] = units.get(lab)
    if mode == "cohort":
        statement = SQL_FILE.read_text(encoding="utf-8")
    else:
        statement = """
            SELECT COUNT(*) FROM patients AS p
            WHERE (:diagnosis IS NULL OR EXISTS (
                SELECT 1 FROM conditions AS c
                WHERE c.patient_id = p.patient_id AND c.diagnosis_code = :diagnosis
            ))
            AND (:drug IS NULL OR EXISTS (
                SELECT 1 FROM medications AS m
                WHERE m.patient_id = p.patient_id AND m.drug_name = :drug
            ))
            AND (:lab IS NULL OR EXISTS (
                SELECT 1 FROM observations AS o
                WHERE o.patient_id = p.patient_id AND o.lab_code = :lab
                  AND o.unit = :unit AND o.lab_value > :threshold
            ));
        """
    (count,) = database.execute(statement, params).fetchone()
    return count


def public_count(database, filters):
    count = count_patients(database, filters)
    if count < MIN_COUNT:
        return {"status": "suppressed", "message": "This cohort is below the minimum group size of 10."}
    return {"status": "ok", "count": count}
