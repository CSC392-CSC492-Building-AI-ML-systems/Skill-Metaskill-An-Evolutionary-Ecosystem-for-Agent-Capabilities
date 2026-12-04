"""generalize_skill: the entry point the metaskill tool calls (tools._ENTRY_POINTS).

It inventories the skill, runs the regex layer and any extra detectors from add-on
plugins (extras.py), replaces every value marked replace (and every review finding a
decisions file approves) with a {{config.<key>}} placeholder, and writes:

    <output>/generalized-skill/    the skill's files, with placeholders in the scanned ones
    <output>/config.schema.json    one required field per new placeholder
    <output>/config.example.json   the same fields, blank
    <output>/findings.json         every finding by location and rule, never a value

Review findings stay unchanged unless approved. The source is never modified. A skill
without a readable root SKILL.md (missing, over the size limit, binary, or not UTF-8) or
with no readable supported source files is refused with no output written. Other files the
inventory could not scan (images, a LICENSE, supporting files over the size limit) are
copied unchanged, since the skill may need them, and listed as copied without being
checked; symlinks and unreadable files are not copied. Placeholders already in the source
are left as they are and kept out of the config schema, as personalize expects (design.md
section 4). The output is staged beside its destination and moved into place only once
complete.

The written skill is rescanned by the regex layer to check what is left. Extra
detectors run once, on the source: they are slow, and a rerun on the output would
only report again the review findings that were left unchanged.

The optional classifier (classify.py) runs only when a caller passes one, after every
detector, on the findings left for review. Its suggestions never change what is
replaced (docs/generalize/classify.md).

The result goes into the agent's context, so it carries counts and locations only,
never a detected value.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import stat
import time
from collections import Counter
from collections.abc import Sequence
from pathlib import Path, PurePosixPath
from typing import Any

from ..links import is_link, through_link
from . import extras
from .classify import Classification, Classifier, classify
from .config import PLACEHOLDER_PATTERN, assign_config_fields, build_config_template
from .detect import Action, Finding, ScanResult, detect_file, detect_file_with_claims
from .inventory import (
    MAX_FILE_BYTES,
    MAX_FILES,
    MAX_TOTAL_BYTES,
    InventoryError,
    SkippedFile,
    SkipReason,
    load_inventory,
)
from .transform import replace_spans

TEMPLATE_DIR = "generalized-skill"
SCHEMA_FILE = "config.schema.json"
EXAMPLE_FILE = "config.example.json"
REPORT_FILE = "findings.json"
SKILL_FILE = "SKILL.md"
# Skipped files that are copied unchanged. A link is never followed, and an unreadable
# file cannot be copied.
COPIED_UNCHECKED = frozenset({SkipReason.UNSUPPORTED, SkipReason.TOO_LARGE,
                              SkipReason.BINARY, SkipReason.NOT_UTF8})

ADDON_INSTALL = (
    "hermes plugins install CSC392-CSC492-Building-AI-ML-systems/"
    "Skill-Metaskill-An-Evolutionary-Ecosystem-for-Agent-Capabilities#plugins/metaskill-laya"
)
# Read by the model when no add-on is installed. The add-on is large and slow, so it
# is offered, never pushed, and only the user decides to install it.
ADDON_NOTE = (
    "Optional add-on metaskill-laya (not installed) also finds names, street addresses, "
    "birth dates, and ID and card numbers, using a local model (about 1 GB, slower). "
    "Mention it only if the user wants deeper detection, and ask before they install it: "
    f"{ADDON_INSTALL}"
)

Span = tuple[int, int]
Replacement = tuple[Finding, str]


class GeneralizeError(ValueError):
    """A refused run. The message names a path or a rule, never file content."""


def generalize_skill(skill_path: str | Path, output_path: str | Path,
                     classifier: Classifier | None = None, *,
                     decisions_path: str | Path | None = None, **limits: int) -> dict:
    """Write a generalized copy of *skill_path* to *output_path* and report counts.

    *classifier* opts in to the semantic stage; without one nothing leaves the machine.
    *decisions_path* is a JSON object mapping review finding IDs to "approve" or "skip".
    A refused run returns status "error" and writes nothing.
    """
    try:
        return _generalize(Path(skill_path).expanduser(), Path(output_path).expanduser(),
                           classifier, decisions_path, limits)
    except (GeneralizeError, InventoryError) as exc:
        return {"status": "error", "error": str(exc)}


# --- paths ------------------------------------------------------------------------

def _check_paths(source: Path, output: Path) -> tuple[Path, Path]:
    """Refuse links, overlap and an existing output before any work is done."""
    if is_link(source):  # a Windows junction too
        raise GeneralizeError(f"{source}: refusing to generalize a symlink")
    try:
        resolved = source.resolve(strict=True)
    except (FileNotFoundError, RuntimeError):
        raise GeneralizeError(f"{source}: skill path does not exist") from None
    if is_link(output):
        raise GeneralizeError("output path: refusing to write through a symlink")
    target = output.resolve()
    if resolved.is_file():  # a standalone SKILL.md: only that file is read
        if target == resolved or resolved.is_relative_to(target):
            raise GeneralizeError("output path: must be outside the source skill")
    elif target.is_relative_to(resolved) or resolved.is_relative_to(target):
        raise GeneralizeError("output path: must be outside the source skill")
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise GeneralizeError("output path: already exists and is not an empty directory")
    return resolved, target


def _create_parents(parent: Path) -> list[Path]:
    """Create the missing parents of the output; return them so a failure can remove them."""
    missing = []
    current = parent
    while not current.exists():
        missing.append(current)
        current = current.parent
    created: list[Path] = []
    try:
        for directory in reversed(missing):
            try:
                directory.mkdir()
                created.append(directory)
            except FileExistsError:
                if not directory.is_dir():
                    raise
    except BaseException:
        _remove_dirs(created)
        raise
    return created


def _remove_dirs(directories: list[Path]) -> None:
    for directory in reversed(directories):
        try:
            directory.rmdir()
        except OSError:
            pass


def _make_stage(parent: Path, name: str) -> Path:
    """A unique staging folder beside the output. mkdir, unlike tempfile.mkdtemp, follows
    the umask, so the moved result can be read by whoever could read a new folder there."""
    for _ in range(100):
        stage = parent / f".{name}-{secrets.token_hex(6)}"
        try:
            stage.mkdir()
            return stage
        except FileExistsError:
            continue
    raise GeneralizeError("output path: could not create a staging folder beside it")


# --- decisions and report rows ------------------------------------------------------

def _read_decisions(path: str | Path | None, findings: list[Finding]) -> dict[str, str]:
    if path is None:
        return {}
    try:
        data = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):  # the parse error quotes the file
        raise GeneralizeError("decisions file must be readable UTF-8 JSON") from None
    if not isinstance(data, dict):
        raise GeneralizeError("decisions file must map finding IDs to 'approve' or 'skip'")
    review = {f.id for f in findings if f.action is Action.REVIEW}
    for finding_id, decision in data.items():
        if finding_id not in review or decision not in ("approve", "skip"):
            raise GeneralizeError(
                "decisions file: every key must be the ID of a finding left for review, "
                "and every value 'approve' or 'skip'")
    return data


def _row(finding: Finding, action: str, status: str, decision: str | None = None,
         placeholder: str | None = None,
         suggestion: Classification | None = None) -> dict[str, Any]:
    """A finding by location and rule; never its value."""
    row: dict[str, Any] = {
        "id": finding.id,
        "file": finding.file,
        "line": finding.line,
        "column": finding.column,
        "category": finding.category.value,
        "rule": finding.rule,
        "detector": finding.detector,
        "confidence": finding.confidence,
        "original_action": finding.action.value,
        "action": action,
        "status": status,
        "sensitive": finding.sensitive,
    }
    if decision:
        row["decision"] = decision
    if placeholder:
        row["placeholder"] = f"{{{{config.{placeholder}}}}}"
    if suggestion is not None:
        row["classification"] = {
            "label": suggestion.label.value,
            "replace": suggestion.replace,
            "config_key": suggestion.config_key,
        }
    return row


# --- output checks -------------------------------------------------------------------

def _shift(position: int, replacements: list[Replacement]) -> int:
    """Where *position* in the source lands in the output."""
    return position + sum(len(new) - (f.end - f.start)
                          for f, new in replacements if f.end <= position)


def _overlaps(spans: list[Span], start: int, end: int) -> bool:
    return any(start < e and s < end for s, e in spans)


def _value_copies(text: str, value: str, allowed: list[Span]) -> list[int]:
    """Starts of whole-word copies of *value* in *text* outside the *allowed* spans."""
    if not value:
        return []
    pattern = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(value)}(?![A-Za-z0-9_])")
    return [m.start() for m in pattern.finditer(text)
            if not _overlaps(allowed, m.start(), m.end())]


def _output_limits(texts: dict[str, str], limits: dict[str, int]) -> dict[str, int]:
    """The source's limits, raised to fit the output: a placeholder is often longer than
    the value it replaced, and a file must not escape the check by growing past them."""
    sizes = [len(text.encode("utf-8")) for text in texts.values()]
    return {
        "max_files": max(limits.get("max_files", MAX_FILES), len(sizes)),
        "max_file_bytes": max(limits.get("max_file_bytes", MAX_FILE_BYTES), max(sizes, default=0)),
        "max_total_bytes": max(limits.get("max_total_bytes", MAX_TOTAL_BYTES), sum(sizes)),
    }


def _write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _copy_inventory(root: Path, files, destination: Path, texts: dict[str, str]) -> None:
    """Write each inventoried file with its read, write and execute bits (never setuid,
    setgid or sticky, which a shared bundle must not carry)."""
    for source in files:
        parts = Path(source.path).parts
        target = destination.joinpath(*parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(texts[source.path], encoding="utf-8", newline="")
        mode = root.joinpath(*parts).lstat().st_mode
        if stat.S_ISLNK(mode):
            raise GeneralizeError(f"{source.path}: became a symlink while generalizing")
        os.chmod(target, stat.S_IMODE(mode) & 0o777)


def _copy_unchecked(root: Path, skipped: list[SkippedFile],
                    destination: Path) -> list[SkippedFile]:
    """Copy each skipped regular file unchanged; return the ones copied. A file reached
    through a link, or that is no longer a regular file, is left out."""
    copied = []
    for item in skipped:
        if item.reason not in COPIED_UNCHECKED:
            continue
        source = root.joinpath(*Path(item.path).parts)
        try:
            mode = source.lstat().st_mode
            if through_link(root, source) or not stat.S_ISREG(mode):
                continue
            data = source.read_bytes()
        except OSError:
            continue
        target = destination.joinpath(*Path(item.path).parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        os.chmod(target, stat.S_IMODE(mode) & 0o777)
        copied.append(item)
    return copied


# Text files that hold no one's setup, copied unchecked without making the run partial:
# notices and project prose by name (README, README.rst too), editor and git settings, and
# stylesheets and vector images by suffix. A template, script or patch can hold a setting.
_NOTICE_NAMES = frozenset({
    "license", "licence", "copying", "notice", "readme", "changelog", "changes", "history",
    "authors", "contributors", "codeowners",
})
_NOTICE_FILES = frozenset({
    ".gitignore", ".gitattributes", ".dockerignore", ".editorconfig", ".npmignore",
})
_NOTICE_SUFFIXES = frozenset({".svg", ".css", ".scss", ".sass", ".less", ".map", ".rst"})
MAX_NAMED_FILES = 10  # unchecked files named in a warning or message


def _may_hold_values(destination: Path, item: SkippedFile) -> bool:
    """Whether a file copied unchecked is text that could hold a value to replace: anything
    but binary data and licence notices. An image is not; a .bat, .html or .netrc is."""
    if item.reason is SkipReason.BINARY:
        return False
    path = PurePosixPath(item.path)
    if (path.name.casefold() in _NOTICE_FILES or path.stem.casefold() in _NOTICE_NAMES
            or path.suffix.casefold() in _NOTICE_SUFFIXES):
        return False
    if item.reason is not SkipReason.UNSUPPORTED:  # too large, or text not in UTF-8
        return True
    try:
        with destination.joinpath(*Path(item.path).parts).open("rb") as f:
            head = f.read(8192)
    except OSError:
        return True
    if b"\0" in head:
        return False
    try:
        head.decode("utf-8")
    except UnicodeDecodeError as e:  # binary, unless only a character cut at the end
        return e.start >= len(head) - 3
    return True


def _named(paths: list[str]) -> str:
    shown = ", ".join(paths[:MAX_NAMED_FILES])
    return shown + (f" and {len(paths) - MAX_NAMED_FILES} more" if len(paths) > MAX_NAMED_FILES
                    else "")


def _unchecked_warning(copied: list[SkippedFile]) -> str:
    reasons = Counter(item.reason.value for item in copied)
    return (f"{len(copied)} file(s) copied without being checked ("
            + ", ".join(f"{n} {r}" for r, n in sorted(reasons.items()))
            + f"): {_named([item.path for item in copied])}")


# --- the pipeline ------------------------------------------------------------------

def _generalize(source: Path, output: Path, classifier: Classifier | None,
                decisions_path: str | Path | None, limits: dict[str, int]) -> dict:
    resolved, output = _check_paths(source, output)
    inventory = load_inventory(resolved, **limits)
    # Refuse before detectors or staging: a skipped or missing entry point cannot yield a
    # usable skill, even when supporting files remain in the inventory.
    skipped_skill = next((item for item in inventory.skipped
                          if item.path.casefold() == "skill.md"), None)
    if skipped_skill is not None:
        raise GeneralizeError(
            f"SKILL.md was not included in the source inventory ({skipped_skill.reason.value}); "
            "no output was written")
    if not inventory.files:
        raise GeneralizeError("no readable supported source files to generalize; no output was written")
    # Only the top-level SKILL.md is the entry point; one in a subfolder is a supporting file,
    # and a standalone file must be SKILL.md itself.
    main_file = resolved.name if resolved.is_file() else SKILL_FILE
    if main_file.casefold() != SKILL_FILE.casefold() or not any(
            item.path.casefold() == SKILL_FILE.casefold() for item in inventory.files):
        raise GeneralizeError("no SKILL.md at the top of the skill; no output was written")

    findings: list[Finding] = []
    claimed: dict[str, list[Span]] = {}
    for item in inventory.files:
        found, claimed[item.path] = detect_file_with_claims(item)
        findings += found

    detectors, warnings, incomplete = ["regex"], [], False
    entries = extras.registered()
    deadline = time.monotonic() + extras.time_limit()
    for entry in entries:
        run = extras.run_extra(entry, inventory.files, claimed, deadline)
        findings += run.findings
        if run.files_scanned:
            detectors.append(run.name)
        if run.warning:
            warnings.append(run.warning)
            incomplete = True
    if inventory.skipped:
        reasons = Counter(s.reason.value for s in inventory.skipped)
        warnings.append("skipped files: " + ", ".join(f"{n} {r}" for r, n in sorted(reasons.items())))

    classification: dict = {"used": False}
    classified_labels: dict[str, Classification] = {}
    if classifier is not None:
        classified = classify(
            ScanResult(inventory.root, inventory.files, inventory.skipped, findings), classifier)
        classification = classified.summary()
        classified_labels = classified.labels
        if classified.error:
            warnings.append(classified.error)

    decisions = _read_decisions(decisions_path, findings)
    texts = {item.path: item.text for item in inventory.files}
    selected: list[Replacement] = [
        (f, texts[f.file][f.start:f.end]) for f in findings
        if f.action is Action.REPLACE or decisions.get(f.id) == "approve"]

    # Placeholders already in the source may be documentation or another tool's syntax:
    # they are left as they are and out of the schema, so personalize leaves them
    # unchanged too (design.md section 4), and new keys avoid them.
    existing_keys = {k for text in texts.values() for k in PLACEHOLDER_PATTERN.findall(text)}
    fields, keys = assign_config_fields(selected, reserved_names=existing_keys)
    schema, example = build_config_template(fields)

    replacements: dict[str, list[Replacement]] = {}
    for finding, _ in selected:
        replacements.setdefault(finding.file, []).append(
            (finding, f"{{{{config.{keys[finding.id]}}}}}"))
    transformed = {path: replace_spans(text, replacements.get(path, []))
                   for path, text in texts.items()}

    # Spans, in the output, of the findings left as they were: a residual there is known,
    # and a copy of an approved value there belongs to a finding the user skipped.
    retained: dict[str, list[Span]] = {}
    for f in findings:
        if f.id not in keys and f.action is not Action.KEEP:
            start = _shift(f.start, replacements.get(f.file, []))
            retained.setdefault(f.file, []).append((start, start + f.end - f.start))

    rows, unresolved = [], []
    for f in findings:
        decision = decisions.get(f.id)
        suggestion = classified_labels.get(f.id)
        if f.id in keys:
            row = _row(f, "replace", "replaced", decision, keys[f.id], suggestion)
        elif f.action is Action.KEEP:
            row = _row(f, "keep", "kept", suggestion=suggestion)
        elif decision == "skip":
            row = _row(f, "keep", "skipped", decision, suggestion=suggestion)
        else:
            row = _row(f, "review", "review", suggestion=suggestion)
            unresolved.append(row)
        rows.append(row)

    created = _create_parents(output.parent)
    stage: Path | None = None
    try:
        stage = _make_stage(output.parent, output.name)
        skill_dir = stage / TEMPLATE_DIR
        skill_dir.mkdir()
        _copy_inventory(inventory.root, inventory.files, skill_dir, transformed)
        # Rescan generated files before copying unchecked supporting files, so a skipped
        # supporting file cannot be pulled into the rescan by expanded output limits.
        residual = _rescan(skill_dir, transformed, limits)
        copied = _copy_unchecked(inventory.root, inventory.skipped, skill_dir)
        # Read now, while the files are in the staging folder.
        unchecked_text = [item.path for item in copied if _may_hold_values(skill_dir, item)]
        placeholders = {k for item in residual.files for k in PLACEHOLDER_PATTERN.findall(item.text)}
        if placeholders - set(fields) - existing_keys:
            raise GeneralizeError("output contains a placeholder without a config field")

        residual_rows, unexpected = [], 0
        for f in residual.findings:
            if f.action is Action.KEEP:
                residual_rows.append(_row(f, "keep", "kept"))
            elif _overlaps(retained.get(f.file, []), f.start, f.end):
                residual_rows.append(_row(f, "review", "expected_review"))
            else:
                residual_rows.append(_row(f, "review", "unexpected_residual"))
                unexpected += 1

        # Search what was written, not what was meant to be: an approved value must not
        # be left anywhere, including where no detector found it.
        written = {item.path: item.text for item in residual.files}
        remaining, seen = [], set()
        for f, value in selected:
            if (f.category, value) in seen:
                continue
            seen.add((f.category, value))
            for path, text in written.items():
                for start in _value_copies(text, value, retained.get(path, [])):
                    remaining.append({"id": f.id, "file": path, "category": f.category.value,
                                      "line": text.count("\n", 0, start) + 1})

        # Personalize fills files of any size; it only refuses a template over its file or
        # total limits.
        bundle = [p for p in skill_dir.rglob("*") if p.is_file()]
        over_bundle = (len(bundle) > MAX_FILES
                       or sum(p.stat().st_size for p in bundle) > MAX_TOTAL_BYTES)

        report = {
            "version": 1,
            "detectors": detectors,
            "scanned_files": [item.path for item in inventory.files],
            "skipped_files": [item.to_dict() for item in inventory.skipped],
            "copied_unchecked": [item.to_dict() for item in copied],
            "existing_placeholders": sorted(existing_keys),
            "findings": rows,
            "unresolved_review_findings": unresolved,
            "residual_findings": residual_rows,
            "approved_values_remaining": remaining,
            "classification": classification,
            "validation": {
                "all_placeholders_defined": True,
                "schema_and_example_match": set(example) == set(schema["properties"]),
                "example_values_blank": all(v == "" for v in example.values()),
                "approved_values_replaced": not remaining,
                "residual_detection_ran": True,
                "residual_count": len(residual.findings),
                "unexpected_residual_count": unexpected,
                "template_over_personalize_limits": over_bundle,
            },
        }
        _write_json(stage / SCHEMA_FILE, schema)
        _write_json(stage / EXAMPLE_FILE, example)
        _write_json(stage / REPORT_FILE, report)
        if output.exists():  # an empty directory, checked above
            output.rmdir()
        os.replace(stage, output)
        stage = None
    except BaseException:  # Ctrl-C too: leave nothing half written behind
        if stage is not None:
            shutil.rmtree(stage, ignore_errors=True)
        _remove_dirs(created)
        raise

    skipped = sum(1 for row in rows if row["status"] == "skipped")
    if copied:
        warnings.append(_unchecked_warning(copied))
    if existing_keys:
        warnings.append(f"{len(existing_keys)} placeholders already in the source were left as "
                        "they are and are not in the config schema")
    if over_bundle:
        warnings.append(f"the template is over personalize's limit of {MAX_FILES} files or "
                        f"{MAX_TOTAL_BYTES} bytes")
    if unresolved:
        warnings.append(f"{len(unresolved)} findings left for review are unchanged in the template")
    if unexpected:
        warnings.append(f"{unexpected} findings after generalization were not expected")
    if remaining:
        warnings.append(f"{len(remaining)} copies of approved values remain in the output")
    partial = bool(unresolved or unexpected or remaining or incomplete or over_bundle
                   or unchecked_text)

    result = {
        "status": "partial" if partial else "ok",
        "message": _message(partial, unresolved, incomplete,
                            over_bundle, unchecked_text),
        "detectors": detectors,
        "artifacts": [str(output / name)
                      for name in (TEMPLATE_DIR, SCHEMA_FILE, EXAMPLE_FILE, REPORT_FILE)],
        "counts": {
            "files_scanned": len(inventory.files),
            "files_skipped": len(inventory.skipped),
            "files_copied_unchecked": len(copied),
            "findings": len(findings),
            "by_action": dict(sorted(Counter(f.action.value for f in findings).items())),
            "by_category": dict(sorted(Counter(f.category.value for f in findings).items())),
            "by_detector": dict(sorted(Counter(f.detector for f in findings).items())),
            "placeholders": len(fields),
            "replacements": len(selected),
            "skipped_reviews": skipped,
            "unresolved_reviews": len(unresolved),
            "residual_findings": len(residual.findings),
            "unexpected_residual_findings": unexpected,
            "approved_values_remaining": len(remaining),
        },
        "classification": classification,
        "unresolved": unresolved,
        "warnings": warnings,
    }
    if not entries:
        result["note"] = ADDON_NOTE
    return result


def _rescan(skill_dir: Path, transformed: dict[str, str], limits: dict[str, int]) -> ScanResult:
    """Run the regex layer over the written skill; every written file must be scanned."""
    inventory = load_inventory(skill_dir, **_output_limits(transformed, limits))
    if {item.path for item in inventory.files} != set(transformed):
        raise GeneralizeError("output check did not scan every generated file")
    findings = [f for item in inventory.files for f in detect_file(item)]
    return ScanResult(inventory.root, inventory.files, inventory.skipped, findings)


def _message(partial: bool, unresolved: list, incomplete: bool,
             over_limits: bool, unchecked_text: Sequence[str] = ()) -> str:
    if not partial:
        return ("The skill was generalized: values were replaced with placeholders and "
                "nothing is left for review.")
    parts = ["The template was written, but it is not fully generalized."]
    if unresolved:
        parts.append(f"{len(unresolved)} findings left for review are still in it unchanged; "
                     "they are listed by file and line in unresolved and findings.json. Tell "
                     "the user, and do not say the skill was fully generalized. To replace "
                     "or keep them, the user decides each one and generalize is run again "
                     "with decisions_path (see the metaskill guide).")
    if unchecked_text:
        files = ("1 text file was" if len(unchecked_text) == 1
                 else f"{len(unchecked_text)} text files were")
        parts.append(f"{files} copied without being checked, so any secret or setting in "
                     f"them is still there: {_named(unchecked_text)}. "
                     "Tell the user to check them before sharing the template.")
    if over_limits:
        parts.append("Some of the output is over the limits personalize can fill; see warnings.")
    if incomplete:
        parts.append("An extra detector did not finish, so some files were not checked by it.")
    return " ".join(parts)
