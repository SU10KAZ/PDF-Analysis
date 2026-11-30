"""An imported case: one expert decision of PDF-proverka written into the memory (`FORK-L9B`, `ADR-0027` addendum 2026-11-27, `R-159a`..`R-159l`).

The old system's decisions have no observation, finding or run of this product, and many have no document. They enter as cases of
``origin_source = 'legacy_import'`` (migration ``0072``):
- a case whose project, document and version are given together when the document was imported, and none of them otherwise;
- content with ``provider_mode`` ``legacy``, ``stage_id`` ``legacy``, no evidence rows and no crops;
- one decision (``origin_kind`` ``imported``, no ledger event) authored by the service account the caller names (`R-159d`), with the
  expert's reason as its text;
- the provenance row (``decision_memory_legacy_origin``);
- the legacy key as a digest (``decision_memory_legacy_key``, migration ``0074``), which makes the write idempotent and, unlike the
  provenance, outlives a forget.

A repeat pass may meet a key again (`FORK-L9D`, `ADR-0027` addendum 2026-11-30, `R-159v`), and what it brings is one of four things:
- the same decision: nothing is written;
- **another decision of the same finding** (the verdict, reason, reviewer or time differ): a decision row is appended and becomes the
  current one, with its provenance in ``decision_memory_legacy_decision``. Nothing is updated;
- **another finding** (the text differs): ``conflict`` with ``conflict_reason`` ``legacy_finding_differs``. The caller decides whether it is
  a case of its own under another key; this module never overwrites;
- a forgotten case: nothing is written, and the case stays forgotten.

A finding is its text. Its other attributes (recommendation, proposed severity, category, section, norm references, page, text source,
document) are what the first import wrote; when a repeat brings other ones they are kept and the result says so.

The vectors are not queued here. The precedents backfill (``add_intents_for_new_cases``) takes every case without an intent, an imported one
included, as it takes a captured one: this context does not import the precedents core (`ADR-0027` decision 6).

The caller owns the transaction. A refusal propagates: nothing here catches a database error or falls back (`AGENTS.md` section 4).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from auditmanager.decision_memory.models import COMMENT_MAX_CHARS, CROP_STATE_NONE_AVAILABLE
from auditmanager.decision_memory.status import KIND_FORGET
from auditmanager.shared.errors import DomainError, ErrorCode
from auditmanager.shared.identity import (
    DecisionMemoryCaseId,
    DecisionMemoryDecisionId,
    DocumentUid,
    IdentityError,
    ProjectUid,
    VersionUid,
)
from auditmanager.shared.identity.ids import UserUid

#: ``decision_memory_case.origin_source``.
ORIGIN_SOURCE_PRODUCT: Final[str] = "product"
ORIGIN_SOURCE_LEGACY_IMPORT: Final[str] = "legacy_import"
ORIGIN_SOURCES: Final[frozenset[str]] = frozenset({ORIGIN_SOURCE_PRODUCT, ORIGIN_SOURCE_LEGACY_IMPORT})

SOURCE_SYSTEM_PDF_PROVERKA: Final[str] = "pdf-proverka"
PROVIDER_MODE_LEGACY: Final[str] = "legacy"
STAGE_LEGACY: Final[str] = "legacy"
#: The shape of an imported case's digest. A change of what an imported case holds is a new version here.
CAPTURE_VERSION_LEGACY: Final[str] = "dm-legacy/1"
#: ``decision_memory_legacy_origin.text_source`` (`R-159i`): the finding text came from the old system's decision log or its latest analysis.
TEXT_SOURCES: Final[frozenset[str]] = frozenset({"log", "latest"})
#: ``decision_memory_case.category`` is 1..64 characters; a legacy category is cut to that, an empty one is this.
CATEGORY_MAX_CHARS: Final[int] = 64
CATEGORY_UNCATEGORISED: Final[str] = "uncategorised"
TEXT_MAX_CHARS: Final[int] = 4000

#: The old system's severity words and their codes (measured on 2026-11-26: five words, two misspellings). An empty severity is ``None``.
SEVERITY_BY_LEGACY: Final[dict[str, str]] = {
    "КРИТИЧЕСКОЕ": "critical",
    "ЭКОНОМИЧЕСКОЕ": "economic",
    "ЭКСПЛУАТАЦИОННОЕ": "operational",
    "РЕКОМЕНДАТЕЛЬНОЕ": "recommendation",
    "РЕКОMENДАТЕЛЬНОЕ": "recommendation",  # Latin M, E, N in the old data
    "ПРОВЕРИТЬ ПО СМЕЖНЫМ": "check_adjacent",
    "ПРОВЕРИТЬ_ПО_СМЕЖНЫМ": "check_adjacent",
}
VERDICT_EVENT: Final[dict[str, str]] = {"accepted": "accept", "rejected": "reject"}

_LOCK = text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))")
_LOCK_PREFIX: Final[str] = "decision_memory_legacy_key:"
#: ``conflict_reason`` of the two refusals a repeat pass can meet (`FORK-L9D`).
CONFLICT_FINDING_DIFFERS: Final[str] = "legacy_finding_differs"
CONFLICT_DECISION_NOT_LATER: Final[str] = "legacy_decision_not_later"

#: :attr:`LegacyImportResult.outcome`.
OUTCOME_CREATED: Final[str] = "created"
OUTCOME_UNCHANGED: Final[str] = "unchanged"
OUTCOME_REVISED: Final[str] = "revised"
OUTCOME_FORGOTTEN: Final[str] = "forgotten"

_FIND = text(
    """
    SELECT y.case_id,
           (SELECT e.kind FROM decision_memory_status_event e WHERE e.case_id = y.case_id
             ORDER BY e.created_at DESC, e.status_event_id DESC LIMIT 1) AS last_status
      FROM decision_memory_legacy_key y
     WHERE y.key_sha256 = :key_sha256
    """
)
_STORED_FINDING = text(
    """
    SELECT c.finding_text, c.recommendation_text, c.proposed_severity, k.category, k.section_code,
           k.origin_project_uid, k.origin_document_uid, k.origin_version_uid, o.legacy_norm_refs, o.legacy_page, o.text_source
      FROM decision_memory_case k
      JOIN decision_memory_content c ON c.case_id = k.case_id
      JOIN decision_memory_legacy_origin o ON o.case_id = k.case_id
     WHERE k.case_id = :case_id
     ORDER BY c.revision DESC LIMIT 1
    """
)
# The order is that of ``decision_memory_case_current`` (migration ``0061``): the row this reads is the case's current decision.
_CURRENT_DECISION = text(
    """
    SELECT d.memory_decision_id, d.verdict, d.decided_at, t.comment,
           CASE WHEN r.memory_decision_id IS NULL THEN o.legacy_reviewer ELSE r.legacy_reviewer END AS reviewer,
           CASE WHEN r.memory_decision_id IS NULL THEN o.full_reason ELSE r.full_reason END AS full_reason
      FROM decision_memory_decision d
      JOIN decision_memory_legacy_origin o ON o.case_id = d.case_id
      LEFT JOIN decision_memory_decision_text t ON t.memory_decision_id = d.memory_decision_id
      LEFT JOIN decision_memory_legacy_decision r ON r.memory_decision_id = d.memory_decision_id
     WHERE d.case_id = :case_id
     ORDER BY d.decided_at DESC, d.memory_decision_id DESC LIMIT 1
    """
)
_INSERT_KEY = text("INSERT INTO decision_memory_legacy_key (key_sha256, case_id) VALUES (:key_sha256, :case_id)")
_INSERT_LEGACY_DECISION = text(
    """
    INSERT INTO decision_memory_legacy_decision (memory_decision_id, case_id, import_batch_id, legacy_reviewer, full_reason)
    VALUES (:memory_decision_id, :case_id, :import_batch_id, :reviewer, :full_reason)
    """
)
_INSERT_CASE = text(
    """
    INSERT INTO decision_memory_case (
        case_id, origin_source, origin_observation_id, origin_finding_uid, origin_project_uid, origin_document_uid,
        origin_version_uid, origin_run_id, category, section_code, data_class, crop_state, capture_version, content_sha256
    ) VALUES (
        :case_id, 'legacy_import', NULL, NULL, :project_uid, :document_uid,
        :version_uid, NULL, :category, :section_code, 'real', :crop_state, :capture_version, :content_sha256
    )
    """
)
_INSERT_CONTENT = text(
    """
    INSERT INTO decision_memory_content (
        case_id, revision, finding_text, recommendation_text, proposed_severity, required_value, stated_value,
        stage_id, analysis_profile_id, prompt_bundle_id, provider_mode, unverified_reason, source_observations
    ) VALUES (
        :case_id, 1, :finding_text, :recommendation_text, :proposed_severity, NULL, NULL,
        :stage_id, NULL, NULL, :provider_mode, NULL, '[]'::jsonb
    )
    """
)
_INSERT_ORIGIN = text(
    """
    INSERT INTO decision_memory_legacy_origin (
        case_id, source_system, legacy_object_id, legacy_document_code, legacy_version_id, legacy_item_id, import_batch_id,
        legacy_reviewer, legacy_norm_refs, legacy_page, text_source, full_reason
    ) VALUES (
        :case_id, :source_system, :object_id, :document_code, :version_id, :item_id, :import_batch_id,
        :reviewer, CAST(:norm_refs AS text[]), :page, :text_source, :full_reason
    )
    """
)
_INSERT_DECISION = text(
    """
    INSERT INTO decision_memory_decision (
        memory_decision_id, case_id, source_decision_id, event_type, verdict, severity, author_user_uid, origin_kind, decided_at
    ) VALUES (
        :memory_decision_id, :case_id, NULL, :event_type, :verdict, :severity, :author_user_uid, 'imported', :decided_at
    )
    """
)
_INSERT_DECISION_TEXT = text(
    "INSERT INTO decision_memory_decision_text (memory_decision_id, comment) VALUES (:memory_decision_id, :comment)"
)


def _invalid(message: str) -> DomainError:
    return DomainError(ErrorCode.VALIDATION_FAILED, message=message)


def _bounded(value: str | None, name: str, maximum: int) -> str | None:
    if value is None:
        return None
    if not value.strip():
        raise _invalid(f"an imported case's {name} is blank; pass None instead")
    if len(value) > maximum:
        raise _invalid(f"an imported case's {name} is longer than {maximum} characters")
    return value


@dataclass(frozen=True, slots=True)
class LegacyKey:
    """The old system's key of one decision: object, document code, version (``None`` when the old record named none) and item."""

    object_id: str
    document_code: str
    version_id: str | None
    item_id: str
    source_system: str = SOURCE_SYSTEM_PDF_PROVERKA

    def __post_init__(self) -> None:
        if self.source_system != SOURCE_SYSTEM_PDF_PROVERKA:
            raise _invalid(f"unknown legacy source system {self.source_system!r}")
        for name, value, maximum in (("object id", self.object_id, 128), ("document code", self.document_code, 256),
                                     ("item id", self.item_id, 64)):
            if not value or len(value) > maximum:
                raise _invalid(f"a legacy key's {name} must be 1..{maximum} characters")
        if self.version_id is not None and not 1 <= len(self.version_id) <= 32:
            raise _invalid("a legacy key's version id must be 1..32 characters")


@dataclass(frozen=True, slots=True)
class ImportedDocument:
    """The product identities of the document the decision belongs to, when that document was imported: all three or none."""

    project_uid: str
    document_uid: str
    version_uid: str

    def __post_init__(self) -> None:
        try:
            ProjectUid.parse(self.project_uid)
            DocumentUid.parse(self.document_uid)
            VersionUid.parse(self.version_uid)
        except IdentityError as exc:
            raise _invalid(str(exc)) from exc


@dataclass(frozen=True, slots=True)
class LegacyDecisionFact:
    """One decision of the old system, as the importer read it. Text limits are the memory's own; nothing is cut silently.

    ``reason`` longer than 4,000 characters is kept whole in the provenance and cut, with a mark, in the decision text.
    """

    key: LegacyKey
    import_batch_id: str
    category: str
    section_code: str | None
    finding_text: str
    recommendation_text: str | None
    legacy_severity: str
    verdict: str
    reason: str | None
    reviewer: str | None
    decided_at: datetime
    text_source: str
    author_user_uid: str
    norm_refs: tuple[str, ...] = ()
    page: str | None = None
    document: ImportedDocument | None = None

    def __post_init__(self) -> None:
        if not 1 <= len(self.import_batch_id) <= 64:
            raise _invalid("an import batch id must be 1..64 characters")
        if not isinstance(self.finding_text, str):
            raise _invalid("an imported case needs its finding text")
        _bounded(self.finding_text, "finding text", TEXT_MAX_CHARS)
        _bounded(self.recommendation_text, "recommendation text", TEXT_MAX_CHARS)
        if self.verdict not in VERDICT_EVENT:
            raise _invalid(f"an imported decision's verdict must be accepted or rejected, not {self.verdict!r}")
        if self.legacy_severity.strip() and self.legacy_severity.strip() not in SEVERITY_BY_LEGACY:
            raise _invalid(f"unknown legacy severity {self.legacy_severity!r}")
        if self.text_source not in TEXT_SOURCES:
            raise _invalid(f"unknown text source {self.text_source!r}")
        if self.section_code is not None and not 1 <= len(self.section_code) <= 64:
            raise _invalid("a section code must be 1..64 characters")
        if self.reviewer is not None and not 1 <= len(self.reviewer) <= 256:
            raise _invalid("a reviewer name must be 1..256 characters")
        if self.page is not None and not 1 <= len(self.page) <= 256:
            raise _invalid("a legacy page must be 1..256 characters")
        if self.decided_at.tzinfo is None:
            raise _invalid("an imported decision's time must carry its zone")
        try:
            UserUid.parse(self.author_user_uid)
        except IdentityError as exc:
            raise _invalid(str(exc)) from exc

    @property
    def severity(self) -> str | None:
        """The finding's proposed severity as this product's code."""
        return SEVERITY_BY_LEGACY.get(self.legacy_severity.strip()) if self.legacy_severity.strip() else None

    @property
    def category_code(self) -> str:
        category = self.category.strip()
        return category[:CATEGORY_MAX_CHARS] if category else CATEGORY_UNCATEGORISED

    @property
    def comment(self) -> str | None:
        """The decision text: the reason, cut with a mark when it exceeds the memory's limit (the whole reason is the provenance's)."""
        if self.reason is None or not self.reason.strip():
            return None
        if len(self.reason) <= COMMENT_MAX_CHARS:
            return self.reason
        mark = " [обрезано, полный текст в справке о происхождении]"
        return self.reason[: COMMENT_MAX_CHARS - len(mark)] + mark

    @property
    def full_reason(self) -> str | None:
        return self.reason if self.reason is not None and len(self.reason) > COMMENT_MAX_CHARS else None


@dataclass(frozen=True, slots=True)
class LegacyImportResult:
    """What one import did. ``created`` is true only for a new case; ``outcome`` says which of the four things happened."""

    case_id: str
    created: bool
    #: The decision this call wrote: the first one of a new case or the one appended to an existing case. ``None`` when nothing was written.
    memory_decision_id: str | None = field(default=None)
    outcome: str = OUTCOME_CREATED
    #: The finding's text is the stored one, but another attribute of the fact differs from what the first import wrote. It was kept.
    attributes_differ: bool = False


def legacy_digest(fact: LegacyDecisionFact) -> str:
    """SHA-256 over what an imported case holds, sorted-key JSON. Equal for a repeat of the same decision, different for any other."""
    body = {
        "capture_version": CAPTURE_VERSION_LEGACY,
        "category": fact.category_code,
        "section_code": fact.section_code,
        "finding_text": fact.finding_text,
        "recommendation_text": fact.recommendation_text,
        "proposed_severity": fact.severity,
        "verdict": fact.verdict,
        "reason": fact.reason,
        "reviewer": fact.reviewer,
        "decided_at": fact.decided_at.isoformat(),
        "norm_refs": list(fact.norm_refs),
        "page": fact.page,
        "text_source": fact.text_source,
        "document": None if fact.document is None else [fact.document.project_uid, fact.document.document_uid, fact.document.version_uid],
    }
    encoded = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def legacy_key_digest(key: LegacyKey) -> str:
    """SHA-256 of a legacy key in its canonical form: equal for equal keys, different otherwise. Migration ``0074`` computes the same in SQL."""
    def part(value: str) -> str:
        return f"{len(value)}:{value}"

    canonical = "|".join((key.source_system, part(key.object_id), part(key.document_code),
                          "-" if key.version_id is None else part(key.version_id), part(key.item_id)))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _attributes_differ(stored: dict[str, object], fact: LegacyDecisionFact) -> bool:
    document = fact.document
    return (
        stored["recommendation_text"], stored["proposed_severity"], stored["category"], stored["section_code"],
        tuple(stored["legacy_norm_refs"] or ()), stored["legacy_page"], stored["text_source"],  # type: ignore[arg-type]
        stored["origin_project_uid"], stored["origin_document_uid"], stored["origin_version_uid"],
    ) != (
        fact.recommendation_text, fact.severity, fact.category_code, fact.section_code, tuple(fact.norm_refs), fact.page, fact.text_source,
        None if document is None else document.project_uid, None if document is None else document.document_uid,
        None if document is None else document.version_uid,
    )


def _insert_decision(session: Session, case_id: str, fact: LegacyDecisionFact) -> str:
    memory_decision_id = DecisionMemoryDecisionId.new().value
    session.execute(_INSERT_DECISION, {
        "memory_decision_id": memory_decision_id, "case_id": case_id, "event_type": VERDICT_EVENT[fact.verdict],
        "verdict": fact.verdict, "severity": fact.severity if fact.verdict == "accepted" else None,
        "author_user_uid": fact.author_user_uid, "decided_at": fact.decided_at,
    })
    session.execute(_INSERT_DECISION_TEXT, {"memory_decision_id": memory_decision_id, "comment": fact.comment})
    return memory_decision_id


def import_legacy_case(session: Session, fact: LegacyDecisionFact) -> LegacyImportResult:
    """Write one decision of the old system, idempotently on its legacy key.

    A new key creates the case. Under a key already imported: the same decision writes nothing; another decision of the same finding is
    appended and becomes current; another finding is a ``conflict`` (``legacy_finding_differs``), never an overwrite; a forgotten case
    takes nothing. A decision that could not become current, because its time is earlier than the current decision's, is a ``conflict``
    (``legacy_decision_not_later``).
    """
    key = fact.key
    params = {"source_system": key.source_system, "object_id": key.object_id, "document_code": key.document_code,
              "version_id": key.version_id, "item_id": key.item_id}
    session.execute(_LOCK, {"key": _LOCK_PREFIX + json.dumps(list(params.values()), ensure_ascii=False)})
    key_sha256 = legacy_key_digest(key)
    found = session.execute(_FIND, {"key_sha256": key_sha256}).mappings().first()
    if found is not None:
        case_id = str(found["case_id"])
        if found["last_status"] == KIND_FORGET:
            return LegacyImportResult(case_id=case_id, created=False, outcome=OUTCOME_FORGOTTEN)
        return _repeat(session, case_id, fact)

    case_id = DecisionMemoryCaseId.new().value
    document = fact.document
    session.execute(_INSERT_CASE, {
        "case_id": case_id,
        "project_uid": None if document is None else document.project_uid,
        "document_uid": None if document is None else document.document_uid,
        "version_uid": None if document is None else document.version_uid,
        "category": fact.category_code,
        "section_code": fact.section_code,
        "crop_state": CROP_STATE_NONE_AVAILABLE,
        "capture_version": CAPTURE_VERSION_LEGACY,
        "content_sha256": legacy_digest(fact),
    })
    session.execute(_INSERT_KEY, {"key_sha256": key_sha256, "case_id": case_id})
    session.execute(_INSERT_CONTENT, {
        "case_id": case_id, "finding_text": fact.finding_text, "recommendation_text": fact.recommendation_text,
        "proposed_severity": fact.severity, "stage_id": STAGE_LEGACY, "provider_mode": PROVIDER_MODE_LEGACY,
    })
    session.execute(_INSERT_ORIGIN, {
        "case_id": case_id, **params, "import_batch_id": fact.import_batch_id, "reviewer": fact.reviewer,
        "norm_refs": list(fact.norm_refs), "page": fact.page, "text_source": fact.text_source, "full_reason": fact.full_reason,
    })
    memory_decision_id = _insert_decision(session, case_id, fact)
    return LegacyImportResult(case_id=case_id, created=True, memory_decision_id=memory_decision_id)


def _repeat(session: Session, case_id: str, fact: LegacyDecisionFact) -> LegacyImportResult:
    """The fact against the case its key already names: the same decision, a later one of the same finding, or another finding."""
    stored = session.execute(_STORED_FINDING, {"case_id": case_id}).mappings().first()
    current = session.execute(_CURRENT_DECISION, {"case_id": case_id}).mappings().first()
    if stored is None or current is None:
        # A key whose case has no content and no forget event: a state no write path of this module leaves. Refuse instead of guessing.
        raise DomainError(ErrorCode.CONFLICT, message="the imported case under this legacy key holds no content to compare with")
    if stored["finding_text"] != fact.finding_text:
        raise DomainError(
            ErrorCode.CONFLICT, message="another finding was already imported under this legacy key; it is never overwritten",
            conflict_reason=CONFLICT_FINDING_DIFFERS,
        )
    differ = _attributes_differ(dict(stored), fact)
    stored_reason = current["full_reason"] if current["full_reason"] is not None else current["comment"]
    fact_reason = fact.full_reason if fact.full_reason is not None else fact.comment
    same_decision = (current["verdict"], stored_reason, current["reviewer"], current["decided_at"]) == (
        fact.verdict, fact_reason, fact.reviewer, fact.decided_at)
    if same_decision:
        return LegacyImportResult(case_id=case_id, created=False, outcome=OUTCOME_UNCHANGED, attributes_differ=differ)
    if fact.decided_at < current["decided_at"]:
        raise DomainError(
            ErrorCode.CONFLICT,
            message="the old system's decision is dated earlier than the case's current one, so it could not become current",
            conflict_reason=CONFLICT_DECISION_NOT_LATER,
        )
    memory_decision_id = _insert_decision(session, case_id, fact)
    session.execute(_INSERT_LEGACY_DECISION, {
        "memory_decision_id": memory_decision_id, "case_id": case_id, "import_batch_id": fact.import_batch_id,
        "reviewer": fact.reviewer, "full_reason": fact.full_reason,
    })
    return LegacyImportResult(case_id=case_id, created=False, memory_decision_id=memory_decision_id, outcome=OUTCOME_REVISED,
                              attributes_differ=differ)
