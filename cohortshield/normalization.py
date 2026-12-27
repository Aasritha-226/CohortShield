"""Documented and conservative clinical value normalization rules."""

from __future__ import annotations

import re
from decimal import Decimal

from .validation import parse_decimal


# Ingredient aliases reviewed against the supplied descriptions. A label maps
# only when exactly one known ingredient is present; combinations stay unmapped.
_INGREDIENT_ALIASES: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.I), generic)
    for pattern, generic in (
        (r"\bmetformin(?:\s+(?:hydrochloride|hcl))?\b", "metformin"),
        (r"\blisinopril\b", "lisinopril"),
        (r"\bhydrochlorothiazide\b", "hydrochlorothiazide"),
        (r"\bamlodipine\b", "amlodipine"),
        (r"\bepoetin\s+alfa\b", "epoetin alfa"),
        (r"\bsimvastatin\b", "simvastatin"),
        (r"\bnitroglycerin\b", "nitroglycerin"),
        (r"\bdigoxin\b", "digoxin"),
        (r"\bwarfarin(?:\s+sodium)?\b", "warfarin"),
        (r"\bverapamil(?:\s+hydrochloride)?\b", "verapamil"),
        (r"\bclopidogrel\b", "clopidogrel"),
        (r"\balbuterol\b", "albuterol"),
        (r"\bfluticasone\s+propionate\b", "fluticasone propionate"),
        (r"\bcisplatin\b", "cisplatin"),
        (r"\bpaclitaxel\b", "paclitaxel"),
        (r"\bacetaminophen\b", "acetaminophen"),
        (r"\bfurosemide\b", "furosemide"),
        (r"\betoposide\b", "etoposide"),
        (r"\bnaproxen(?:\s+sodium)?\b", "naproxen"),
        (r"\bcarvedilol\b", "carvedilol"),
        (r"\bibuprofen\b", "ibuprofen"),
        (r"\blosartan(?:\s+potassium)?\b", "losartan"),
        (r"\balteplase\b", "alteplase"),
        (r"\balendronic\s+acid\b", "alendronic acid"),
        (r"\bleuprolide\s+acetate\b", "leuprolide acetate"),
        (r"\bdocetaxel\b", "docetaxel"),
        (r"\bprednisone\b", "prednisone"),
        (r"\bnaproxen\b", "naproxen"),
        (r"\bepinephrine\b", "epinephrine"),
        (r"\bglipizide\b", "glipizide"),
        (r"\batorvastatin\b", "atorvastatin"),
        (r"\bcephalexin\b", "cephalexin"),
        (r"\bwarfarin\b", "warfarin"),
        (r"\bdoxycycline\b", "doxycycline"),
        (r"\bgabapentin\b", "gabapentin"),
        (r"\bomeprazole\b", "omeprazole"),
        (r"\bsertraline\b", "sertraline"),
        (r"\btramadol\b", "tramadol"),
    )
)

_UNIT_ALIASES = {
    "[iu]/l": "U/L",
    "u/l": "U/L",
    "g/l": "g/L",
    "g/dl": "g/dL",
    "ml/min/{1.73_m2}": "mL/min/{1.73_m2}",
    "ml/min": "mL/min",
    "%": "%",
}


def generic_drug_name(description: str | None) -> str | None:
    label = (description or "").strip()
    if re.search(r"\s/\s|\s\+\s", label):
        return None
    matches = {generic for pattern, generic in _INGREDIENT_ALIASES if pattern.search(label)}
    return next(iter(matches)) if len(matches) == 1 else None


def generic_name_case_sql(description_expression: str) -> str:
    """Build a CASE from the fixed ingredient allowlist for the bulk pipeline."""
    description = f"coalesce({description_expression}, '')"
    combinations = f"regexp_matches({description}, '\\s/\\s|\\s\\+\\s')"
    grouped: dict[str, list[str]] = {}
    for pattern, generic in _INGREDIENT_ALIASES:
        grouped.setdefault(generic, []).append(pattern.pattern)
    matchers = {
        generic: "(" + " OR ".join(
            f"regexp_matches(lower({description}), '{pattern}')" for pattern in patterns
        ) + ")"
        for generic, patterns in grouped.items()
    }
    ambiguous = " + ".join(f"CASE WHEN {matcher} THEN 1 ELSE 0 END" for matcher in matchers.values()) + " > 1"
    clauses = [f"WHEN {matcher} THEN '{generic}'" for generic, matcher in matchers.items()]
    return "CASE WHEN " + combinations + " OR (" + ambiguous + ") THEN NULL " + " ".join(clauses) + " ELSE NULL END"


def identifies_metformin(description: str | None, generic_name: str | None = None) -> bool:
    return generic_name == "metformin" or bool(re.search(r"\bmetformin\b", description or "", re.I))


def normalize_observation(code: str, raw_value: str, raw_unit: str) -> tuple[str | None, Decimal | None, str | None, str | None]:
    """Return (clean value text, numeric canonical value, unit, flag).

    Known code-specific rules:
    - 10834-0 uses g/L; g/dL values are multiplied by 10.
    - 1742-6, 1920-8, and 6768-6 accept `[iU]/L` as the label alias `U/L`.
    - 33914-3 requires indexed mL/min/{1.73_m2}; unindexed mL/min is kept
      as an incompatible unit because no body-surface-area conversion is possible.
    - HbA1c 4548-4 accepts `%` only for the reference research calculation.
    """
    value_text = (raw_value or "").strip() or None
    unit_text = (raw_unit or "").strip()
    lower = unit_text.casefold()
    numeric: Decimal | None = None
    parse_error: str | None = None
    if value_text is not None:
        try:
            numeric = parse_decimal(value_text)
        except ValueError:
            parse_error = "NON_NUMERIC_VALUE"

    if not unit_text:
        flag = "MISSING_UNIT"
        if code == "4548-4" and parse_error:
            flag = "HBA1C_NON_NUMERIC_VALUE"
        elif code == "4548-4":
            flag = "HBA1C_MISSING_UNIT"
        return value_text, numeric, None, flag

    canonical = _UNIT_ALIASES.get(lower, unit_text)
    if code == "10834-0" and lower == "g/dl":
        if numeric is not None:
            numeric *= Decimal(10)
        canonical = "g/L"
    if code == "10834-0" and lower not in {"g/l", "g/dl"}:
        return value_text, numeric, None, "UNIT_INCOMPATIBLE_WITH_CODE"
    if code in {"1742-6", "1920-8", "6768-6"} and lower not in {"u/l", "[iu]/l"}:
        return value_text, numeric, None, "UNIT_INCOMPATIBLE_WITH_CODE"
    if code == "33914-3" and lower != "ml/min/{1.73_m2}":
        return value_text, numeric, None, "UNIT_INCOMPATIBLE_WITH_CODE"
    if code == "4548-4":
        if lower != "%":
            return value_text, numeric, None, "HBA1C_UNIT_INCOMPATIBLE"
        if parse_error or numeric is None:
            return value_text, None, "%", "HBA1C_NON_NUMERIC_VALUE"
        return value_text, numeric, "%", None
    return value_text, numeric, canonical, None

