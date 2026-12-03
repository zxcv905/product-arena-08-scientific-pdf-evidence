#!/usr/bin/env python3
"""Conservative semantic-invariant guard for human/Agent academic edits.

This program never rewrites prose. It compares protected surface markers and
validates an editable ledger. A clean report is not proof of semantic equivalence.
"""

import argparse
import bisect
import json
import re
import sys
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

TOOL_NAME = "semantic-polish-guard"
VERSION = "2.0.0"
CATEGORIES = (
    "numeric",
    "unit",
    "citation",
    "doi",
    "figure_table",
    "math",
    "negation",
    "hedge",
    "causal_modal",
)
CHANGE_TYPES = frozenset(
    {
        "grammar",
        "syntax",
        "terminology",
        "style",
        "clarity",
        "punctuation",
        "spelling",
        "word_choice",
        "conciseness",
        "register",
        "abbreviation",
        "other",
    }
)
SEMANTIC_CAVEAT = (
    "Token/marker comparison and a valid ledger do not prove semantic equivalence; "
    "a qualified human or the editing Agent must read the before/after prose and "
    "resolve every review finding in context."
)


class InputError(Exception):
    """An input, schema, or invocation error suitable for a concise diagnostic."""


class GuardArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(1, f"{self.prog}: error: {message}\n")


def line_starts(text):
    starts = [0]
    for match in re.finditer(r"\r\n|\r|\n", text):
        starts.append(match.end())
    return starts


def located_occurrence(text, starts, start, end, category):
    line_index = bisect.bisect_right(starts, start) - 1
    end_line_index = bisect.bisect_right(starts, end) - 1
    return {
        "category": category,
        "text": text[start:end],
        "start": start,
        "end": end,
        "line": line_index + 1,
        "column": start - starts[line_index] + 1,
        "end_line": end_line_index + 1,
        "end_column": end - starts[end_line_index] + 1,
    }


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InputError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def read_text(path, label):
    if not path.is_file():
        raise InputError(f"{label} is not a regular file: {path}")
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            return handle.read()
    except (OSError, UnicodeError) as exc:
        raise InputError(f"cannot read {label} as UTF-8 text: {path}: {exc}") from exc


def read_json(path, label):
    text = read_text(path, label)
    try:
        return json.loads(text, object_pairs_hook=unique_object)
    except json.JSONDecodeError as exc:
        raise InputError(
            f"invalid JSON in {label}: {path}: line {exc.lineno}, "
            f"column {exc.colno}: {exc.msg}"
        ) from exc


# Numeric boundaries deliberately permit an immediately following unit (10mg).
NUM_CORE = (
    r"(?:[+\-\u2212]\s*)?"
    r"(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d*)?|\.\d+)"
    r"(?:[eE][+\-]?\d+)?"
)
NUMERIC_RE = re.compile(rf"(?<![\w.]){NUM_CORE}(?![\d.])")

UNIT_BASE = (
    r"(?:mg/kg|ug/kg|µg/kg|μg/kg|g/kg|kg/m\^3|g/cm\^3|"
    r"mol/L|mmol/L|umol/L|µmol/L|μmol/L|nmol/L|mol/mL|"
    r"km/h|m/s|cm/s|mm/s|m/s\^2|m/s²|"
    r"ppm|ppb|ppt|"
    r"kilograms?|grams?|milligrams?|micrograms?|"
    r"kilometers?|kilometres?|meters?|metres?|centimeters?|centimetres?|"
    r"millimeters?|millimetres?|micrometers?|micrometres?|nanometers?|nanometres?|"
    r"liters?|litres?|milliliters?|millilitres?|microliters?|microlitres?|"
    r"hours?|hrs?|minutes?|mins?|seconds?|secs?|milliseconds?|"
    r"°C|°F|°K|℃|℉|"
    r"kg|mg|ug|µg|μg|ng|pg|g|km|cm|mm|um|µm|μm|nm|pm|m|"
    r"kL|mL|uL|µL|μL|nL|L|kPa|MPa|GPa|Pa|bar|atm|"
    r"kHz|MHz|GHz|THz|Hz|kJ|MJ|J|kcal|cal|kW|MW|W|"
    r"kV|mV|uV|µV|μV|V|kA|mA|uA|µA|μA|A|"
    r"kmol|mmol|umol|µmol|μmol|nmol|mol|"
    r"ks|ms|us|µs|μs|ns|ps|s|h|min|K|M|%)"
)
UNIT_SUFFIX = r"(?:\s*(?:\^\s*\{?[+\-\u2212]?\d+\}?|[²³]))?"
UNIT_RE = re.compile(
    rf"(?<![\w.]){NUM_CORE}\s*{UNIT_BASE}{UNIT_SUFFIX}(?![A-Za-z])"
)

DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Z0-9]+", re.IGNORECASE)

CITATION_RES = (
    re.compile(
        r"\\[A-Za-z]*cite[A-Za-z]*\s*"
        r"(?:\[[^\]\r\n]*\]\s*){0,2}\{[^{}\r\n]+\}",
        re.IGNORECASE,
    ),
    re.compile(r"\[@[^\]\r\n]+\]"),
    re.compile(
        r"\[\d+(?:\s*[-–—]\s*\d+)?"
        r"(?:\s*[,;]\s*\d+(?:\s*[-–—]\s*\d+)?)*\]"
    ),
    # Broad author-year candidates: conservative review is preferable to a miss.
    re.compile(
        r"\((?=[^()\r\n]{0,300}\b(?:19|20)\d{2}[a-z]?\b)"
        r"(?=[^()\r\n]*[A-Za-z])[^()\r\n]{1,300}\)"
    ),
    re.compile(
        r"\b[A-Z][A-Za-z'’\-]+"
        r"(?:\s+(?:et\s+al\.?|and\s+[A-Z][A-Za-z'’\-]+|"
        r"&\s*[A-Z][A-Za-z'’\-]+))?\s*"
        r"\((?:19|20)\d{2}[a-z]?\)"
    ),
)

FIGURE_TABLE_RES = (
    re.compile(
        r"\b(?:(?:Extended\s+Data|Supplementary)\s+)?"
        r"(?:Figure|Fig\.?|Table|Tab\.?)\s*"
        r"(?:S\s*)?[A-Z]?\d+(?:[.:_-]?[A-Za-z0-9]+)*",
        re.IGNORECASE,
    ),
    re.compile(r"(?:图|表)\s*(?:S\s*)?[A-Z]?\d+(?:[.:_-]?[A-Za-z0-9]+)*"),
    re.compile(
        r"\\(?:ref|eqref|autoref|pageref|cref|Cref|labelcref)\s*"
        r"\{[^{}\r\n]+\}"
    ),
    re.compile(r"!\[[^\]\r\n]*\]\([^)\r\n]+\)"),
    re.compile(r"!\[[^\]\r\n]*\]\[[^\]\r\n]*\]"),
    re.compile(
        r"\\includegraphics\s*(?:\[[^\]\r\n]*\]\s*)?\{[^{}\r\n]+\}"
    ),
)

MATH_RES = (
    re.compile(
        r"\\begin\{(?:equation|align|gather|multline|eqnarray|math|displaymath)\*?\}"
        r".*?"
        r"\\end\{(?:equation|align|gather|multline|eqnarray|math|displaymath)\*?\}",
        re.DOTALL,
    ),
    re.compile(r"(?<!\\)\$\$.*?(?<!\\)\$\$", re.DOTALL),
    re.compile(r"\\\[.*?\\\]", re.DOTALL),
    re.compile(r"\\\(.*?\\\)", re.DOTALL),
    re.compile(r"(?<![\\$])\$(?!\$)(?:\\.|[^$\\\r\n])+(?<!\\)\$(?!\$)"),
)


def lexical_regex(english, chinese=()):
    english_part = (
        rf"(?<![A-Za-z_])(?:{english})(?![A-Za-z_])" if english else r"(?!)"
    )
    chinese_part = rf"(?:{chinese})" if chinese else r"(?!)"
    return re.compile(rf"{english_part}|{chinese_part}", re.IGNORECASE)


NEGATION_RE = lexical_regex(
    r"n't|not|no|never|neither|nor|none|nobody|nothing|nowhere|"
    r"cannot|can’t|can't|without|hardly|scarcely|seldom|rarely",
    r"并不是|并非|并没有|没有|未必|不会|不能|不可|不再|无效|否认|缺乏|未|无|不|非",
)
HEDGE_RE = lexical_regex(
    r"to\s+some\s+extent|in\s+part|may|might|could|possibly|probably|"
    r"potentially|approximately|about|around|likely|unlikely|appears?|"
    r"seems?|suggests?|suggested|suggesting|indicates?|indicated|"
    r"indicating|tends?|tended|somewhat|relatively|generally|typically|"
    r"usually|often|sometimes|largely|primarily|mainly|roughly|nearly",
    r"在一定程度上|一定程度上|可能|或许|也许|大概|大约|约|似乎|"
    r"表明|提示|倾向于|相对|通常|一般|往往|有时|主要|大致|接近",
)
CAUSAL_MODAL_RE = lexical_regex(
    r"associated\s+with|correlated\s+with|linked\s+to|due\s+to|"
    r"because\s+of|because|caused\s+by|causes?|caused|causing|"
    r"leads?\s+to|led\s+to|results?\s+in|resulted\s+in|resulting\s+in|"
    r"contributes?\s+to|contributed\s+to|drives?|drove|driven|"
    r"induces?|induced|attributable\s+to|therefore|thus|consequently|hence|"
    r"demonstrates?|demonstrated|proves?|proved|establishes?|established|"
    r"ought\s+to|must|should|could|can|may|might|would|will|shall",
    r"导致|引起|造成|由于|因此|因而|从而|相关|关联|促进|驱动|"
    r"证明|证实|表明|必须|应当|应该|可以|可能|能够|会|将",
)


def regex_matches(text, starts, category, patterns):
    found = []
    for pattern in patterns:
        for match in pattern.finditer(text):
            if match.start() != match.end():
                found.append(
                    located_occurrence(
                        text, starts, match.start(), match.end(), category
                    )
                )
    return found


def doi_matches(text, starts):
    found = []
    for match in DOI_RE.finditer(text):
        start, end = match.span()
        candidate = text[start:end]
        while candidate.endswith((".", ",")):
            candidate = candidate[:-1]
            end -= 1
        while candidate.endswith(")") and candidate.count(")") > candidate.count("("):
            candidate = candidate[:-1]
            end -= 1
        if candidate:
            found.append(located_occurrence(text, starts, start, end, "doi"))
    return found


def sorted_unique(occurrences):
    unique = {}
    for occurrence in occurrences:
        key = (occurrence["start"], occurrence["end"], occurrence["text"])
        unique[key] = occurrence
    return [unique[key] for key in sorted(unique)]


def extract_markers(text):
    starts = line_starts(text)
    return {
        "numeric": sorted_unique(regex_matches(text, starts, "numeric", (NUMERIC_RE,))),
        "unit": sorted_unique(regex_matches(text, starts, "unit", (UNIT_RE,))),
        "citation": sorted_unique(
            regex_matches(text, starts, "citation", CITATION_RES)
        ),
        "doi": sorted_unique(doi_matches(text, starts)),
        "figure_table": sorted_unique(
            regex_matches(text, starts, "figure_table", FIGURE_TABLE_RES)
        ),
        "math": sorted_unique(regex_matches(text, starts, "math", MATH_RES)),
        "negation": sorted_unique(
            regex_matches(text, starts, "negation", (NEGATION_RE,))
        ),
        "hedge": sorted_unique(regex_matches(text, starts, "hedge", (HEDGE_RE,))),
        "causal_modal": sorted_unique(
            regex_matches(text, starts, "causal_modal", (CAUSAL_MODAL_RE,))
        ),
    }


def normalized_marker(category, text):
    if category in {"negation", "hedge", "causal_modal"}:
        return re.sub(r"\s+", " ", text).casefold()
    return text


def decimal_value(text):
    cleaned = text.replace("\u2212", "-").replace(",", "")
    cleaned = re.sub(r"(?<=[+\-])\s+", "", cleaned)
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def finding(code, category, message, original=None, revised=None, **extra):
    result = {
        "code": code,
        "severity": "review",
        "category": category,
        "message": message,
        "original": original or [],
        "revised": revised or [],
    }
    result.update(extra)
    return result


def compare_category(category, original, revised):
    revised_by_key = defaultdict(list)
    for occurrence in revised:
        revised_by_key[normalized_marker(category, occurrence["text"])].append(
            occurrence
        )

    missing = []
    for occurrence in original:
        key = normalized_marker(category, occurrence["text"])
        if revised_by_key[key]:
            revised_by_key[key].pop(0)
        else:
            missing.append(occurrence)
    added = [occurrence for group in revised_by_key.values() for occurrence in group]
    added.sort(key=lambda item: (item["start"], item["end"], item["text"]))
    findings = []

    if category == "numeric" and missing and added:
        original_by_value = defaultdict(list)
        revised_by_value = defaultdict(list)
        for occurrence in missing:
            value = decimal_value(occurrence["text"])
            if value is not None:
                original_by_value[value].append(occurrence)
        for occurrence in added:
            value = decimal_value(occurrence["text"])
            if value is not None:
                revised_by_value[value].append(occurrence)

        paired_original = set()
        paired_revised = set()
        for value in sorted(original_by_value.keys() & revised_by_value.keys(), key=str):
            originals = original_by_value[value]
            revisions = revised_by_value[value]
            for old, new in zip(originals, revisions):
                paired_original.add(id(old))
                paired_revised.add(id(new))
                findings.append(
                    finding(
                        "numeric_format_changed",
                        "numeric",
                        "Numeric values compare equal after Decimal normalization, "
                        "but their surface forms differ; review the formatting and "
                        "meaning rather than treating this as a silent pass.",
                        [old],
                        [new],
                        numeric_value=str(value),
                    )
                )
        missing = [item for item in missing if id(item) not in paired_original]
        added = [item for item in added if id(item) not in paired_revised]

    if missing:
        findings.append(
            finding(
                f"{category}_missing",
                category,
                f"Original {category} marker(s) have no exact revised counterpart; "
                "review whether information or claim strength was removed or changed.",
                missing,
                [],
            )
        )
    if added:
        findings.append(
            finding(
                f"{category}_added",
                category,
                f"Revised {category} marker(s) have no exact original counterpart; "
                "review whether information or claim strength was introduced or changed.",
                [],
                added,
            )
        )
    return findings


def require_nonempty_string(item, field, context):
    value = item.get(field)
    if not isinstance(value, str) or not value.strip():
        raise InputError(f"{context}.{field} must be a non-empty string")
    return value


def unique_substring_location(text, starts, substring, context, field):
    first = text.find(substring)
    if first < 0:
        raise InputError(f"{context}.{field} is not an exact substring of the {field} text")
    second = text.find(substring, first + 1)
    if second >= 0:
        raise InputError(
            f"{context}.{field} is ambiguous (multiple exact matches); "
            "use a larger sentence/span with surrounding context"
        )
    return located_occurrence(
        text, starts, first, first + len(substring), "ledger_span"
    )


def validate_ledger(data, original, revised, original_starts, revised_starts):
    if not isinstance(data, dict):
        raise InputError("ledger root must be a JSON object")
    changes = data.get("changes")
    if not isinstance(changes, list):
        raise InputError("ledger.changes must be an array")
    unresolved = data.get("unresolved_reviews", [])
    if not isinstance(unresolved, list):
        raise InputError("ledger.unresolved_reviews must be an array when present")

    seen_ids = set()
    validated_changes = []
    for index, item in enumerate(changes):
        context = f"ledger.changes[{index}]"
        if not isinstance(item, dict):
            raise InputError(f"{context} must be an object")
        change_id = require_nonempty_string(item, "id", context)
        if change_id in seen_ids:
            raise InputError(f"duplicate ledger id: {change_id!r}")
        seen_ids.add(change_id)
        old = require_nonempty_string(item, "original", context)
        new = require_nonempty_string(item, "revised", context)
        if old == new:
            raise InputError(f"{context} is a no-op; original and revised must differ")
        change_type = require_nonempty_string(item, "type", context)
        if change_type not in CHANGE_TYPES:
            raise InputError(
                f"{context}.type {change_type!r} is unsupported; "
                f"choose one of {', '.join(sorted(CHANGE_TYPES))}"
            )
        require_nonempty_string(item, "reason", context)
        record = dict(item)
        record["original_location"] = unique_substring_location(
            original, original_starts, old, context, "original"
        )
        record["revised_location"] = unique_substring_location(
            revised, revised_starts, new, context, "revised"
        )
        validated_changes.append(record)

    validated_reviews = []
    for index, item in enumerate(unresolved):
        context = f"ledger.unresolved_reviews[{index}]"
        if not isinstance(item, dict):
            raise InputError(f"{context} must be an object")
        review_id = require_nonempty_string(item, "id", context)
        if review_id in seen_ids:
            raise InputError(f"duplicate ledger id: {review_id!r}")
        seen_ids.add(review_id)
        old = require_nonempty_string(item, "original", context)
        new = require_nonempty_string(item, "revised", context)
        require_nonempty_string(item, "reason", context)
        if "category" in item:
            require_nonempty_string(item, "category", context)
        if "status" in item and item["status"] != "open":
            raise InputError(f"{context}.status must be 'open' when present")
        record = dict(item)
        record["original_location"] = unique_substring_location(
            original, original_starts, old, context, "original"
        )
        record["revised_location"] = unique_substring_location(
            revised, revised_starts, new, context, "revised"
        )
        validated_reviews.append(record)

    return {"changes": validated_changes, "unresolved_reviews": validated_reviews}


def gap_difference(
    original,
    revised,
    original_starts,
    revised_starts,
    original_base,
    revised_base,
    original_gap,
    revised_gap,
    ledger_id,
):
    """Locate the complete non-common middle of one supposedly unchanged gap."""
    prefix = 0
    common = min(len(original_gap), len(revised_gap))
    while prefix < common and original_gap[prefix] == revised_gap[prefix]:
        prefix += 1
    suffix = 0
    remaining = common - prefix
    while (
        suffix < remaining
        and original_gap[len(original_gap) - suffix - 1]
        == revised_gap[len(revised_gap) - suffix - 1]
    ):
        suffix += 1
    original_start = original_base + prefix
    revised_start = revised_base + prefix
    original_end = original_base + len(original_gap) - suffix
    revised_end = revised_base + len(revised_gap) - suffix
    return finding(
        "ledger_uncovered_difference",
        "ledger",
        "Text outside the declared change spans differs. Add a non-overlapping "
        "sentence/paragraph change record for every edit; unchanged gaps must match "
        "exactly. This finding concerns audit coverage, not semantic equivalence.",
        [
            located_occurrence(
                original,
                original_starts,
                original_start,
                original_end,
                "uncovered_original",
            )
        ],
        [
            located_occurrence(
                revised,
                revised_starts,
                revised_start,
                revised_end,
                "uncovered_revised",
            )
        ],
        adjacent_ledger_id=ledger_id,
        uncovered_original_characters=original_end - original_start,
        uncovered_revised_characters=revised_end - revised_start,
    )


def review_ledger_coverage(
    original, revised, original_starts, revised_starts, changes
):
    """Check that every character difference lies inside declared disjoint pairs.

    This is a reconstruction check over exact spans, not a semantic comparison.
    Reordering must be represented by one enclosing change so each pair has the
    same document order in the original and revised texts.
    """
    ordered = sorted(
        changes,
        key=lambda item: (
            item["original_location"]["start"],
            item["original_location"]["end"],
        ),
    )
    findings = []
    previous_original_end = 0
    previous_revised_end = 0
    uncovered_original_characters = 0
    uncovered_revised_characters = 0
    for item in ordered:
        old = item["original_location"]
        new = item["revised_location"]
        if old["start"] < previous_original_end or new["start"] < previous_revised_end:
            findings.append(
                finding(
                    "ledger_span_overlap_or_reorder",
                    "ledger",
                    "Change spans must be disjoint and have the same document order "
                    "in both texts. Use one enclosing sentence/paragraph record for "
                    "overlapping edits or reordering.",
                    [old],
                    [new],
                    ledger_id=item["id"],
                )
            )
            continue
        original_gap = original[previous_original_end : old["start"]]
        revised_gap = revised[previous_revised_end : new["start"]]
        if original_gap != revised_gap:
            gap_finding = gap_difference(
                original,
                revised,
                original_starts,
                revised_starts,
                previous_original_end,
                previous_revised_end,
                original_gap,
                revised_gap,
                item["id"],
            )
            findings.append(gap_finding)
            uncovered_original_characters += gap_finding[
                "uncovered_original_characters"
            ]
            uncovered_revised_characters += gap_finding["uncovered_revised_characters"]
        previous_original_end = old["end"]
        previous_revised_end = new["end"]

    original_gap = original[previous_original_end:]
    revised_gap = revised[previous_revised_end:]
    if original_gap != revised_gap:
        gap_finding = gap_difference(
            original,
            revised,
            original_starts,
            revised_starts,
            previous_original_end,
            previous_revised_end,
            original_gap,
            revised_gap,
            ordered[-1]["id"] if ordered else None,
        )
        findings.append(gap_finding)
        uncovered_original_characters += gap_finding[
            "uncovered_original_characters"
        ]
        uncovered_revised_characters += gap_finding["uncovered_revised_characters"]

    return findings, {
        "coverage_complete": not findings,
        "uncovered_original_characters": uncovered_original_characters,
        "uncovered_revised_characters": uncovered_revised_characters,
        "note": (
            "Complete coverage means all character differences are enclosed by "
            "validated disjoint before/after pairs. It does not prove semantic "
            "equivalence, rationale quality, grammatical correctness, or minimality."
        ),
    }


def surface_pattern(surface, case_sensitive):
    prefix = r"(?<![A-Za-z0-9_])" if re.match(r"[A-Za-z0-9_]", surface[0]) else ""
    suffix = r"(?![A-Za-z0-9_])" if re.match(r"[A-Za-z0-9_]", surface[-1]) else ""
    return re.compile(
        prefix + re.escape(surface) + suffix,
        0 if case_sensitive else re.IGNORECASE,
    )


def surface_occurrences(text, starts, surface, case_sensitive, category="glossary"):
    pattern = surface_pattern(surface, case_sensitive)
    return [
        located_occurrence(text, starts, match.start(), match.end(), category)
        for match in pattern.finditer(text)
    ]


def validate_glossary(data):
    if not isinstance(data, dict):
        raise InputError("glossary root must be an object")
    if "terms" not in data:
        data = dict(data)
        data["terms"] = []
    if not isinstance(data.get("terms"), list):
        raise InputError("glossary.terms must be an array when present")
    terms = []
    for index, item in enumerate(data["terms"]):
        context = f"glossary.terms[{index}]"
        if not isinstance(item, dict):
            raise InputError(f"{context} must be an object")
        concept = require_nonempty_string(item, "concept", context)
        preferred = require_nonempty_string(item, "preferred", context)
        case_sensitive = item.get("case_sensitive", False)
        if not isinstance(case_sensitive, bool):
            raise InputError(f"{context}.case_sensitive must be boolean")
        accepted = item.get("accepted", [])
        avoid = item.get("avoid", [])
        if not isinstance(accepted, list) or not isinstance(avoid, list):
            raise InputError(f"{context}.accepted and .avoid must be arrays")
        for field, values in (("accepted", accepted), ("avoid", avoid)):
            for value_index, value in enumerate(values):
                if not isinstance(value, str) or not value.strip():
                    raise InputError(
                        f"{context}.{field}[{value_index}] must be a non-empty string"
                    )
        terms.append(
            {
                "concept": concept,
                "preferred": preferred,
                "accepted": accepted,
                "avoid": avoid,
                "case_sensitive": case_sensitive,
                "index": index,
            }
        )
    return terms


def validate_abbreviations(data):
    configured = data.get("abbreviations", [])
    if not isinstance(configured, list):
        raise InputError("glossary.abbreviations must be an array when present")
    abbreviations = []
    seen = set()
    for index, item in enumerate(configured):
        context = f"glossary.abbreviations[{index}]"
        if not isinstance(item, dict):
            raise InputError(f"{context} must be an object")
        abbreviation = require_nonempty_string(item, "abbreviation", context)
        expansion = require_nonempty_string(item, "expansion", context)
        first_use = item.get("first_use", "expanded_first")
        if first_use not in {"expanded_first", "abbreviation_first"}:
            raise InputError(
                f"{context}.first_use must be 'expanded_first' or 'abbreviation_first'"
            )
        case_sensitive = item.get("case_sensitive", True)
        if not isinstance(case_sensitive, bool):
            raise InputError(f"{context}.case_sensitive must be boolean")
        signature = (
            abbreviation if case_sensitive else abbreviation.casefold(),
            expansion.casefold(),
            first_use,
            case_sensitive,
        )
        if signature in seen:
            raise InputError(f"duplicate abbreviation configuration: {abbreviation!r}")
        seen.add(signature)
        abbreviations.append(
            {
                "abbreviation": abbreviation,
                "expansion": expansion,
                "first_use": first_use,
                "case_sensitive": case_sensitive,
                "index": index,
            }
        )
    return abbreviations


def flexible_literal(text):
    return r"\s+".join(re.escape(part) for part in text.split())


def abbreviation_definition_pattern(item):
    abbreviation = flexible_literal(item["abbreviation"])
    expansion = flexible_literal(item["expansion"])
    first = item["abbreviation"][0]
    prefix = r"(?<![A-Za-z0-9_])" if re.match(r"[A-Za-z0-9_]", first) else ""
    if item["first_use"] == "expanded_first":
        body = rf"{expansion}\s*\(\s*{abbreviation}\s*\)"
    else:
        body = rf"{abbreviation}\s*\(\s*{expansion}\s*\)"
    return re.compile(
        prefix + body,
        0 if item["case_sensitive"] else re.IGNORECASE,
    )


def review_abbreviations(data, original, revised, original_starts, revised_starts):
    """Audit only explicitly supplied abbreviation/expansion pairs.

    These are surface and placement checks. They do not infer an expansion or
    establish that an expansion is conceptually correct.
    """
    configured = validate_abbreviations(data)
    groups = defaultdict(list)
    for item in configured:
        key = (
            item["abbreviation"]
            if item["case_sensitive"]
            else item["abbreviation"].casefold()
        )
        groups[key].append(item)

    findings = []
    audits = []
    for group in groups.values():
        item = group[0]
        abbreviation = item["abbreviation"]
        conflicting = len(group) > 1 and any(
            (other["expansion"].casefold(), other["first_use"])
            != (item["expansion"].casefold(), item["first_use"])
            for other in group[1:]
        )
        if conflicting:
            findings.append(
                finding(
                    "abbreviation_internal_conflict",
                    "abbreviation",
                    "The same abbreviation has conflicting configured expansions "
                    "or first-use conventions; resolve the source/style conflict.",
                    abbreviations=[other["abbreviation"] for other in group],
                    expansions=[other["expansion"] for other in group],
                )
            )
            audits.append(
                {
                    "abbreviation": abbreviation,
                    "configured_count": len(group),
                    "status": "configuration_conflict",
                }
            )
            continue

        original_occurrences = surface_occurrences(
            original,
            original_starts,
            abbreviation,
            item["case_sensitive"],
            category="abbreviation",
        )
        revised_occurrences = surface_occurrences(
            revised,
            revised_starts,
            abbreviation,
            item["case_sensitive"],
            category="abbreviation",
        )
        if original_occurrences and not revised_occurrences:
            findings.append(
                finding(
                    "abbreviation_missing",
                    "abbreviation",
                    f"Original abbreviation {abbreviation!r} has no revised "
                    "occurrence; review whether terminology was removed.",
                    original_occurrences,
                    [],
                    abbreviation=abbreviation,
                )
            )

        definition_pattern = abbreviation_definition_pattern(item)
        definitions = list(definition_pattern.finditer(revised))
        definition_locations = [
            located_occurrence(
                revised, starts=revised_starts, start=match.start(), end=match.end(),
                category="abbreviation_definition"
            )
            for match in definitions
        ]
        if len(definitions) > 1:
            findings.append(
                finding(
                    "abbreviation_multiple_definitions",
                    "abbreviation",
                    f"Abbreviation {abbreviation!r} has more than one configured "
                    "first-use definition; normally define it once and review any "
                    "intentional redefinition.",
                    [],
                    definition_locations,
                    abbreviation=abbreviation,
                )
            )
        first_use_valid = None
        if revised_occurrences:
            first = revised_occurrences[0]
            first_use_valid = any(
                match.start() <= first["start"] and match.end() >= first["end"]
                for match in definitions
            )
            if not first_use_valid:
                convention = (
                    "expanded term (ABBR)"
                    if item["first_use"] == "expanded_first"
                    else "ABBR (expanded term)"
                )
                findings.append(
                    finding(
                        "abbreviation_first_use_not_expanded",
                        "abbreviation",
                        f"First revised occurrence of {abbreviation!r} is not in "
                        f"the configured {convention} form. Check the actual first "
                        "occurrence; do not invent an expansion.",
                        [],
                        [first],
                        abbreviation=abbreviation,
                        expansion=item["expansion"],
                        first_use=item["first_use"],
                    )
                )
        audits.append(
            {
                "abbreviation": abbreviation,
                "expansion": item["expansion"],
                "first_use": item["first_use"],
                "original_count": len(original_occurrences),
                "revised_count": len(revised_occurrences),
                "definition_count": len(definitions),
                "first_use_surface_check": (
                    "pass" if first_use_valid else "review" if revised_occurrences else "not_applicable"
                ),
            }
        )
    return findings, {
        "configured_count": len(configured),
        "note": (
            "Only declared abbreviation/expansion pairs are checked. Surface first-use "
            "placement does not prove that the expansion is correct or complete."
        ),
        "items": audits,
    }


def glossary_conflicts(terms):
    findings = []
    by_concept = defaultdict(list)
    for term in terms:
        by_concept[term["concept"].casefold()].append(term)
    for concept_group in by_concept.values():
        preferred_values = {term["preferred"].casefold() for term in concept_group}
        if len(concept_group) > 1 and len(preferred_values) > 1:
            findings.append(
                finding(
                    "glossary_internal_conflict",
                    "glossary",
                    "The same concept has conflicting preferred terms.",
                    concepts=[term["concept"] for term in concept_group],
                    surfaces=[term["preferred"] for term in concept_group],
                )
            )

    for index, left in enumerate(terms):
        for right in terms[index:]:
            directions = [(left, right)] if left is right else [(left, right), (right, left)]
            for allowed_owner, avoid_owner in directions:
                left_allowed = [allowed_owner["preferred"]] + allowed_owner["accepted"]
                for allowed in left_allowed:
                    for avoided in avoid_owner["avoid"]:
                        if allowed.casefold() == avoided.casefold():
                            findings.append(
                                finding(
                                    "glossary_internal_conflict",
                                    "glossary",
                                    "A surface form is both allowed and avoided by the glossary.",
                                    concepts=[allowed_owner["concept"], avoid_owner["concept"]],
                                    surfaces=[allowed, avoided],
                                )
                            )

    avoid_uses = defaultdict(list)
    for term in terms:
        for surface in term["avoid"]:
            avoid_uses[surface.casefold()].append((surface, term))
    for uses in avoid_uses.values():
        concepts = {term["concept"].casefold() for _, term in uses}
        preferred = {term["preferred"].casefold() for _, term in uses}
        if len(uses) > 1 and (len(concepts) > 1 or len(preferred) > 1):
            findings.append(
                finding(
                    "glossary_internal_conflict",
                    "glossary",
                    "The same avoided surface is assigned to multiple concepts or preferred terms.",
                    concepts=list(dict.fromkeys(term["concept"] for _, term in uses)),
                    surfaces=list(dict.fromkeys(surface for surface, _ in uses)),
                )
            )
    return findings


def review_glossary(data, original, revised, original_starts, revised_starts):
    terms = validate_glossary(data)
    findings = glossary_conflicts(terms)
    avoid_count = 0
    concept_audits = []
    for term in terms:
        allowed = list(dict.fromkeys([term["preferred"]] + term["accepted"]))
        original_triggers = []
        revised_allowed = []
        allowed_surface_counts = {}
        present_allowed_keys = set()
        for surface in allowed + term["avoid"]:
            original_triggers.extend(
                surface_occurrences(
                    original,
                    original_starts,
                    surface,
                    term["case_sensitive"],
                )
            )
        for surface in allowed:
            occurrences = surface_occurrences(
                revised,
                revised_starts,
                surface,
                term["case_sensitive"],
            )
            revised_allowed.extend(occurrences)
            allowed_surface_counts[surface] = len(occurrences)
            if occurrences:
                present_allowed_keys.add(
                    surface if term["case_sensitive"] else surface.casefold()
                )
        revised_avoid = []
        for surface in term["avoid"]:
            revised_avoid.extend(
                surface_occurrences(
                    revised,
                    revised_starts,
                    surface,
                    term["case_sensitive"],
                )
            )
        avoid_count += len(revised_avoid)
        concept_audits.append(
            {
                "concept": term["concept"],
                "preferred": term["preferred"],
                "revised_allowed_surface_counts": allowed_surface_counts,
                "revised_avoid_count": len(revised_avoid),
            }
        )
        if revised_avoid:
            findings.append(
                finding(
                    "glossary_avoid_used",
                    "glossary",
                    f"Revised text uses avoided terminology for {term['concept']!r}; "
                    f"prefer {term['preferred']!r} or an accepted form after review.",
                    [],
                    sorted_unique(revised_avoid),
                    concept=term["concept"],
                )
            )
        if len(present_allowed_keys) > 1:
            findings.append(
                finding(
                    "glossary_mixed_variants",
                    "glossary",
                    f"Revised text mixes allowed surface variants for "
                    f"{term['concept']!r}. Review the whole requested scope and use "
                    "one context-appropriate form unless the case explicitly allows "
                    "the variation.",
                    [],
                    sorted_unique(revised_allowed),
                    concept=term["concept"],
                    surfaces=[
                        surface
                        for surface, count in allowed_surface_counts.items()
                        if count
                    ],
                )
            )
        if original_triggers and not revised_allowed:
            findings.append(
                finding(
                    "glossary_preferred_missing",
                    "glossary",
                    f"Original text contains terminology for {term['concept']!r}, but "
                    "the revised text has no preferred or accepted surface form; "
                    "review replacement or deletion in context.",
                    sorted_unique(original_triggers),
                    [],
                    concept=term["concept"],
                )
            )
    return findings, {
        "term_count": len(terms),
        "revised_avoid_count": avoid_count,
        "concepts": concept_audits,
    }


def contract_fields(contract):
    """Return (field name, explicit type descriptor) pairs from common contracts."""
    if isinstance(contract, list):
        raw_fields = contract
    elif isinstance(contract, dict):
        if "fields" in contract:
            return contract_fields(contract["fields"])
        if "properties" in contract or (
            contract.get("type") == "object" and "required" in contract
        ):
            properties = contract.get("properties", {})
            if not isinstance(properties, dict):
                raise InputError("case.output_contract.properties must be an object")
            raw_fields = [
                {"name": name, "descriptor": descriptor}
                for name, descriptor in properties.items()
            ]
            required = contract.get("required", [])
            if not isinstance(required, list) or not all(
                isinstance(name, str) and name for name in required
            ):
                raise InputError(
                    "case.output_contract.required must be an array of field names"
                )
            known = {item["name"] for item in raw_fields}
            raw_fields.extend(
                {"name": name, "descriptor": None}
                for name in required
                if name not in known
            )
        else:
            metadata = {
                "$schema",
                "$id",
                "$defs",
                "definitions",
                "type",
                "required",
                "additionalProperties",
                "title",
                "description",
            }
            raw_fields = [
                {"name": name, "descriptor": descriptor}
                for name, descriptor in contract.items()
                if name not in metadata
            ]
    else:
        raise InputError("case.output_contract must be an object or an array")

    fields = []
    seen = set()
    for index, item in enumerate(raw_fields):
        if isinstance(item, str):
            name, descriptor = item, None
        elif isinstance(item, dict) and ("name" in item or "field" in item):
            name = item.get("name", item.get("field"))
            descriptor = item.get("descriptor", item)
        elif isinstance(item, dict) and len(item) == 1:
            name, descriptor = next(iter(item.items()))
        else:
            raise InputError(
                "output contract field entries must be names, one-field objects, "
                "or objects with name/field"
            )
        if not isinstance(name, str) or not name:
            raise InputError(f"output contract field {index} has no valid name")
        if name in seen:
            raise InputError(f"duplicate output contract field: {name!r}")
        seen.add(name)
        fields.append((name, descriptor))
    return fields


JSON_TYPE_NAMES = {
    "string",
    "object",
    "array",
    "boolean",
    "number",
    "integer",
    "null",
}


def expected_json_types(descriptor):
    if isinstance(descriptor, str):
        value = descriptor
    elif isinstance(descriptor, dict):
        value = descriptor.get("type", descriptor.get("expected_type"))
    else:
        value = None
    if isinstance(value, str) and value in JSON_TYPE_NAMES:
        return {value}
    if isinstance(value, list):
        if value and all(
            isinstance(item, str) and item in JSON_TYPE_NAMES for item in value
        ):
            return set(value)
        raise InputError(
            "explicit output contract type arrays must contain only supported JSON types"
        )
    return set()


def matches_json_type(value, expected):
    if "null" in expected and value is None:
        return True
    if "boolean" in expected and isinstance(value, bool):
        return True
    if "integer" in expected and isinstance(value, int) and not isinstance(value, bool):
        return True
    if "number" in expected and isinstance(value, (int, float)) and not isinstance(value, bool):
        return True
    if "string" in expected and isinstance(value, str):
        return True
    if "object" in expected and isinstance(value, dict):
        return True
    if "array" in expected and isinstance(value, list):
        return True
    return False


def explicit_status_values(descriptor):
    """Return exact case-sensitive status values imposed by the actual contract."""
    if not isinstance(descriptor, dict):
        return None
    if isinstance(descriptor.get("enum"), list):
        values = descriptor["enum"]
    elif "const" in descriptor:
        values = [descriptor["const"]]
    else:
        return None
    if not values or not all(isinstance(item, str) and item for item in values):
        raise InputError("result status enum/const must contain nonempty strings")
    return values


DEFAULT_RESULT_STATUSES = {"complete", "completed", "success", "partial", "failed"}
SUCCESS_RESULT_STATUSES = {"complete", "completed", "success"}
LIMITED_RESULT_STATUSES = {"partial", "failed", "failure", "error"}


def substantive(value):
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict)):
        return bool(value)
    return False


def review_delivery(case_data, result_data, paths, ledger):
    """Structurally audit the actual case contract and synchronized editables."""
    if not isinstance(case_data, dict):
        raise InputError("case root must be a JSON object")
    case_id = case_data.get("case_id")
    if not isinstance(case_id, str) or not case_id:
        raise InputError("case.case_id must be a non-empty string")
    if "output_contract" not in case_data:
        raise InputError("case.output_contract is required for delivery review")
    fields = contract_fields(case_data["output_contract"])
    status_descriptor = next(
        (descriptor for name, descriptor in fields if name == "status"), None
    )
    contract_statuses = explicit_status_values(status_descriptor)
    allowed_statuses = (
        contract_statuses
        if contract_statuses is not None
        else sorted(DEFAULT_RESULT_STATUSES)
    )
    if not isinstance(result_data, dict):
        raise InputError("result root must be a JSON object")

    findings = []
    result_case_id = result_data.get("case_id")
    case_id_match = result_case_id == case_id
    if not case_id_match:
        findings.append(
            finding(
                "result_case_id_mismatch",
                "delivery",
                "result.case_id must exactly match the actual case.case_id.",
                case_id=case_id,
                result_case_id=result_case_id,
            )
        )

    missing = [name for name, _ in fields if name not in result_data]
    if missing:
        findings.append(
            finding(
                "result_contract_field_missing",
                "delivery",
                "result.json omits original output_contract field(s); restore the "
                "original names instead of substituting a Skill-specific schema.",
                fields=missing,
            )
        )
    type_mismatches = []
    for name, descriptor in fields:
        expected = expected_json_types(descriptor)
        if name in result_data and expected and not matches_json_type(
            result_data[name], expected
        ):
            type_mismatches.append(
                {
                    "field": name,
                    "expected": sorted(expected),
                    "actual": type(result_data[name]).__name__,
                }
            )
    if type_mismatches:
        findings.append(
            finding(
                "result_contract_type_mismatch",
                "delivery",
                "A result field does not match its explicit output_contract JSON type.",
                fields=type_mismatches,
            )
        )

    status = result_data.get("status")
    if not isinstance(status, str) or not status.strip():
        findings.append(
            finding(
                "result_status_missing",
                "delivery",
                "result.status must be a nonempty string allowed by the actual contract.",
                allowed_statuses=allowed_statuses,
            )
        )
        normalized_status = None
    else:
        normalized_status = status.casefold()
        status_allowed = (
            status in contract_statuses
            if contract_statuses is not None
            else normalized_status in DEFAULT_RESULT_STATUSES
        )
        if not status_allowed:
            findings.append(
                finding(
                    "result_status_unrecognized",
                    "delivery",
                    "Use an honest result.status permitted by the explicit contract "
                    "enum/const, or the default complete/completed/success/partial/"
                    "failed vocabulary when the contract does not constrain values.",
                    status=status,
                    allowed_statuses=allowed_statuses,
                )
            )

    uncertainty_present = any(
        key in result_data for key in ("uncertainty", "uncertainties")
    )
    if not uncertainty_present:
        findings.append(
            finding(
                "result_uncertainty_missing",
                "delivery",
                "Include uncertainty or uncertainties, using an empty value only "
                "when there is genuinely nothing left to flag.",
            )
        )
    limit_fields = (
        "uncertainty",
        "uncertainties",
        "material_gaps",
        "unprocessed_sections",
        "limitations",
        "errors",
    )
    substantive_limits = [
        key for key in limit_fields if key in result_data and substantive(result_data[key])
    ]
    if normalized_status in LIMITED_RESULT_STATUSES and not substantive_limits:
        findings.append(
            finding(
                "partial_status_without_limits",
                "delivery",
                "A partial/failed result must substantively identify uncertainty, "
                "material gaps, unprocessed sections, limitations, or errors.",
                status=status,
            )
        )
    if normalized_status in SUCCESS_RESULT_STATUSES:
        if substantive(result_data.get("unprocessed_sections")):
            findings.append(
                finding(
                    "result_complete_with_unprocessed_sections",
                    "delivery",
                    "A complete result cannot retain non-empty unprocessed_sections.",
                    unprocessed_sections=result_data["unprocessed_sections"],
                )
            )
        if ledger["unresolved_reviews"]:
            findings.append(
                finding(
                    "result_complete_with_open_reviews",
                    "delivery",
                    "A complete result cannot retain open ledger reviews; use partial "
                    "and explain the remaining limits.",
                    ledger_ids=[
                        review["id"] for review in ledger["unresolved_reviews"]
                    ],
                )
            )

    editable = result_data.get("editable_outputs")
    editable_findings = []
    roles = defaultdict(list)
    existing_outputs = []
    if not isinstance(editable, list) or not editable:
        editable_findings.append(
            finding(
                "editable_outputs_missing",
                "delivery",
                "result.editable_outputs must list the polished text and change "
                "ledger as editable files relative to the result directory.",
            )
        )
        editable = []
    output_root = paths["result"].parent.resolve()
    for index, item in enumerate(editable):
        role = None
        if isinstance(item, str):
            raw_path = item
        elif isinstance(item, dict):
            raw_path = item.get("path")
            role = item.get("role")
            if role is not None and role not in {
                "polished_text",
                "change_ledger",
                "other",
            }:
                editable_findings.append(
                    finding(
                        "editable_output_invalid",
                        "delivery",
                        "editable_outputs.role must be polished_text, change_ledger, "
                        "or other when present.",
                        index=index,
                        role=role,
                    )
                )
                continue
        else:
            raw_path = None
        if not isinstance(raw_path, str) or not raw_path.strip():
            editable_findings.append(
                finding(
                    "editable_output_invalid",
                    "delivery",
                    "Each editable output needs a non-empty path string.",
                    index=index,
                )
            )
            continue
        try:
            candidate = Path(raw_path).expanduser()
            if not candidate.is_absolute():
                candidate = output_root / candidate
            candidate = candidate.resolve()
            candidate.relative_to(output_root)
        except (OSError, ValueError) as exc:
            editable_findings.append(
                finding(
                    "editable_output_outside_result_directory",
                    "delivery",
                    "Editable outputs must resolve inside the result.json directory.",
                    index=index,
                    path=raw_path,
                    diagnostic=str(exc),
                )
            )
            continue
        record = {"path": str(candidate), "role": role, "index": index}
        if not candidate.is_file():
            editable_findings.append(
                finding(
                    "editable_output_not_file",
                    "delivery",
                    "A declared editable output is missing or not a regular file.",
                    **record,
                )
            )
            continue
        existing_outputs.append(record)
        if role in {"polished_text", "change_ledger"}:
            roles[role].append(record)
            source_path = paths[
                "revised" if role == "polished_text" else "ledger"
            ]
            try:
                synchronized = candidate.read_bytes() == source_path.read_bytes()
            except OSError as exc:
                editable_findings.append(
                    finding(
                        "editable_output_read_failed",
                        "delivery",
                        "Could not compare an editable output with its working source.",
                        diagnostic=str(exc),
                        **record,
                    )
                )
                continue
            if not synchronized:
                editable_findings.append(
                    finding(
                        "editable_output_stale",
                        "delivery",
                        "The delivered editable file differs from the checked working "
                        "revised text or ledger; copy the current file before delivery.",
                        **record,
                    )
                )

    for role in ("polished_text", "change_ledger"):
        if len(roles[role]) != 1:
            editable_findings.append(
                finding(
                    "editable_output_role_missing" if not roles[role] else "editable_output_role_duplicate",
                    "delivery",
                    f"Exactly one existing editable output must have role {role!r}.",
                    role=role,
                    count=len(roles[role]),
                )
            )
    findings.extend(editable_findings)
    return findings, {
        "case_id": case_id,
        "case_id_match": case_id_match,
        "required_fields": [name for name, _ in fields],
        "missing_fields": missing,
        "status": status,
        "allowed_statuses": allowed_statuses,
        "status_values_source": "output_contract" if contract_statuses is not None else "default",
        "uncertainty_present": uncertainty_present,
        "substantive_limit_fields": substantive_limits,
        "editable_output_count": len(existing_outputs),
        "editable_roles": {role: len(items) for role, items in roles.items()},
        "note": (
            "Delivery validation is structural: original fields/case_id, explicit JSON "
            "types, honest status markers, and synchronized editable files. It does "
            "not prove task quality, factual accuracy, semantic equivalence, target "
            "register, or that every required source claim is correct."
        ),
    }


def base_report(paths):
    return {
        "tool": TOOL_NAME,
        "version": VERSION,
        "schema_version": 2,
        "status": "invalid",
        "inputs": {key: str(value) if value is not None else None for key, value in paths.items()},
        "semantic_equivalence": {"proven": False, "statement": SEMANTIC_CAVEAT},
        "protected": {},
        "findings": [],
        "ledger": None,
        "glossary": None,
        "delivery": None,
        "summary": {},
        "errors": [],
    }


def write_report(path, report):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
    except OSError as exc:
        raise InputError(f"cannot write output report: {path}: {exc}") from exc


def run_guard(args, paths):
    original_path = paths["original"]
    revised_path = paths["revised"]
    ledger_path = paths["ledger"]
    original = read_text(original_path, "original")
    revised = read_text(revised_path, "revised")
    ledger_data = read_json(ledger_path, "ledger")
    original_starts = line_starts(original)
    revised_starts = line_starts(revised)
    ledger = validate_ledger(
        ledger_data, original, revised, original_starts, revised_starts
    )

    original_markers = extract_markers(original)
    revised_markers = extract_markers(revised)
    protected = {}
    findings = []
    coverage_findings, coverage_summary = review_ledger_coverage(
        original, revised, original_starts, revised_starts, ledger["changes"]
    )
    findings.extend(coverage_findings)
    for category in CATEGORIES:
        protected[category] = {
            "original_count": len(original_markers[category]),
            "revised_count": len(revised_markers[category]),
            "original": original_markers[category],
            "revised": revised_markers[category],
        }
        findings.extend(
            compare_category(
                category, original_markers[category], revised_markers[category]
            )
        )

    if original != revised and not ledger["changes"]:
        findings.append(
            finding(
                "ledger_no_changes_for_changed_text",
                "ledger",
                "The texts differ but the ledger has no changes; document the edits "
                "or explain why no edit was made.",
            )
        )

    glossary_summary = None
    if paths["glossary"] is not None:
        glossary_data = read_json(paths["glossary"], "glossary")
        glossary_findings, glossary_summary = review_glossary(
            glossary_data, original, revised, original_starts, revised_starts
        )
        findings.extend(glossary_findings)
        abbreviation_findings, abbreviation_summary = review_abbreviations(
            glossary_data, original, revised, original_starts, revised_starts
        )
        findings.extend(abbreviation_findings)
        glossary_summary["abbreviations"] = abbreviation_summary

    delivery_summary = None
    if paths["case"] is not None:
        case_data = read_json(paths["case"], "case")
        result_data = read_json(paths["result"], "result")
        delivery_findings, delivery_summary = review_delivery(
            case_data, result_data, paths, ledger
        )
        findings.extend(delivery_findings)

    for review in ledger["unresolved_reviews"]:
        findings.append(
            finding(
                "ledger_unresolved_review",
                review.get("category", "semantics"),
                f"Ledger review {review['id']!r} remains unresolved: {review['reason']}",
                [review["original_location"]],
                [review["revised_location"]],
                ledger_id=review["id"],
            )
        )

    for index, item in enumerate(findings, 1):
        item["finding_id"] = f"F{index:03d}"

    report = base_report(paths)
    report["status"] = "review_required" if findings else "ok"
    report["protected"] = protected
    report["findings"] = findings
    report["ledger"] = {
        "change_count": len(ledger["changes"]),
        "changes": ledger["changes"],
        "unresolved_review_count": len(ledger["unresolved_reviews"]),
        "unresolved_reviews": ledger["unresolved_reviews"],
        "coverage": coverage_summary,
        "coverage_note": (
            "All character differences must be enclosed by exact, unique, disjoint "
            "before/after spans in matching document order. Complete diff coverage "
            "does not prove semantic equivalence, rationale quality, or minimality."
        ),
    }
    report["glossary"] = glossary_summary
    report["delivery"] = delivery_summary
    report["summary"] = {
        "finding_count": len(findings),
        "change_count": len(ledger["changes"]),
        "unresolved_review_count": len(ledger["unresolved_reviews"]),
        "ledger_coverage_complete": coverage_summary["coverage_complete"],
        "original_character_count": len(original),
        "revised_character_count": len(revised),
    }
    return report


def build_parser():
    parser = GuardArgumentParser(
        description=(
            "Check complete exact-span ledger coverage, protected academic markers, "
            "optional glossary/first-use rules, and optional case delivery structure. "
            "This guard does not rewrite text or prove semantic equivalence."
        )
    )
    parser.add_argument("--original", required=True, help="original UTF-8 text path")
    parser.add_argument("--revised", required=True, help="revised UTF-8 text path")
    parser.add_argument("--ledger", required=True, help="editable UTF-8 JSON ledger path")
    parser.add_argument("--output", required=True, help="JSON report output path")
    parser.add_argument("--glossary", help="optional UTF-8 JSON glossary path")
    parser.add_argument("--case", help="actual case.json path; requires --result")
    parser.add_argument("--result", help="actual result.json path; requires --case")
    parser.add_argument("--version", action="version", version=f"{TOOL_NAME} {VERSION}")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if (args.case is None) != (args.result is None):
        parser.error("--case and --result must be supplied together")
    paths = {
        "original": Path(args.original).expanduser().resolve(),
        "revised": Path(args.revised).expanduser().resolve(),
        "ledger": Path(args.ledger).expanduser().resolve(),
        "output": Path(args.output).expanduser().resolve(),
        "glossary": (
            Path(args.glossary).expanduser().resolve() if args.glossary else None
        ),
        "case": Path(args.case).expanduser().resolve() if args.case else None,
        "result": Path(args.result).expanduser().resolve() if args.result else None,
    }
    collisions = [
        name
        for name in ("original", "revised", "ledger", "glossary", "case", "result")
        if paths[name] is not None and paths["output"] == paths[name]
    ]
    if collisions:
        print(
            "semantic guard invalid: --output must differ from input path(s): "
            + ", ".join(collisions),
            file=sys.stderr,
        )
        return 1
    report = base_report(paths)
    try:
        report = run_guard(args, paths)
    except InputError as exc:
        report["status"] = "invalid"
        report["errors"].append(str(exc))
        try:
            write_report(paths["output"], report)
        except InputError as write_exc:
            print(str(write_exc), file=sys.stderr)
            return 1
        print(f"semantic guard invalid: {exc}", file=sys.stderr)
        print(f"status=invalid output={paths['output']}")
        return 1

    try:
        write_report(paths["output"], report)
    except InputError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(
        f"status={report['status']} findings={report['summary']['finding_count']} "
        f"output={paths['output']}"
    )
    return 2 if report["status"] == "review_required" else 0


if __name__ == "__main__":
    sys.exit(main())
