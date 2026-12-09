"""What the encoder is given for a case, and the check of what it returns (`ADR-0029` decision 8, `DECISION-MEMORY-01` section 3.6, `FORK-L3`).

Pure: text and numbers in, text and bytes out. The encoder is the resident ``bge-embed`` (:mod:`~auditmanager.precedents.vectors.embedder` asks it);
what it answers is checked here before one vector reaches a table.

**The view** ``finding_v1`` is the category, the finding text and the head of the recommendation, in one budget of :data:`INPUT_BUDGET_CHARS`
characters so that it stays below the 512 tokens at which the encoder would cut (about 400 tokens at 2.5 characters a token, plan-v5 section 2.2).
A cut is marked with :data:`CUT_MARK`, never silent. The view is versioned by its name: a change of the budget or of the layout is a new view
kind, because ``input_sha256`` is the identity of the input and a new text under an old kind would answer for the wrong thing.

**A vector** (:func:`vector_from_values`) is held to the bytes the night encoder wrote before it was retired: 1024 float32 big-endian values,
finite and of unit norm (the CHECK of ``decision_memory_embedding``, restated), and its digest is of those bytes. A text over :data:`MAX_TOKENS`
tokens is ``poisoned`` by the caller: a text is never truncated to fit.
"""

from __future__ import annotations

import hashlib
import math
import struct
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

__all__ = [
    "CUT_MARK", "DIMENSIONS", "EMBEDDING_PROFILE", "INPUT_BUDGET_CHARS", "MAX_ATTEMPTS", "MAX_TOKENS", "MODEL_REVISION",
    "POISON_ATTEMPTS", "POISON_DIGEST_MISMATCH", "POISON_TOKEN_LIMIT", "UNIT_NORM_TOLERANCE",
    "VIEW_FINDING", "EncodedVector", "build_finding_view", "input_sha256", "pgvector_literal", "vector_from_values",
]

#: The frozen profile (`norms/embedding/profile.py`); a test holds these equal to the norms package's own, which the image runs.
EMBEDDING_PROFILE: Final[str] = "bge-m3-dense-v1"
MODEL_REVISION: Final[str] = "5617a9f61b028005a4858fdac845db406aefb181"
DIMENSIONS: Final[int] = 1024
MAX_TOKENS: Final[int] = 512
#: Accepted distance between a vector's L2 norm and 1: the bound of ``ck_decision_memory_embedding_unit_norm``.
UNIT_NORM_TOLERANCE: Final[float] = 0.0001

VIEW_FINDING: Final[str] = "finding_v1"
INPUT_BUDGET_CHARS: Final[int] = 1000
CUT_MARK: Final[str] = " [обрезано]"
_CATEGORY_LINE: Final[str] = "Категория: "
_FINDING_LINE: Final[str] = "Находка: "
_RECOMMENDATION_LINE: Final[str] = "Рекомендация: "
#: A recommendation head shorter than this is not worth a line of its own: it would be a cut with nothing to read.
_MIN_RECOMMENDATION_CHARS: Final[int] = 40

#: ``decision_memory_embedding_intent.attempts`` is at most 5 (its CHECK); the fifth failed attempt poisons the intent.
MAX_ATTEMPTS: Final[int] = 5
POISON_TOKEN_LIMIT: Final[str] = "token_limit_exceeded"
POISON_DIGEST_MISMATCH: Final[str] = "input_digest_mismatch"
POISON_ATTEMPTS: Final[str] = "attempts_exhausted"

_VECTOR_FORMAT: Final[str] = f"!{DIMENSIONS}f"
_VECTOR_BYTES: Final[int] = struct.calcsize(_VECTOR_FORMAT)
_HEX64: Final[frozenset[str]] = frozenset("0123456789abcdef")


def input_sha256(text: str) -> str:
    """SHA-256 of the exact inference input: the identity of a text in the queue (`norms/embedding/windowing.py` computes it the same way)."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _squeeze(text: str) -> str:
    """One line, single spaces: two spellings of the same sentence are one input."""
    return " ".join(text.split())


def _head(text: str, room: int) -> str:
    """At most ``room`` characters of ``text``, cut at a word and marked when anything was cut."""
    if len(text) <= room:
        return text
    keep = room - len(CUT_MARK)
    if keep <= 0:
        return ""
    cut = text[:keep]
    space = cut.rfind(" ")
    if space >= keep // 2:
        cut = cut[:space]
    return cut.rstrip() + CUT_MARK


def build_finding_view(*, category: str, finding_text: str, recommendation_text: str) -> str:
    """The text of ``finding_v1``: at most :data:`INPUT_BUDGET_CHARS` characters, the finding before the recommendation.

    The category and the finding take what they need (the finding is cut and marked if it alone is over the budget); the recommendation takes
    the room that is left, as a head, and is left out when the room is smaller than :data:`_MIN_RECOMMENDATION_CHARS`."""
    category_line = _CATEGORY_LINE + _squeeze(category)
    finding = _squeeze(finding_text)
    recommendation = _squeeze(recommendation_text)
    if not finding:
        raise ValueError("a finding view needs the finding's text")
    room = INPUT_BUDGET_CHARS - len(category_line) - 1 - len(_FINDING_LINE)
    finding_part = _head(finding, room)
    lines = [category_line, _FINDING_LINE + finding_part]
    used = len(category_line) + 1 + len(_FINDING_LINE) + len(finding_part)
    left = INPUT_BUDGET_CHARS - used - 1 - len(_RECOMMENDATION_LINE)
    if recommendation and left >= _MIN_RECOMMENDATION_CHARS:
        lines.append(_RECOMMENDATION_LINE + _head(recommendation, left))
    text = "\n".join(lines)
    assert len(text) <= INPUT_BUDGET_CHARS
    return text


@dataclass(frozen=True, slots=True)
class EncodedVector:
    """A vector the encoder answered for one text: its bytes are checked (1024 big-endian float32, unit norm) and ``embedding_sha256`` is their digest."""

    input_sha256: str
    embedding_sha256: str
    values: tuple[float, ...]


def _is_digest(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and set(value) <= _HEX64


def _checked(packed: bytes) -> tuple[float, ...]:
    """The values of ``packed`` (1024 float32, big-endian) when they are finite and of unit norm; a refusal names why."""
    if len(packed) != _VECTOR_BYTES:
        raise ValueError(f"the vector has {len(packed)} bytes, not {_VECTOR_BYTES}")
    values = struct.unpack(_VECTOR_FORMAT, packed)
    if not all(math.isfinite(value) for value in values):
        raise ValueError("the vector holds NaN or infinity")
    norm = math.sqrt(math.fsum(value * value for value in values))
    if abs(norm - 1.0) > UNIT_NORM_TOLERANCE:
        raise ValueError(f"the vector's norm is {norm:.8f}, not 1 within {UNIT_NORM_TOLERANCE}")
    return values


def vector_from_values(digest: str, values: Sequence[object]) -> EncodedVector:
    """`FORK-L3`: a vector the resident embedder answered as numbers, held to the night encoder's bytes: packed as 1024 float32 big-endian (the
    digest is of those bytes, as the night answer's was), finite and of unit norm. Raises :class:`ValueError` naming why it is refused."""
    if not _is_digest(digest):
        raise ValueError("the input digest is not 64 lower-case hex digits")
    if len(values) != DIMENSIONS or not all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in values):
        raise ValueError(f"the vector is not {DIMENSIONS} numbers")
    try:
        packed = struct.pack(_VECTOR_FORMAT, *values)  # type: ignore[arg-type]
    except (struct.error, OverflowError) as exc:
        raise ValueError(f"the vector cannot be held as float32: {exc}") from exc
    return EncodedVector(digest, hashlib.sha256(packed).hexdigest(), _checked(packed))


def pgvector_literal(values: Sequence[float]) -> str:
    """The pgvector text of a vector, nine significant digits: it round-trips a float32 exactly, so the norm the database checks is the one checked here."""
    return "[" + ",".join(format(value, ".9g") for value in values) + "]"
