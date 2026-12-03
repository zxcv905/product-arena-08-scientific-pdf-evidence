# Nanopublication evidence package guide

This is the exact interface for the accompanying `scripts/nanopublication_evidence.py`. It uses only the Python standard library and local files. It does not retrieve papers, resolve identifiers, publish content, or create a trusty Nanopublication. New work uses package/profile version 2.0; version 1.0 remains readable for legacy regression compatibility but does not enforce the v2 grounding, relation-mapping, confidence, identifier-syntax, or structured-deferral requirements.

## Invocation

```text
python /skills/weekly-skill/scripts/nanopublication_evidence.py \
  --source-text /app/work/source.txt \
  --assertion-package /app/work/assertion-package.json \
  --output /app/output/result.json \
  --jsonld-output /app/output/result.jsonld
```

On Windows, use the actual installed script path and ordinary Windows paths. The three required options are `--source-text`, `--assertion-package`, and `--output`. All are explicit paths; the script does not search the current directory or infer a paper from its filename. `--jsonld-output` is optional. If omitted, it is `--output` with its suffix replaced by `.jsonld` (for example, `result.json` produces `result.jsonld`). Parent directories are created. Output paths must be different from each other and from both input paths.

The source is UTF-8 (an initial UTF-8 BOM is accepted). The package is UTF-8 JSON. No global installation or third-party package is required. Run from any working directory.

### Exit codes and files

| Code | Meaning | Files |
|---|---|---|
| `0` | Mechanical validation completed and both serializations were written. Status is `valid` if there are no issues, or `needs_review` if review issues remain. `completion_status` is `partial` when deferred candidates are present, otherwise `complete`. | Editable `--output` JSON and JSON-LD. |
| `2` | CLI usage, JSON syntax, schema, identifier, source, evidence, literal-anchor, relation-mapping, confidence, duplicate, contradiction, or other validation error. | A best-effort editable diagnostic `--output` JSON with `nanopublication.status = "invalid"`; no validated JSON-LD is written. A stale sibling JSON-LD file is removed when it is a regular file. |
| `3` | Source/output I/O, UTF-8 decoding, or internal execution failure. | No successful export is claimed; preserve any separately saved partial result and report the error. |

`valid` is not a truth judgment, a semantic entailment proof, or Nanopublication certification. `needs_review` still exports JSON-LD so that a reviewer can inspect the complete evidence graph. A partial export preserves supported assertions but never promotes deferred candidates to `ScientificAssertion` nodes. An invalid package must not be represented as a successful extraction.

## Package schema

The root is an object with these fields:

| Field | Required | Meaning |
|---|---|---|
| `package_version` | yes | Exactly `"2.0"` for this workflow. Legacy `"1.0"` is accepted for backward compatibility only. |
| `case_id` | yes | Nonempty string copied from the actual case. |
| `result_fields` | operationally yes | Object containing **all** original `output_contract` result fields and their actual values. The exporter deep-copies these fields unchanged to the result root. Do not include `nanopublication`; it is reserved. If `case_id` is also present here it must equal the root package `case_id`. |
| `source` | yes | Paper/source metadata and exact metadata evidence, described below. |
| `assertions` | yes | List of supported, grounded assertions. It may be empty in v2 only when at least one valid deferred candidate is present. |
| `deferred_assertions` | no, default `[]` | V2 structured unsupported candidates; any nonempty list makes the export partial and `needs_review`. |
| `conflicts` | no, default `[]` | Conflict records, including unresolved contradictions. |
| `uncertainties` | no, default `[]` | List of nonempty strings describing missing material, ambiguity, extraction limits, and unresolved questions. |
| `change_records` | no, default `[]` | Actual editing/processing records. Each item has an integer `sequence`, nonempty `action`, and nonempty `details`; additional fields are retained. Do not invent timestamps or runtime traces. |

Unknown root, assertion, evidence, qualifier, locator, and conflict fields are errors. This catches misspellings instead of silently dropping them. `result_fields` is the intentional exception: its keys are the original case contract and are preserved.

The result root is the original `result_fields`, plus the matching `case_id` and a generated `nanopublication` object. The generated object contains `profile`, `status`, `completion_status`, `package_id`, `source_index`, `source`, resolved `assertions`, `deferred_assertions`, `conflicts`, `unresolved_conflicts`, `uncertainties`, `change_records`, `issues`, `validation_scope`, and `nanopublication_compliance`. The original fields are not nested away or overwritten.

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

In v2, `identifiers` accepts only `doi`, `pmid`, `pmcid`, and `arxiv` (case-insensitive keys). Use bare values, not resolver URLs: DOI `10.<registrant>/<suffix>` with no whitespace, PMID one to nine digits without a leading zero, PMCID `PMC` followed by digits without a leading zero, or modern/old-style arXiv syntax with an optional version. Syntax and exact containment still do **not** prove registry existence or ownership; no lookup is performed. Put other source labels in `data_source` details rather than mislabeling them as controlled identifiers.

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
      "quote": "In the synthetic cohort, Drug A increased marker X after 7 days",
      "locator": {
        "page": 1,
        "start_line": 5,
        "end_line": 5,
        "section": "Results"
      },
      "anchors": {
        "conditions": "synthetic cohort",
        "subject": "Drug A",
        "predicate": "increased",
        "object": "marker X",
        "scope": "after 7 days"
      },
      "minimality_rationale": "The single clause anchors every facet; no surrounding sentence adds a required condition."
    }
  ],
  "claim_origin": "author_assertion",
  "evidence_mode": "direct",
  "evidence_strength": "strong",
  "evidence_sufficiency": "sufficient",
  "evidence_rationale": "The exact clause states the subject, direction, object, cohort, and time qualifier.",
  "relation_mapping": {
    "evidence_id": "e-001",
    "source_phrase": "increased",
    "direction": "subject_to_object",
    "rationale": "Drug A is the agent of increased and marker X is its grammatical object."
  },
  "confidence": {
    "level": "high",
    "basis": "The direct clause anchors every facet; this is source-fidelity confidence, not replication probability."
  }
}
```

Or, for a proposition that should not be forced into a triple:

```text
{
  "id": "a-002",
  "proposition": "In the stated cohort, the observed difference was not statistically significant.",
  "qualifiers": {"conditions": ["stated cohort"], "scope": null, "negation": true},
  "evidence": [{
    "id": "e-002",
    "quote": "In the stated cohort, the observed difference was not statistically significant",
    "locator": {"page": 1, "start_line": 8, "end_line": 8},
    "anchors": {
      "proposition": "observed difference was not statistically significant",
      "conditions": "stated cohort",
      "negation": "not"
    },
    "minimality_rationale": "The statistical clause alone retains the cohort, proposition, and negation; surrounding discussion is unnecessary."
  }],
  "claim_origin": "author_inference",
  "evidence_mode": "direct",
  "evidence_strength": "moderate",
  "evidence_sufficiency": "sufficient",
  "evidence_rationale": "This exact quote supports only the reported statistical interpretation in the stated cohort, not a claim of equivalence.",
  "confidence": {
    "level": "moderate",
    "basis": "The wording is explicit but the schematic example supplies no test statistic or uncertainty interval."
  }
}
```

All of the following are required for every assertion:

- `id`: lowercase kebab-case, at most 64 characters, unique from other assertion/evidence ids. Use stable local ids such as `a-001`; do not use array position as an implicit identity.
- `spo.subject`, `spo.predicate`, `spo.object`: nonempty strings, with one predicate only. Or `proposition`: one faithful, nonempty, independently assessable proposition. Do not supply both forms.
- `qualifiers.conditions`: list of nonempty strings, or `[]` if no additional conditions are explicit. `qualifiers.scope`: a string or `null` when not explicit. `qualifiers.negation`: literal JSON `true` or `false`, never omitted or numeric. Conditions and scope are not a license to add unsupported details.
- `evidence`: a nonempty list of bindings for every supported assertion. Each binding has a unique lowercase kebab-case `id`, a literal contiguous `quote`, a locator, v2 `anchors`, and a v2 `minimality_rationale`. The same source sentence may support several atomic assertions, but each assertion still needs its own facet coverage and assessment.
- `anchors` (v2): nonempty object whose keys are applicable facets and whose values are one literal substring of the same quote or a nonempty list of such substrings. SPO bindings must collectively cover `subject`, `predicate`, and `object`; proposition bindings must collectively cover `proposition`. Nonempty `conditions`, non-null `scope`, and `negation: true` add required facets. Only `subject`, `predicate`, `object`, `conditions`, `scope`, and `negation` are valid for SPO; only `proposition`, `conditions`, `scope`, and `negation` are valid for proposition form. Missing facets, out-of-quote anchors, and duplicate quote bindings are errors.
- `minimality_rationale` (v2): nonempty record-specific explanation of why the quote and binding set contain the required facets without unnecessary context. This is an auditable rationale, not a mechanical proof of semantic minimality.
- `relation_mapping` (v2, required for SPO, forbidden for proposition): object with `evidence_id`, `source_phrase`, `direction`, and `rationale`, as detailed below.
- `confidence` (v2): object with `level` (`low`, `moderate`, or `high`) and a concrete `basis`. Confidence is source-fidelity judgment, not a fabricated numerical probability. It cannot exceed the cap from evidence strength (`strong` allows high/moderate/low, `moderate` allows moderate/low, `weak` allows low); reviewer inference cannot be high.
- `claim_origin`: `author_assertion` for a directly stated author result/observation, `author_inference` for a directly stated author interpretation, or `reviewer_inference` for a new inference made by the extractor. The first two require `evidence_mode = "direct"`; the last requires `"indirect_inference"` and the inference object below.
- `evidence_mode`: `direct` or `indirect_inference`.
- `evidence_strength`: `strong`, `moderate`, `weak`, or `insufficient`. Weak evidence produces a review issue. Insufficient strength is an error for a supported export.
- `evidence_sufficiency`: `sufficient` or `insufficient`. Insufficiency is an error for a supported export; retain the candidate and explanation in a partial/uncertain result instead of promoting it.
- `evidence_rationale`: a nonempty explanation of the support and strength, including important limitations.

V2 rejects explicitly coordinated independent clauses and `respectively`/`分别` constructions with `NON_ATOMIC_ASSERTION`; split them into separate records and retain each record's qualifiers. Other ambiguous conjunctions still produce review issues because no finite heuristic can prove atomicity. SPO is appropriate only when an explicit source cue maps to a controlled relation without changing meaning; otherwise use proposition form.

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

Every v2 SPO record also has:

```text
"relation_mapping": {
  "evidence_id": "e-001",
  "source_phrase": "increased",
  "direction": "subject_to_object",
  "rationale": "Drug A is the grammatical agent and marker X is the object."
}
```

`evidence_id` must belong to the same assertion. `source_phrase` must be literal text in that evidence quote, exactly equal one of its predicate anchors, and full-match the selected relation's case-insensitive `cue` regular expression in `scripts/nanopublication_evidence.py`. `direction` is `subject_to_object` for every asymmetric relation and `symmetric` for the four symmetric relations. The rationale must explain the source direction rather than merely repeat the predicate. The exported `ControlledRelation` node carries the predicate's meaning, symmetry, and cue pattern, and each assertion's predicate link resolves to that node. If the phrase is implicit, passive and ambiguous, or maps to a different predicate, do not force SPO: use a faithful proposition or a clearly labelled reviewer inference.

No relation is inherently negated. Use `qualifiers.negation = true` for a negated proposition and keep the predicate controlled. Subject/object order is retained exactly in output. Only the four relations marked symmetric have subject/object order normalized for duplicate/contradiction detection; for example, reversing `increases` does **not** make a duplicate. The tool does not infer inverse relations such as `part_of` versus `has_part`; review those separately.

The duplicate key includes normalized SPO/proposition, conditions, scope, and polarity. Identical records are an error to merge manually, retaining all evidence under one assertion. Opposite polarity with the same normalized key is an undeclared-contradiction error unless a conflict record declares the pair. The validator cannot detect every paraphrase, numeric inconsistency, or proposition-only contradiction.

### Deferred candidates and honest partial export (v2)

Use root `deferred_assertions` for candidates that must not be promoted to supported assertions:

```text
{
  "id": "d-001",
  "candidate": "Drug A increases marker Z after 7 days in the synthetic cohort.",
  "reason": "not_reported",
  "details": "Marker Z is absent from the supplied Results; resume if a passage containing that outcome is supplied."
}
```

Each item requires a unique lowercase kebab-case `id` (also distinct from assertion, evidence, and conflict ids), faithful nonempty `candidate` text, a controlled `reason`, and actionable `details` identifying the missing material or manual handoff. Reasons are `not_reported`, `evidence_missing`, `evidence_insufficient`, `source_inaccessible`, `unextracted_figure_or_table`, `ambiguous`, `conflicting_evidence`, or `other`.

A package may mix supported and deferred assertions, or contain only deferred assertions. Any deferral produces a `DEFERRED_ASSERTIONS` review issue, `status = "needs_review"`, and `completion_status = "partial"` while still exporting directly parseable JSON and JSON-LD. Deferred records become `npe:DeferredAssertion` nodes, never `npe:ScientificAssertion` nodes, and have no evidence-derivation link unless they are later manually extracted and validated as supported assertions. With neither supported nor deferred records, `NO_ASSERTIONS` remains an error.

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

Editable JSON is UTF-8, sorted by keys, two-space indented, and newline-terminated. It is deterministic for identical input bytes and package JSON. Assertions retain their input order; evidence and conflict lists retain their supplied order. `package_id` is a deterministic URN derived from canonical package JSON. Assertion/evidence/conflict URNs are derived from the package id and local ids. No current timestamp, random id, absolute working directory, or network result is inserted.

JSON-LD is a JSON object with an explicit `@context` and `@graph`. The graph contains:

- one `npe:EvidencePackage` node with validation status, completion status, `prov:used` source, supported assertion links, and any deferred assertion links;
- one `schema:CreativeWork`/`npe:SourceText` node with available metadata, hashes, and metadata-evidence links;
- `npe:ScientificAssertion` nodes with SPO or proposition, qualifiers, origin, evidence assessment, confidence level/basis, relation mapping, and `prov:wasDerivedFrom` evidence links;
- `npe:EvidenceBinding` nodes with exact quote, quote hash, resolved locator, literal facet anchors, minimality rationale, and source derivation;
- `npe:MetadataEvidenceBinding` nodes with field name, exact quote/hash, resolved locator, and source derivation;
- `npe:ControlledRelation` nodes with controlled meaning, symmetry, and accepted source-cue pattern;
- `npe:DeferredAssertion` nodes with candidate, controlled reason, and handoff details, kept separate from supported assertions;
- conflict nodes when supplied.

The context declares `npe`, `prov`, `dct`, `schema`, and `xsd`, plus `@vocab`. The serializer performs JSON round-trip and internal node/prefix/@id checks. A downstream RDF parser can be used for additional validation, but no third-party parser or SHACL validation is required or bundled.

The package node explicitly says `npe:nanopublicationStatus = "not-a-trusty-nanopublication"`, `npe:hasTrustyUri = false`, and `npe:hasDigitalSignature = false`. This output is **not** labelled `np:Nanopublication`. It has no TriG `head`, `assertion`, `provenance`, and `publicationInfo` named-graph implementation, no trusty URI/signature, and no publication step. Do not describe a generic assertion or this evidence graph as a valid Nanopublication unless a separate implementation actually satisfies the applicable structural and trust requirements.

## Synthetic example (not a formal case or an answer key)

The following complete toy input is deliberately fictional and only demonstrates the v2 interface. Save the source as `synthetic.md` and the package as `synthetic-package.json`, then invoke the CLI with those paths and an output path.

**`synthetic.md`**

```markdown
# Synthetic Paper
DOI: 10.1234/synthetic.2024
Authors: Ada Example, Ben Example
Published: 2024
Version: v1

## Results

In the synthetic cohort, Drug A increased marker X after 7 days.
```

The result quote below occurs on page 1, global line 9, in section `Results`. Every metadata value also has its own exact source-text binding.

**`synthetic-package.json`**

```json
{
  "package_version": "2.0",
  "case_id": "synthetic-001",
  "result_fields": {
    "answer": "Synthetic example only: Drug A increased marker X after 7 days.",
    "custom_contract_field": "preserve me"
  },
  "source": {
    "paper_id": "synthetic-paper",
    "title": "Synthetic Paper",
    "authors": ["Ada Example", "Ben Example"],
    "year": 2024,
    "version": "v1",
    "identifiers": {"doi": "10.1234/synthetic.2024"},
    "metadata_gaps": [],
    "metadata_evidence": {
      "title": {"quote": "Synthetic Paper", "locator": {"page": 1, "start_line": 1, "end_line": 1}},
      "authors": {"quote": "Authors: Ada Example, Ben Example", "locator": {"page": 1, "start_line": 3, "end_line": 3}},
      "year": {"quote": "Published: 2024", "locator": {"page": 1, "start_line": 4, "end_line": 4}},
      "version": {"quote": "Version: v1", "locator": {"page": 1, "start_line": 5, "end_line": 5}},
      "identifiers": {"quote": "DOI: 10.1234/synthetic.2024", "locator": {"page": 1, "start_line": 2, "end_line": 2}}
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
          "quote": "In the synthetic cohort, Drug A increased marker X after 7 days",
          "locator": {"page": 1, "start_line": 9, "end_line": 9, "section": "Results"},
          "anchors": {
            "conditions": "synthetic cohort",
            "subject": "Drug A",
            "predicate": "increased",
            "object": "marker X",
            "scope": "after 7 days"
          },
          "minimality_rationale": "This one clause anchors every facet; excluding any displayed field would omit a facet and no surrounding sentence is needed."
        }
      ],
      "claim_origin": "author_assertion",
      "evidence_mode": "direct",
      "evidence_strength": "strong",
      "evidence_sufficiency": "sufficient",
      "evidence_rationale": "The exact clause directly states the subject, increasing relation, object, cohort, and time; no causal extrapolation is made.",
      "relation_mapping": {
        "evidence_id": "e-001",
        "source_phrase": "increased",
        "direction": "subject_to_object",
        "rationale": "Drug A is the grammatical agent of increased and marker X is its object; no reversal or causal broadening is applied."
      },
      "confidence": {
        "level": "high",
        "basis": "One direct, explicit, internally anchored result sentence supports all facets; confidence concerns source fidelity, not independent scientific replication."
      }
    }
  ],
  "deferred_assertions": [],
  "conflicts": [],
  "uncertainties": ["This is a synthetic example, not a scientific claim."],
  "change_records": [{"sequence": 1, "action": "created", "details": "Created the synthetic V2 interface example."}]
}
```

Expected invocation shape:

```text
python /skills/weekly-skill/scripts/nanopublication_evidence.py --source-text /app/work/synthetic.md --assertion-package /app/work/synthetic-package.json --output /app/output/result.json --jsonld-output /app/output/result.jsonld
```

Expected result properties for this toy input are exit code `0`, `nanopublication.status = "valid"`, `completion_status = "complete"`, the unchanged top-level `answer` and `custom_contract_field`, one resolved assertion/evidence binding with five literal facet anchors, five metadata-evidence nodes, one controlled-relation node, and a parseable JSON-LD graph. The actual hashes and deterministic URNs are computed from the supplied bytes; do not copy a hash from this guide.

## Limitations and review checklist

- The CLI validates exact text, declared structure, literal facet anchors, and controlled relation cues, not scientific truth, semantic entailment, causal validity, or whether a quote is genuinely minimal/sufficient. A stated minimality rationale is reviewable evidence of the process, not a mathematical minimality proof. Human review must compare each complete assertion with its source context.
- The atomicity check is conservative. V2 rejects obvious coordinated clauses and respective constructions; other compound/contrast wording and some polarity mismatches produce review issues. A clean heuristic does not prove atomicity. Split manually whenever two truth values could differ.
- Direction checking combines controlled semantics, literal source-cue mapping, preserved SPO order, and conservative symmetric duplicate normalization. It cannot infer every intended biological/causal direction from prose or detect all inverse, passive, coreference, or paraphrase errors.
- Exact source-text metadata evidence and identifier syntax cannot verify external DOI, author, year, version, or data-source claims against a registry. No network lookup is performed.
- Plain text/Markdown with form-feed pages is supported. The script itself does not parse PDF, OCR scans, read images, reconstruct tables, or access inaccessible sources. Use actual runtime tools first and record extraction limitations. For inaccessible or unextracted material, use an empty actual extraction only when truthful, mark metadata gaps, and retain deferred candidates rather than inventing quotes.
- Repeated quotes need enough locator fields to disambiguate them. Quotes spanning pages need careful page/end-page review. Character offsets are Unicode code points, not byte offsets.
- No TriG export is provided. JSON-LD parseability does not establish the Nanopublication named-graph structure, trusty URI, signature, or publication. The internal shape check is not a third-party RDF or SHACL validator.
- Before delivery, read back the result and JSON-LD, check every original `output_contract` field and `case_id`, inspect all `issues`, `deferred_assertions`, and `unresolved_conflicts`, and retain `uncertainties` and actual `change_records`. Save partial work early and never replace an honest limitation with a guessed value.
