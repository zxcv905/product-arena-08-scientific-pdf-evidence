# CLI and argument-map guide

## Scope and dependencies

`scripts/evidence_cli.py` is a Python 3.9+ standard-library CLI. It needs no package installation, network access, credentials, or working-directory discovery. It reads and writes UTF-8 text. Optional PDF-to-text staging may use an already available local `pdftotext`; the CLI itself does **not** parse PDF, DOCX, TeX macros, or rendered figures.

The tool checks rhetorical traceability: exact source locations and quotations, citation-key presence, claim support declarations, route comparisons, gap inference, contribution anchors, and links to the current draft. It does not decide whether the science is true, a paraphrase is fair, a gap is actually novel, or a comparison is intellectually sufficient.

## Exact invocation

The evaluation installation normally places the Skill at `/skills/weekly-skill`. These concrete commands assume the actual case material has been staged at the shown absolute paths; substitute the **actual discovered absolute paths** when they differ. Do not rely on the current directory.

```bash
python3 /skills/weekly-skill/scripts/evidence_cli.py init --output /app/work/argument-map.json --case-id actual-case-id

python3 /skills/weekly-skill/scripts/evidence_cli.py scan --draft /app/output/introduction_related_work.md --bib /app/work/references.bib --output /app/work/citation-scan.json

python3 /skills/weekly-skill/scripts/evidence_cli.py validate --map /app/work/argument-map.json --source-root /app/work/sources --bib /app/work/references.bib --draft /app/output/introduction_related_work.md --output /app/work/validation.json --expect-case-id actual-case-id
```

Replace `actual-case-id` with the value read from the actual `/input/case.json`. Repeat `--draft /absolute/path/file.tex` for each additional draft. All path arguments must be absolute. `init` refuses to overwrite an existing file. `scan` and `validate` refuse to overwrite any supplied input through `--output`; their reports may be overwritten on repeated runs.

For local PDF staging only, an optional command is:

```bash
pdftotext -layout -enc UTF-8 /actual/input/paper.pdf /app/work/sources/paper.txt
```

Read the staged text and verify extraction quality. Do not stage a PDF if the task supplies a better authoritative text extraction. Source paths in the map remain relative to `--source-root`, for example `paper.txt` or `supplement/methods.txt`.

### Exit behavior

- `init`: 0 after creating the empty template; 1 for path, parsing, or I/O errors.
- `scan`: 0 when inputs were read and a report was written, even if the report has `status: attention`; 1 for path/read/write errors. Inspect `unknown_keys`, `bib_errors`, and `bib_warnings`.
- `validate`: 0 only for `status: pass`; 2 for `status: fail` or `status: incomplete`; 1 for path/read/write/JSON errors or `--expect-case-id` mismatch. Argument-parser usage errors also use 2.
- Warnings do not prevent a pass. Every non-pass report is still written so it can guide editing.

A validation report is an audit artifact, not the case's `/app/output/result.json`. The latter must follow the actual `output_contract` and retain every original field and `case_id`.

## Source and citation rules

### Source locations

- `source_path` is an exact, normalized, relative POSIX path beneath `source-root`: no leading slash, drive prefix, backslash, `.`/`..`, repeated separator, or case-insensitive fallback.
- `line` is one-based, counting `\n` boundaries. CRLF is accepted. `quote` must be a verbatim substring of that one source line and cannot contain a newline or form feed. Use multiple evidence records for multiline passages.
- `page` is optional, but if present it must equal one plus the number of form-feed characters (`\f`) before the quote. Without form feeds the page is 1. This is a text-page convention, not a printed-page-number inference.
- `quote_sha256` is the lowercase hexadecimal SHA-256 of `quote.encode("utf-8")`, without adding whitespace or a newline. A mismatch report includes the hash of the supplied quote to make correction auditable.

### Draft citation scanner

- Markdown/Pandoc: detects forms such as `[@smith2024]`, `[see @smith2024; @doe2023]`, and in-text `@smith2024`. It masks fenced code, inline code, and HTML comments and avoids ordinary email-like `name@example.com` matches.
- LaTeX: detects brace arguments of commands containing `cite`, plus `nocite`, including optional arguments and comma-separated keys. It masks unescaped `%` comments. `*` is not treated as a citation key.
- Repeatable drafts are scanned independently and occurrences retain actual path, one-based line, key, and style.
- BibTeX: handles brace or parenthesis entries, nested braces, quoted values, `@comment`, `@preamble`, `@string`, standard month macros, and simple `#` concatenation. Entry keys are case-sensitive. Duplicate keys and unterminated entries are errors; unresolved macros and malformed fields produce warnings or conservatively retained text. This is not a full TeX expansion engine.
- Citation-key presence is checked against the supplied library. Author/year/title/source metadata are extracted minimally for inspection but are **not** verified against external databases or the cited paper.

## JSON schema, version 1.0

Initialize the smallest template rather than handwriting the top level:

```json
{
  "schema_version": "1.0",
  "case_id": "",
  "status": "partial",
  "sections": {
    "background": {"status": "missing"},
    "related_work": {"status": "missing"},
    "research_gap": {"status": "missing"},
    "contributions": {"status": "missing"}
  },
  "claims": [],
  "evidence": [],
  "routes": [],
  "gaps": [],
  "contributions": []
}
```

Duplicate JSON object keys are rejected. IDs must be nonempty and unique within each list. All list fields shown below are required, although some may be empty in a partial map.

### Claims

```json
{
  "id": "rw-alpha-limit",
  "section": "related_work",
  "role": "limitation",
  "label": "source_reported",
  "support_status": "supported",
  "text": "Alpha methods require a fixed grid",
  "citation_keys": ["alpha2024"],
  "evidence_ids": ["ev-alpha"],
  "draft_anchor": "Alpha methods require a fixed grid"
}
```

Fields:

- `section`: exactly `background`, `related_work`, `research_gap`, or `contributions`.
- `role`: `context`, `constraint`, `finding`, `comparison`, `limitation`, `gap`, `contribution`, or `other`.
- `label`: `source_reported`, `author_inference`, or `own_work`.
- `support_status`: `supported`, `unsupported`, or `needs_review`.
- `text`: the bounded claim being audited, not necessarily an entire paragraph.
- `citation_keys`: exact BibTeX keys attached to this claim. Use `[]` for own work and normally for a gap conclusion.
- `evidence_ids`: exact evidence records supporting the claim. Use `[]` for an author inference; its support comes from gap premises.
- `draft_anchor`: a nonempty exact substring of at least one supplied draft. It detects stale maps after prose edits; it is not required to contain the citation itself.

A supported `source_reported` claim needs at least one citation and one verified literature evidence record. Every citation on that claim must be represented in its linked evidence's `citation_keys`, and every linked evidence record must share at least one claim citation. A supported `own_work` claim needs own-work evidence. An `author_inference` claim must be the conclusion of a gap. `unsupported` produces an error; `needs_review` produces an incomplete finding.

### Evidence

```json
{
  "id": "ev-alpha",
  "kind": "literature",
  "source_path": "alpha.txt",
  "line": 1,
  "page": 1,
  "quote": "Alpha methods require a fixed grid.",
  "quote_sha256": "64 lowercase hexadecimal characters",
  "citation_keys": ["alpha2024"]
}
```

`kind` is `literature`, `method`, `figure`, or `result`. Literature evidence needs at least one citation key. Own-work method/figure/result evidence normally uses `citation_keys: []`. The `page` member may be omitted. `quote_sha256` above is schematic, not a valid literal hash; compute the real value for each quote.

### Method-route groups

```json
{
  "id": "route-grid",
  "name": "Grid-based and learned routes",
  "citation_keys": ["alpha2024", "beta2024"],
  "comparison_dimensions": [
    {"name": "problem setting", "claim_ids": ["rw-alpha-limit", "rw-beta-limit"]},
    {"name": "data requirement", "claim_ids": ["rw-alpha-limit", "rw-beta-limit"]}
  ],
  "limitation_claim_ids": ["rw-alpha-limit", "rw-beta-limit"]
}
```

A complete route has at least two members, two named comparison dimensions, and at least one limitation claim. Each dimension's related-work claims must collectively cover at least two members. Limitation IDs must reference `related_work` claims with `role: limitation`. Every related-work citation must be routed, and every route member must occur in a related-work claim. These are structural minima, not a demand to invent routes or limitations unsupported by the material.

### Gap inference

```json
{
  "id": "gap-transfer",
  "premise_claim_ids": ["rw-alpha-limit", "rw-beta-limit"],
  "conclusion_claim_id": "gap-1",
  "contribution_ids": ["contrib-1"]
}
```

A complete map has at least one gap. Premises must be verified `source_reported` claims. The conclusion must be a `research_gap` claim with `label: author_inference` and `role: gap`. At least one verified contribution must address it. The prose must make clear which statements are source findings and which are the authors' inference.

### Contribution alignment

```json
{
  "id": "contrib-1",
  "claim_id": "contribution-1",
  "method_evidence_ids": ["ev-method"],
  "figure_evidence_ids": ["ev-figure"],
  "result_evidence_ids": ["ev-result"]
}
```

The claim must have `section: contributions`, `label: own_work`, and `role: contribution`. A complete contribution needs at least one method anchor and at least one figure or result anchor. Each list must reference valid evidence of exactly its named kind. The claim's `evidence_ids` set must exactly equal the union of these three lists. Every contribution must be linked from at least one gap.

## Completeness and findings

A pass requires all of the following; otherwise the report remains editable but does not pass:

- map `status: ready`, nonempty `case_id`, schema `1.0`, and all four sections `complete` and nonempty;
- background and related work each include a source-reported claim;
- all supported claims have their required verified evidence and citations;
- at least one valid route, gap, and contribution satisfy the rules above;
- every claim has an exact current `draft_anchor`;
- every draft citation exists in BibTeX and is mapped to a claim, and every claim citation occurs in a supplied draft;
- no unsupported assertion, dangling ID, stale route/anchor, source mismatch, or BibTeX parse error.

Report status is `fail` if any error exists, otherwise `incomplete` if any incomplete finding exists, otherwise `pass`. Important codes include `unsupported_assertion`, `unknown_citation`, `unmapped_draft_citation`, `stale_claim_citation`, `stale_draft_anchor`, `evidence_quote_mismatch`, `evidence_hash_mismatch`, `evidence_page_mismatch`, `invalid_source_path`, `dangling_evidence_mapping`, `unrouted_related_work_citation`, `unsupported_gap_premise`, `unsupported_gap_inference`, `missing_method_anchor`, `missing_figure_or_result_anchor`, `contribution_claim_anchor_mismatch`, `incomplete_section`, and `map_partial`.

The tool never repairs prose or silently changes a support status. `orphan_evidence`, duplicate list entries, BibTeX recoverable issues, and priority wording can produce warnings. Novelty/first/best language in an author inference is an error; elsewhere it still requires manual review because a structurally valid quote does not prove field-wide priority.

## Synthetic example (not a case, benchmark, or official answer)

This self-contained example deliberately uses imaginary papers. Run it only in a scratch runtime. It creates a complete map programmatically so quote hashes cannot be copied incorrectly.

```python
# Save as /app/work/synthetic/make_example.py, then run with Python 3.
import hashlib
import json
from pathlib import Path

root = Path("/app/work/synthetic")
sources = root / "sources"
sources.mkdir(parents=True, exist_ok=True)
(sources / "alpha.txt").write_text("Alpha methods need fixed grids.\n", encoding="utf-8")
(sources / "beta.txt").write_text("\fBeta methods need labeled examples.\n", encoding="utf-8")
(sources / "own.txt").write_text(
    "We use a modular controller.\nTable 1 reports six runs.\n", encoding="utf-8"
)
(root / "references.bib").write_text(
    """@article{alpha2024,
  author = {A. Author}, title = {A {Nested} Title},
  year = {2024}, journal = {Synthetic Journal}
}
@article(beta2024,
  author = {B. Author}, title = {Beta Title},
  year = {2024}, journal = {Synthetic Journal}
)
""",
    encoding="utf-8",
)
draft_text = (
    "Alpha methods need fixed grids [@alpha2024]. "
    "Beta methods need labeled examples [@beta2024].\n\n"
    "We therefore examine a controller for this combined setting.\n\n"
    "Our contribution is a modular controller evaluated in Table 1.\n"
)
(root / "draft.md").write_text(draft_text, encoding="utf-8")

def evidence(identifier, source, line, quote, kind="literature", keys=None, page=None):
    item = {
        "id": identifier, "kind": kind, "source_path": source, "line": line,
        "quote": quote, "quote_sha256": hashlib.sha256(quote.encode("utf-8")).hexdigest(),
        "citation_keys": keys or [],
    }
    if page is not None:
        item["page"] = page
    return item

def claim(identifier, section, role, label, text, keys=None, evidence_ids=None):
    return {
        "id": identifier, "section": section, "role": role, "label": label,
        "support_status": "supported", "text": text,
        "citation_keys": keys or [], "evidence_ids": evidence_ids or [],
        "draft_anchor": text,
    }

mapping = {
    "schema_version": "1.0", "case_id": "synthetic-only", "status": "ready",
    "sections": {name: {"status": "complete"} for name in
                 ("background", "related_work", "research_gap", "contributions")},
    "claims": [
        claim("bg-1", "background", "constraint", "source_reported",
              "Alpha methods need fixed grids", ["alpha2024"], ["ev-alpha"]),
        claim("rw-alpha", "related_work", "limitation", "source_reported",
              "Alpha methods need fixed grids", ["alpha2024"], ["ev-alpha"]),
        claim("rw-beta", "related_work", "limitation", "source_reported",
              "Beta methods need labeled examples", ["beta2024"], ["ev-beta"]),
        claim("gap-1", "research_gap", "gap", "author_inference",
              "We therefore examine a controller for this combined setting"),
        claim("contribution-1", "contributions", "contribution", "own_work",
              "Our contribution is a modular controller evaluated in Table 1",
              evidence_ids=["ev-method", "ev-result"]),
    ],
    "evidence": [
        evidence("ev-alpha", "alpha.txt", 1, "Alpha methods need fixed grids.", keys=["alpha2024"]),
        evidence("ev-beta", "beta.txt", 1, "Beta methods need labeled examples.", keys=["beta2024"], page=2),
        evidence("ev-method", "own.txt", 1, "We use a modular controller.", kind="method"),
        evidence("ev-result", "own.txt", 2, "Table 1 reports six runs.", kind="result"),
    ],
    "routes": [{
        "id": "route-1", "name": "Fixed-grid and learned routes",
        "citation_keys": ["alpha2024", "beta2024"],
        "comparison_dimensions": [
            {"name": "problem setting", "claim_ids": ["rw-alpha", "rw-beta"]},
            {"name": "data requirement", "claim_ids": ["rw-alpha", "rw-beta"]},
        ],
        "limitation_claim_ids": ["rw-alpha", "rw-beta"],
    }],
    "gaps": [{
        "id": "gap-map-1", "premise_claim_ids": ["rw-alpha", "rw-beta"],
        "conclusion_claim_id": "gap-1", "contribution_ids": ["contrib-1"],
    }],
    "contributions": [{
        "id": "contrib-1", "claim_id": "contribution-1",
        "method_evidence_ids": ["ev-method"], "figure_evidence_ids": [],
        "result_evidence_ids": ["ev-result"],
    }],
}
(root / "map.json").write_text(json.dumps(mapping, indent=2) + "\n", encoding="utf-8")
```

Invoke the validator with actual absolute paths:

```bash
python3 /app/work/synthetic/make_example.py
python3 /skills/weekly-skill/scripts/evidence_cli.py validate --map /app/work/synthetic/map.json --source-root /app/work/synthetic/sources --bib /app/work/synthetic/references.bib --draft /app/work/synthetic/draft.md --output /app/work/synthetic/validation.json --expect-case-id synthetic-only
```

Expected synthetic result: exit 0 and a report containing `"status": "pass"` and `"scientific_truth_checked": false`. Changing the draft without updating an anchor, misspelling a BibTeX key, changing a quote without changing its location, or removing a gap premise produces actionable non-pass findings.

## Known limitations

- Exact single-line quotations are intentionally strict. Wrapped PDF lines, hyphenation, OCR errors, mathematical notation, and multiline passages may require carefully staged text and multiple records; do not silently normalize a source to force a pass.
- The citation scanner is not a complete Markdown or LaTeX parser. Exotic citation commands, generated keys, Unicode edge cases, or citations inside macros may need manual review. Unknown commands are not proof that no citation exists.
- BibTeX parsing is conservative, not a TeX implementation. Complex macros, nested commentary, and nonstandard syntax can yield warnings or errors. Missing metadata remains unknown.
- The validator cannot establish citation coverage of an entire field, factual completeness, semantic equivalence, actual novelty, experimental correctness, or figure quality. Route dimensions and contribution anchors can be structurally present yet substantively weak. It does not segment or classify every prose sentence, so an uncited assertion omitted from `claims` can escape detection; manual draft review remains necessary.
- A pass is a necessary audit checkpoint, not permission to skip source reading, task-specific formatting, or the actual output contract. Material gaps, conflicts, and execution failures must remain explicit in the case result.
