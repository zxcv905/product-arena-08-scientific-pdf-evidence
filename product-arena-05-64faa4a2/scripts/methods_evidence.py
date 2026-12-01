#!/usr/bin/env python3
"""Evidence-bound method/experiment candidate extraction and validation.

This tool emits candidates, not established facts. It uses only the Python
standard library and deliberately supports conservative, line-evidenced subsets
of the input formats documented in references/guide.md.
"""

import argparse
import ast
import bisect
import csv
import hashlib
from decimal import Decimal
import io
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import sys

SCHEMA_VERSION = "1.0"
TOOL_NAME = "methods-evidence-rescue"
LEDGER_NAME = "evidence-ledger.json"
COVERAGE_NAME = "coverage-matrix.json"
REPORT_NAME = "validation-report.json"

TEXT_FORMATS = {
    ".json": "json", ".jsonl": "jsonl",
    ".yaml": "yaml", ".yml": "yaml", ".toml": "toml",
    ".ini": "ini", ".cfg": "ini", ".conf": "ini",
    ".py": "python", ".sh": "shell", ".bash": "shell",
    ".md": "markdown", ".markdown": "markdown", ".rst": "text",
    ".txt": "text", ".log": "log", ".csv": "csv", ".tsv": "tsv",
}
KINDS = {"parameter", "step", "environment", "data", "evaluation", "limitation"}
STATUSES = {"unverified", "needs_review", "reviewed", "rejected"}
COVERAGE_STATUSES = {"missing", "candidates_unverified", "needs_review", "covered"}
HEX64 = re.compile(r"^[0-9a-f]{64}$")
NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")

# Canonical names are intentional: aliases do not establish that two scoped
# settings are interchangeable. They only make review and coverage possible.
FIELD_DEFS = [
    ("learning_rate", "parameter", ["learning_rate", "learning rate", "learning-rate", "lr"]),
    ("weight_decay", "parameter", ["weight_decay", "weight decay", "weight-decay"]),
    ("batch_size", "parameter", ["batch_size", "batch size", "batch-size"]),
    ("train_batch_size", "parameter", ["train_batch_size", "training_batch_size"]),
    ("validation_batch_size", "parameter", ["validation_batch_size", "val_batch_size"]),
    ("test_batch_size", "parameter", ["test_batch_size"]),
    ("eval_batch_size", "parameter", ["eval_batch_size", "evaluation_batch_size"]),
    ("epochs", "parameter", ["epochs", "num_epochs", "n_epochs", "number of epochs"]),
    ("max_steps", "parameter", ["max_steps", "maximum_steps"]),
    ("warmup_steps", "parameter", ["warmup_steps", "warmup steps"]),
    ("warmup_ratio", "parameter", ["warmup_ratio", "warmup ratio"]),
    ("optimizer", "parameter", ["optimizer", "optimiser"]),
    ("scheduler", "parameter", ["scheduler", "lr_scheduler", "learning_rate_scheduler"]),
    ("momentum", "parameter", ["momentum"]),
    ("beta1", "parameter", ["beta1", "beta_1"]), ("beta2", "parameter", ["beta2", "beta_2"]),
    ("dropout", "parameter", ["dropout", "dropout_rate"]),
    ("max_grad_norm", "parameter", ["max_grad_norm", "gradient_clip", "grad_clip"]),
    ("mixed_precision", "parameter", ["mixed_precision", "mixed precision"]),
    ("max_length", "parameter", ["max_length", "max_seq_length", "sequence_length"]),
    ("temperature", "parameter", ["temperature"]), ("top_p", "parameter", ["top_p", "top-p"]),
    ("top_k", "parameter", ["top_k", "top-k"]), ("num_beams", "parameter", ["num_beams", "beam_count"]),
    ("image_size", "parameter", ["image_size", "image size"]),
    ("num_workers", "parameter", ["num_workers", "dataloader_workers"]),
    ("seed", "parameter", ["seed", "random_seed", "random seed"]),
    ("python_version", "environment", ["python_version", "python version"]),
    ("pytorch_version", "environment", ["pytorch_version", "torch_version", "pytorch version"]),
    ("tensorflow_version", "environment", ["tensorflow_version", "tensorflow version"]),
    ("numpy_version", "environment", ["numpy_version", "numpy version"]),
    ("cuda_version", "environment", ["cuda_version", "cuda version"]),
    ("cudnn_version", "environment", ["cudnn_version", "cudnn version"]),
    ("gpu", "environment", ["gpu", "gpu_model", "gpu model", "gpu_type"]),
    ("cpu", "environment", ["cpu", "cpu_model"]), ("hardware", "environment", ["hardware"]),
    ("device", "environment", ["device"]), ("os", "environment", ["os", "operating_system", "operating system"]),
    ("platform", "environment", ["platform"]), ("runtime", "environment", ["runtime"]),
    ("container_image", "environment", ["container_image", "docker_image", "container image"]),
    ("code_version", "environment", ["code_version", "git_commit", "commit", "revision", "code version"]),
    ("dataset", "data", ["dataset", "dataset_name", "dataset name"]),
    ("dataset_version", "data", ["dataset_version", "data_version", "dataset version"]),
    ("train_split", "data", ["train_split", "training_split", "train split", "training split"]),
    ("validation_split", "data", ["validation_split", "val_split", "validation split", "val split"]),
    ("test_split", "data", ["test_split", "test split"]),
    ("train_samples", "data", ["train_samples", "training_samples", "num_train_samples", "training examples"]),
    ("validation_samples", "data", ["validation_samples", "val_samples", "num_validation_samples", "validation examples"]),
    ("test_samples", "data", ["test_samples", "num_test_samples", "test examples"]),
    ("split", "data", ["split", "data_split", "data split"]),
    ("preprocessing", "data", ["preprocessing", "preprocessing_steps", "pre-processing"]),
    ("normalization", "data", ["normalization", "normalisation", "normalize", "normalise"]),
    ("augmentation", "data", ["augmentation", "data_augmentation"]),
    ("transform", "data", ["transform", "transforms"]),
    ("metric", "evaluation", ["metric", "metrics", "evaluation_metric", "evaluation metric"]),
    ("accuracy", "evaluation", ["accuracy", "eval_accuracy", "evaluation_accuracy"]),
    ("f1", "evaluation", ["f1", "f1_score", "eval_f1", "f1 score"]),
    ("recall", "evaluation", ["recall", "eval_recall"]),
    ("precision", "evaluation", ["eval_precision", "evaluation_precision"]),
    ("auc", "evaluation", ["auc", "auroc"]), ("bleu", "evaluation", ["bleu"]),
    ("rouge", "evaluation", ["rouge"]), ("loss", "evaluation", ["loss", "eval_loss", "evaluation_loss"]),
    ("perplexity", "evaluation", ["perplexity"]), ("rmse", "evaluation", ["rmse"]),
    ("mae", "evaluation", ["mae"]), ("baseline", "evaluation", ["baseline", "control"]),
    ("baseline_version", "evaluation", ["baseline_version", "control_version"]),
    ("repeats", "evaluation", ["repeats", "repetitions", "num_runs", "n_runs", "runs", "repeat_count"]),
    ("confidence_interval", "evaluation", ["confidence_interval", "confidence interval", "ci"]),
    ("std", "evaluation", ["std", "standard_deviation", "standard deviation"]),
    ("limitation", "limitation", ["limitation", "limitations", "failure_condition", "failure condition", "applicability"]),
]

ALIASES = {}
LOG_ALIAS_STRINGS = set()
for _canonical, _kind, _names in FIELD_DEFS:
    for _alias in _names:
        _norm = re.sub(r"[\s-]+", "_", _alias.strip().lower())
        ALIASES[_norm] = (_kind, _canonical)
        LOG_ALIAS_STRINGS.add(_alias)
LOG_ASSIGN_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?P<key>" +
    "|".join(re.escape(x) for x in sorted(LOG_ALIAS_STRINGS, key=len, reverse=True)) +
    r")\s*=\s*(?P<value>\"[^\"\n]*\"|'[^'\n]*'|[^\s,;]+)",
    re.IGNORECASE,
)
LABEL_RE = re.compile(
    r"^(?:[-*+]\s+)?(?P<key>\*{0,2}[A-Za-z][A-Za-z0-9_. -]{0,55}\*{0,2})"
    r"\s*(?::|=)\s*(?P<value>.+?)\s*$"
)
YAML_KEY_RE = re.compile(
    r"^(?P<indent> *)(?P<key>[A-Za-z_][A-Za-z0-9_.-]*|\"[^\"\n]+\"|'[^'\n]+')"
    r"\s*:\s*(?P<value>.*)$"
)
SECTION_RE = re.compile(r"^\s*\[(?P<section>[^\]]+)\]\s*(?:[#;].*)?$")
ASSIGN_RE = re.compile(
    r"^\s*(?:export\s+)?(?P<key>[A-Za-z_][A-Za-z0-9_.-]*)\s*(?P<sep>=|:)\s*(?P<value>.+?)\s*$"
)
STEP_RE = re.compile(
    r"^\s*(?:(?P<number>\d+[.)])|(?P<step>step\s+\d+\s*[:.)]?)|(?P<zh>步骤\s*\d+\s*[:：.]?))\s*(?P<text>\S.*)$",
    re.IGNORECASE,
)
ACTION_RE = re.compile(
    r"^(?:prepare|download|load|read|preprocess|split|train|fit|validate|evaluate|test|run|set|configure|"
    r"save|compute|calculate|repeat|report|compare|initialize|initialise|fine-tune|tokenize|normalize|normalise|shuffle|"
    r"准备|下载|加载|读取|预处理|划分|训练|验证|评估|测试|运行|设置|保存|计算|重复|报告|比较|初始化|微调|分词|归一化|打乱)\b",
    re.IGNORECASE,
)
COMMAND_RE = re.compile(r"^(?:python(?:3)?(?:\.exe)?|py|torchrun|accelerate|deepspeed|bash|sh)(?:\s|$)", re.IGNORECASE)
COMMAND_LABEL_RE = re.compile(r"^(?:command|cmd)\s*[:=]\s*(?P<command>.+)$", re.IGNORECASE)

SECTION_FIELDS = {
    "procedure": {"steps": {"kind": "step"}},
    "setup": {
        "hardware": {"names": {"gpu", "cpu", "hardware", "device"}},
        "software_versions": {"names": {"python_version", "pytorch_version", "tensorflow_version", "numpy_version", "cuda_version", "cudnn_version"}},
        "runtime_environment": {"names": {"os", "platform", "runtime", "container_image"}},
    },
    "parameters": {
        "parameter_values": {"kind": "parameter"},
        "parameter_scope": {"kind": "parameter", "requires_scope": True},
    },
    "data": {
        "dataset_identity": {"names": {"dataset"}},
        "dataset_version": {"names": {"dataset_version"}},
        "train_split": {"names": {"train_split", "train_samples"}},
        "validation_split": {"names": {"validation_split", "validation_samples"}},
        "test_split": {"names": {"test_split", "test_samples"}},
        "preprocessing": {"names": {"preprocessing", "normalization", "augmentation", "transform"}},
    },
    "controls/metrics": {
        "controls_or_baselines": {"names": {"baseline", "baseline_version"}},
        "evaluation_metrics": {"names": {"metric", "accuracy", "f1", "recall", "precision", "auc", "bleu", "rouge", "loss", "perplexity", "rmse", "mae"}},
        "repetitions": {"names": {"repeats"}},
        "statistics": {"names": {"confidence_interval", "std"}},
    },
    "reproducibility/limitations": {
        "commands": {"names": {"command"}},
        "code_version": {"names": {"code_version"}},
        "random_seed": {"names": {"seed"}},
        "limitations": {"kind": "limitation"},
    },
}


def normalize_key(key):
    key = key.strip().strip("*").strip().strip("\"'").strip()
    return re.sub(r"[\s-]+", "_", key.lower())


def classify(key, scope=""):
    norm = normalize_key(key)
    if norm == "name":
        if any(part.lower() in {"dataset", "data", "datasets"} for part in re.split(r"[./]", scope)):
            return "data", "dataset"
    if norm == "version" and any(part.lower() in {"dataset", "data", "datasets"} for part in re.split(r"[./]", scope)):
        return "data", "dataset_version"
    return ALIASES.get(norm, (None, None))


def strip_inline_comment(value):
    quote = None
    escaped = False
    for index, char in enumerate(value):
        if escaped:
            escaped = False
            continue
        if char == "\\" and quote:
            escaped = True
            continue
        if char in "\"'":
            if quote == char:
                quote = None
            elif quote is None:
                quote = char
        elif char == "#" and quote is None and (index == 0 or value[index - 1].isspace()):
            return value[:index]
    return value


def parse_scalar(raw, strip_comment=False, trailing_comma=False):
    """Return (supported, scalar). Unsupported/missing values are not emitted."""
    text = raw.strip()
    if strip_comment:
        text = strip_inline_comment(text).strip()
    if trailing_comma and text.endswith(","):
        text = text[:-1].rstrip()
    if not text or text in {"|", ">", "[", "{"} or text[0] in "[{" or text.startswith(("&", "*", "!")):
        return False, None
    if text[0] in "\"'":
        if len(text) < 2 or text[-1] != text[0] or "\\" in text:
            return False, None
        return True, text[1:-1]
    lowered = text.lower()
    if lowered in {"null", "none", "~", "nan", ".nan", "inf", "+inf", "-inf", ".inf", "-.inf", "+.inf"}:
        return False, None
    if lowered == "true":
        return True, True
    if lowered == "false":
        return True, False
    if re.fullmatch(r"[-+]?(?:0|[1-9][0-9]*)", text):
        try:
            return True, int(text)
        except ValueError:
            return False, None
    if re.fullmatch(r"[-+]?(?:(?:[0-9]+\.[0-9]*|\.[0-9]+|[0-9]+)(?:[eE][-+]?[0-9]+))", text) or re.fullmatch(r"[-+]?[0-9]+\.[0-9]*", text) or re.fullmatch(r"[-+]?\.[0-9]+", text):
        try:
            value = float(text)
            return (math.isfinite(value), value if math.isfinite(value) else None)
        except ValueError:
            return False, None
    return True, text


def is_scalar(value):
    if value is None or isinstance(value, (dict, list, tuple)):
        return False
    if not isinstance(value, (str, int, float, bool)):
        return False
    return not isinstance(value, float) or math.isfinite(value)


def value_key(value):
    if isinstance(value, bool):
        return "bool", str(value)
    if isinstance(value, (int, float)):
        # Decimal avoids false equality for integers beyond float precision;
        # Decimal also treats 1, 1.0, and signed zero as numerically equal.
        try:
            number = Decimal(str(value))
            if number.is_finite():
                return "number", number
        except (ValueError, ArithmeticError):
            pass
        return "number", repr(value)
    return "string", value


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def physical_lines(text):
    """Yield trimmed verbatim substrings with physical LF line/page positions."""
    lines = text.split("\n")
    offset = 0
    page_before = 1
    has_pages = "\f" in text
    for number, segment in enumerate(lines, 1):
        raw = segment[:-1] if segment.endswith("\r") else segment
        stripped = raw.strip()
        if stripped:
            local = raw.find(stripped)
            page = page_before + raw[:local].count("\f") if has_pages else None
            yield {
                "line": number, "offset": offset + local, "quote": stripped,
                "raw": raw, "page": page,
            }
        offset += len(segment) + 1
        page_before += segment.count("\f")


def decode_utf8(raw):
    return raw.decode("utf-8-sig", errors="strict")


def json_token(value):
    if isinstance(value, str):
        if "\\" in value or "\n" in value or "\r" in value:
            return None
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)) and is_scalar(value):
        return json.dumps(value, allow_nan=False)
    return None


def extract_json(text, add, jsonl=False):
    lines = list(physical_lines(text))
    cursor = [0]

    def walk(value, path, forced_line=None):
        if isinstance(value, dict):
            for key, child in value.items():
                if is_scalar(child):
                    kind, name = classify(str(key), ".".join(path))
                    if not kind:
                        continue
                    token = json_token(child)
                    if token is None:
                        continue
                    key_token = json.dumps(str(key), ensure_ascii=False)
                    indices = [forced_line] if forced_line is not None else range(cursor[0], len(lines))
                    for index in indices:
                        if index is None or index >= len(lines):
                            continue
                        line = lines[index]
                        if key_token in line["quote"] and token in line["quote"]:
                            scope = ".".join(path) if path else "<root>"
                            add(line, kind, name, child, scope)
                            if forced_line is None:
                                cursor[0] = index
                            break
                elif isinstance(child, (dict, list)):
                    walk(child, path + [str(key)], forced_line)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                walk(child, path + ["[" + str(index) + "]"], forced_line)

    if jsonl:
        for index, line in enumerate(lines):
            try:
                value = json.loads(line["quote"])
            except (json.JSONDecodeError, ValueError):
                continue
            walk(value, ["line_" + str(line["line"])], index)
    else:
        try:
            value = json.loads(text)
        except (json.JSONDecodeError, ValueError):
            return
        walk(value, [])


def command_target(tokens):
    if not tokens:
        return "unknown"
    for index, token in enumerate(tokens[:-1]):
        if token == "-m":
            return tokens[index + 1]
    for token in tokens[1:]:
        if token.endswith(".py"):
            return token
    return tokens[0]


def extract_command(command, line, add, include_step=True):
    command = command.strip()
    if not command or not COMMAND_RE.match(command):
        return False
    if include_step:
        add(line, "step", "command", command, "")
    try:
        tokens = shlex.split(command, posix=True)
    except ValueError:
        return True
    scope = "command:" + command_target(tokens)
    index = 1
    while index < len(tokens):
        token = tokens[index]
        key = value = None
        if token.startswith("--") and "=" in token:
            key, value = token[2:].split("=", 1)
        elif token.startswith("--") and len(token) > 2 and index + 1 < len(tokens) and not tokens[index + 1].startswith("--"):
            key = token[2:]
            value = tokens[index + 1]
            index += 1
        if key is not None:
            kind, name = classify(key, scope)
            if kind:
                supported, scalar = parse_scalar(value)
                if supported:
                    add(line, kind, name, scalar, scope)
        index += 1
    return True


def extract_python(text, add):
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return
    lines = {line["line"]: line for line in physical_lines(text)}

    class Visitor(ast.NodeVisitor):
        def __init__(self):
            self.scopes = []

        def visit_ClassDef(self, node):
            self.scopes.append(node.name)
            self.generic_visit(node)
            self.scopes.pop()

        def visit_FunctionDef(self, node):
            self.scopes.append(node.name)
            self.generic_visit(node)
            self.scopes.pop()

        visit_AsyncFunctionDef = visit_FunctionDef

        def handle(self, node, targets):
            if node.lineno != getattr(node, "end_lineno", node.lineno):
                return
            try:
                value = ast.literal_eval(node.value)
            except (ValueError, TypeError, SyntaxError):
                return
            if not is_scalar(value):
                return
            for target in targets:
                if not isinstance(target, ast.Name):
                    continue
                scope = ".".join(self.scopes) if self.scopes else "<module>"
                kind, name = classify(target.id, scope)
                if kind and node.lineno in lines:
                    add(lines[node.lineno], kind, name, value, scope)

        def visit_Assign(self, node):
            self.handle(node, node.targets)
            self.generic_visit(node)

        def visit_AnnAssign(self, node):
            if node.value is not None:
                self.handle(node, [node.target])
            self.generic_visit(node)

    Visitor().visit(tree)


def extract_csv(text, add, delimiter):
    lines = {line["line"]: line for line in physical_lines(text)}
    try:
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
        header = next(reader)
    except (csv.Error, StopIteration, UnicodeError):
        return
    headers = [normalize_key(cell) for cell in header]
    previous_end = 1
    key_indexes = [i for i, h in enumerate(headers) if h in {"name", "key", "parameter", "metric", "field"}]
    value_indexes = [i for i, h in enumerate(headers) if h == "value"]
    scope_indexes = [i for i, h in enumerate(headers) if h in {"scope", "section", "group"}]
    try:
        for row in reader:
            end_line = reader.line_num
            start_line = previous_end + 1
            previous_end = end_line
            if not row or end_line != start_line or end_line not in lines:
                continue
            line = lines[end_line]
            if key_indexes and value_indexes:
                ki, vi = key_indexes[0], value_indexes[0]
                if ki >= len(row) or vi >= len(row):
                    continue
                explicit_scope = ""
                if scope_indexes and scope_indexes[0] < len(row):
                    explicit_scope = row[scope_indexes[0]].strip()
                kind, name = classify(row[ki], explicit_scope)
                supported, scalar = parse_scalar(row[vi])
                if kind and supported:
                    add(line, kind, name, scalar, explicit_scope or "<root>")
            else:
                for index, header in enumerate(headers):
                    if index >= len(row):
                        continue
                    kind, name = classify(header)
                    supported, scalar = parse_scalar(row[index])
                    if kind and supported:
                        add(line, kind, name, scalar, "row:" + str(end_line))
    except (csv.Error, UnicodeError):
        return


def make_extractor(relative, text, file_hash):
    candidates = []
    seen = set()

    def add(line, kind, name, value, scope):
        if not kind or not name or not is_scalar(value) or "\f" in line["quote"]:
            return
        fingerprint = (line["line"], kind, name, scope, value_key(value), line["quote"])
        if fingerprint in seen:
            return
        seen.add(fingerprint)
        quote_bytes = line["quote"].encode("utf-8")
        candidates.append({
            "id": "", "kind": kind, "name": name, "value": value,
            "scope": scope, "unit": None, "status": "unverified", "review_notes": "",
            "evidence": {
                "source_path": relative, "line_start": line["line"], "line_end": line["line"],
                "page_start": line["page"], "page_end": line["page"],
                "quote": line["quote"], "quote_sha256": sha256_bytes(quote_bytes),
                "file_sha256": file_hash,
            },
        })

    suffix = Path(relative).suffix.lower()
    fmt = TEXT_FORMATS[suffix]
    if fmt in {"json", "jsonl"}:
        extract_json(text, add, jsonl=(fmt == "jsonl"))
    elif fmt == "python":
        extract_python(text, add)
    elif fmt in {"csv", "tsv"}:
        extract_csv(text, add, "\t" if fmt == "tsv" else ",")
    else:
        yaml_stack = []
        section = ""
        heading_stack = []
        for line in physical_lines(text):
            quote = line["quote"]
            raw = line["raw"]
            if not quote or quote.startswith("#") or quote.startswith(";"):
                continue
            if fmt == "yaml":
                match = YAML_KEY_RE.match(raw)
                if not match or raw.lstrip().startswith("- "):
                    continue
                indent = len(match.group("indent"))
                key = match.group("key").strip("\"'")
                while yaml_stack and yaml_stack[-1][0] >= indent:
                    yaml_stack.pop()
                path = [entry[1] for entry in yaml_stack]
                scope = ".".join(path) if path else "<root>"
                value_text = match.group("value")
                if not value_text.strip():
                    yaml_stack.append((indent, key))
                    continue
                kind, name = classify(key, scope)
                supported, scalar = parse_scalar(value_text, strip_comment=True)
                if kind and supported:
                    add(line, kind, name, scalar, scope)
                continue
            if fmt in {"ini", "toml"}:
                section_match = SECTION_RE.match(quote)
                if section_match:
                    section = section_match.group("section").strip()
                    continue
                match = ASSIGN_RE.match(quote)
                if match:
                    scope = section or "<root>"
                    kind, name = classify(match.group("key"), scope)
                    supported, scalar = parse_scalar(match.group("value"), strip_comment=True)
                    if kind and supported:
                        add(line, kind, name, scalar, scope)
                continue
            if fmt == "shell":
                match = ASSIGN_RE.match(quote)
                if match and not COMMAND_LABEL_RE.match(quote):
                    kind, name = classify(match.group("key"), "<script>")
                    supported, scalar = parse_scalar(match.group("value"), strip_comment=True)
                    if kind and supported:
                        add(line, kind, name, scalar, "<script>")
                command = quote[2:].strip() if quote.startswith("$ ") else quote
                extract_command(command, line, add)
                continue

            current_scope = ""
            if fmt == "markdown":
                heading = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", quote)
                if heading:
                    level = len(heading.group(1))
                    heading_stack = heading_stack[:level - 1]
                    heading_stack.append(heading.group(2).strip())
                    continue
                if heading_stack:
                    current_scope = " / ".join(heading_stack)
                if quote.startswith("|") and quote.endswith("|"):
                    cells = [cell.strip() for cell in quote.strip("|").split("|")]
                    if len(cells) >= 2:
                        kind, name = classify(cells[0], current_scope)
                        supported, scalar = parse_scalar(cells[1])
                        if kind and supported:
                            add(line, kind, name, scalar, current_scope)
                        continue

            command_match = COMMAND_LABEL_RE.match(quote)
            if command_match:
                extract_command(command_match.group("command"), line, add)
                continue
            command = quote[2:].strip() if quote.startswith("$ ") else quote
            if extract_command(command, line, add):
                continue

            step_match = STEP_RE.match(quote)
            if step_match:
                step_text = step_match.group("text").strip()
                if step_match.group("step") or step_match.group("zh") or ACTION_RE.match(step_text):
                    add(line, "step", "step", step_text, current_scope)

            matches = list(LOG_ASSIGN_RE.finditer(quote)) if fmt == "log" else []
            labeled = LABEL_RE.match(quote)
            labeled_added = False
            if labeled and len(matches) <= 1:
                kind, name = classify(labeled.group("key"), current_scope)
                supported, scalar = parse_scalar(labeled.group("value"))
                if kind and supported:
                    add(line, kind, name, scalar, current_scope)
                    labeled_added = True
            if fmt == "log" and not labeled_added:
                for match in matches:
                    kind, name = classify(match.group("key"), current_scope)
                    supported, scalar = parse_scalar(match.group("value"))
                    if kind and supported:
                        add(line, kind, name, scalar, current_scope)
    return candidates


def safe_output_inside(path, output):
    try:
        return path.resolve(strict=False) == output.resolve(strict=False)
    except OSError:
        return False


def collect_materials(materials, output):
    root = materials.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("--materials must be an existing directory")
    output = output.resolve(strict=False)
    inventory = []
    skipped = []
    texts = {}
    hashes = {}

    def walk_error(error):
        skipped.append({"path": "", "reason": "directory_read_error: " + str(error)})

    for directory, dirnames, filenames in os.walk(str(root), topdown=True, onerror=walk_error, followlinks=False):
        base = Path(directory)
        kept = []
        for dirname in sorted(dirnames):
            child = base / dirname
            if child.is_symlink():
                skipped.append({"path": child.relative_to(root).as_posix(), "reason": "symlink_directory"})
            elif safe_output_inside(child, output):
                continue
            else:
                kept.append(dirname)
        dirnames[:] = kept
        for filename in sorted(filenames):
            path = base / filename
            relative = path.relative_to(root).as_posix()
            if path.is_symlink():
                skipped.append({"path": relative, "reason": "symlink_file"})
                continue
            suffix = path.suffix.lower()
            if suffix not in TEXT_FORMATS:
                skipped.append({"path": relative, "reason": "unsupported_extension"})
                continue
            try:
                raw = path.read_bytes()
            except OSError as error:
                skipped.append({"path": relative, "reason": "read_error: " + str(error)})
                continue
            try:
                text = decode_utf8(raw)
            except UnicodeDecodeError:
                skipped.append({"path": relative, "reason": "not_utf8"})
                continue
            digest = sha256_bytes(raw)
            texts[relative] = text
            hashes[relative] = digest
            inventory.append({
                "path": relative, "format": TEXT_FORMATS[suffix], "size_bytes": len(raw),
                "sha256": digest, "line_count": 0 if text == "" else len(text.split("\n")),
                "page_count": text.count("\f") + 1 if "\f" in text else None,
            })
    inventory.sort(key=lambda item: item["path"])
    skipped.sort(key=lambda item: (item["path"], item["reason"]))
    return root, inventory, skipped, texts, hashes


def compute_review(candidates, update_status=True):
    active = [c for c in candidates if c.get("status") != "rejected"]
    duplicate_groups = {}
    scoped_groups = {}
    unscoped_groups = {}
    for candidate in active:
        value = candidate["value"]
        duplicate_key = (candidate["kind"], candidate["name"], candidate["scope"], value_key(value))
        duplicate_groups.setdefault(duplicate_key, []).append(candidate)
        group_key = (candidate["kind"], candidate["name"], candidate["scope"])
        if candidate["scope"]:
            scoped_groups.setdefault(group_key, []).append(candidate)
        else:
            unscoped_groups.setdefault(group_key, []).append(candidate)

    duplicates = []
    conflicts = []
    possible = []
    review_ids = set()
    for group in duplicate_groups.values():
        if len(group) > 1:
            first = group[0]
            duplicates.append({
                "candidate_ids": [c["id"] for c in group], "kind": first["kind"],
                "name": first["name"], "scope": first["scope"], "value": first["value"],
            })
            review_ids.update(c["id"] for c in group)
    for destination, groups in ((conflicts, scoped_groups), (possible, unscoped_groups)):
        for group in groups.values():
            if len({value_key(c["value"]) for c in group}) > 1:
                first = group[0]
                destination.append({
                    "candidate_ids": [c["id"] for c in group], "kind": first["kind"],
                    "name": first["name"], "scope": first["scope"],
                    "values": [{"candidate_id": c["id"], "value": c["value"]} for c in group],
                })
                review_ids.update(c["id"] for c in group)
    duplicates.sort(key=lambda item: item["candidate_ids"])
    conflicts.sort(key=lambda item: item["candidate_ids"])
    possible.sort(key=lambda item: item["candidate_ids"])
    if update_status:
        for candidate in candidates:
            if candidate["id"] in review_ids and candidate["status"] == "unverified":
                candidate["status"] = "needs_review"
    return {"duplicates": duplicates, "conflicts": conflicts, "possible_conflicts": possible}


def supports(candidate, rule):
    if "kind" in rule and candidate["kind"] != rule["kind"]:
        return False
    if "names" in rule and candidate["name"] not in rule["names"]:
        return False
    if rule.get("requires_scope") and not candidate["scope"]:
        return False
    return True


def section_affinity(section, candidate):
    if section == "procedure":
        return candidate["kind"] == "step"
    if section == "setup":
        return candidate["kind"] == "environment"
    if section == "parameters":
        return candidate["kind"] == "parameter"
    if section == "data":
        return candidate["kind"] == "data"
    if section == "controls/metrics":
        return candidate["kind"] == "evaluation"
    return candidate["kind"] == "limitation" or candidate["name"] in {"command", "code_version", "seed"}


def expected_coverage(candidates, prior_sections=None):
    active = [c for c in candidates if c.get("status") != "rejected"]
    sections = {}
    for section, fields in SECTION_FIELDS.items():
        affiliated = [c for c in active if section_affinity(section, c)]
        missing = []
        for field, rule in fields.items():
            if not any(supports(c, rule) for c in affiliated):
                missing.append(field)
        unsupported = []
        if prior_sections and section in prior_sections:
            candidate_unsupported = prior_sections[section].get("unsupported_fields", [])
            if isinstance(candidate_unsupported, list):
                unsupported = candidate_unsupported
        if not affiliated:
            status = "missing"
        elif unsupported or missing or any(c["status"] == "needs_review" for c in affiliated):
            status = "needs_review"
        elif any(c["status"] == "unverified" for c in affiliated):
            status = "candidates_unverified"
        else:
            status = "covered"
        sections[section] = {
            "status": status, "candidate_ids": [c["id"] for c in affiliated],
            "missing_fields": missing, "unsupported_fields": unsupported,
        }
    return sections


def make_coverage(candidates):
    return {
        "schema_version": SCHEMA_VERSION,
        "notice": "Coverage concerns candidate evidence only; it is not scientific validation or a claim of chapter completeness.",
        "sections": expected_coverage(candidates),
    }


def build(materials, output):
    root, inventory, skipped, texts, hashes = collect_materials(materials, output)
    candidates = []
    for relative in sorted(texts):
        candidates.extend(make_extractor(relative, texts[relative], hashes[relative]))
    for index, candidate in enumerate(candidates, 1):
        candidate["id"] = "c" + str(index).zfill(6)
    review = compute_review(candidates)
    ledger = {
        "schema_version": SCHEMA_VERSION,
        "notice": "All entries are extraction candidates, not established facts. Review source context and scope before writing.",
        "inventory": inventory, "skipped": skipped, "candidates": candidates, "review": review,
    }
    coverage = make_coverage(candidates)
    return root, ledger, coverage


def write_json(path, value):
    temporary = path.with_name(path.name + ".tmp")
    data = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(data)
    os.replace(str(temporary), str(path))


def add_error(errors, code, message, location=None):
    item = {"code": code, "message": message}
    if location:
        item["location"] = location
    errors.append(item)


def valid_int(value, minimum=1):
    return isinstance(value, int) and not isinstance(value, bool) and value >= minimum


def source_path_parts(value):
    if not isinstance(value, str) or not value or "\\" in value or "\x00" in value:
        return None
    if re.match(r"^[A-Za-z]:", value) or value.startswith("/"):
        return None
    pure = PurePosixPath(value)
    if pure.is_absolute() or any(part in {"", ".", ".."} for part in pure.parts):
        return None
    if pure.as_posix() != value:
        return None
    return pure.parts


def line_offsets(text):
    offsets = [0]
    for match in re.finditer("\n", text):
        offsets.append(match.end())
    return offsets


def validate_ledger(materials, output, ledger, coverage):
    errors = []
    warnings = []
    try:
        root, current_inventory, current_skipped, texts, hashes = collect_materials(materials, output)
    except (OSError, ValueError) as error:
        raise ValueError(str(error))

    if not isinstance(ledger, dict):
        add_error(errors, "ledger_type", "Evidence ledger must be a JSON object.")
        ledger = {}
    if ledger.get("schema_version") != SCHEMA_VERSION:
        add_error(errors, "schema_version", "Unsupported or missing ledger schema_version.", "schema_version")
    if not isinstance(ledger.get("notice"), str) or not ledger.get("notice"):
        add_error(errors, "notice_type", "Ledger notice must be a non-empty candidate-warning string.", "notice")
    if ledger.get("inventory") != current_inventory:
        add_error(errors, "inventory_stale", "Inventory does not exactly match current materials; rebuild the ledger.", "inventory")
    if ledger.get("skipped") != current_skipped:
        add_error(errors, "skipped_stale", "Skipped-material records do not match current materials.", "skipped")
    if current_skipped:
        warnings.append({"code": "materials_skipped", "count": len(current_skipped)})

    candidates = ledger.get("candidates")
    if not isinstance(candidates, list):
        add_error(errors, "candidates_type", "candidates must be an array.", "candidates")
        candidates = []
    structurally_valid = True
    ids = {}
    evidence_jobs = []
    required_candidate = {"id", "kind", "name", "value", "scope", "unit", "status", "review_notes", "evidence"}
    required_evidence = {"source_path", "line_start", "line_end", "page_start", "page_end", "quote", "quote_sha256", "file_sha256"}
    for index, candidate in enumerate(candidates):
        location = "candidates[" + str(index) + "]"
        if not isinstance(candidate, dict):
            add_error(errors, "candidate_type", "Candidate must be an object.", location)
            structurally_valid = False
            continue
        missing = sorted(required_candidate - set(candidate))
        if missing:
            add_error(errors, "candidate_fields", "Missing candidate fields: " + ", ".join(missing), location)
            structurally_valid = False
            continue
        cid = candidate["id"]
        if not isinstance(cid, str) or not cid:
            add_error(errors, "id_type", "Candidate id must be a non-empty string.", location + ".id")
            structurally_valid = False
        elif cid in ids:
            add_error(errors, "duplicate_id", "Duplicate candidate id: " + cid, location + ".id")
            structurally_valid = False
        else:
            ids[cid] = candidate
        if not isinstance(candidate["kind"], str) or candidate["kind"] not in KINDS:
            add_error(errors, "kind", "Unknown candidate kind.", location + ".kind")
            structurally_valid = False
        if not isinstance(candidate["name"], str) or not NAME_RE.fullmatch(candidate["name"]):
            add_error(errors, "name", "Candidate name must be lowercase snake_case.", location + ".name")
            structurally_valid = False
        if not is_scalar(candidate["value"]):
            add_error(errors, "value_type", "Candidate value must be a finite number, string, or boolean; null/containers are unsupported.", location + ".value")
            structurally_valid = False
        if not isinstance(candidate["scope"], str):
            add_error(errors, "scope_type", "scope must be a string; empty means unstated.", location + ".scope")
            structurally_valid = False
        if candidate["unit"] is not None and (not isinstance(candidate["unit"], str) or not candidate["unit"]):
            add_error(errors, "unit_type", "unit must be null or a non-empty string explicitly supported by evidence.", location + ".unit")
            structurally_valid = False
        if not isinstance(candidate["status"], str) or candidate["status"] not in STATUSES:
            add_error(errors, "status", "Unknown candidate status.", location + ".status")
            structurally_valid = False
        if not isinstance(candidate["review_notes"], str):
            add_error(errors, "review_notes_type", "review_notes must be a string.", location + ".review_notes")
            structurally_valid = False
        evidence = candidate["evidence"]
        if not isinstance(evidence, dict) or required_evidence - set(evidence):
            add_error(errors, "evidence_fields", "evidence must contain all required source, position, quote, and hash fields.", location + ".evidence")
            structurally_valid = False
            continue
        parts = source_path_parts(evidence["source_path"])
        if parts is None:
            add_error(errors, "source_path", "source_path must be a normalized relative POSIX path inside --materials.", location + ".evidence.source_path")
            structurally_valid = False
        if not valid_int(evidence["line_start"]) or not valid_int(evidence["line_end"]) or evidence["line_end"] < evidence["line_start"]:
            add_error(errors, "line_range", "line_start/line_end must be positive integers with end >= start.", location + ".evidence")
            structurally_valid = False
        for page_key in ("page_start", "page_end"):
            page = evidence[page_key]
            if page is not None and not valid_int(page):
                add_error(errors, "page_type", page_key + " must be null or a positive integer.", location + ".evidence." + page_key)
                structurally_valid = False
        if not isinstance(evidence["quote"], str) or not evidence["quote"]:
            add_error(errors, "quote_type", "quote must be a non-empty verbatim string.", location + ".evidence.quote")
            structurally_valid = False
        for hash_key in ("quote_sha256", "file_sha256"):
            if not isinstance(evidence[hash_key], str) or not HEX64.fullmatch(evidence[hash_key]):
                add_error(errors, "sha256_format", hash_key + " must be 64 lowercase hexadecimal characters.", location + ".evidence." + hash_key)
                structurally_valid = False
        evidence_jobs.append((location, candidate, parts))

    offsets_cache = {}
    breaks_cache = {}
    for location, candidate, parts in evidence_jobs:
        evidence = candidate["evidence"]
        if parts is None:
            continue
        relative = evidence["source_path"]
        source = root.joinpath(*parts)
        try:
            resolved = source.resolve(strict=True)
            resolved.relative_to(root)
        except (OSError, ValueError):
            add_error(errors, "source_missing", "Evidence source is missing or escapes --materials: " + relative, location + ".evidence.source_path")
            continue
        if source.is_symlink() or not source.is_file() or relative not in texts:
            add_error(errors, "source_not_inventoried", "Evidence source is not an inventoried UTF-8 text-like file: " + relative, location + ".evidence.source_path")
            continue
        text = texts[relative]
        if evidence["file_sha256"] != hashes[relative]:
            add_error(errors, "file_hash_mismatch", "file_sha256 does not match the current source bytes.", location + ".evidence.file_sha256")
        quote = evidence["quote"]
        if isinstance(quote, str) and quote and isinstance(evidence["quote_sha256"], str):
            actual_quote_hash = sha256_bytes(quote.encode("utf-8"))
            if evidence["quote_sha256"] != actual_quote_hash:
                add_error(errors, "quote_hash_mismatch", "quote_sha256 does not match quote encoded as UTF-8.", location + ".evidence.quote_sha256")
        if not valid_int(evidence["line_start"]) or not valid_int(evidence["line_end"]):
            continue
        lines = text.split("\n")
        start, end = evidence["line_start"], evidence["line_end"]
        if end > len(lines) or end < start:
            add_error(errors, "line_out_of_range", "Evidence line range is outside the source.", location + ".evidence")
            continue
        segment = "\n".join(lines[start - 1:end])
        if not isinstance(quote, str) or quote not in text or quote not in segment:
            add_error(errors, "quote_not_found", "quote must occur verbatim in the cited source and line range.", location + ".evidence.quote")
            continue
        if relative not in offsets_cache:
            offsets_cache[relative] = line_offsets(text)
            breaks_cache[relative] = [match.start() for match in re.finditer("\f", text)]
        absolute = offsets_cache[relative][start - 1] + segment.find(quote)
        has_pages = bool(breaks_cache[relative])
        if has_pages:
            page_start = bisect.bisect_right(breaks_cache[relative], absolute) + 1
            page_end = bisect.bisect_right(breaks_cache[relative], absolute + len(quote) - 1) + 1
            if evidence["page_start"] != page_start or evidence["page_end"] != page_end:
                add_error(errors, "page_mismatch", "Form-feed page positions do not match the quote.", location + ".evidence")
        elif evidence["page_start"] is not None or evidence["page_end"] is not None:
            add_error(errors, "unexpected_page", "Pages must be null when the source contains no form feed.", location + ".evidence")

    computed_review = None
    if structurally_valid and len(ids) == len(candidates):
        computed_review = compute_review(candidates, update_status=False)
        if ledger.get("review") != computed_review:
            add_error(errors, "review_stale", "review must match recomputed duplicate/conflict groups; rebuild after candidate edits.", "review")
        for group_name in ("duplicates", "conflicts", "possible_conflicts"):
            for group in computed_review[group_name]:
                statuses = [ids[cid]["status"] for cid in group["candidate_ids"]]
                if "unverified" in statuses:
                    add_error(errors, "review_not_acknowledged", group_name + " require needs_review, reviewed, or rejected statuses: " + ", ".join(group["candidate_ids"]), "review." + group_name)
        for group_name in ("duplicates", "conflicts", "possible_conflicts"):
            if computed_review[group_name]:
                warnings.append({"code": group_name, "count": len(computed_review[group_name])})

    if not isinstance(coverage, dict):
        add_error(errors, "coverage_type", "Coverage matrix must be a JSON object.")
        coverage = {}
    if coverage.get("schema_version") != SCHEMA_VERSION:
        add_error(errors, "coverage_schema", "Unsupported or missing coverage schema_version.", "coverage.schema_version")
    if not isinstance(coverage.get("notice"), str) or not coverage.get("notice"):
        add_error(errors, "coverage_notice", "Coverage notice must be a non-empty limitation string.", "coverage.notice")
    sections = coverage.get("sections")
    if not isinstance(sections, dict) or set(sections) != set(SECTION_FIELDS):
        add_error(errors, "coverage_sections", "sections must contain exactly the six required coverage keys.", "coverage.sections")
        sections = {}
    coverage_shape_valid = True
    for section, fields in SECTION_FIELDS.items():
        entry = sections.get(section)
        location = "coverage.sections." + section
        if not isinstance(entry, dict) or not {"status", "candidate_ids", "missing_fields", "unsupported_fields"}.issubset(entry):
            add_error(errors, "coverage_entry", "Coverage entry requires status, candidate_ids, missing_fields, and unsupported_fields.", location)
            coverage_shape_valid = False
            continue
        if not isinstance(entry["status"], str) or entry["status"] not in COVERAGE_STATUSES:
            add_error(errors, "coverage_status", "Unknown coverage status.", location + ".status")
            coverage_shape_valid = False
        for key in ("candidate_ids", "missing_fields", "unsupported_fields"):
            if not isinstance(entry[key], list) or any(not isinstance(item, str) or not item for item in entry[key]):
                add_error(errors, "coverage_list", key + " must be an array of non-empty strings.", location + "." + key)
                coverage_shape_valid = False
        if isinstance(entry["candidate_ids"], list) and all(isinstance(item, str) and item for item in entry["candidate_ids"]):
            if len(set(entry["candidate_ids"])) != len(entry["candidate_ids"]):
                add_error(errors, "coverage_duplicate_id", "candidate_ids must not contain duplicates.", location + ".candidate_ids")
                coverage_shape_valid = False
        if isinstance(entry["missing_fields"], list) and all(isinstance(item, str) and item for item in entry["missing_fields"]) and any(field not in fields for field in entry["missing_fields"]):
            add_error(errors, "unknown_missing_field", "missing_fields contains a field outside the documented section schema.", location + ".missing_fields")
            coverage_shape_valid = False
        if isinstance(entry["unsupported_fields"], list) and all(isinstance(item, str) and item for item in entry["unsupported_fields"]) and any(field not in fields for field in entry["unsupported_fields"]):
            add_error(errors, "unknown_unsupported_field", "unsupported_fields contains a field outside the documented section schema.", location + ".unsupported_fields")
            coverage_shape_valid = False
        if isinstance(entry["candidate_ids"], list) and all(isinstance(item, str) and item for item in entry["candidate_ids"]):
            for cid in entry["candidate_ids"]:
                if cid not in ids:
                    add_error(errors, "coverage_unknown_id", "Coverage references an unknown candidate id: " + cid, location + ".candidate_ids")
                    coverage_shape_valid = False

    if computed_review is not None and coverage_shape_valid:
        expected = expected_coverage(candidates, sections)
        for section, expected_entry in expected.items():
            actual = sections[section]
            location = "coverage.sections." + section
            if set(actual["candidate_ids"]) != set(expected_entry["candidate_ids"]):
                add_error(errors, "coverage_candidates_stale", "candidate_ids do not match active ledger candidates for this section.", location + ".candidate_ids")
            if set(actual["missing_fields"]) != set(expected_entry["missing_fields"]):
                add_error(errors, "coverage_missing_stale", "missing_fields do not match evidence-supported required fields.", location + ".missing_fields")
            if set(actual["missing_fields"]) & set(actual["unsupported_fields"]):
                add_error(errors, "coverage_unsupported_overlap", "A missing field cannot also be marked as having insufficient existing support.", location)
            if actual["unsupported_fields"] and actual["status"] != "needs_review":
                add_error(errors, "unsupported_needs_review", "unsupported_fields requires needs_review status.", location + ".status")
            if actual["status"] != expected_entry["status"]:
                add_error(errors, "coverage_status_stale", "Coverage status is inconsistent with candidate review state and gaps; expected " + expected_entry["status"] + ".", location + ".status")

    for section, entry in sections.items():
        if isinstance(entry, dict) and isinstance(entry.get("missing_fields"), list) and entry.get("missing_fields"):
            warnings.append({"code": "coverage_gap", "section": section, "missing_fields": entry["missing_fields"]})
        if isinstance(entry, dict) and isinstance(entry.get("unsupported_fields"), list) and entry.get("unsupported_fields"):
            warnings.append({"code": "unsupported_field", "section": section, "fields": entry["unsupported_fields"]})
    report = {
        "schema_version": SCHEMA_VERSION, "valid": not errors,
        "notice": "Schema/evidence validation only; no scientific correctness, completeness, or benchmark score is asserted.",
        "checked": {"inventory_files": len(current_inventory), "candidates": len(candidates)},
        "errors": errors, "warnings": warnings,
    }
    return report


def load_json(path):
    try:
        with path.open("r", encoding="utf-8-sig") as handle:
            return json.load(handle), None
    except (OSError, json.JSONDecodeError, UnicodeError) as error:
        return None, str(error)


def run(args):
    materials = Path(args.materials).expanduser()
    output = Path(args.output).expanduser()
    materials_resolved = materials.resolve(strict=True)
    if materials_resolved == output.resolve(strict=False):
        raise ValueError("--output must differ from --materials; use a separate or nested output directory")
    output.mkdir(parents=True, exist_ok=True)
    if not output.is_dir():
        raise ValueError("--output must name a directory")
    if args.command == "build":
        _, ledger, coverage = build(materials, output)
        write_json(output / LEDGER_NAME, ledger)
        write_json(output / COVERAGE_NAME, coverage)
    else:
        ledger, ledger_error = load_json(output / LEDGER_NAME)
        coverage, coverage_error = load_json(output / COVERAGE_NAME)
        if ledger_error is not None or coverage_error is not None:
            errors = []
            if ledger_error is not None:
                add_error(errors, "ledger_load", "Cannot load evidence ledger: " + ledger_error, LEDGER_NAME)
            if coverage_error is not None:
                add_error(errors, "coverage_load", "Cannot load coverage matrix: " + coverage_error, COVERAGE_NAME)
            report = {
                "schema_version": SCHEMA_VERSION, "valid": False,
                "notice": "Schema/evidence validation only; no scientific correctness or score is asserted.",
                "checked": {"inventory_files": 0, "candidates": 0}, "errors": errors, "warnings": [],
            }
            write_json(output / REPORT_NAME, report)
            print(json.dumps({"command": "validate", "valid": False, "errors": len(errors), "report": str((output / REPORT_NAME).resolve())}, ensure_ascii=False))
            return 1
    report = validate_ledger(materials, output, ledger, coverage)
    write_json(output / REPORT_NAME, report)
    summary = {
        "command": args.command, "valid": report["valid"],
        "candidates": report["checked"]["candidates"], "errors": len(report["errors"]),
        "warnings": len(report["warnings"]), "report": str((output / REPORT_NAME).resolve()),
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if report["valid"] else 1


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    subparsers = result.add_subparsers(dest="command", required=True)
    for command, help_text in (("build", "Inventory materials and emit candidate ledger/coverage."), ("validate", "Validate existing ledger/coverage against current materials.")):
        sub = subparsers.add_parser(command, help=help_text)
        sub.add_argument("--materials", required=True, help="Existing root directory of actual UTF-8 text-like materials.")
        sub.add_argument("--output", required=True, help="Directory for ledger, coverage matrix, and validation report.")
    return result


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        return run(args)
    except (OSError, ValueError) as error:
        print(json.dumps({"error": "runtime_or_input", "message": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
