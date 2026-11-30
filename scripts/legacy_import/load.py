"""FORK-L9C: load one PDF-proverka object into the fork (`R-159a`…`R-159o`, `docs/program/tasks/FORK-L9C-LEGACY-LOADER.md`).

The plan comes from the read-only inventory (:mod:`inventory`, stage 1). The load goes only through the product's own paths:

* the object becomes an «Объект» through ``IngestService.create_project_under_key``;
* each loadable version is uploaded as the portal bundle it already is on disk (``<stem>.pdf``, ``<stem>_blocks.json``,
  ``<stem>_results.md`` and the optional ``_results.html`` / ``_stamp_audit.json``). The first version goes through
  ``upload_bundle`` with the document's section, and the later ones through ``upload_next_version``;
* every decision of the object goes through ``decision_memory.public.import_legacy_case``, authored by the service account
  «Импорт из старой системы» (`R-159d`). That account is created by the product's own registration and approval when absent.

Nothing is written by SQL or to the bucket directly, and nothing is ever deleted. Every key is derived from the legacy key:
a hash of the old object id, kind, stage, document code and version id, never from a path or a display name. A repeat of an
unchanged object changes nothing: the commands replay, and ``import_legacy_case`` returns the existing case.

PDF-proverka is still in use, so a repeat may meet what it changed (`FORK-L9D`, `R-159v`, `R-159w`):

* a decision made since comes over as a new case, and a later version of a document as the next version;
* a decision of the same finding that changed (verdict, reason, reviewer or time) is appended to its case and becomes current
  (``revised``);
* another finding under an already loaded number is a case of its own, under the key «number ~ hash of the finding's text»
  (``separate_finding``). The inventory's two rows of a drifted number load this way: the log's decision first, then the review's.

Not loaded as documents (their decisions still enter memory, with no document):

* versions without a PDF (`R-159h`);
* versions whose recognition is in the old format (`R-159o`: 104 versions of 214);
* a PDF already loaded into the same object (`R-159k`).

Decisions without any finding text are skipped and counted. A run is a dry run (the plan) unless ``--apply``. ``--apply`` needs
``--rehearsal`` (a loopback database whose name ends in ``_rehearsal``) or ``--copy-record`` (the one-off copy of `R-88`/`R-110`
taken for this load).

Usage::

    PYTHONPATH=src .venv/bin/python scripts/legacy_import/load.py --object 213_Mosfilmovskaya_31A_KingSons \\
        --objects-root /srv/auditmanager/data/projects_v2/objects \\
        --decisions-log /home/coder/projects/PDF-proverka/knowledge_base/decisions_log.json \\
        [--apply (--rehearsal | --copy-record PATH) --admin-login LOGIN]

``DATABASE_URL`` and ``S3_ENDPOINT_URL``, ``S3_REGION``, ``S3_ACCESS_KEY_ID``, ``S3_SECRET_ACCESS_KEY`` and ``S3_BUCKET`` come
from the environment, as for the stack.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import secrets
import sys
import tempfile
import zipfile
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import inventory as inv  # noqa: E402  (the sibling stage-1 module, read-only)

KEY_SCHEME = "pdfp1"
SERVICE_LOGIN = "legacy-import@pdf-proverka.ru"
SERVICE_LAST_NAME = "Импорт"
SERVICE_FIRST_NAME = "Из старой системы"
SERVICE_ROLES = frozenset({"viewer"})
REQUIRED_SUFFIXES = ("_blocks.json", "_results.md")
OPTIONAL_SUFFIXES = ("_results.html", "_stamp_audit.json")
OLD_FORMAT_SUFFIXES = ("_result.json", "_document.md", "_ocr.html")
TEXT_LIMIT = 4000
#: The old system wrote some times with ``datetime.now().isoformat()`` (no zone) on its server, whose zone is Moscow
#: (measured 2026-11-27: ``date +%Z`` is MSK, ``/etc/timezone`` is Europe/Moscow). A zone-less time is read in that zone.
LEGACY_SERVER_ZONE = ZoneInfo("Europe/Moscow")
STAGE_TITLES = {"stage_1": "стадия 1", "stage_2": "стадия 2"}
SEVERITY_WORDS = frozenset({
    "КРИТИЧЕСКОЕ", "ЭКОНОМИЧЕСКОЕ", "ЭКСПЛУАТАЦИОННОЕ", "РЕКОМЕНДАТЕЛЬНОЕ", "РЕКОMENДАТЕЛЬНОЕ",
    "ПРОВЕРИТЬ ПО СМЕЖНЫМ", "ПРОВЕРИТЬ_ПО_СМЕЖНЫМ",
})


#: Latin letters typed inside the old system's Cyrillic severity words (measured: «РЕКОMENДАТЕЛЬНОЕ», «РЕКОMENDАТЕЛЬНОЕ»).
_CYRILLIC_FOR_LATIN = str.maketrans("ABCDEHKMNOPTX", "АВСДЕНКМНОРТХ")


def normalise_severity(word: str) -> str:
    """The old severity word with its Latin look-alike letters made Cyrillic; an unknown word stays as it is."""
    fixed = word.strip().translate(_CYRILLIC_FOR_LATIN)
    return fixed if fixed in SEVERITY_WORDS else word


class LoadRefused(Exception):
    """A precondition of ``--apply`` is not met; nothing was written."""


def derive_key(kind: str, *parts: str | None) -> str:
    """A command key from the legacy key: ASCII, at most 128 characters, equal for equal parts and different otherwise."""
    body = json.dumps([KEY_SCHEME, kind, *parts], ensure_ascii=False, separators=(",", ":"))
    return f"{KEY_SCHEME}:{kind}:{hashlib.sha256(body.encode('utf-8')).hexdigest()[:48]}"


#: ``decision_memory_legacy_origin.legacy_item_id`` holds at most this many characters.
ITEM_ID_LIMIT = 64


def separate_item_id(item_id: str, finding_text: str) -> str | None:
    """The item id of another finding that met an already loaded number: the number and a hash of the finding's own text.

    Derived from the old data alone, so a repeat finds the same case. ``None`` when the result would not fit the key.
    """
    derived = f"{item_id}~{hashlib.sha256(finding_text.encode('utf-8')).hexdigest()[:16]}"
    return derived if len(derived) <= ITEM_ID_LIMIT else None


# --- the plan ---------------------------------------------------------------------------------------------------------


@dataclass
class PlannedVersion:
    kind: str
    stage: str | None
    document_code: str
    version_id: str
    version_no: int | None
    section: str | None
    title: str
    key: str
    pdf_path: str | None
    members: dict[str, str] = field(default_factory=dict)  # archive name -> source path
    skip_reason: str | None = None
    duplicate_of: str | None = None


@dataclass
class PlannedDecision:
    row: dict[str, Any]
    skip_reason: str | None = None
    notes: list[str] = field(default_factory=list)


@dataclass
class Plan:
    object_folder: str
    object_id: str
    object_name: str
    project_key: str
    versions: list[PlannedVersion]
    decisions: list[PlannedDecision]


def portal_members(pdf_path: Path) -> tuple[dict[str, str], str | None]:
    """The bundle members next to a version's PDF, by their own names, or why it cannot be one."""
    stem, folder = pdf_path.stem, pdf_path.parent
    members = {pdf_path.name: str(pdf_path)}
    missing = [suffix for suffix in REQUIRED_SUFFIXES if not (folder / f"{stem}{suffix}").is_file()]
    if missing:
        old = any((folder / f"{stem}{suffix}").is_file() for suffix in OLD_FORMAT_SUFFIXES)
        return {}, "old_format" if old else "no_portal_files"
    for suffix in REQUIRED_SUFFIXES + OPTIONAL_SUFFIXES:
        member = folder / f"{stem}{suffix}"
        if member.is_file():
            members[member.name] = str(member)
    return members, None


def document_group(row: inv.VersionRow) -> tuple[str, str | None, str]:
    return row.kind, row.stage, row.document_code


def build_plan(folder: str, versions: Sequence[inv.VersionRow], decisions: Sequence[inv.DecisionRow]) -> Plan:
    rows = [row for row in versions if row.object_folder == folder]
    mine = [row for row in decisions if row.object_folder == folder]
    if not rows and not mine:
        raise LoadRefused(f"the inventory has no object {folder!r}")
    object_id = (rows[0].object_id if rows else mine[0].object_id) or folder
    object_name = rows[0].object_name if rows else folder
    order = sorted(rows, key=lambda r: (r.kind, r.stage or "", r.document_code, r.version_no or 0, r.version_id))
    seen: dict[str, str] = {}
    planned: list[PlannedVersion] = []
    for row in order:
        title = row.document_code if row.stage is None else f"{row.document_code} · {STAGE_TITLES.get(row.stage, row.stage)}"
        item = PlannedVersion(
            kind=row.kind, stage=row.stage, document_code=row.document_code, version_id=row.version_id,
            version_no=row.version_no, section=row.section if row.section_status in ("known", "pending") else None,
            title=title, key=derive_key("ver", object_id, row.kind, row.stage, row.document_code, row.version_id),
            pdf_path=row.pdf_path,
        )
        if row.pdf_path is None:
            item.skip_reason = "no_pdf"
        else:
            item.members, item.skip_reason = portal_members(Path(row.pdf_path))
            if item.skip_reason is None and row.pdf_sha256:
                here = f"{row.kind}/{row.stage or '-'}/{row.document_code}/{row.version_id}"
                if row.pdf_sha256 in seen:
                    item.skip_reason, item.duplicate_of = "duplicate_pdf", seen[row.pdf_sha256]
                else:
                    seen[row.pdf_sha256] = here
        planned.append(item)
    planned_decisions = [plan_decision(asdict(row)) for row in mine]
    return Plan(folder, object_id, object_name, derive_key("prj", object_id), planned, planned_decisions)


def plan_decision(row: dict[str, Any]) -> PlannedDecision:
    item = PlannedDecision(row=row)
    text = (row.get("text") or "").strip()
    if not text:
        item.skip_reason = "no_text"
    elif len(text) > TEXT_LIMIT:
        item.skip_reason = "text_too_long"
    elif row.get("severity", "").strip() and normalise_severity(row["severity"]) not in SEVERITY_WORDS:
        item.skip_reason = "unknown_severity"
    elif not row.get("decided_at"):
        item.skip_reason = "no_date"
    if len(row.get("recommendation") or "") > TEXT_LIMIT:
        item.notes.append("recommendation_too_long_dropped")
    return item


def plan_summary(plan: Plan) -> dict[str, Any]:
    versions = Counter(v.skip_reason or "load" for v in plan.versions)
    documents = {(v.kind, v.stage, v.document_code) for v in plan.versions if v.skip_reason is None}
    decisions = Counter(d.skip_reason or "import" for d in plan.decisions)
    return {
        "object": plan.object_folder, "object_id": plan.object_id, "object_name": plan.object_name,
        "versions": dict(versions), "documents_to_load": len(documents),
        "bytes_to_load": sum(Path(v.pdf_path).stat().st_size for v in plan.versions if v.skip_reason is None and v.pdf_path),
        "decisions": dict(decisions),
        "decision_notes": dict(Counter(note for d in plan.decisions for note in d.notes)),
        # `FORK-L9D`: how the two sources of a number related. A drifted number gives two rows (``split_log`` and ``split_review``).
        "decision_relations": dict(Counter(d.row.get("relation") or "single" for d in plan.decisions)),
    }


@contextlib.contextmanager
def bundle_file(version: PlannedVersion) -> Iterator[Any]:
    """The version's own portal files as one ZIP in a temporary file, stored uncompressed and under their own names."""
    with tempfile.TemporaryFile() as handle:
        with zipfile.ZipFile(handle, "w", compression=zipfile.ZIP_STORED) as archive:
            for name, source in sorted(version.members.items()):
                archive.write(source, arcname=name)
        handle.seek(0)
        yield handle


# --- the load ---------------------------------------------------------------------------------------------------------


def parse_time(value: str) -> tuple[datetime, bool]:
    """An ISO time; a time without a zone is the old server's local time (Moscow), and is counted in the report."""
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        return moment.replace(tzinfo=LEGACY_SERVER_ZONE), True
    return moment, False


def page_text(value: Any) -> str | None:
    if value in (None, "", []):
        return None
    text = ", ".join(str(v) for v in value) if isinstance(value, list) else str(value)
    return text[:256]


def check_target(database_url: str, *, rehearsal: bool, copy_record: str | None) -> dict[str, Any]:
    from auditmanager.shared.db.config import parse_database_url

    url = parse_database_url(database_url)
    if rehearsal == (copy_record is not None):
        raise LoadRefused("--apply needs exactly one of --rehearsal and --copy-record")
    if rehearsal:
        if url.host not in ("127.0.0.1", "localhost") or not str(url.database or "").endswith("_rehearsal"):
            raise LoadRefused("--rehearsal loads only into a loopback database whose name ends in _rehearsal")
        return {"mode": "rehearsal", "database": url.database}
    record = Path(copy_record or "")
    if not record.is_file():
        raise LoadRefused("--copy-record names no file: the one-off copy of R-88 precedes a real load")
    return {"mode": "real", "database": url.database, "copy_record": str(record),
            "copy_record_sha256": hashlib.sha256(record.read_bytes()).hexdigest()}


def ensure_service_account(factory: Any, admin_login: str) -> tuple[str, bool]:
    """The account «Импорт из старой системы»: found by its login, or created by registration and an administrator's approval."""
    from auditmanager.access.public import RegistrationRepository, UserRepository
    from auditmanager.shared.db.session import session_scope

    users = UserRepository()
    with session_scope(factory) as session:
        existing = users.find_by_login(session, SERVICE_LOGIN)
        if existing is not None:
            return str(existing.user_uid), False
        admin = users.find_by_login(session, admin_login)
        if admin is None:
            raise LoadRefused(f"no active account has the administrator login {admin_login!r}")
        registrations = RegistrationRepository()
        # The password is never kept: nobody signs in as this account; it only authors the imported decisions.
        request = registrations.submit(session, login=SERVICE_LOGIN, password=secrets.token_urlsafe(36) + "Aa9!",
                                       last_name=SERVICE_LAST_NAME, first_name=SERVICE_FIRST_NAME)
        _, user = registrations.approve(session, actor_uid=str(admin.user_uid), request_id=str(request.request_id),
                                        roles=SERVICE_ROLES)
        return str(user.user_uid), True


def apply_plan(plan: Plan, *, admin_login: str, batch_id: str) -> dict[str, Any]:
    from auditmanager.decision_memory.public import (
        CONFLICT_FINDING_DIFFERS, ImportedDocument, LegacyDecisionFact, LegacyKey, import_legacy_case,
    )
    from auditmanager.ingest import IngestService
    from auditmanager.shared.db.config import DatabaseSettings, parse_database_url
    from auditmanager.shared.db.engine import create_database_engine
    from auditmanager.shared.db.session import create_session_factory, session_scope
    from auditmanager.shared.errors import DomainError
    from auditmanager.shared.identity import IdempotencyKey
    from auditmanager.storage import S3BlobStore, S3StorageSettings

    engine = create_database_engine(DatabaseSettings(url=parse_database_url(os.environ["DATABASE_URL"])))
    factory = create_session_factory(engine)
    store = S3BlobStore(S3StorageSettings(
        endpoint_url=os.environ["S3_ENDPOINT_URL"], region=os.environ["S3_REGION"],
        access_key_id=os.environ["S3_ACCESS_KEY_ID"], secret_access_key=os.environ["S3_SECRET_ACCESS_KEY"],
        bucket=os.environ["S3_BUCKET"],
    ))
    store.check_access()
    ingest = IngestService(store, session_factory=factory)
    author, author_created = ensure_service_account(factory, admin_login)
    project, project_replayed = ingest.create_project_under_key(name=plan.object_name,
                                                                idempotency_key=IdempotencyKey(plan.project_key))
    project_uid = project.project_uid

    report: dict[str, Any] = {"project_uid": str(project_uid), "project_replayed": project_replayed,
                              "service_account_created": author_created, "versions": Counter(), "refusals": []}
    loaded: dict[tuple[str, str], ImportedDocument] = {}  # (document code, version id) of a plain version -> identities
    documents: dict[tuple[str, str | None, str], Any] = {}
    for version in plan.versions:
        if version.skip_reason is not None:
            report["versions"][f"skipped:{version.skip_reason}"] += 1
            continue
        group = (version.kind, version.stage, version.document_code)
        try:
            with bundle_file(version) as handle:
                stem = Path(version.pdf_path or "").stem
                if group in documents:
                    outcome = ingest.upload_next_version(
                        project_uid=project_uid, document_uid=documents[group], content=handle,
                        source_filename=f"{stem}.zip", idempotency_key=IdempotencyKey(version.key))
                else:
                    outcome = ingest.upload_bundle(
                        project_uid=project_uid, content=handle, source_filename=f"{stem}.zip",
                        display_title=version.title, idempotency_key=IdempotencyKey(version.key),
                        section=version.section)
        except DomainError as error:
            report["versions"]["refused"] += 1
            report["refusals"].append({"what": "version", "document_code": version.document_code,
                                       "version_id": version.version_id, "stage": version.stage,
                                       "error_code": str(error.code), "message": str(error)})
            continue
        record = outcome.version
        documents.setdefault(group, record.document_uid)
        report["versions"]["replayed" if outcome.replayed else "loaded"] += 1
        if version.kind == "plain":
            loaded[(version.document_code, version.version_id)] = ImportedDocument(
                project_uid=str(project_uid), document_uid=str(record.document_uid), version_uid=str(record.version_uid))
    report["documents"] = len(documents)

    decisions: Counter[str] = Counter()
    naive_times = 0
    pending = [d for d in plan.decisions if d.skip_reason is None]
    for d in plan.decisions:
        if d.skip_reason is not None:
            decisions[f"skipped:{d.skip_reason}"] += 1
    outcome_names = {"created": "imported", "unchanged": "already_present", "revised": "revised", "forgotten": "forgotten"}
    for start in range(0, len(pending), 200):
        with session_scope(factory) as session:
            for item in pending[start:start + 200]:
                row = item.row
                decided_at, naive = parse_time(row["decided_at"])
                naive_times += naive
                document = loaded.get((row["document_code"], row["version_id"])) if row.get("version_id") else None
                recommendation = (row.get("recommendation") or "").strip() or None
                if recommendation is not None and len(recommendation) > TEXT_LIMIT:
                    recommendation = None
                finding_text = row["text"].strip()

                def fact_under(item_id: str) -> Any:
                    return LegacyDecisionFact(
                        key=LegacyKey(object_id=plan.object_id, document_code=row["document_code"],
                                      version_id=row.get("version_id"), item_id=item_id),
                        import_batch_id=batch_id, category=row.get("category") or "", section_code=(row.get("section") or None),
                        finding_text=finding_text, recommendation_text=recommendation,
                        legacy_severity=normalise_severity(row.get("severity") or ""), verdict=row["verdict"],
                        reason=(row.get("reason") or "").strip() or None,
                        reviewer=(row.get("reviewer") or "").strip()[:256] or None, decided_at=decided_at,
                        text_source=row["text_source"] if row.get("text_source") in ("log", "latest") else "log",
                        author_user_uid=author, norm_refs=tuple(str(n) for n in row.get("norm_refs") or ()),
                        page=page_text(row.get("page")), document=document,
                    )

                def refuse(error: DomainError) -> None:
                    decisions["refused"] += 1
                    report["refusals"].append({"what": "decision", "document_code": row["document_code"],
                                               "version_id": row.get("version_id"), "item_id": row["item_id"],
                                               "error_code": str(error.code),
                                               "conflict_reason": error.detail_fields.get("conflict_reason"),
                                               "message": str(error)})

                separate = False
                try:
                    try:
                        with session.begin_nested():
                            result = import_legacy_case(session, fact_under(row["item_id"]))
                    except DomainError as error:
                        if error.detail_fields.get("conflict_reason") != CONFLICT_FINDING_DIFFERS:
                            raise
                        # Another finding already holds this number: this one is a case of its own.
                        derived = separate_item_id(row["item_id"], finding_text)
                        if derived is None:
                            raise
                        separate = True
                        with session.begin_nested():
                            result = import_legacy_case(session, fact_under(derived))
                except DomainError as error:
                    refuse(error)
                    continue
                decisions[outcome_names[result.outcome]] += 1
                decisions["separate_finding"] += separate
                decisions["attributes_kept"] += result.attributes_differ
                decisions["with_document" if document is not None else "without_document"] += 1
    report["decisions"] = decisions
    report["zone_less_times_read_as_moscow"] = naive_times
    report["versions"] = dict(report["versions"])
    report["decisions"] = {name: count for name, count in report["decisions"].items() if count}
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--object", required=True, help="the old object's folder name, e.g. 213_Mosfilmovskaya_31A_KingSons")
    parser.add_argument("--objects-root", type=Path, required=True)
    parser.add_argument("--decisions-log", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, default=Path(".local/legacy-import"))
    parser.add_argument("--apply", action="store_true", help="load; without it the run prints and saves the plan only")
    parser.add_argument("--rehearsal", action="store_true", help="the target is a throwaway loopback *_rehearsal database")
    parser.add_argument("--copy-record", help="the one-off copy of R-88 taken for this load (a real load)")
    parser.add_argument("--admin-login", default="admin", help="the administrator who approves the service account")
    args = parser.parse_args(argv)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    started = datetime.now(timezone.utc)
    stamp = started.strftime("%Y%m%dT%H%M%SZ")
    with (args.output_dir / "load.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("another load is running", file=sys.stderr)
            return 3
        versions, objects = inv.inventory_versions(args.objects_root, verify=False)
        decisions, _ = inv.inventory_decisions(args.objects_root, args.decisions_log, versions, objects)
        try:
            plan = build_plan(args.object, versions, decisions)
            report: dict[str, Any] = {"started_at": started.isoformat(), "object": args.object,
                                      "plan": plan_summary(plan), "mode": "dry_run"}
            if args.apply:
                report["target"] = check_target(os.environ.get("DATABASE_URL", ""), rehearsal=args.rehearsal,
                                                 copy_record=args.copy_record)
                batch = f"pdfp-{plan.object_id}-{stamp}"[:64]
                report["mode"], report["import_batch_id"] = "apply", batch
                report["result"] = apply_plan(plan, admin_login=args.admin_login, batch_id=batch)
        except LoadRefused as refused:
            print(f"refused: {refused}", file=sys.stderr)
            return 2
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        out = args.output_dir / f"load-{args.object}-{report['mode']}-{stamp}.json"
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
        print(json.dumps({"report": str(out), "plan": report["plan"], "result": report.get("result")},
                         ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
