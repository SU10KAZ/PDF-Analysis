"""FORK-L9-LEGACY-IMPORT stage 1: a read-only inventory of PDF-proverka's data (`R-159a`…`R-159g`).

It reads the old system's object tree and its global decision log and writes a manifest of what the
import would bring: one row per document version with its source PDF, one row per expert decision,
and a summary with the anomalies the owner approves before any load. It writes nothing anywhere
except ``--output``. It never touches the new system.

Sources and how they are read:

* ``objects/<object>/disciplines/<section>/documents/<code>/versions/vNNN`` — ordinary documents.
  The source PDF is the one ``01_input/input_manifest.json`` names with role ``pdf``; a version
  without one falls back to ``01_input/*.pdf`` and then to ``02_work/document.pdf``.
* ``objects/<object>/comparison/stage_N/documents/<code>/versions/vNNN`` — stage documents of the
  comparison objects. ``R-159g``: their PDFs enter as ordinary documents. ``assemblies`` are derived
  joins of several documents, not originals, and are skipped.
* Decisions come from two sources that disagree in size: each version's
  ``04_review/expert_review.json`` and the global ``knowledge_base/decisions_log.json`` (a partial
  projection). The inventory takes their union by (object, document, version, item) and records
  which source held each decision.
* A legacy ``item_id`` such as ``F-001`` is a display number. A re-run may have renumbered the
  findings, so the text found under that number in ``03_analysis/latest`` is compared with the
  decision log's own summary where both exist. A disagreement is reported, never resolved here.
* A decision is one event read from one record (``FORK-L9D``, ``R-159w``). The log stopped on
  2026-10-02 and the review files are the live state, so a key both hold is one of three things
  (:func:`relate`): the same event in both; the same finding decided again, where the later record
  is taken whole; or two decisions about two findings that met under one number, which become two
  rows. Nothing is mixed across two events.
* A log entry that names no version is attached to the document's current version. When that
  version holds another finding under the number, the entry belongs to the newest version that
  holds the log's own text under it (``matched_version``); only when none does is it a second
  decision on the current version.

Usage::

    python3 scripts/legacy_import/inventory.py \
        --objects-root /srv/auditmanager/data/projects_v2/objects \
        --decisions-log /home/coder/projects/PDF-proverka/knowledge_base/decisions_log.json \
        --output .local/legacy-import/inventory-YYYY-MM-DD [--verify-hashes]
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

REPOSITORY = Path(__file__).resolve().parents[2]
CONTRACT = REPOSITORY / "contracts/api/v1/openapi.json"


def contract_sections(contract: Path = CONTRACT) -> frozenset[str]:
    """The new system's section codes: the contract's ``ProjectSection`` enum."""
    schema = json.loads(contract.read_text(encoding="utf-8"))["components"]["schemas"]["ProjectSection"]
    return frozenset(schema["enum"])


SECTION_CODES = contract_sections()
#: Sections the new system does not have yet; `R-159e` adds ИРД as a storage-only section.
PENDING_SECTIONS = frozenset({"IRD"})
VERDICTS = frozenset({"accepted", "rejected"})


@dataclass
class VersionRow:
    kind: str  # "plain" or "comparison_source"
    object_folder: str
    object_id: str
    object_name: str
    section: str
    section_status: str  # "known", "pending" (R-159e) or "unknown"
    document_code: str
    version_id: str
    version_no: int | None
    label: str
    is_current: bool
    stage: str | None
    pdf_path: str | None
    pdf_bytes: int | None
    pdf_sha256: str | None
    sha256_source: str | None  # "manifest", "computed" or None
    anomalies: list[str] = field(default_factory=list)


@dataclass
class DecisionRow:
    object_folder: str
    object_id: str
    document_code: str
    version_id: str | None
    item_id: str
    item_type: str
    verdict: str
    reason: str
    reviewer: str
    decided_at: str
    sources: list[str]
    # "exact"; "assumed_current" (the log named no version: the document's current one); "matched_version" (the log named no
    # version and the current one holds another finding under the number: the newest version that holds the log's text);
    # "document_missing"; "object_missing"
    version_resolution: str
    text: str
    text_source: str  # "log", "latest", "none"
    text_check: str  # "same", "different", "only_one", "none"
    norm_refs: list[str]
    page: Any
    # FORK-L9C: what the loader needs beyond the inventory's first cut. The log's own values win; the latest analysis fills them
    # only where its text agrees with the log's or the log has none (`R-159i`), so a renumbered item lends nothing.
    severity: str = ""
    category: str = ""
    recommendation: str = ""
    section: str = ""  # the log's section, else the section of the document the decision belongs to
    # FORK-L9D: how the two sources of the key relate. "single" (one source), "one_event" (both record the same decision),
    # "re_decided" (the same finding decided again: the later record whole), "split_log" / "split_review" (two decisions about
    # two findings under one number: each record whole, the log's first).
    relation: str = "single"


def read_json(path: Path) -> Any:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def try_json(path: Path) -> Any:
    try:
        return read_json(path)
    except (OSError, ValueError):
        return None


def version_key(raw: str | None) -> str | None:
    """``v1``/``v001`` → ``v001``; anything else as is."""
    if not raw:
        return None
    match = re.fullmatch(r"v(\d+)", raw.strip())
    return f"v{int(match.group(1)):03d}" if match else raw


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def section_status(code: str) -> str:
    if code in SECTION_CODES:
        return "known"
    return "pending" if code in PENDING_SECTIONS else "unknown"


def source_pdf(version_dir: Path) -> tuple[Path | None, str | None, list[str]]:
    """The version's source PDF, its manifest sha256 if any, and how it was found."""
    notes: list[str] = []
    manifest = try_json(version_dir / "01_input" / "input_manifest.json")
    if isinstance(manifest, dict):
        for item in manifest.get("input_quad") or []:
            if item.get("role") == "pdf" and item.get("present") and item.get("legacy_name"):
                candidate = version_dir / "01_input" / item["legacy_name"]
                if candidate.is_file():
                    return candidate, item.get("sha256"), notes
                notes.append("manifest_pdf_missing")
    direct = sorted(p for p in (version_dir / "01_input").glob("*.pdf") if p.is_file())
    if len(direct) > 1:
        notes.append("several_input_pdfs")
    if direct:
        return direct[0], None, notes
    work = version_dir / "02_work" / "document.pdf"
    if work.is_file():
        notes.append("pdf_from_02_work")
        return work, None, notes
    notes.append("no_pdf")
    return None, None, notes


def iter_document_dirs(root: Path) -> Iterator[tuple[str, Path, str | None]]:
    """(kind, document directory, stage) for every document of every object."""
    for object_dir in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith("_")):
        for doc_dir in sorted(object_dir.glob("disciplines/*/documents/*")):
            if doc_dir.is_dir():
                yield "plain", doc_dir, None
        for stage_dir in sorted(object_dir.glob("comparison/stage_*")):
            for doc_dir in sorted(stage_dir.glob("documents/*")):
                if doc_dir.is_dir():
                    yield "comparison_source", doc_dir, stage_dir.name


def object_of(doc_dir: Path, root: Path) -> Path:
    return root / doc_dir.relative_to(root).parts[0]


def inventory_versions(root: Path, verify: bool) -> tuple[list[VersionRow], dict[str, dict[str, str]]]:
    rows: list[VersionRow] = []
    objects: dict[str, dict[str, str]] = {}
    for kind, doc_dir, stage in iter_document_dirs(root):
        object_dir = object_of(doc_dir, root)
        info = try_json(object_dir / "object.json") or {}
        object_id = str(info.get("object_id") or "")
        objects[object_dir.name] = {"object_id": object_id, "name": str(info.get("display_name") or object_dir.name)}
        document = try_json(doc_dir / "document.json") or {}
        code = str(document.get("document_code") or doc_dir.name)
        section = str(document.get("discipline") or (doc_dir.parent.parent.name if kind == "plain" else ""))
        current = (doc_dir / "current_version.txt").read_text(encoding="utf-8").strip() if (
            doc_dir / "current_version.txt").is_file() else str(document.get("current_version") or "")
        declared = {v.get("version_id"): v for v in document.get("versions") or [] if isinstance(v, dict)}
        doc_notes = [n for n, present in (
            ("document_json_missing", not document),
            ("rename_bak_present", any(doc_dir.glob("*.rename_bak"))),
        ) if present]
        for version_dir in sorted(p for p in (doc_dir / "versions").glob("v*") if p.is_dir()):
            meta = try_json(version_dir / "version.json") or declared.get(version_dir.name) or {}
            pdf, manifest_sha, notes = source_pdf(version_dir)
            sha, sha_source = (manifest_sha, "manifest") if manifest_sha else (None, None)
            if pdf is not None and (verify or sha is None):
                computed = sha256_of(pdf)
                if sha and computed != sha:
                    notes.append("manifest_sha_mismatch")
                sha, sha_source = computed, "computed"
            status = section_status(section)
            if status != "known":
                notes.append(f"section_{status}:{section}")
            rows.append(VersionRow(
                kind=kind, object_folder=object_dir.name, object_id=object_id,
                object_name=objects[object_dir.name]["name"], section=section, section_status=status,
                document_code=code, version_id=version_dir.name,
                version_no=meta.get("version_no") if isinstance(meta.get("version_no"), int) else None,
                label=str(meta.get("label") or ""), is_current=version_dir.name == current, stage=stage,
                pdf_path=str(pdf) if pdf else None, pdf_bytes=pdf.stat().st_size if pdf else None,
                pdf_sha256=sha, sha256_source=sha_source, anomalies=doc_notes + notes,
            ))
    first_by_sha: dict[str, str] = {}
    for row in rows:
        if row.pdf_sha256:
            where = f"{row.object_folder}/{row.document_code}/{row.version_id}"
            if row.pdf_sha256 in first_by_sha:
                row.anomalies.append(f"duplicate_pdf_of:{first_by_sha[row.pdf_sha256]}")
            else:
                first_by_sha[row.pdf_sha256] = where
    return rows, objects


def normalise(text: str) -> str:
    return re.sub(r"[\W_]+", " ", text.lower()).strip()


def same_text(a: str, b: str) -> bool:
    """A loose check: one normalised text starts the other, or their first 60 characters agree."""
    na, nb = normalise(a), normalise(b)
    if not na or not nb:
        return False
    return na.startswith(nb[:60]) or nb.startswith(na[:60]) or nb[:60] in na or na[:60] in nb


def latest_items(version_dir: Path) -> dict[str, dict[str, Any]]:
    items: dict[str, dict[str, Any]] = {}
    findings = try_json(version_dir / "03_analysis" / "latest" / "03_findings.json")
    for item in (findings or {}).get("findings") or [] if isinstance(findings, dict) else []:
        if isinstance(item, dict) and item.get("id"):
            items[str(item["id"])] = {
                "text": " ".join(str(item.get(k) or "") for k in ("problem", "description")).strip(),
                "norm_refs": [str(item["norm"])] if item.get("norm") else [], "page": item.get("page"),
                "severity": str(item.get("severity") or ""), "category": str(item.get("category") or ""),
                "recommendation": str(item.get("solution") or ""),
            }
    optimisation = try_json(version_dir / "03_analysis" / "latest" / "optimization.json")
    for item in (optimisation or {}).get("items") or [] if isinstance(optimisation, dict) else []:
        if isinstance(item, dict) and item.get("id"):
            text = " ".join(str(item.get(k) or "") for k in ("current", "proposed", "description", "title")).strip()
            items[str(item["id"])] = {"text": text, "norm_refs": [], "page": item.get("page"), "severity": "",
                                      "category": str(item.get("category") or ""),
                                      "recommendation": str(item.get("proposed") or "")}
    return items


#: A zone-less time of the old system is its server's local time, Moscow (measured 2026-11-27; no daylight saving since 2014).
LEGACY_ZONE = timezone(timedelta(hours=3))
#: Two records of one decision event carry the same verdict and times at most this far apart.
ONE_EVENT_SECONDS = 120


def legacy_time(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=LEGACY_ZONE)


def review_time(review: dict[str, Any]) -> datetime | None:
    return legacy_time(review.get("timestamp") or review.get("_reviewed_at"))


def review_is_later(review: dict[str, Any], log: dict[str, Any]) -> bool:
    """The review file is the live state and the log stopped on 2026-10-02, so an unknown time counts for the review."""
    review_at, log_at = review_time(review), legacy_time(log.get("expert_date"))
    return review_at is None or log_at is None or review_at >= log_at


def relate(review: dict[str, Any], log: dict[str, Any], latest: dict[str, Any]) -> str:
    """How a review item and a log entry of one key relate (`FORK-L9D`, `R-159w`).

    ``one_event``: the same verdict, and either the same finding or times within two minutes (a reworded text is still the decision
    the log recorded). ``re_decided``: the same finding, another verdict. ``split``: different finding texts and different events,
    so two decisions about two findings. A record that names no verdict relates as ``one_event``: the other one decides alone.
    """
    review_verdict, log_verdict = str(review.get("decision") or ""), str(log.get("expert_decision") or "")
    if review_verdict not in VERDICTS or log_verdict not in VERDICTS:
        return "one_event"
    log_text, latest_text = str(log.get("summary") or ""), str(latest.get("text") or "")
    drifted = bool(log_text and latest_text) and not same_text(log_text, latest_text)
    review_at, log_at = review_time(review), legacy_time(log.get("expert_date"))
    close = review_at is not None and log_at is not None and abs((review_at - log_at).total_seconds()) <= ONE_EVENT_SECONDS
    if drifted and not (review_verdict == log_verdict and close):
        return "split"
    return "one_event" if review_verdict == log_verdict else "re_decided"


def decision_row(where: dict[str, Any], log: dict[str, Any], review: dict[str, Any], resolution: str,
                 relation: str) -> DecisionRow | None:
    """One decision of one key from the records given; ``None`` when they name no verdict."""
    latest = where["latest"]
    log_text, latest_text = str(log.get("summary") or ""), str(latest.get("text") or "")
    if log_text and latest_text:
        check = "same" if same_text(log_text, latest_text) else "different"
    else:
        check = "only_one" if (log_text or latest_text) else "none"
    lend = latest if check != "different" else {}
    if relation == "re_decided:review":
        decided = {"verdict": review.get("decision"), "reason": review.get("rejection_reason") or review.get("reason"),
                   "reviewer": review.get("reviewer") or review.get("_reviewer_file"),
                   "decided_at": review.get("timestamp") or review.get("_reviewed_at")}
    elif relation == "re_decided:log":
        decided = {"verdict": log.get("expert_decision"), "reason": log.get("expert_reason"),
                   "reviewer": log.get("expert_reviewer"), "decided_at": log.get("expert_date")}
    else:
        decided = {"verdict": review.get("decision") or log.get("expert_decision"),
                   "reason": review.get("rejection_reason") or review.get("reason") or log.get("expert_reason"),
                   "reviewer": log.get("expert_reviewer") or review.get("reviewer") or review.get("_reviewer_file"),
                   "decided_at": log.get("expert_date") or review.get("timestamp") or review.get("_reviewed_at")}
    verdict = str(decided["verdict"] or "")
    if verdict not in VERDICTS:
        return None
    page = log.get("page") if log.get("page") not in (None, "") else lend.get("page")
    return DecisionRow(
        object_folder=where["folder"], object_id=where["object_id"], document_code=where["code"], version_id=where["version"],
        item_id=where["item_id"], item_type=str(log.get("item_type") or review.get("item_type") or ""), verdict=verdict,
        reason=str(decided["reason"] or ""), reviewer=str(decided["reviewer"] or ""), decided_at=str(decided["decided_at"] or ""),
        sources=sorted(name for name, record in (("log", log), ("review", review)) if record), version_resolution=resolution,
        text=log_text or latest_text, text_source="log" if log_text else ("latest" if latest_text else "none"),
        text_check=check, norm_refs=list(log.get("norm_refs") or lend.get("norm_refs") or []), page=page,
        severity=str(log.get("severity") or lend.get("severity") or ""),
        category=str(log.get("category") or lend.get("category") or ""),
        recommendation=str(lend.get("recommendation") or ""),
        section=str(log.get("section") or where["section"]),
        relation=relation.split(":")[0],
    )


def inventory_decisions(root: Path, log_path: Path, versions: list[VersionRow],
                        objects: dict[str, dict[str, str]]) -> tuple[list[DecisionRow], collections.Counter]:
    folder_by_id = {v["object_id"]: k for k, v in objects.items() if v["object_id"]}
    plain = {(r.object_folder, r.document_code): r for r in versions if r.kind == "plain" and r.is_current}
    plain_versions = {(r.object_folder, r.document_code, r.version_id) for r in versions if r.kind == "plain"}
    section_of = {(r.object_folder, r.document_code): r.section for r in versions if r.kind == "plain"}
    stats: collections.Counter = collections.Counter()
    merged: dict[tuple[str, str, str | None, str], dict[str, Any]] = {}

    for review_path in sorted(root.glob("*/disciplines/*/documents/*/versions/v*/04_review/expert_review.json")):
        parts = review_path.relative_to(root).parts
        # <object>/disciplines/<section>/documents/<code>/versions/<vNNN>/04_review/expert_review.json
        folder, code, version = parts[0], parts[4], parts[6]
        document = try_json(root.joinpath(*parts[:5], "document.json")) or {}
        code = str(document.get("document_code") or code)
        review = try_json(review_path)
        if not isinstance(review, dict):
            stats["review_file_unreadable"] += 1
            continue
        for item in review.get("decisions") or []:
            if not isinstance(item, dict) or not item.get("item_id"):
                continue
            key = (folder, code, version, str(item["item_id"]))
            merged.setdefault(key, {"sources": []})
            merged[key]["sources"].append("review")
            merged[key]["review"] = {**item, "_reviewer_file": review.get("reviewer") or "",
                                     "_reviewed_at": review.get("reviewed_at") or ""}

    latest_cache: dict[tuple[str, str, str], dict[str, dict[str, Any]]] = {}

    def latest_of(folder: str, code: str, version: str) -> dict[str, dict[str, Any]]:
        """The latest analysis of one version of one document, by item id."""
        cache_key = (folder, code, version)
        if cache_key not in latest_cache:
            doc_dirs = list(root.glob(f"{folder}/disciplines/*/documents/*/versions/{version}"))
            match = [d for d in doc_dirs if (try_json(d.parent.parent / "document.json") or {}).get(
                "document_code", d.parent.parent.name) == code]
            latest_cache[cache_key] = latest_items(match[0]) if match else {}
        return latest_cache[cache_key]

    # The versions of a document, newest first: where a log entry that names no version is looked for.
    versions_of: dict[tuple[str, str], list[str]] = collections.defaultdict(list)
    for row in sorted((r for r in versions if r.kind == "plain"), key=lambda r: (r.version_no or 0, r.version_id), reverse=True):
        versions_of[(row.object_folder, row.document_code)].append(row.version_id)

    entries = (read_json(log_path) or {}).get("entries") or []
    named: set[tuple[str, str, str | None, str]] = set()
    for entry in entries:
        folder = folder_by_id.get(str(entry.get("object_id") or "")) or f"?{entry.get('object_id')}"
        named.add((folder, str(entry.get("source_project") or ""), version_key(entry.get("current_version_id")),
                   str(entry.get("item_id") or "")))
    for entry in entries:
        folder = folder_by_id.get(str(entry.get("object_id") or ""))
        if folder is None:
            stats["log_object_unknown"] += 1
            folder = f"?{entry.get('object_id')}"
        code = str(entry.get("source_project") or "")
        item_id = str(entry.get("item_id") or "")
        version = version_key(entry.get("current_version_id"))
        resolution = "exact"
        if version is None:
            current = plain.get((folder, code))
            version, resolution = (current.version_id, "assumed_current") if current else (None, "document_missing")
            # The current version is an assumption. When its finding under this number is another finding, the entry belongs to the
            # version that holds the log's own text under the number (the newest such), not to the current one (`FORK-L9D`).
            log_text = str(entry.get("summary") or "")
            here = str(latest_of(folder, code, version).get(item_id, {}).get("text") or "") if current else ""
            if log_text and here and not same_text(log_text, here):
                for other in versions_of[(folder, code)]:
                    there = str(latest_of(folder, code, other).get(item_id, {}).get("text") or "")
                    if other != version and there and same_text(log_text, there) and (folder, code, other, item_id) not in named:
                        version, resolution = other, "matched_version"
                        break
        key = (folder, code, version, item_id)
        merged.setdefault(key, {"sources": []})
        merged[key]["sources"].append("log")
        merged[key]["log"] = entry
        merged[key]["resolution"] = resolution

    rows: list[DecisionRow] = []
    for (folder, code, version, item_id), found in merged.items():
        review, log = found.get("review") or {}, found.get("log") or {}
        resolution = found.get("resolution", "exact")
        if folder.startswith("?"):
            resolution = "object_missing"
        elif version is not None and (folder, code, version) not in plain_versions:
            resolution = "document_missing"
        latest: dict[str, Any] = {}
        if resolution in ("exact", "assumed_current", "matched_version") and version is not None:
            latest = latest_of(folder, code, version).get(item_id, {})
        where = {"folder": folder, "object_id": objects.get(folder, {}).get("object_id", folder.lstrip("?")), "code": code,
                 "version": version, "item_id": item_id, "section": section_of.get((folder, code)) or "", "latest": latest}
        relation = relate(review, log, latest) if review and log else "single"
        if relation == "split":
            # Two decisions about two findings met under one number (`R-159w`): each is read whole from its own record.
            pairs = [(log, {}, resolution, "split_log"), ({}, review, "exact", "split_review")]
            stats["split_into_two"] += 1
        elif relation == "re_decided":
            # The same finding decided again: the later record whole; the text stays the log's (`R-159i`).
            later = "review" if review_is_later(review, log) else "log"
            pairs = [(log, review, resolution, f"re_decided:{later}")]
            stats["superseded_in_source"] += 1
        else:
            pairs = [(log, review, resolution, relation)]
        for one_log, one_review, one_resolution, one_relation in pairs:
            row = decision_row(where, one_log, one_review, one_resolution, one_relation)
            if row is None:
                stats["no_verdict"] += 1
            else:
                rows.append(row)
    return rows, stats


def write_jsonl(path: Path, rows: Iterable[Any]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(asdict(row), ensure_ascii=False) + "\n")


def summarise(versions: list[VersionRow], decisions: list[DecisionRow], stats: collections.Counter) -> dict[str, Any]:
    per_object: dict[str, dict[str, Any]] = {}
    for row in versions:
        o = per_object.setdefault(row.object_folder, {
            "name": row.object_name, "documents": set(), "versions": 0, "versions_with_pdf": 0,
            "unique_pdf_bytes": 0, "comparison_versions": 0, "decisions": 0})
        o["documents"].add((row.kind, row.stage, row.document_code))
        o["versions"] += 1
        o["comparison_versions"] += row.kind == "comparison_source"
        if row.pdf_path:
            o["versions_with_pdf"] += 1
            if not any(a.startswith("duplicate_pdf_of:") for a in row.anomalies):
                o["unique_pdf_bytes"] += row.pdf_bytes or 0
    for d in decisions:
        if d.object_folder in per_object:
            per_object[d.object_folder]["decisions"] += 1
    for o in per_object.values():
        o["documents"] = len(o["documents"])
    anomalies = collections.Counter(a.split(":")[0] if not a.startswith("section_") else a
                                    for r in versions for a in r.anomalies)
    count = collections.Counter
    return {
        "objects": per_object,
        "totals": {
            "documents": sum(o["documents"] for o in per_object.values()),
            "versions": len(versions),
            "versions_with_pdf": sum(1 for r in versions if r.pdf_path),
            "unique_pdf_bytes": sum(o["unique_pdf_bytes"] for o in per_object.values()),
            "decisions": len(decisions),
        },
        "version_anomalies": dict(anomalies.most_common()),
        "decisions": {
            "by_verdict": dict(count(d.verdict for d in decisions)),
            "by_item_type": dict(count(d.item_type or "?" for d in decisions)),
            "by_sources": dict(count("+".join(d.sources) for d in decisions)),
            "by_version_resolution": dict(count(d.version_resolution for d in decisions)),
            "by_text_source": dict(count(d.text_source for d in decisions)),
            "by_text_check": dict(count(d.text_check for d in decisions)),
            "by_relation": dict(count(d.relation for d in decisions)),
            "reviewers": dict(count(d.reviewer or "(нет)" for d in decisions).most_common()),
            "by_month": dict(sorted(count(d.decided_at[:7] or "(нет)" for d in decisions).items())),
            "skipped": dict(stats),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--objects-root", type=Path, required=True)
    parser.add_argument("--decisions-log", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--verify-hashes", action="store_true", help="hash every PDF, even one the manifest names")
    args = parser.parse_args(argv)
    if not args.objects_root.is_dir():
        print(f"objects root is not a directory: {args.objects_root}", file=sys.stderr)
        return 2
    if not args.decisions_log.is_file():
        print(f"decision log is not a file: {args.decisions_log}", file=sys.stderr)
        return 2
    args.output.mkdir(parents=True, exist_ok=True)
    versions, objects = inventory_versions(args.objects_root, args.verify_hashes)
    decisions, stats = inventory_decisions(args.objects_root, args.decisions_log, versions, objects)
    write_jsonl(args.output / "versions.jsonl", versions)
    write_jsonl(args.output / "decisions.jsonl", decisions)
    summary = summarise(versions, decisions, stats)
    (args.output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary["totals"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
