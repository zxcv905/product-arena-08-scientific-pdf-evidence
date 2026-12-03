#!/usr/bin/env python3
"""Run an existing TeX engine and preserve auditable build diagnostics.

This utility never rewrites LaTeX source.  It is a build/orchestration helper,
not a TeX engine, a package installer, or a scientific correctness checker.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCHEMA_VERSION = "1.1"
ENGINES = ("latexmk", "pdflatex", "xelatex", "lualatex", "tectonic")
AUTO_ORDER = ("latexmk", "pdflatex", "xelatex", "lualatex", "tectonic")
AUX_SUFFIXES = (".aux", ".bbl", ".bcf", ".lof", ".lot", ".out", ".run.xml", ".toc")
LOCATION_RE = re.compile(r"^(?P<file>.+?):(?P<line>\d+):\s*(?P<message>.*)$")
SOURCE_OPEN_RE = re.compile(
    r"\((?P<path>(?:[A-Za-z]:[\\/]|\.{1,2}[\\/]|[\\/])?[^()]+?\.(?:tex|ltx))(?=\s|\)|$)",
    re.IGNORECASE,
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def decode_output(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return bytes(value).decode("utf-8", errors="replace")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def is_within(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except (ValueError, OSError):
        return False


def portable_path(path: Optional[Path], output: Path) -> Optional[str]:
    if path is None:
        return None
    try:
        return path.resolve().relative_to(output.resolve()).as_posix()
    except (ValueError, OSError):
        return str(path)


def display_command(command: Sequence[str]) -> str:
    return subprocess.list2cmdline(list(command)) if os.name == "nt" else shlex.join(command)


def base_diagnostic(
    code: str,
    category: str,
    severity: str,
    root_cause: str,
    recommendation: str,
    rerun: bool = False,
) -> Dict[str, Any]:
    return {
        "code": code,
        "category": category,
        "severity": severity,
        "root_cause": root_cause,
        "recommendation": recommendation,
        "rerun_recommended": rerun,
    }


def classify_message(message: str) -> Optional[Dict[str, Any]]:
    """Map one common TeX log message to a heuristic, actionable diagnosis."""
    missing = re.search(r"File\s+[`'\"](?P<name>.+?)['\"]\s+not found", message, re.IGNORECASE)
    if missing:
        name = missing.group("name")
        suffix = Path(name).suffix.lower()
        if suffix in (".sty", ".cls"):
            kind = "class" if suffix == ".cls" else "package"
            return base_diagnostic(
                "LATEX_CLASS_NOT_FOUND" if suffix == ".cls" else "LATEX_PACKAGE_NOT_FOUND",
                "missing_package",
                "error",
                f"The required {kind} '{name}' is not visible to this TeX engine.",
                "Restore the supplied template dependency or correct its path; record the version. Do not silently substitute or download a dependency.",
            )
        return base_diagnostic(
            "LATEX_FILE_NOT_FOUND",
            "missing_file",
            "error",
            f"The required input or asset '{name}' is not visible at the recorded path.",
            "Restore the supplied file or fix the relative path and encoding. Verify case sensitivity; do not invent missing scientific content.",
        )

    cant_find = re.search(r"I can't find file\s+[`'\"]?(?P<name>[^.'\"\s]+(?:\.[^.'\"\s]+)?)", message, re.IGNORECASE)
    if cant_find:
        name = cant_find.group("name")
        return base_diagnostic(
            "TEX_FILE_NOT_FOUND",
            "missing_file",
            "error",
            f"TeX could not find '{name}'.",
            "Check the source path, file name, and project structure; restore only inputs supported by the supplied materials.",
        )

    if (
        re.search(r"fontspec\s+(?:Error|error).*font-not-found", message, re.IGNORECASE)
        or re.search(r"The font\s+[`'\"].+?cannot be found", message, re.IGNORECASE)
        or re.search(r"Font\s+.+not loadable|Metric \(TFM\) file not found", message, re.IGNORECASE)
        or re.search(r"font.*(?:not found|cannot be found)", message, re.IGNORECASE)
    ):
        return base_diagnostic(
            "FONT_NOT_FOUND",
            "missing_font",
            "error",
            "A requested font or font metric is unavailable to the selected engine.",
            "Use the template-required installed font or an explicitly approved supplied font; record the font and engine change for review.",
        )

    if "Undefined control sequence" in message:
        return base_diagnostic(
            "UNDEFINED_CONTROL_SEQUENCE",
            "undefined_control",
            "error",
            "A command was used before a valid definition or its providing package was not loaded.",
            "Inspect the token in the evidence, then restore the correct definition/package and load order. Do not add a dummy definition merely to suppress the error.",
        )

    if re.search(r"Citation\s+.+undefined", message, re.IGNORECASE):
        return base_diagnostic(
            "CITATION_UNDEFINED",
            "citation",
            "warning",
            "A citation key is unresolved because the bibliography pass has not converged or the key is absent.",
            "Check the .bib key and bibliography tool, run the required bibliography/engine sequence, and never invent a replacement source.",
            True,
        )

    if re.search(r"Reference\s+.+undefined|There were undefined references|Label\s+.+undefined", message, re.IGNORECASE):
        return base_diagnostic(
            "REFERENCE_UNDEFINED",
            "reference",
            "warning",
            "A cross-reference is unresolved or auxiliary data are stale or incomplete.",
            "Verify the label and referenced object, then repeat compilation until labels stabilize; keep duplicate-label fixes semantically faithful.",
            True,
        )

    bbl_missing = re.search(r"No file\s+(?P<name>\S+\.bbl)", message, re.IGNORECASE)
    if bbl_missing:
        return base_diagnostic(
            "BBL_MISSING",
            "bibliography",
            "warning",
            f"The bibliography artifact '{bbl_missing.group('name')}' has not been generated.",
            "Run the bibliography tool supported by the project (or latexmk), then repeat LaTeX; inspect missing .bib entries separately.",
            True,
        )

    if re.search(r"Label\(s\) may have changed|Rerun to get|Please rerun|rerun LaTeX", message, re.IGNORECASE):
        return base_diagnostic(
            "RERUN_REQUIRED",
            "rerun",
            "warning",
            "The engine reports that auxiliary information changed or is incomplete.",
            "Repeat the same build and compare auxiliary-state hashes and remaining diagnostics; investigate rather than masking warnings that persist.",
            True,
        )

    if re.search(r"Extra alignment tab|Misplaced \\noalign|Misplaced \\omit|Illegal pream-token|Missing # inserted in alignment", message, re.IGNORECASE):
        return base_diagnostic(
            "TABLE_ALIGNMENT_ERROR",
            "table",
            "error",
            "Table preamble, alignment-tab, row, or noalign structure is inconsistent.",
            "Count columns and inspect &, \\\\, \\noalign/\\hline placement and multirow/multicolumn structure. Preserve every source value and label.",
        )

    if re.search(r"Missing \$ inserted|Bad math environment delimiter|Display math should end|Double superscript|Double subscript", message, re.IGNORECASE):
        return base_diagnostic(
            "MATH_MODE_ERROR",
            "math",
            "error",
            "Math-mode delimiters, environment structure, or scripts are inconsistent.",
            "Repair the smallest delimiter/environment/script error while preserving symbols, numbering, alignment, and scientific meaning.",
        )

    environment = re.search(r"\\begin\{(?P<open>[^}]+)\}.+ended by \\end\{(?P<close>[^}]+)\}", message)
    if environment:
        math_names = {"align", "align*", "equation", "equation*", "gather", "gather*", "math", "displaymath", "multline", "multline*"}
        is_math = environment.group("open") in math_names or environment.group("close") in math_names
        return base_diagnostic(
            "MATH_ENVIRONMENT_MISMATCH" if is_math else "ENVIRONMENT_MISMATCH",
            "math" if is_math else "syntax",
            "error",
            f"Environment \\begin{{{environment.group('open')}}} is closed by \\end{{{environment.group('close')}}}.",
            "Restore balanced environments at the reported location and inspect earlier unclosed groups before changing later cascaded errors.",
        )

    overfull = re.search(r"Overfull\s+\\(?P<kind>[hv])box\s+\((?P<amount>[^)]+)\)", message, re.IGNORECASE)
    if overfull:
        return base_diagnostic(
            "OVERFULL_" + overfull.group("kind").upper() + "BOX",
            "overfull_box",
            "warning",
            f"Typeset material exceeds the available {overfull.group('kind')}box dimension ({overfull.group('amount')}).",
            "Inspect the rendered location and fix content, line breaking, table width, or float layout without shrinking away information or changing values.",
        )

    underfull = re.search(r"Underfull\s+\\(?P<kind>[hv])box", message, re.IGNORECASE)
    if underfull:
        return base_diagnostic(
            "UNDERFULL_" + underfull.group("kind").upper() + "BOX",
            "underfull_box",
            "warning",
            "TeX could not stretch or break the box optimally; this may be benign or may indicate forced breaks.",
            "Inspect the page before editing; remove unnecessary forced breaks or adjust layout only when the visual result is defective.",
        )

    if re.search(r"Missing [}{] inserted|Too many }|Paragraph ended before|Runaway argument", message, re.IGNORECASE):
        return base_diagnostic(
            "TEX_SYNTAX_ERROR",
            "syntax",
            "error",
            "Braces, command arguments, or paragraph boundaries are unbalanced or invalid.",
            "Inspect the first reported token and nearby opening delimiters; fix the earliest root error before downstream cascades.",
        )

    if re.search(r"No pages of output|Emergency stop|Fatal error", message, re.IGNORECASE):
        return base_diagnostic(
            "TEX_FATAL_ERROR",
            "fatal",
            "error",
            "The engine stopped before completing a normal document build.",
            "Use earlier file/line diagnostics as the likely root cause and retain this message as evidence, not as a standalone scientific fix.",
        )

    generic = re.search(r"(?:LaTeX|Package\s+\S+)\s+Error:\s*(?P<text>.+)", message, re.IGNORECASE)
    if generic or message.lstrip().startswith("!"):
        return base_diagnostic(
            "LATEX_ERROR" if generic else "TEX_ERROR",
            "latex" if generic else "tex",
            "error",
            generic.group("text") if generic else "TeX reported an error not covered by a more specific rule.",
            "Read the evidence and nearest source location, fix the earliest causal error, then rebuild to remove cascades.",
        )

    warning = re.search(r"(?:LaTeX|Package\s+(?P<package>\S+))\s+Warning:\s*(?P<text>.+)", message, re.IGNORECASE)
    if warning:
        return base_diagnostic(
            "LATEX_WARNING",
            "latex_warning",
            "warning",
            warning.group("text"),
            "Review this warning against the template and rendered output; do not suppress it without understanding the cause.",
        )

    return None


def parse_diagnostics(text: str, source_log: str = "synthetic.log") -> List[Dict[str, Any]]:
    """Parse common errors/warnings without stopping at the first message.

    Locations from file-line-error messages are explicit.  Otherwise the most
    recently opened .tex file and following l.<n> context are marked inferred.
    """
    lines = text.splitlines()
    diagnostics: List[Dict[str, Any]] = []
    last_source_file: Optional[str] = None
    for index, raw in enumerate(lines):
        opens = list(SOURCE_OPEN_RE.finditer(raw))
        if opens:
            last_source_file = opens[-1].group("path")

        location = LOCATION_RE.match(raw.strip())
        explicit_file = location.group("file") if location else None
        explicit_line = int(location.group("line")) if location else None
        message = location.group("message") if location else raw.strip()
        if explicit_file:
            last_source_file = explicit_file

        candidate = (
            location is not None
            or message.startswith("!")
            or "LaTeX Warning:" in message
            or "LaTeX Error:" in message
            or re.search(r"Package\s+\S+\s+(?:Warning|Error):", message) is not None
            or re.search(r"(?:Overfull|Underfull)\s+\\[hv]box", message) is not None
            or re.search(r"No file\s+\S+\.bbl", message, re.IGNORECASE) is not None
            or "There were undefined references" in message
        )
        if not candidate:
            continue
        finding = classify_message(message)
        if finding is None:
            continue

        inferred_line = explicit_line
        if inferred_line is None:
            input_line = re.search(r"on input line\s+(\d+)", message, re.IGNORECASE)
            box_line = re.search(r"(?:at|detected at) lines?\s+(\d+)", message, re.IGNORECASE)
            if input_line:
                inferred_line = int(input_line.group(1))
            elif box_line:
                inferred_line = int(box_line.group(1))
            elif message.startswith("!"):
                for following in lines[index + 1 : index + 7]:
                    context_line = re.match(r"\s*l\.(\d+)", following)
                    if context_line:
                        inferred_line = int(context_line.group(1))
                        break

        finding.update(
            {
                "message": message[:1000],
                "file": explicit_file or last_source_file,
                "line": inferred_line,
                "location_confidence": "explicit" if explicit_file else ("inferred" if last_source_file or inferred_line is not None else "unknown"),
                "log_path": source_log,
                "log_line": index + 1,
                "evidence": "\n".join(lines[index : index + 3])[:1600],
            }
        )
        diagnostics.append(finding)
    return diagnostics


def probe_tool(name: str, path: str) -> Dict[str, Any]:
    command = [path, "-v"] if name in ("latexmk", "pdftoppm") else [path, "--version"]
    started = time.monotonic()
    try:
        completed = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=10,
            check=False,
        )
        output = (decode_output(completed.stdout) + "\n" + decode_output(completed.stderr)).strip()
        first_line = next((line.strip() for line in output.splitlines() if line.strip()), "")
        return {
            "path": path,
            "version_command": command,
            "version": first_line[:500] or None,
            "version_exit_code": completed.returncode,
            "version_duration_seconds": round(time.monotonic() - started, 6),
            "version_error": None,
        }
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "path": path,
            "version_command": command,
            "version": None,
            "version_exit_code": None,
            "version_duration_seconds": round(time.monotonic() - started, 6),
            "version_error": f"{type(exc).__name__}: {exc}",
        }


def discover_tools() -> Dict[str, Dict[str, Any]]:
    tools: Dict[str, Dict[str, Any]] = {}
    for name in ENGINES + ("pdftoppm",):
        path = shutil.which(name)
        if path:
            tools[name] = probe_tool(name, path)
    return tools


def select_engine(requested: str, tools: Dict[str, Dict[str, Any]]) -> Optional[str]:
    if requested != "auto":
        return requested if requested in tools else None
    return next((name for name in AUTO_ORDER if name in tools), None)


def engine_command(engine: str, executable: str, run_dir: Path, main_relative: Path) -> List[str]:
    main_arg = main_relative.as_posix()
    if engine == "latexmk":
        return [
            executable,
            "-norc",
            "-g",
            "-pdf",
            "-interaction=nonstopmode",
            "-file-line-error",
            "-halt-on-error",
            f"-outdir={run_dir}",
            main_arg,
        ]
    if engine == "tectonic":
        return [executable, "--keep-logs", "--keep-intermediates", "--outdir", str(run_dir), main_arg]
    return [
        executable,
        "-interaction=nonstopmode",
        "-file-line-error",
        "-halt-on-error",
        f"-output-directory={run_dir}",
        main_arg,
    ]


def find_artifact(run_dir: Path, filename: str) -> Optional[Path]:
    direct = run_dir / filename
    if direct.is_file():
        return direct
    matches = sorted((path for path in run_dir.rglob(filename) if path.is_file()), key=lambda p: len(p.parts))
    return matches[0] if matches else None


def auxiliary_state(run_dir: Path, output: Path) -> Tuple[str, List[Dict[str, Any]]]:
    entries: List[Dict[str, Any]] = []
    convergence_entries: List[Dict[str, Any]] = []
    for path in sorted(run_dir.rglob("*")):
        if not path.is_file() or not any(path.name.endswith(suffix) for suffix in AUX_SUFFIXES):
            continue
        try:
            file_hash = sha256_file(path)
            entries.append({"path": portable_path(path, output), "sha256": file_hash})
            # Run directories differ by design; compare relative names + contents.
            convergence_entries.append({"path": path.relative_to(run_dir).as_posix(), "sha256": file_hash})
        except OSError as exc:
            error = {"path": path.relative_to(run_dir).as_posix(), "hash_error": str(exc)}
            entries.append({"path": portable_path(path, output), "hash_error": str(exc)})
            convergence_entries.append(error)
    canonical = json.dumps(convergence_entries, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest(), entries


def snapshot_project(project: Path, output: Path) -> Dict[str, Any]:
    entries: List[Dict[str, Any]] = []
    errors: List[str] = []
    for path in sorted(project.rglob("*")):
        if is_within(path, output) or any(part in {".git", ".svn", ".hg"} for part in path.parts):
            continue
        if path.is_symlink():
            continue
        if not path.is_file():
            continue
        try:
            entries.append(
                {
                    "path": path.relative_to(project).as_posix(),
                    "size": path.stat().st_size,
                    "sha256": sha256_file(path),
                }
            )
        except OSError as exc:
            errors.append(f"{path}: {exc}")
    canonical = json.dumps(entries, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return {"file_count": len(entries), "tree_sha256": hashlib.sha256(canonical).hexdigest(), "files": entries, "errors": errors}


def execute_run(
    run_number: int,
    engine: str,
    executable: str,
    project: Path,
    main: Path,
    output: Path,
    runs_root: Path,
    timeout: float,
) -> Tuple[Dict[str, Any], List[Tuple[str, str]]]:
    phase = "baseline" if run_number == 1 else "repeat"
    run_dir = runs_root / f"run-{run_number:02d}"
    run_dir.mkdir(parents=True, exist_ok=False)
    main_relative = main.relative_to(project)
    command = engine_command(engine, executable, run_dir, main_relative)
    started_at = utc_now()
    started = time.monotonic()
    stdout_text = ""
    stderr_text = ""
    exit_code: Optional[int] = None
    timed_out = False
    launch_error: Optional[str] = None
    try:
        completed = subprocess.run(
            command,
            cwd=str(project),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
        exit_code = completed.returncode
        stdout_text = decode_output(completed.stdout)
        stderr_text = decode_output(completed.stderr)
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        stdout_text = decode_output(exc.output)
        stderr_text = decode_output(exc.stderr)
        launch_error = f"Timeout after {timeout} seconds"
    except OSError as exc:
        launch_error = f"{type(exc).__name__}: {exc}"
        stderr_text = launch_error + "\n"
    duration = time.monotonic() - started

    stdout_path = run_dir / "stdout.log"
    stderr_path = run_dir / "stderr.log"
    stdout_path.write_text(stdout_text, encoding="utf-8", errors="replace")
    stderr_path.write_text(stderr_text, encoding="utf-8", errors="replace")
    command_record = {
        "run": run_number,
        "phase": phase,
        "command": command,
        "display_command": display_command(command),
        "cwd": str(project),
        "started_at": started_at,
        "finished_at": utc_now(),
        "duration_seconds": round(duration, 6),
        "exit_code": exit_code,
        "timed_out": timed_out,
        "launch_error": launch_error,
    }
    command_path = run_dir / "command.json"
    command_path.write_text(json.dumps(command_record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    pdf_path = find_artifact(run_dir, main.stem + ".pdf")
    tex_log_path = find_artifact(run_dir, main.stem + ".log")
    pdf_header_valid = False
    if pdf_path:
        try:
            with pdf_path.open("rb") as handle:
                pdf_header_valid = b"%PDF-" in handle.read(1024)
        except OSError:
            pdf_path = None
    aux_hash, aux_entries = auxiliary_state(run_dir, output)
    record: Dict[str, Any] = dict(command_record)
    record.update(
        {
            "command_json": portable_path(command_path, output),
            "stdout_path": portable_path(stdout_path, output),
            "stderr_path": portable_path(stderr_path, output),
            "stdout_sha256": sha256_file(stdout_path),
            "stderr_sha256": sha256_file(stderr_path),
            "tex_log_path": portable_path(tex_log_path, output),
            "tex_log_sha256": sha256_file(tex_log_path) if tex_log_path else None,
            "pdf_path": portable_path(pdf_path, output),
            "pdf_sha256": sha256_file(pdf_path) if pdf_path else None,
            "pdf_header_valid": pdf_header_valid,
            "auxiliary_state_sha256": aux_hash,
            "auxiliary_files": aux_entries,
            "diagnostic_ids": [],
        }
    )
    log_texts = [(portable_path(stdout_path, output) or "stdout.log", stdout_text), (portable_path(stderr_path, output) or "stderr.log", stderr_text)]
    if tex_log_path:
        log_texts.append((portable_path(tex_log_path, output) or "engine.log", decode_output(tex_log_path.read_bytes())))
    return record, log_texts


def merge_run_diagnostics(
    report: Dict[str, Any], run: Dict[str, Any], log_texts: List[Tuple[str, str]]
) -> None:
    run_number = run["run"]
    merged: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
    for log_path, text in log_texts:
        for finding in parse_diagnostics(text, log_path):
            finding["run"] = run_number
            key = (
                run_number,
                finding["code"],
                finding.get("file"),
                finding.get("line"),
                finding.get("message"),
            )
            if key in merged:
                existing_sources = merged[key].setdefault("additional_log_paths", [])
                if log_path != merged[key]["log_path"] and log_path not in existing_sources:
                    existing_sources.append(log_path)
            else:
                merged[key] = finding
    for finding in merged.values():
        finding["id"] = f"D{len(report['diagnostics']) + 1:03d}"
        report["diagnostics"].append(finding)
        run["diagnostic_ids"].append(finding["id"])


def update_counts(report: Dict[str, Any]) -> None:
    counts = {"error": 0, "warning": 0, "info": 0}
    for finding in report["diagnostics"]:
        counts[finding["severity"]] = counts.get(finding["severity"], 0) + 1
    report["diagnostic_counts"] = counts


def markdown_escape(value: Any) -> str:
    if value is None:
        return "unknown"
    return str(value).replace("|", "\\|").replace("\n", "<br>")


def diagnostics_markdown(report: Dict[str, Any]) -> str:
    lines = [
        "# LaTeX build diagnostics",
        "",
        f"- **Status:** `{report['status']}`",
        f"- **Project:** `{report['inputs']['project']}`",
        f"- **Main:** `{report['inputs']['main']}`",
        f"- **Selected engine:** `{report.get('selected_engine')}`",
        f"- **Runs:** {len(report.get('runs', []))}",
        "- **Source edits by this script:** none; source-tree before/after hashes are in `build-report.json`.",
        "",
        "Diagnostics are log-based heuristics. They localize likely causes but do not prove scientific correctness, and inferred locations require source inspection.",
        "",
        "## Runs",
        "",
        "| Run | Phase | Exit | Seconds | Timed out | PDF SHA-256 | Command |",
        "|---:|---|---:|---:|---|---|---|",
    ]
    for run in report.get("runs", []):
        lines.append(
            "| {run} | {phase} | {exit_code} | {duration_seconds} | {timed_out} | {pdf} | `{command}` |".format(
                run=run["run"],
                phase=run["phase"],
                exit_code=run["exit_code"],
                duration_seconds=run["duration_seconds"],
                timed_out=run["timed_out"],
                pdf=(run.get("pdf_sha256") or "none")[:16],
                command=markdown_escape(run["display_command"]),
            )
        )
    if not report.get("runs"):
        lines.append("| none | none | none | none | none | none | No compilation run was performed. |")
    lines.extend(["", "## Findings", ""])
    if not report["diagnostics"]:
        lines.append("No configured diagnostic pattern matched. This does **not** prove that the build or scientific content is correct.")
    for finding in report["diagnostics"]:
        location = finding.get("file") or "unknown file"
        if finding.get("line") is not None:
            location += f":{finding['line']}"
        lines.extend(
            [
                f"### {finding['id']} — {finding['code']}",
                "",
                f"- **Run / severity / category:** {finding.get('run', 'n/a')} / {finding['severity']} / {finding['category']}",
                f"- **Location:** `{location}` ({finding.get('location_confidence', 'unknown')})",
                f"- **Observed message:** {finding['message']}",
                f"- **Likely root cause:** {finding['root_cause']}",
                f"- **Action:** {finding['recommendation']}",
                f"- **Evidence:** `{finding.get('log_path', 'n/a')}:{finding.get('log_line', 'n/a')}`",
                "",
            ]
        )
    convergence = report.get("convergence", {})
    lines.extend(
        [
            "## Convergence and limits",
            "",
            f"- Assessed: `{convergence.get('assessed', False)}`; converged: `{convergence.get('converged')}`; stop reason: `{convergence.get('stop_reason')}`.",
            f"- Source tree unchanged: `{report.get('source_tree_unchanged')}`.",
            "- A zero exit code, a PDF header, or a stable auxiliary hash is not a full scientific, visual, or byte-for-byte reproducibility proof.",
            "",
        ]
    )
    return "\n".join(lines)


def write_outputs(output: Path, report: Dict[str, Any]) -> None:
    report["updated_at"] = utc_now()
    update_counts(report)
    (output / "build-report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (output / "diagnostics.md").write_text(diagnostics_markdown(report), encoding="utf-8")


def environment_diagnostic(code: str, root: str, action: str) -> Dict[str, Any]:
    finding = base_diagnostic(code, "environment" if code == "ENGINE_UNAVAILABLE" else "input", "error", root, action)
    finding.update(
        {
            "message": root,
            "file": None,
            "line": None,
            "location_confidence": "unknown",
            "log_path": None,
            "log_line": None,
            "evidence": root,
            "run": None,
        }
    )
    return finding


def render_preview(output: Path, report: Dict[str, Any], tools: Dict[str, Dict[str, Any]], timeout: float) -> None:
    final_pdf = report.get("final_pdf")
    if not final_pdf:
        report["preview"] = {"status": "not_attempted", "reason": "No successful-run PDF is available."}
        return
    executable = tools.get("pdftoppm", {}).get("path")
    if not executable:
        report["preview"] = {"status": "unavailable", "reason": "pdftoppm was not found on PATH; compilation result is unchanged."}
        return
    pdf_path = output / final_pdf
    prefix = output / "preview-first-page"
    command = [executable, "-f", "1", "-l", "1", "-singlefile", "-r", "144", "-png", str(pdf_path), str(prefix)]
    started = time.monotonic()
    record: Dict[str, Any] = {"command": command, "display_command": display_command(command), "started_at": utc_now()}
    try:
        completed = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, check=False)
        stdout = decode_output(completed.stdout)
        stderr = decode_output(completed.stderr)
        record.update({"exit_code": completed.returncode, "timed_out": False})
    except subprocess.TimeoutExpired as exc:
        stdout = decode_output(exc.output)
        stderr = decode_output(exc.stderr)
        record.update({"exit_code": None, "timed_out": True, "error": f"Timeout after {timeout} seconds"})
    except OSError as exc:
        stdout = ""
        stderr = str(exc)
        record.update({"exit_code": None, "timed_out": False, "error": f"{type(exc).__name__}: {exc}"})
    record["duration_seconds"] = round(time.monotonic() - started, 6)
    (output / "preview.stdout.log").write_text(stdout, encoding="utf-8", errors="replace")
    (output / "preview.stderr.log").write_text(stderr, encoding="utf-8", errors="replace")
    png = output / "preview-first-page.png"
    record["status"] = "success" if record["exit_code"] == 0 and png.is_file() else "failed"
    record["png"] = portable_path(png, output) if png.is_file() else None
    record["png_sha256"] = sha256_file(png) if png.is_file() else None
    record["stderr_path"] = "preview.stderr.log"
    report["preview"] = record


def positive_float(value: str) -> float:
    parsed = float(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return parsed


def bounded_runs(value: str) -> int:
    parsed = int(value)
    if not 1 <= parsed <= 20:
        raise argparse.ArgumentTypeError("must be between 1 and 20")
    return parsed


def argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project", required=True, help="Existing LaTeX project root")
    parser.add_argument("--main", required=True, help="Main .tex file, relative to --project or an absolute path inside it")
    parser.add_argument("--output", required=True, help="Build evidence directory (use a fresh directory)")
    parser.add_argument("--engine", choices=("auto",) + ENGINES, default="auto", help="Existing engine on PATH; auto order: " + ", ".join(AUTO_ORDER))
    parser.add_argument("--runs", type=bounded_runs, default=3, help="Maximum outer engine runs, including baseline (default: 3)")
    parser.add_argument("--timeout", type=positive_float, default=180.0, help="Timeout in seconds for each engine/preview process (default: 180)")
    parser.add_argument("--render-preview", action="store_true", help="Render page 1 of the latest successful PDF using existing pdftoppm")
    parser.add_argument("--version", action="version", version="latex-build-rescue " + SCHEMA_VERSION)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = argument_parser().parse_args(argv)
    output = Path(args.output).expanduser().resolve()
    try:
        if output.exists() and not output.is_dir():
            print(f"Cannot use output path because it is not a directory: {output}", file=sys.stderr)
            return 2
        if output.is_dir() and any(output.iterdir()):
            print(
                f"Cannot reuse non-empty output directory {output}: stale artifacts could be mistaken for this build. "
                "Choose a new or empty directory; existing files were left untouched and no new report was written.",
                file=sys.stderr,
            )
            return 2
        output.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print(f"Cannot prepare output directory {output}: {exc}", file=sys.stderr)
        return 2

    project = Path(args.project).expanduser().resolve()
    main_arg = Path(args.main).expanduser()
    main_file = (main_arg if main_arg.is_absolute() else project / main_arg).resolve()
    build_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + f"-{os.getpid()}"
    runs_root = output / "runs" / build_id
    report: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "build_id": build_id,
        "created_at": utc_now(),
        "status": "running",
        "inputs": {
            "project": str(project),
            "main": str(main_file),
            "main_argument": args.main,
            "output": str(output),
            "main_sha256": None,
        },
        "options": {"engine": args.engine, "runs": args.runs, "timeout_seconds": args.timeout, "render_preview": args.render_preview},
        "selected_engine": None,
        "tools": {},
        "runs": [],
        "diagnostics": [],
        "convergence": {"assessed": False, "converged": None, "stop_reason": None},
        "scientific_content_edited_by_script": False,
        "source_tree_unchanged": None,
        "final_pdf": None,
        "preview": {"status": "not_requested" if not args.render_preview else "pending"},
        "runtime": {"python": sys.version.split()[0], "platform": platform.platform()},
        "limitations": [
            "No TeX engine is bundled or installed by this script.",
            "Log parsing is heuristic and does not establish scientific correctness.",
            "Engine-controlled filesystem side effects cannot be completely sandboxed; project before/after hashes are recorded.",
        ],
    }

    input_errors: List[str] = []
    if not project.is_dir():
        input_errors.append(f"Project directory does not exist or is not a directory: {project}")
    if not main_file.is_file():
        input_errors.append(f"Main .tex file does not exist or is not a file: {main_file}")
    if main_file.suffix.lower() != ".tex":
        input_errors.append("Main input must have a .tex suffix.")
    if project.is_dir() and not is_within(main_file, project):
        input_errors.append("Main input must be inside the project directory.")
    if output == project or is_within(project, output):
        input_errors.append("Output must not equal or contain the project directory; choose a separate or project-nested build directory.")
    if input_errors:
        report["status"] = "input_error"
        report["convergence"]["stop_reason"] = "invalid_input"
        for message in input_errors:
            finding = environment_diagnostic("INVALID_INPUT", message, "Correct --project/--main/--output and rerun; no source or dependency was changed.")
            finding["id"] = f"D{len(report['diagnostics']) + 1:03d}"
            report["diagnostics"].append(finding)
        write_outputs(output, report)
        print(json.dumps({"status": report["status"], "report": str(output / 'build-report.json')}, ensure_ascii=False))
        return 2

    report["inputs"]["main_sha256"] = sha256_file(main_file)
    source_before = snapshot_project(project, output)
    report["source_snapshot_before"] = source_before
    tools = discover_tools()
    report["tools"] = tools
    selected = select_engine(args.engine, tools)
    report["selected_engine"] = selected
    if selected is None:
        report["status"] = "no_engine"
        report["convergence"]["stop_reason"] = "engine_unavailable"
        requested = args.engine if args.engine != "auto" else "any supported engine"
        finding = environment_diagnostic(
            "ENGINE_UNAVAILABLE",
            f"No compilation was attempted: {requested} was not found on PATH.",
            "Make an existing latexmk, pdflatex, xelatex, lualatex, or tectonic executable available on PATH, or select another installed engine. This tool does not install TeX or claim a PDF build.",
        )
        finding["id"] = "D001"
        report["diagnostics"].append(finding)
        report["source_snapshot_after"] = snapshot_project(project, output)
        report["source_tree_unchanged"] = source_before["tree_sha256"] == report["source_snapshot_after"]["tree_sha256"]
        write_outputs(output, report)
        print(json.dumps({"status": report["status"], "report": str(output / 'build-report.json')}, ensure_ascii=False))
        return 3

    write_outputs(output, report)
    previous_aux: Optional[str] = None
    stop_reason = "max_runs"
    converged: Optional[bool] = None
    latest_good: Optional[Dict[str, Any]] = None
    try:
        for run_number in range(1, args.runs + 1):
            run, log_texts = execute_run(
                run_number,
                selected,
                tools[selected]["path"],
                project,
                main_file,
                output,
                runs_root,
                args.timeout,
            )
            report["runs"].append(run)
            merge_run_diagnostics(report, run, log_texts)
            own_diagnostics = [finding for finding in report["diagnostics"] if finding.get("run") == run_number]
            has_errors = any(finding["severity"] == "error" for finding in own_diagnostics)
            run["succeeded"] = run["exit_code"] == 0 and run["pdf_header_valid"] and not has_errors
            if run["succeeded"]:
                latest_good = run
                final_pdf = output / (main_file.stem + ".pdf")
                shutil.copy2(Path(output / run["pdf_path"]), final_pdf)
                report["final_pdf"] = portable_path(final_pdf, output)
                report["final_pdf_sha256"] = sha256_file(final_pdf)
                report["final_pdf_origin_run"] = run_number
            write_outputs(output, report)

            if not run["succeeded"]:
                stop_reason = "run_failure"
                converged = False
                break
            if args.runs == 1:
                stop_reason = "single_run"
                converged = None
                break
            rerun_recommended = any(finding.get("rerun_recommended") for finding in own_diagnostics)
            if run_number >= 2 and not rerun_recommended and run["auxiliary_state_sha256"] == previous_aux:
                stop_reason = "converged"
                converged = True
                break
            previous_aux = run["auxiliary_state_sha256"]
        else:
            stop_reason = "max_runs"
            converged = False

        report["convergence"] = {"assessed": args.runs > 1, "converged": converged, "stop_reason": stop_reason}
        if report["runs"] and report["runs"][-1]["succeeded"]:
            report["status"] = "success"
            exit_status = 0
        else:
            report["status"] = "failed"
            exit_status = 1
    except KeyboardInterrupt:
        report["status"] = "interrupted"
        report["convergence"] = {"assessed": args.runs > 1, "converged": False, "stop_reason": "interrupted"}
        exit_status = 130
    except Exception as exc:
        report["status"] = "internal_error"
        report["convergence"] = {"assessed": args.runs > 1, "converged": False, "stop_reason": "internal_error"}
        finding = environment_diagnostic("INTERNAL_ERROR", f"{type(exc).__name__}: {exc}", "Inspect the recorded failure; no successful build is claimed.")
        finding["id"] = f"D{len(report['diagnostics']) + 1:03d}"
        report["diagnostics"].append(finding)
        exit_status = 1

    if latest_good is None:
        report["final_pdf"] = None
        report.pop("final_pdf_sha256", None)
        report.pop("final_pdf_origin_run", None)
    if args.render_preview:
        render_preview(output, report, tools, args.timeout)
    report["source_snapshot_after"] = snapshot_project(project, output)
    report["source_tree_unchanged"] = source_before["tree_sha256"] == report["source_snapshot_after"]["tree_sha256"]
    write_outputs(output, report)
    print(json.dumps({"status": report["status"], "report": str(output / 'build-report.json'), "diagnostics": str(output / 'diagnostics.md')}, ensure_ascii=False))
    return exit_status


if __name__ == "__main__":
    sys.exit(main())
