#!/usr/bin/env python3
"""Read-only, standard-library checks for template-guided writing.

These checks verify recorded strings, references, coverage and hashes. They do
not establish truth, logical validity, semantic support, or user authorization.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile


SCOPE = "mechanical_only"
NOTICE = (
    "Only strings, identifiers, references, recorded metadata, coverage and hashes "
    "are checked. Human review is required for meaning, facts, logic, completeness "
    "of extraction, evidence support, concept identity and user authorization."
)
SHA256 = re.compile(r"^[0-9a-fA-F]{64}$")


class InputError(Exception):
    """A friendly, actionable error in inputs or report output."""


class Report:
    def __init__(self, command):
        self.data = {
            "schema_version": "1.0", "command": command, "scope": SCOPE,
            "semantic_review": "required", "notice": NOTICE,
            "position_convention": "Offsets are zero-based Unicode code points, end-exclusive; lines and columns are one-based.",
            "errors": [], "warnings": [], "notes": [],
        }
        self.inputs = set()

    def add(self, level, code, message, **details):
        self.data[level].append({"code": code, "message": message, **details})

    def error(self, code, message, **details):
        self.add("errors", code, message, **details)

    def warning(self, code, message, **details):
        self.add("warnings", code, message, **details)

    def note(self, code, message, **details):
        self.add("notes", code, message, **details)

    def protect(self, path):
        try:
            self.inputs.add(Path(path).resolve())
        except (OSError, ValueError, RuntimeError) as exc:
            raise InputError(f"Invalid input path {path!r}: {exc}") from None

    def finish(self, exit_code=None):
        if exit_code is None:
            exit_code = 1 if self.data["errors"] else 0
        self.data["summary"] = {
            "scope": SCOPE, "semantic_review": "required", "exit_code": exit_code,
            "errors": len(self.data["errors"]),
            "warnings": len(self.data["warnings"]),
            "result": "input_error" if exit_code == 2 else (
                "mechanical_findings" if self.data["errors"] else (
                    "no_mechanical_errors_with_warnings" if self.data["warnings"]
                    else "no_mechanical_errors"
                )
            ),
        }
        return exit_code


def obj(value, where):
    if not isinstance(value, dict):
        raise InputError(f"{where}: expected a JSON object")
    return value


def field(record, key, typ, where, nonempty=False):
    if key not in record:
        raise InputError(f"{where}: missing required field {key!r}")
    value = record[key]
    if not isinstance(value, typ) or (typ is int and isinstance(value, bool)):
        raise InputError(f"{where}.{key}: expected {typ.__name__}")
    if nonempty and (not value or (isinstance(value, str) and not value.strip())):
        raise InputError(f"{where}.{key}: must not be empty")
    return value


def strings(record, key, where, nonempty_items=True):
    values = field(record, key, list, where)
    if any(not isinstance(v, str) or (nonempty_items and not v.strip()) for v in values):
        raise InputError(f"{where}.{key}: expected an array of nonempty strings")
    return values


def choice(record, key, allowed, where):
    value = field(record, key, str, where)
    if value not in allowed:
        raise InputError(f"{where}.{key}: expected one of {', '.join(sorted(allowed))}")
    return value


def sha_value(value, where, nullable=False):
    if nullable and value is None:
        return None
    if not isinstance(value, str) or SHA256.fullmatch(value) is None:
        raise InputError(f"{where}: expected a 64-character SHA-256 hexadecimal string")
    return value.lower()


def schema(record, where):
    obj(record, where)
    if field(record, "schema_version", str, where) != "1.0":
        raise InputError(f"{where}.schema_version: only '1.0' is supported")


def read_bytes(path, report):
    report.protect(path)
    try:
        return Path(path).read_bytes()
    except (OSError, ValueError) as exc:
        raise InputError(f"Cannot read {path}: {getattr(exc, 'strerror', None) or str(exc)}") from None


def decode(data, path):
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputError(f"{path}: expected UTF-8 text (invalid bytes near offset {exc.start})") from None


def unique_json(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InputError(f"JSON contains duplicate object key {key!r}")
        result[key] = value
    return result


def invalid_constant(value):
    raise InputError(f"Nonstandard JSON number {value!r} is not supported")


def read_json(path, report):
    try:
        value = json.loads(
            decode(read_bytes(path, report), path), object_pairs_hook=unique_json,
            parse_constant=invalid_constant,
        )
    except json.JSONDecodeError as exc:
        raise InputError(f"{path}: invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}") from None
    except RecursionError:
        raise InputError(f"{path}: JSON nesting is too deep") from None
    return obj(value, str(path))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def blueprint_fingerprint(blueprint):
    payload = {key: value for key, value in blueprint.items() if key not in {"status", "confirmation"}}
    try:
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        return digest(encoded.encode("utf-8"))
    except (ValueError, UnicodeEncodeError, RecursionError) as exc:
        raise InputError(f"Blueprint cannot be canonicalized: {exc}") from None


def indexed(records, where, report):
    result = {}
    for i, record in enumerate(records):
        location = f"{where}[{i}]"
        obj(record, location)
        identifier = field(record, "id", str, location, nonempty=True)
        if identifier in result:
            report.error("duplicate_id", "Identifier occurs more than once.", location=location, id=identifier)
        else:
            result[identifier] = record
    return result


def manifest(path, report, relevant_role):
    data = read_json(path, report)
    schema(data, "sources")
    records = field(data, "sources", list, "sources")
    sources = indexed(records, "sources.sources", report)
    units = {}
    for source_id, source in sources.items():
        where = f"source[{source_id}]"
        role = choice(source, "role", {"reference", "material"}, where)
        source_path = field(source, "path", str, where, nonempty=True)
        if not Path(source_path).is_absolute():
            raise InputError(f"{where}.path: source paths must be absolute")
        report.protect(source_path)
        status = choice(source, "extraction_status", {"ok", "partial", "failed", "needs_ocr"}, where)
        if "sha256" not in source:
            raise InputError(f"{where}: missing required field 'sha256'")
        expected = sha_value(source["sha256"], f"{where}.sha256", nullable=status == "failed")
        source_warnings = strings(source, "warnings", where)
        source_units = indexed(field(source, "units", list, where), f"{where}.units", report)
        for unit_id, unit in source_units.items():
            unit_where = f"{where}.unit[{unit_id}]"
            choice(unit, "kind", {"paragraph", "heading", "table_cell", "list_item", "caption", "other"}, unit_where)
            field(unit, "anchor", str, unit_where, nonempty=True)
            field(unit, "text", str, unit_where)
            if unit_id in units:
                report.error("duplicate_source_unit_id", "Source unit identifiers must be globally unique.", source_id=source_id, source_unit_id=unit_id)
            else:
                units[unit_id] = (source_id, unit)
        source["_unit_index"] = source_units
        if role != relevant_role:
            continue
        for warning in source_warnings:
            report.warning("source_extraction_warning", warning, source_id=source_id)
        if status in {"failed", "needs_ocr"}:
            report.error("source_extraction_unavailable", "This source cannot receive a complete mechanical coverage assessment.", source_id=source_id, extraction_status=status)
        elif status == "partial":
            report.warning("source_extraction_partial", "Coverage can assess only the extracted text; the source is incomplete.", source_id=source_id)
        if not source_units and status == "ok":
            report.error("empty_extraction", "An 'ok' source has no extracted units.", source_id=source_id)
        if expected is None:
            report.error("source_hash_unavailable", "No source hash is available; source identity cannot be checked.", source_id=source_id)
        try:
            actual = digest(Path(source_path).read_bytes())
        except OSError as exc:
            report.warning("source_file_unreadable", "Local source bytes could not be checked.", source_id=source_id, path=source_path, reason=exc.strerror or str(exc))
        else:
            if expected is not None and actual != expected:
                report.error("source_file_hash_mismatch", "Local source bytes differ from the manifest hash.", source_id=source_id, path=source_path, expected=expected, actual=actual)
    return sources


def position(text, start, end):
    return {
        "start_offset": start, "end_offset": end,
        "line": text.count("\n", 0, start) + 1,
        "column": start - text.rfind("\n", 0, start),
        "end_line": text.count("\n", 0, end) + 1,
        "end_column": end - text.rfind("\n", 0, end),
    }


def occurrences(text, quote, prefix):
    found = []
    start = 0
    while True:
        start = text.find(quote, start)
        if start < 0:
            return found
        end = start + len(quote)
        left, right = prefix[start], prefix[end]
        if right > left:
            found.append((left, right, start, end))
        start += 1


def assign_occurrences(candidates):
    """Assign disjoint occurrences, with bounded backtracking for ambiguity."""
    ordered = sorted(candidates, key=lambda key: (len(candidates[key]), -(candidates[key][0][1] - candidates[key][0][0])))
    picked, used = {}, 0
    # Fast path handles ordinary sentence sequences and repeated sentences.
    for key in ordered:
        for candidate in candidates[key]:
            left, right, _, _ = candidate
            bits = ((1 << (right - left)) - 1) << left
            if not bits & used:
                picked[key] = candidate
                used |= bits
                break
    if len(picked) == len(ordered) or len(ordered) > 120:
        return picked, len(picked) != len(ordered) and len(ordered) > 120
    # Smaller ambiguous paragraphs are searched rather than assuming the first
    # appearance of a short quote is its intended occurrence.
    visits = 0
    solution = {}

    def search(index, occupied):
        nonlocal visits
        visits += 1
        if visits > 20000:
            return False
        if index == len(ordered):
            return True
        key = ordered[index]
        for candidate in candidates[key]:
            left, right, _, _ = candidate
            bits = ((1 << (right - left)) - 1) << left
            if not bits & occupied:
                solution[key] = candidate
                if search(index + 1, occupied | bits):
                    return True
                solution.pop(key, None)
        return False

    if search(0, 0):
        return solution, False
    return picked, visits > 20000


def coverage(text, quotes, report, location):
    """Quotes must be literal substrings; only coverage ignores whitespace."""
    prefix, offsets = [0], []
    for offset, char in enumerate(text):
        if not char.isspace():
            offsets.append(offset)
        prefix.append(len(offsets))
    candidates = {}
    for index, item in enumerate(quotes):
        matches = occurrences(text, item["quote"], prefix)
        if not matches:
            report.error("quote_not_found", "Quote is not an exact nonempty substring of the recorded text.", **location, quote_id=item["id"], quote=item["quote"])
        else:
            candidates[index] = matches
    chosen, limited = assign_occurrences(candidates)
    if limited:
        report.warning("coverage_assignment_limit", "Ambiguous quote placement exceeded the bounded search; review placement manually.", **location)
    used = [False] * len(offsets)
    placements = []
    for index, candidate in chosen.items():
        left, right, start, end = candidate
        used[left:right] = [True] * (right - left)
        placements.append({"quote_id": quotes[index]["id"], **position(text, start, end)})
    for index in candidates.keys() - chosen.keys():
        report.error("quote_occurrence_conflict", "No unused, nonoverlapping occurrence was assigned. Repeated text requires a separate occurrence for each quote.", **location, quote_id=quotes[index]["id"], quote=quotes[index]["quote"])
    uncovered = []
    i = 0
    while i < len(used):
        if used[i]:
            i += 1
            continue
        start = i
        while i < len(used) and not used[i]:
            i += 1
        raw_start, raw_end = offsets[start], offsets[i - 1] + 1
        uncovered.append({**position(text, raw_start, raw_end), "text": text[raw_start:raw_end]})
    if uncovered:
        report.error("uncovered_content", "Recorded non-whitespace content is not covered by quotes.", **location, spans=uncovered)
    return {
        **location, "state": "uncovered_content" if uncovered else "covered_recorded_text",
        "non_whitespace_chars": len(offsets), "covered_chars": sum(used),
        "uncovered_chars": len(offsets) - sum(used),
        "uncovered_spans": uncovered, "placements": sorted(placements, key=lambda v: v["start_offset"]),
    }


def check_membership(parents, child_key, children, owner_key, report, label):
    memberships = {key: [] for key in children}
    for parent_id, parent in parents.items():
        for child_id in strings(parent, child_key, f"{label}[{parent_id}]"):
            if child_id not in children:
                report.error("unknown_child_id", "Listed child identifier does not exist.", parent_id=parent_id, child_id=child_id)
            else:
                memberships[child_id].append(parent_id)
    for child_id, child in children.items():
        owner = field(child, owner_key, str, f"item[{child_id}]", nonempty=True)
        actual = memberships[child_id]
        if owner not in parents:
            report.error("unknown_parent_id", "Declared parent identifier does not exist.", child_id=child_id, parent_id=owner)
        if actual != [owner]:
            report.error("membership_mismatch", "Every child must occur exactly once under its declared parent.", child_id=child_id, declared_parent=owner, listed_under=actual)


def check_blueprint(args, report):
    blueprint = read_json(args.blueprint, report)
    schema(blueprint, "blueprint")
    field(blueprint, "template_id", str, "blueprint", nonempty=True)
    field(blueprint, "revision", int, "blueprint")
    status = choice(blueprint, "status", {"draft", "confirmed"}, "blueprint")
    for key in ("terms", "rules", "issues"):
        field(blueprint, key, list, "blueprint")
    if "confirmation" not in blueprint:
        raise InputError("blueprint: missing required field 'confirmation'")
    current_hash = blueprint_fingerprint(blueprint)
    report.data["blueprint_sha256"] = current_hash
    confirmation = blueprint["confirmation"]
    if status == "confirmed" and confirmation is None:
        report.error("missing_confirmation_record", "A confirmed blueprint requires a confirmation record.")
    if confirmation is not None:
        obj(confirmation, "blueprint.confirmation")
        choice(confirmation, "by", {"user"}, "blueprint.confirmation")
        field(confirmation, "evidence", str, "blueprint.confirmation", nonempty=True)
        expected = sha_value(confirmation.get("blueprint_sha256"), "blueprint.confirmation.blueprint_sha256")
        if expected != current_hash:
            report.error("confirmation_hash_mismatch", "The recorded confirmation refers to different blueprint content.", expected=expected, actual=current_hash)
        else:
            report.note("confirmation_metadata_consistent", "The recorded hash matches; this does not prove that the user gave permission.")
    if status == "draft":
        report.note("blueprint_draft", "The blueprint remains a draft; mechanical results do not confer approval.")
    sources = manifest(args.sources, report, "reference")
    selected = {}
    for i, item in enumerate(field(blueprint, "sources", list, "blueprint")):
        where = f"blueprint.sources[{i}]"
        obj(item, where)
        source_id = field(item, "source_id", str, where, nonempty=True)
        if source_id in selected:
            report.error("duplicate_blueprint_source", "Source is listed more than once.", source_id=source_id)
        selected[source_id] = item
        source = sources.get(source_id)
        if source is None:
            report.error("unknown_blueprint_source", "Blueprint source is absent from the manifest.", source_id=source_id)
            continue
        if source["role"] != "reference":
            report.error("wrong_blueprint_source_role", "Blueprint sources must have role 'reference'.", source_id=source_id)
        value = sha_value(item.get("sha256"), f"{where}.sha256", nullable=source["sha256"] is None)
        if value is None:
            report.error("blueprint_source_hash_unavailable", "Blueprint source identity has no hash to verify.", source_id=source_id)
        elif source["sha256"] is None or value != source["sha256"].lower():
            report.error("blueprint_source_hash_mismatch", "Blueprint and manifest source hashes differ.", source_id=source_id, blueprint_sha256=value, manifest_sha256=source["sha256"])
    sections = indexed(field(blueprint, "framework", list, "blueprint"), "blueprint.framework", report)
    paragraphs = indexed(field(blueprint, "paragraphs", list, "blueprint"), "blueprint.paragraphs", report)
    units = indexed(field(blueprint, "units", list, "blueprint"), "blueprint.units", report)
    seen = set()
    for category in (sections, paragraphs, units):
        for identifier in category:
            if identifier in seen:
                report.error("duplicate_blueprint_id", "Blueprint identifiers must be unique across sections, paragraphs and units.", id=identifier)
            seen.add(identifier)
    for section_id, section in sections.items():
        for key in ("title", "purpose"):
            field(section, key, str, f"section[{section_id}]", nonempty=True)
    for paragraph_id, paragraph in paragraphs.items():
        for key in ("purpose", "progression"):
            field(paragraph, key, str, f"paragraph[{paragraph_id}]", nonempty=True)
    check_membership(sections, "paragraph_ids", paragraphs, "section_id", report, "section")
    check_membership(paragraphs, "unit_ids", units, "paragraph_id", report, "paragraph")
    quotes = {}
    for unit_id, unit in units.items():
        where = f"blueprint.unit[{unit_id}]"
        for key in ("quote", "function", "relation", "new_information"):
            field(unit, key, str, where, nonempty=True)
        choice(unit, "carryover", {"structure", "literal", "example_only", "adaptable_phrase"}, where)
        confidence = choice(unit, "confidence", {"high", "medium", "low"}, where)
        alternatives = field(unit, "alternatives", list, where)
        if confidence == "low" and not any(
            (isinstance(v, str) and v.strip()) or (isinstance(v, dict) and any(isinstance(x, str) and x.strip() for x in v.values()))
            for v in alternatives
        ):
            report.error("unexplained_low_confidence", "Low confidence requires a written alternative interpretation or explanation.", unit_id=unit_id)
        for target in strings(unit, "connects_to", where):
            if target not in units:
                report.error("unknown_connection", "Connected blueprint unit does not exist.", unit_id=unit_id, connects_to=target)
        source_id = field(unit, "source_id", str, where, nonempty=True)
        source_unit_id = field(unit, "source_unit_id", str, where, nonempty=True)
        if source_id not in selected:
            report.error("unlisted_blueprint_source", "Unit refers to a source missing from blueprint.sources.", unit_id=unit_id, source_id=source_id)
        source = sources.get(source_id)
        if source is None or source_unit_id not in source["_unit_index"]:
            report.error("unknown_source_unit", "Referenced source or source unit does not exist.", unit_id=unit_id, source_id=source_id, source_unit_id=source_unit_id)
        else:
            if source["role"] != "reference":
                report.error("wrong_unit_source_role", "Blueprint units must refer to reference text.", unit_id=unit_id, source_id=source_id)
            quotes.setdefault((source_id, source_unit_id), []).append(unit)
    excluded = {}
    for i, item in enumerate(field(blueprint, "excluded_units", list, "blueprint")):
        where = f"blueprint.excluded_units[{i}]"
        obj(item, where)
        source_id = field(item, "source_id", str, where, nonempty=True)
        source_unit_id = field(item, "source_unit_id", str, where, nonempty=True)
        reason = field(item, "reason", str, where, nonempty=True)
        key = (source_id, source_unit_id)
        source = sources.get(source_id)
        if key in excluded:
            report.error("duplicate_exclusion", "Source unit is excluded more than once.", source_id=source_id, source_unit_id=source_unit_id)
        excluded[key] = reason
        if source is None or source_unit_id not in source["_unit_index"]:
            report.error("unknown_excluded_unit", "Excluded source unit does not exist.", source_id=source_id, source_unit_id=source_unit_id)
        elif source["role"] != "reference":
            report.error("wrong_exclusion_source_role", "Only reference units can be excluded from a blueprint.", source_id=source_id, source_unit_id=source_unit_id)
    report.data["coverage"] = []
    for source_id, source in sources.items():
        if source["role"] != "reference":
            continue
        if source_id not in selected:
            report.warning("reference_not_selected", "This manifest reference is not listed in blueprint.sources; its text is still reported for coverage.", source_id=source_id)
        for source_unit_id, original in source["_unit_index"].items():
            key = (source_id, source_unit_id)
            location = {"source_id": source_id, "source_unit_id": source_unit_id, "anchor": original["anchor"]}
            if key in excluded:
                report.warning("explicitly_excluded_content", "Excluded content remains outside sentence coverage and requires human review.", **location, reason=excluded[key], text=original["text"])
                if key in quotes:
                    report.error("excluded_and_quoted", "A source unit cannot be both excluded and assigned to blueprint quotes.", **location)
                report.data["coverage"].append({**location, "state": "excluded_content", "non_whitespace_chars": sum(not c.isspace() for c in original["text"]), "covered_chars": 0, "excluded_text": original["text"], "reason": excluded[key]})
            else:
                item = coverage(original["text"], quotes.get(key, []), report, location)
                item["extraction_status"] = source["extraction_status"]
                if source["extraction_status"] != "ok":
                    item["state"] = "incomplete_extraction"
                report.data["coverage"].append(item)
    for issue in blueprint["issues"]:
        report.warning("recorded_blueprint_issue", "An explicitly recorded blueprint issue requires human review.", issue=issue)


def escaped(text, index):
    count = 0
    while index > 0 and text[index - 1] == "\\":
        index -= 1
        count += 1
    return count % 2 == 1


def markdown_skips(text):
    """Mask code and link destinations while preserving original positions."""
    mask = bytearray(len(text))
    regions = []

    def mark(start, end, kind, reason):
        if end > start:
            mask[start:end] = b"\x01" * (end - start)
            regions.append({"kind": kind, "reason": reason, **position(text, start, end)})

    fence = None
    offset = 0
    for line in text.splitlines(keepends=True):
        if fence is None:
            match = re.match(r"^ {0,3}(`{3,}|~{3,})(.*?)(?:\r?\n)?$", line)
            if match and not (match[1][0] == "`" and "`" in match[2]):
                fence = (match[1][0], len(match[1]), offset)
        elif re.match(r"^ {0,3}" + re.escape(fence[0]) + "{" + str(fence[1]) + r",}[ \t]*(?:\r?\n)?$", line):
            mark(fence[2], offset + len(line), "fenced_code", "Markdown fenced code is excluded.")
            fence = None
        offset += len(line)
    if fence is not None:
        mark(fence[2], len(text), "unclosed_fenced_code", "An unclosed Markdown fence excludes text through end of file; inspect the fence.")
    runs = list(re.finditer(r"`+", text))
    i = 0
    while i < len(runs):
        opener = runs[i]
        if mask[opener.start()] or escaped(text, opener.start()):
            i += 1
            continue
        found = None
        for j in range(i + 1, len(runs)):
            closer = runs[j]
            if not mask[closer.start()] and len(opener[0]) == len(closer[0]):
                found = j
                break
        if found is None:
            i += 1
        else:
            mark(opener.start(), runs[found].end(), "inline_code", "Markdown inline code is excluded.")
            i = found + 1

    def destination(start, end_limit):
        while start < end_limit and text[start].isspace():
            start += 1
        if start >= end_limit:
            return
        if text[start] == "<":
            end = start + 1
            while end < end_limit and (text[end] != ">" or escaped(text, end)):
                end += 1
            if end < end_limit:
                mark(start, end + 1, "link_url", "Link destinations are excluded; display text is checked.")
            return
        end, depth = start, 0
        while end < end_limit:
            char = text[end]
            if not escaped(text, end):
                if char.isspace() or (char == ")" and depth == 0):
                    break
                if char == "(":
                    depth += 1
                elif char == ")":
                    depth -= 1
            end += 1
        if end > start:
            mark(start, end, "link_url", "Link destinations are excluded; display text is checked.")

    for match in re.finditer(r"\]\(", text):
        if not mask[match.start()] and not escaped(text, match.start()):
            destination(match.end(), len(text))
    for match in re.finditer(r"(?m)^ {0,3}\[[^\]\n]+\]:[ \t]*", text):
        if not mask[match.start()]:
            end = text.find("\n", match.end())
            destination(match.end(), len(text) if end < 0 else end)
    for match in re.finditer(r"<(?:(?:[A-Za-z][A-Za-z0-9+.-]*:)[^<>\s]*|[^<>\s@]+@[^<>\s@]+)>", text):
        if not any(mask[match.start():match.end()]):
            mark(match.start(), match.end(), "autolink_url", "Autolink URLs and email addresses are excluded.")
    for match in re.finditer(r"(?:https?://|ftp://|mailto:|www\.)[^\s<>]+", text, re.IGNORECASE):
        if not any(mask[match.start():match.end()]):
            mark(match.start(), match.end(), "bare_url", "Bare URL text is excluded.")
    return mask, regions


def check_terms(args, report):
    draft = decode(read_bytes(args.draft, report), args.draft)
    glossary = read_json(args.glossary, report)
    schema(glossary, "glossary")
    field(glossary, "project_id", str, "glossary", nonempty=True)
    terms = indexed(field(glossary, "terms", list, "glossary"), "glossary.terms", report)
    mask, regions = markdown_skips(draft)
    report.data["skip_rules"] = {
        "markdown": ["fenced code", "inline code", "inline/reference link destinations", "autolink URLs", "bare http(s)/ftp/mailto/www URLs"],
        "link_display_text": "checked", "exception_context": "original physical line",
        "exception_matching": "case-sensitive literal contains; no inferred exceptions",
        "word_boundaries": "ASCII English letters, digits and underscore",
        "exceptions": [],
    }
    report.data["skipped_regions"] = regions
    report.data["skipped_occurrences"] = []
    report.note("term_check_limit", "Only declared forbidden_forms are detected. Absence of a finding does not establish that terms describe the same concept.")
    for region in regions:
        if region["kind"] == "unclosed_fenced_code":
            report.warning("unclosed_markdown_fence", region["reason"], **{k: v for k, v in region.items() if k not in {"reason", "kind"}})
    for term_id, term in terms.items():
        where = f"glossary.term[{term_id}]"
        preferred = field(term, "preferred", str, where, nonempty=True)
        field(term, "definition", str, where, nonempty=True)
        aliases = strings(term, "allowed_aliases", where)
        forms = strings(term, "forbidden_forms", where)
        sensitive = field(term, "case_sensitive", bool, where)
        mode = choice(term, "match", {"literal", "word"}, where)
        exceptions = field(term, "exceptions", list, where)
        for i, exception in enumerate(exceptions):
            obj(exception, f"{where}.exceptions[{i}]")
            contains = field(exception, "contains", str, f"{where}.exceptions[{i}]", nonempty=True)
            reason = field(exception, "reason", str, f"{where}.exceptions[{i}]", nonempty=True)
            report.data["skip_rules"]["exceptions"].append({"term_id": term_id, "contains": contains, "reason": reason})
        normalize = (lambda s: s) if sensitive else (lambda s: s.casefold())
        accepted = {normalize(v) for v in [preferred, *aliases]}
        for form in dict.fromkeys(forms):
            if normalize(form) in accepted:
                report.error("contradictory_term_rule", "A forbidden form is also a preferred or allowed form.", term_id=term_id, forbidden_form=form)
            pattern = re.escape(form)
            if mode == "word":
                pattern = r"(?<![A-Za-z0-9_])" + pattern + r"(?![A-Za-z0-9_])"
            for match in re.finditer(pattern, draft, 0 if sensitive else re.IGNORECASE):
                location = position(draft, match.start(), match.end())
                item = {"term_id": term_id, "forbidden_form": form, "text": match[0], "preferred": preferred, **location}
                if any(mask[match.start():match.end()]):
                    item["reasons"] = sorted({r["kind"] for r in regions if r["start_offset"] < match.end() and r["end_offset"] > match.start()})
                    report.data["skipped_occurrences"].append(item)
                    continue
                left = draft.rfind("\n", 0, match.start()) + 1
                right = draft.find("\n", match.start())
                context = draft[left:len(draft) if right < 0 else right]
                applied = [exception for exception in exceptions if exception["contains"] in context]
                if applied:
                    report.data["skipped_occurrences"].append({**item, "reasons": ["explicit_context_exception"], "context": context, "exceptions": applied})
                else:
                    report.error("forbidden_term_form", "A declared forbidden term form occurs in checked prose.", **item, context=context)


def check_evidence(args, report):
    mapping = read_json(args.map, report)
    schema(mapping, "evidence_map")
    expected = sha_value(mapping.get("draft_sha256"), "evidence_map.draft_sha256")
    data = read_bytes(args.draft, report)
    draft = decode(data, args.draft)
    actual = digest(data)
    report.data["draft_sha256"] = actual
    if expected != actual:
        report.error("draft_hash_mismatch", "The evidence map refers to different draft bytes.", expected=expected, actual=actual)
    sources = manifest(args.materials, report, "material")
    claims = indexed(field(mapping, "claims", list, "evidence_map"), "evidence_map.claims", report)
    for claim_id, claim in claims.items():
        where = f"claim[{claim_id}]"
        field(claim, "quote", str, where, nonempty=True)
        kind = choice(claim, "kind", {"fact", "inference", "transition", "structural", "gap"}, where)
        refs = field(claim, "source_refs", list, where)
        rationale = field(claim, "rationale", str, where)
        status = choice(claim, "status", {"supported", "pending", "conflict", "not_applicable"}, where)
        if status in {"pending", "conflict"}:
            report.error("claim_requires_human_resolution", "Claim is explicitly pending or conflicting; it cannot be silently accepted.", claim_id=claim_id, status=status, quote=claim["quote"])
        if kind == "fact" and status == "supported" and not refs:
            report.error("supported_fact_without_source", "A supported fact requires at least one material reference.", claim_id=claim_id)
        if kind in {"fact", "inference"} and status == "not_applicable":
            report.error("substantive_claim_not_applicable", "A fact or inference cannot bypass evidence checks with not_applicable.", claim_id=claim_id)
        if kind == "inference" and (not refs or not rationale.strip()):
            report.error("inference_missing_basis", "An inference requires material references and a written rationale.", claim_id=claim_id)
        if kind == "gap":
            report.warning("gap_claim_recorded", "A draft gap is explicitly marked and still requires human review.", claim_id=claim_id, quote=claim["quote"])
        for i, ref in enumerate(refs):
            ref_where = f"{where}.source_refs[{i}]"
            obj(ref, ref_where)
            source_id = field(ref, "source_id", str, ref_where, nonempty=True)
            source_unit_id = field(ref, "source_unit_id", str, ref_where, nonempty=True)
            quote = field(ref, "quote", str, ref_where, nonempty=True)
            source = sources.get(source_id)
            location = {"claim_id": claim_id, "source_id": source_id, "source_unit_id": source_unit_id}
            if source is None or source_unit_id not in source["_unit_index"]:
                report.error("unknown_material_unit", "Material source or unit does not exist.", **location)
                continue
            original = source["_unit_index"][source_unit_id]
            if source["role"] != "material":
                report.error("non_material_evidence", "Evidence must come from role 'material', not reference/template text.", **location)
            if quote not in original["text"]:
                report.error("material_quote_not_found", "Quoted evidence is not an exact substring of the material unit.", **location, anchor=original["anchor"], quote=quote)
    gaps = field(mapping, "gaps", list, "evidence_map")
    for i, gap in enumerate(gaps):
        report.warning("recorded_evidence_gap", "An explicit evidence gap remains for human review.", gap_index=i, gap=gap)
    report.data["coverage"] = coverage(draft, list(claims.values()), report, {"draft": str(Path(args.draft).resolve())})
    report.note("evidence_check_limit", "Exact material quotes and full recorded-text coverage do not establish semantic support or truth. Coverage includes raw Markdown punctuation and headings.")


def fingerprint(args, report):
    blueprint = read_json(args.blueprint, report)
    schema(blueprint, "blueprint")
    report.data["blueprint_sha256"] = blueprint_fingerprint(blueprint)
    report.data["canonicalization"] = {
        "excluded_top_level_keys": ["status", "confirmation"],
        "encoding": "UTF-8 without BOM", "ensure_ascii": False,
        "sort_keys": True, "separators": [",", ":"],
        "unicode_normalization": "none", "trailing_newline": False,
    }
    report.note("fingerprint_only", "Fingerprinting does not validate the blueprint or prove user confirmation.")


def write_report(path, text, overwrite, report):
    output = Path(path)
    resolved = output.resolve()
    for source in report.inputs:
        same = resolved == source
        if not same:
            try:
                same = output.exists() and source.exists() and os.path.samefile(output, source)
            except OSError:
                pass
        if same:
            raise InputError(f"Refusing to replace an input file with a report: {path}")
    try:
        if not overwrite:
            with output.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(text)
        else:
            # Replace the report atomically; never truncate a linked input file.
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", prefix=".writing-check-", dir=output.parent, delete=False) as stream:
                    temporary = stream.name
                    stream.write(text)
                os.replace(temporary, output)
            finally:
                if temporary is not None and os.path.exists(temporary):
                    os.unlink(temporary)
    except FileExistsError:
        raise InputError(f"Report already exists: {path}. Choose a new path or explicitly use --overwrite.") from None
    except OSError as exc:
        raise InputError(f"Cannot write report {path}: {exc.strerror or str(exc)}") from None


def parser():
    cli = argparse.ArgumentParser(
        description="Read-only mechanical checks for template-guided writing. All results require semantic review.",
        epilog="Exit codes: 0 = no mechanical errors (warnings may remain); 1 = validation errors; 2 = invalid input/output. No command edits the draft or sources.",
    )
    sub = cli.add_subparsers(dest="command", required=True)
    definitions = [
        ("blueprint", check_blueprint, "Check IDs, hierarchy, literal quotes, occurrence coverage, source hashes and confirmation metadata.", [("--blueprint", "Blueprint JSON"), ("--sources", "Source-manifest JSON")]),
        ("terms", check_terms, "Locate declared forbidden forms outside code/link URLs; never rewrite prose. Explicit exceptions use the original physical line.", [("--draft", "UTF-8 Markdown draft"), ("--glossary", "Project glossary JSON")]),
        ("evidence", check_evidence, "Check draft hash, material-only references, literal quotes and all raw Markdown non-whitespace coverage; do not infer semantic support.", [("--map", "Evidence-map JSON"), ("--materials", "Source-manifest JSON"), ("--draft", "UTF-8 Markdown draft")]),
        ("fingerprint", fingerprint, "Hash canonical JSON excluding only top-level status and confirmation. Does not validate content or establish permission.", [("--blueprint", "Blueprint JSON")]),
    ]
    for name, handler, description, inputs in definitions:
        command = sub.add_parser(name, help=description, description=description)
        for flag, help_text in inputs:
            command.add_argument(flag, required=True, metavar="FILE", help=help_text)
        command.add_argument("--out", metavar="REPORT.json", help="Also save the JSON report; existing files are protected by default.")
        command.add_argument("--overwrite", action="store_true", help="Explicitly replace an existing report (input files remain protected).")
        command.set_defaults(handler=handler)
    return cli


def main(argv=None):
    args = parser().parse_args(argv)
    report = Report(args.command)
    try:
        # Protect every named input before parsing any of them. A malformed
        # first input must not let --out replace a later, unread input.
        for name in ("blueprint", "sources", "draft", "glossary", "map", "materials"):
            if hasattr(args, name):
                report.protect(getattr(args, name))
        if args.overwrite and not args.out:
            raise InputError("--overwrite requires --out")
        args.handler(args, report)
        exit_code = report.finish()
    except InputError as exc:
        report.error("input_error", str(exc))
        exit_code = report.finish(2)
    rendered = json.dumps(report.data, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        try:
            write_report(args.out, rendered, args.overwrite, report)
        except InputError as exc:
            report.error("report_output_error", str(exc))
            exit_code = report.finish(2)
            rendered = json.dumps(report.data, ensure_ascii=False, indent=2) + "\n"
    try:
        sys.stdout.write(rendered)
    except BrokenPipeError:
        return exit_code
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
