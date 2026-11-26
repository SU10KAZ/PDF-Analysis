"""An imported case: one expert decision of PDF-proverka written into the memory (`FORK-L9B`, `ADR-0027` addendum 2026-11-27, `R-159a`..`R-159l`).

The old system's decisions have no observation, finding or run of this product, and many have no document. They enter as cases of
``origin_source = 'legacy_import'`` (migration ``0072``):
- a case whose project, document and version are given together when the document was imported, and none of them otherwise;
- content with ``provider_mode`` ``legacy``, ``stage_id`` ``legacy``, no evidence rows and no crops;
- one decision (``origin_kind`` ``imported``, no ledger event) authored by the service account the caller names (`R-159d`), with the
  expert's reason as its text;
- the provenance row (``decision_memory_legacy_origin``) whose legacy key makes the write idempotent.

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
_FIND = text(
    """
    SELECT k.case_id, k.content_sha256 FROM decision_memory_legacy_origin o
      JOIN decision_memory_case k ON k.case_id = o.case_id
     WHERE o.source_system = :source_system AND o.legacy_object_id = :object_id AND o.legacy_document_code = :document_code
       AND o.legacy_version_id IS NOT DISTINCT FROM :version_id AND o.legacy_item_id = :item_id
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
    case_id: str
    created: bool
    memory_decision_id: str | None = field(default=None)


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


def import_legacy_case(session: Session, fact: LegacyDecisionFact) -> LegacyImportResult:
    """Write one imported case, idempotently on its legacy key.

    A repeat of the same decision returns the existing case and writes nothing. A different decision under a key already imported is a
    ``conflict``, never an overwrite. Forgetting an imported case leaves its case and decision rows, so a repeat after a forget also returns
    the existing case and writes nothing.
    """
    key = fact.key
    params = {"source_system": key.source_system, "object_id": key.object_id, "document_code": key.document_code,
              "version_id": key.version_id, "item_id": key.item_id}
    session.execute(_LOCK, {"key": _LOCK_PREFIX + json.dumps(list(params.values()), ensure_ascii=False)})
    digest = legacy_digest(fact)
    found = session.execute(_FIND, params).mappings().first()
    if found is not None:
        if found["content_sha256"] != digest:
            raise DomainError(ErrorCode.CONFLICT,
                              message="a different decision was already imported under this legacy key; it is never overwritten")
        return LegacyImportResult(case_id=str(found["case_id"]), created=False)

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
        "content_sha256": digest,
    })
    session.execute(_INSERT_CONTENT, {
        "case_id": case_id, "finding_text": fact.finding_text, "recommendation_text": fact.recommendation_text,
        "proposed_severity": fact.severity, "stage_id": STAGE_LEGACY, "provider_mode": PROVIDER_MODE_LEGACY,
    })
    session.execute(_INSERT_ORIGIN, {
        "case_id": case_id, **params, "import_batch_id": fact.import_batch_id, "reviewer": fact.reviewer,
        "norm_refs": list(fact.norm_refs), "page": fact.page, "text_source": fact.text_source, "full_reason": fact.full_reason,
    })
    memory_decision_id = DecisionMemoryDecisionId.new().value
    session.execute(_INSERT_DECISION, {
        "memory_decision_id": memory_decision_id, "case_id": case_id, "event_type": VERDICT_EVENT[fact.verdict],
        "verdict": fact.verdict, "severity": fact.severity if fact.verdict == "accepted" else None,
        "author_user_uid": fact.author_user_uid, "decided_at": fact.decided_at,
    })
    session.execute(_INSERT_DECISION_TEXT, {"memory_decision_id": memory_decision_id, "comment": fact.comment})
    return LegacyImportResult(case_id=case_id, created=True, memory_decision_id=memory_decision_id)
