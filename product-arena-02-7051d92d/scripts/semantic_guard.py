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
VERSION = "1.0.0"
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
    if not isinstance(data, dict) or not isinstance(data.get("terms"), list):
        raise InputError("glossary root must be an object with a terms array")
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
    for term in terms:
        allowed = [term["preferred"]] + term["accepted"]
        original_triggers = []
        revised_allowed = []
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
            revised_allowed.extend(
                surface_occurrences(
                    revised,
                    revised_starts,
                    surface,
                    term["case_sensitive"],
                )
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
    return findings, {"term_count": len(terms), "revised_avoid_count": avoid_count}


def base_report(paths):
    return {
        "tool": TOOL_NAME,
        "version": VERSION,
        "schema_version": 1,
        "status": "invalid",
        "inputs": {key: str(value) if value is not None else None for key, value in paths.items()},
        "semantic_equivalence": {"proven": False, "statement": SEMANTIC_CAVEAT},
        "protected": {},
        "findings": [],
        "ledger": None,
        "glossary": None,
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
        "coverage_note": (
            "Exact unique before/after spans and required metadata are validated. "
            "The guard does not prove that every prose difference is covered by the ledger."
        ),
    }
    report["glossary"] = glossary_summary
    report["summary"] = {
        "finding_count": len(findings),
        "change_count": len(ledger["changes"]),
        "unresolved_review_count": len(ledger["unresolved_reviews"]),
        "original_character_count": len(original),
        "revised_character_count": len(revised),
    }
    return report


def build_parser():
    parser = GuardArgumentParser(
        description=(
            "Compare protected academic markers and validate an exact-span change "
            "ledger. This guard does not rewrite text or prove semantic equivalence."
        )
    )
    parser.add_argument("--original", required=True, help="original UTF-8 text path")
    parser.add_argument("--revised", required=True, help="revised UTF-8 text path")
    parser.add_argument("--ledger", required=True, help="editable UTF-8 JSON ledger path")
    parser.add_argument("--output", required=True, help="JSON report output path")
    parser.add_argument("--glossary", help="optional UTF-8 JSON glossary path")
    parser.add_argument("--version", action="version", version=f"{TOOL_NAME} {VERSION}")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    paths = {
        "original": Path(args.original).expanduser().resolve(),
        "revised": Path(args.revised).expanduser().resolve(),
        "ledger": Path(args.ledger).expanduser().resolve(),
        "output": Path(args.output).expanduser().resolve(),
        "glossary": (
            Path(args.glossary).expanduser().resolve() if args.glossary else None
        ),
    }
    collisions = [
        name
        for name in ("original", "revised", "ledger", "glossary")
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
