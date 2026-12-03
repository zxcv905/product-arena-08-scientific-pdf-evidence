# Nanopublication evidence package guide

This is the exact interface for the accompanying `scripts/nanopublication_evidence.py`. It uses only the Python standard library and local files. It does not retrieve papers, resolve identifiers, publish content, or create a trusty Nanopublication.

## Invocation

```text
python /skills/weekly-skill/scripts/nanopublication_evidence.py \
  --source-text /app/work/source.txt \
  --assertion-package /app/work/assertion-package.json \
  --case-json /input/case.json \
  --output /app/output/result.json \
  --jsonld-output /app/output/result.jsonld
```

On Windows, use the actual installed script path and ordinary Windows paths. The three original required options are `--source-text`, `--assertion-package`, and `--output`. All are explicit paths; the script does not search the current directory or infer a paper from its filename. For the final case-aware workflow, also supply `--case-json` with the actual case JSON. It checks that the package `case_id` equals the case `case_id` and that every field declared by the actual `output_contract` remains a key in `result_fields`; null, empty, or partial values are retained rather than treated as missing. The generated `nanopublication.result_contract` records the actual case-byte SHA-256, ordered required fields, preserved fields, and missing fields. It does not validate field types or scientific completeness. Omitting `--case-json` preserves the legacy v1 CLI/output behavior but cannot establish original-contract coverage. `--jsonld-output` is optional. If omitted, it is `--output` with its suffix replaced by `.jsonld` (for example, `result.json` produces `result.jsonld`). Parent directories are created. Output paths must be different from each other and from every input path.

The source is UTF-8 (an initial UTF-8 BOM is accepted). The package and optional actual case are UTF-8 JSON objects. No global installation or third-party package is required. Run from any working directory.

For `--case-json`, supported `output_contract` shapes are a list of field names or field objects (`name`, `key`, or `field`), a map under `fields`, a direct field map, a JSON-schema-style `properties` object, or a schema `required` list. Duplicate or empty field declarations and missing/unrecognized contracts are validation errors. Extra retained `result_fields` keys are not discarded. The check is deliberately limited to key presence and `case_id`; it does not infer replacement values or overwrite an honest partial answer.

### Actual result-contract closure

A case-aware invalid export uses `LOST_RESULT_FIELD` for each omitted contract key, `CASE_INPUT_MISMATCH` for a package/case identity mismatch, `INVALID_CASE_INPUT_ID` for an absent case id, and `INVALID_CASE_CONTRACT` for an unusable contract. These are errors: fix the editable package or retain the separate honest partial result; do not describe the export as valid. With no `--case-json`, none of these actual-case checks is claimed.

### Exit codes and files

| Code | Meaning | Files |
|---|---|---|
| `0` | Mechanical validation completed and both serializations were written. Status is `valid` if there are no issues, or `needs_review` if review issues remain. | Editable `--output` JSON and JSON-LD. |
| `2` | CLI usage, package/case JSON syntax, schema, actual case identity or output-contract coverage, identifier, source, evidence, duplicate, contradiction, or other validation error. | A best-effort editable diagnostic `--output` JSON with `nanopublication.status = "invalid"`; no validated JSON-LD is written. A stale sibling JSON-LD file is removed when it is a regular file. |
| `3` | Source/output I/O, UTF-8 decoding, or internal execution failure. | No successful export is claimed; preserve any separately saved partial result and report the error. |

`valid` is not a truth judgment, a semantic entailment proof, or Nanopublication certification. `needs_review` still exports JSON-LD so that a reviewer can inspect the complete evidence graph. An invalid package must not be represented as a successful extraction.

## Package schema

The root is an object with these fields:

| Field | Required | Meaning |
|---|---|---|
| `package_version` | yes | Exactly `"1.0"`. |
| `case_id` | yes | Nonempty string copied from the actual case. |
| `result_fields` | operationally yes | Object containing **all** original `output_contract` result fields and their actual values. The exporter deep-copies these fields unchanged to the result root. Do not include `nanopublication`; it is reserved. If `case_id` is also present here it must equal the root package `case_id`. |
| `source` | yes | Paper/source metadata and exact metadata evidence, described below. |
| `assertions` | yes | Nonempty list for a valid export. A case with no supportable assertions should remain an honest partial result rather than inventing a record. |
| `conflicts` | no, default `[]` | Conflict records, including unresolved contradictions. |
| `uncertainties` | no, default `[]` | List of nonempty strings describing missing material, ambiguity, extraction limits, and unresolved questions. |
| `change_records` | no, default `[]` | Actual editing/processing records. Each item has an integer `sequence`, nonempty `action`, and nonempty `details`; additional fields are retained. Do not invent timestamps or runtime traces. |

Unknown root, assertion, evidence, qualifier, locator, and conflict fields are errors. This catches misspellings instead of silently dropping them. `result_fields` is the intentional exception: its keys are the original case contract and are preserved.

The result root is the original `result_fields`, plus the matching `case_id` and a generated `nanopublication` object. The generated object contains `profile`, `status`, `package_id`, `source_index`, `source`, resolved `assertions`, `conflicts`, `unresolved_conflicts`, `uncertainties`, `change_records`, `issues`, `validation_scope`, and `nanopublication_compliance`. When `--case-json` is supplied, it also contains the `result_contract` coverage record described above. The original fields are not nested away or overwritten.

### Source metadata

```text
source = {
  "paper_id": "local-paper-id",
  "title": "...",                         // optional if unavailable
  "authors": ["..."],                    // optional if unavailable
  "year": 2024,                            // optional four-digit integer
  "version": "...",                       // optional if unavailable
  "identifiers": {"doi": "..."},        // optional if unavailable
  "metadata_gaps": ["version", ...],     // required
  "metadata_evidence": {                   // required for each reported field
    "title": {"quote": "...", "locator": {...}},
    "authors": {"quote": "...", "locator": {...}},
    "year": {"quote": "...", "locator": {...}},
    "version": {"quote": "...", "locator": {...}},
    "identifiers": {"quote": "...", "locator": {...}}
  },
  "data_source": {
    "name": "supplied-paper.txt",
    "media_type": "text/plain",
    "extraction": "pdf_text_extraction",
    "extraction_tool": "...",
    "extraction_version": "..."
  },
  "file_sha256": "..."                     // optional expected raw-byte hash
}
```

`paper_id` is a local lowercase kebab-case identifier, not an invented external identifier. `data_source.name` and `data_source.extraction` are required. Extraction is one of `plain_text`, `markdown`, `pdf_text_extraction`, `ocr`, `other`, or `unknown`; `unknown` is preferable to a fabricated extraction claim. `media_type`, tool, and version are optional. Additional data-source details are retained but are not independently verified by this script.

For each of `title`, `authors`, `year`, `version`, and `identifiers`, either provide a real value and an exact `metadata_evidence` binding, or omit the value and include the field name in `metadata_gaps`. A reported title/version must occur literally in its evidence quote; every listed author and every identifier value must occur literally in its quote; the four-digit year must occur in its quote. This is a conservative check against wrong source metadata, not external metadata verification. If the only metadata comes from a case manifest and is absent from the source text, leave it as a gap unless the case supplies another auditable source-text representation.

`file_sha256`, when supplied, is checked against the exact source bytes. The generated source index always contains both that raw-byte hash and `text_sha256`, which hashes the decoded text after BOM removal. Do not put a hash in the package unless it was actually computed.

### Assertion records

Each item has exactly one of `spo` or `proposition`:

```text
{
  "id": "a-001",
  "spo": {
    "subject": "Drug A",
    "predicate": "increases",
    "object": "marker X"
  },
  "qualifiers": {
    "conditions": ["synthetic cohort"],
    "scope": "after 7 days",
    "negation": false
  },
  "evidence": [
    {
      "id": "e-001",
      "quote": "Drug A increased marker X after 7 days",
      "locator": {
        "page": 1,
        "start_line": 5,
        "end_line": 5,
        "section": "Results"
      }
    }
  ],
  "claim_origin": "author_assertion",
  "evidence_mode": "direct",
  "evidence_strength": "strong",
  "evidence_sufficiency": "sufficient",
  "evidence_rationale": "The exact clause states the subject, direction, object, and time qualifier."
}
```

Or, for a proposition that should not be forced into a triple:

```text
{
  "id": "a-002",
  "proposition": "In the stated cohort, the observed difference was not statistically significant.",
  "qualifiers": {"conditions": ["stated cohort"], "scope": null, "negation": true},
  "evidence": [{"id": "e-002", "quote": "...", "locator": {"page": 1, "start_line": 8, "end_line": 8}}],
  "claim_origin": "author_inference",
  "evidence_mode": "direct",
  "evidence_strength": "moderate",
  "evidence_sufficiency": "sufficient",
  "evidence_rationale": "Why this exact quote is sufficient for this one proposition."
}
```

All of the following are required for every assertion:

- `id`: lowercase kebab-case, at most 64 characters, unique from other assertion/evidence ids. Use stable local ids such as `a-001`; do not use array position as an implicit identity.
- `spo.subject`, `spo.predicate`, `spo.object`: nonempty strings, with one predicate only. Or `proposition`: one faithful, nonempty, independently assessable proposition. Do not supply both forms.
- `qualifiers.conditions`: list of nonempty strings, or `[]` if no additional conditions are explicit. `qualifiers.scope`: a string or `null` when not explicit. `qualifiers.negation`: literal JSON `true` or `false`, never omitted or numeric. Conditions and scope are not a license to add unsupported details.
- `evidence`: a nonempty list of bindings. Each binding has a unique lowercase kebab-case `id`, a literal contiguous `quote`, and a locator. The same source sentence may support several atomic assertions, but each assertion still needs its own assessment.
- `claim_origin`: `author_assertion` for a directly stated author result/observation, `author_inference` for a directly stated author interpretation, or `reviewer_inference` for a new inference made by the extractor. The first two require `evidence_mode = "direct"`; the last requires `"indirect_inference"` and the inference object below.
- `evidence_mode`: `direct` or `indirect_inference`.
- `evidence_strength`: `strong`, `moderate`, `weak`, or `insufficient`. Weak evidence produces a review issue. Insufficient strength is an error for a supported export.
- `evidence_sufficiency`: `sufficient` or `insufficient`. Insufficiency is an error for a supported export; retain the candidate and explanation in a partial/uncertain result instead of promoting it.
- `evidence_rationale`: a nonempty explanation of the support and strength, including important limitations.

For `reviewer_inference`, add:

```text
"inference": {
  "explanation": "The reviewer combines the cited observations by ...",
  "basis_assertion_ids": ["a-001"]
}
```

`basis_assertion_ids` is optional, but when present must contain unique existing assertion ids and cannot contain the assertion itself. An `inference` object on an author-origin assertion is an error. Reviewer inference always produces a review issue even when the exact evidence is present.

### Locators and source index

The source index treats form-feed (`\f`) characters as page breaks. `page` and optional `end_page` are one-based. `start_line` and `end_line` are one-based **global** LF-delimited line numbers, inclusive; they do not restart on each page. `start_char` and `end_char` are optional zero-based Unicode code-point offsets with an exclusive end. `section` is optional and must match the nearest current Markdown ATX heading or recognized plain-text heading (the leaf heading text, not a parent-joined path). Examples of recognized plain headings include `Abstract`, `Introduction`, `Methods`, `Results`, `Discussion`, `Conclusion`, and `References`, optionally numbered. A quote spanning a page break must have the actual `end_page` if that field is supplied.

`page`, `start_line`, and `end_line` are required in every input locator. The other fields are recommended when available and required to disambiguate repeated quotes on the same line. The validator searches for every exact occurrence, compares every supplied locator field, and errors on a missing quote, mismatched locator, or ambiguous match. It returns the actual resolved locator and `quote_sha256` in editable output. A newline, hyphenation, Unicode normalization, or whitespace change means a different quote; do not silently repair it.

### Controlled relation vocabulary and direction

The only accepted SPO predicates are:

| Predicate | Symmetric for duplicate normalization |
|---|---|
| `activates` | no |
| `associated_with` | yes |
| `binds` | no |
| `causes` | no |
| `compared_with` | no |
| `correlates_with` | yes |
| `decreases` | no |
| `derives_from` | no |
| `different_from` | yes |
| `downregulates` | no |
| `expresses` | no |
| `has_part` | no |
| `has_property` | no |
| `has_value` | no |
| `increases` | no |
| `inhibits` | no |
| `located_in` | no |
| `measures` | no |
| `part_of` | no |
| `predicts` | no |
| `prevents` | no |
| `produces` | no |
| `regulates` | no |
| `same_as` | yes |
| `treats` | no |
| `upregulates` | no |
| `uses` | no |

No relation is inherently negated. Use `qualifiers.negation = true` for a negated proposition and keep the predicate controlled. Subject/object order is retained exactly in output. Only the four relations marked symmetric have subject/object order normalized for duplicate/contradiction detection; for example, reversing `increases` does **not** make a duplicate. The tool does not infer inverse relations such as `part_of` versus `has_part`; review those separately.

The duplicate key includes normalized SPO/proposition, conditions, scope, and polarity. Identical records are an error to merge manually, retaining all evidence under one assertion. Opposite polarity with the same normalized key is an undeclared-contradiction error unless a conflict record declares the pair. The validator cannot detect every paraphrase, numeric inconsistency, or proposition-only contradiction.

### Conflict records

```text
{
  "id": "conflict-001",
  "assertion_ids": ["a-001", "a-003"],
  "description": "The two scoped records make opposite claims ...",
  "status": "unresolved",
  "resolution": null
}
```

`status` is `unresolved` or `resolved`. At least two distinct existing assertion ids and a description are required. A resolved conflict needs a nonempty resolution. Unresolved conflicts produce `needs_review`; do not delete one side merely to make the package pass. The generated result includes both the full `conflicts` list and `unresolved_conflicts` for downstream review.

## Output and JSON-LD contract

Editable JSON is UTF-8, sorted by keys, two-space indented, and newline-terminated. It is deterministic for identical source bytes, package JSON, and (when supplied) actual case JSON. Assertions retain their input order; evidence and conflict lists retain their supplied order. `package_id` is a deterministic URN derived from canonical package JSON. Assertion/evidence/conflict URNs are derived from the package id and local ids. No current timestamp, random id, absolute working directory, or network result is inserted.

JSON-LD is a JSON object with an explicit `@context` and `@graph`. The graph contains:

- one `npe:EvidencePackage` node with validation status and `prov:used` source;
- one `schema:CreativeWork`/`npe:SourceText` node with available metadata and hashes;
- `npe:ScientificAssertion` nodes with SPO or proposition, qualifiers, origin, evidence assessment, and `prov:wasDerivedFrom` evidence links;
- `npe:EvidenceBinding` nodes with exact quote, quote hash, resolved locator, and source derivation;
- conflict nodes when supplied.

The context declares `npe`, `prov`, `dct`, `schema`, and `xsd`, plus `@vocab`. The serializer performs JSON round-trip and internal node/prefix/@id checks. A downstream RDF parser can be used for additional validation, but no third-party parser or SHACL validation is required or bundled.

The package node explicitly says `npe:nanopublicationStatus = "not-a-trusty-nanopublication"`, `npe:hasTrustyUri = false`, and `npe:hasDigitalSignature = false`. This output is **not** labelled `np:Nanopublication`. It has no TriG `head`, `assertion`, `provenance`, and `publicationInfo` named-graph implementation, no trusty URI/signature, and no publication step. Do not describe a generic assertion or this evidence graph as a valid Nanopublication unless a separate implementation actually satisfies the applicable structural and trust requirements.

## Synthetic example (not a formal case or an answer key)

The following complete toy input is deliberately fictional and only demonstrates the interface. Save the source as `synthetic.md` and the package as `synthetic-package.json`, then invoke the CLI with those paths and an output path.

**`synthetic.md`**

```markdown
# Synthetic Paper

## Results

In the synthetic cohort, Drug A increased marker X after 7 days.
```

The exact quote below occurs on page 1, global line 5, in section `Results`.

**`synthetic-package.json`**

```json
{
  "package_version": "1.0",
  "case_id": "synthetic-001",
  "result_fields": {
    "case_id": "synthetic-001",
    "answer": "Synthetic example only: Drug A increased marker X after 7 days.",
    "custom_contract_field": "preserve me"
  },
  "source": {
    "paper_id": "synthetic-paper",
    "title": "Synthetic Paper",
    "metadata_gaps": ["authors", "year", "version", "identifiers"],
    "metadata_evidence": {
      "title": {
        "quote": "Synthetic Paper",
        "locator": {"page": 1, "start_line": 1, "end_line": 1}
      }
    },
    "data_source": {"name": "synthetic.md", "media_type": "text/markdown", "extraction": "markdown"}
  },
  "assertions": [
    {
      "id": "a-001",
      "spo": {"subject": "Drug A", "predicate": "increases", "object": "marker X"},
      "qualifiers": {"conditions": ["synthetic cohort"], "scope": "after 7 days", "negation": false},
      "evidence": [
        {
          "id": "e-001",
          "quote": "Drug A increased marker X after 7 days",
          "locator": {"page": 1, "start_line": 5, "end_line": 5, "section": "Results"}
        }
      ],
      "claim_origin": "author_assertion",
      "evidence_mode": "direct",
      "evidence_strength": "strong",
      "evidence_sufficiency": "sufficient",
      "evidence_rationale": "The exact synthetic clause states the subject, direction, object, and time qualifier."
    }
  ],
  "conflicts": [],
  "uncertainties": ["This is a synthetic example, not a scientific claim."],
  "change_records": [{"sequence": 1, "action": "created", "details": "Created the synthetic interface example."}]
}
```

**`synthetic-case.json`**

```json
{
  "case_id": "synthetic-001",
  "output_contract": {
    "fields": ["case_id", "answer", "custom_contract_field"]
  }
}
```

Expected invocation shape:

```text
python /skills/weekly-skill/scripts/nanopublication_evidence.py --source-text /app/work/synthetic.md --assertion-package /app/work/synthetic-package.json --case-json /app/work/synthetic-case.json --output /app/output/result.json --jsonld-output /app/output/result.jsonld
```

Expected result properties for this toy input are exit code `0`, `nanopublication.status = "valid"`, the unchanged top-level `case_id`, `answer` and `custom_contract_field`, `nanopublication.result_contract.checked = true` with no missing fields, one resolved assertion/evidence binding, and a parseable JSON-LD graph. The actual hashes and deterministic URNs are computed from the supplied bytes; do not copy a hash from this guide.

## Limitations and review checklist

- The CLI validates exact text and declared structure, not scientific truth, semantic entailment, causal validity, or whether a quote is genuinely minimal/sufficient. Human review must compare each complete assertion with its source context.
- The atomicity check is a conservative heuristic. Compound/contrast/respective wording and some polarity mismatches produce review issues; a clean heuristic does not prove atomicity. Split manually whenever two truth values could differ.
- Direction checking is limited to controlled vocabulary, preserved SPO order, and conservative symmetric duplicate normalization. It cannot infer the intended biological/causal direction from prose or detect all inverse/paraphrase errors.
- Exact source-text metadata evidence cannot verify external DOI, author, year, version, or data-source claims against a registry. No network lookup is performed.
- Plain text/Markdown with form-feed pages is supported. The script itself does not parse PDF, OCR scans, read images, reconstruct tables, or access inaccessible sources. Use actual runtime tools first and record extraction limitations.
- Repeated quotes need enough locator fields to disambiguate them. Quotes spanning pages need careful page/end-page review. Character offsets are Unicode code points, not byte offsets.
- No TriG export is provided. JSON-LD parseability does not establish the Nanopublication named-graph structure, trusty URI, signature, or publication.
- Before delivery, read back the result and JSON-LD, check every original `output_contract` field and `case_id` (use `--case-json` and require an empty `result_contract.missing_fields`), inspect all `issues` and `unresolved_conflicts`, and retain `uncertainties` and actual `change_records`. Save partial work early and never replace an honest limitation with a guessed value. Contract-key presence proves neither a complete answer nor valid field content.
