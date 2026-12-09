"""`FORK-L3`: the precedents' encoder is the stand's resident ``bge-embed`` (`FORK-L2-RESIDENT-EMBEDDER`), asked over HTTP.

The night window (`ADR-0029` decision 8) made the vectors of the memory and of the findings in a container the host started once a night. The
resident service runs **the same encoder** (``BgeM3Encoder`` of profile ``bge-m3-dense-v1`` at the pinned revision, fp32, unit norm), so a vector
it answers is the vector the night would have made. Three things keep it so, and each refusal is named, never a silent fallback (AGENTS section 4):

* **identity** -- ``GET /healthz`` must name this profile and this model revision. ``AUDITMANAGER_NORM_EMBED_URL`` may still point at the
  temporary int8 ``norm-embed``, whose vectors only approximate the profile: such a service is refused, and nothing is encoded;
* **the token limit** -- the service truncates a text past 512 tokens; its ``token_counts`` say which, and such a text is set aside
  (``token_limit_exceeded``) instead of keeping the vector of its first 512 tokens, as the night encoder set it aside. A service that
  answers no counts is an older one and is refused;
* **the bytes** -- each vector is held as 1024 big-endian float32, finite and of unit norm (:func:`intents.vector_from_values`), and its digest is
  of those bytes, as the night answer's was.

A fault of the service as a whole (no answer, a refused identity, an answer that is not one, a path it does not serve) raises
:class:`EmbedderUnavailable` and nothing is counted against a text. A batch the service fails or refuses for its content (HTTP 5xx, 400, 413) is
asked again one text at a time, and only a text that fails alone counts as an attempt against it, so one text never holds the queue.
"""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Protocol

from auditmanager.precedents.vectors.intents import (
    DIMENSIONS,
    EMBEDDING_PROFILE,
    MAX_TOKENS,
    MODEL_REVISION,
    EncodedVector,
    input_sha256,
    vector_from_values,
)

__all__ = ["BATCH_TEXTS", "EMBED_URL_ENV", "EmbedderUnavailable", "Encoded", "HttpEmbedder", "TextEmbedder"]

#: The service's address; the norms' semantic lookup reads the same variable (``auditmanager.norms.semantic``). Unset or blank: no encoding.
EMBED_URL_ENV: Final[str] = "AUDITMANAGER_NORM_EMBED_URL"
#: Texts in one request. The service answers one request at a time, and a run's norm lookup waits behind at most one such batch.
BATCH_TEXTS: Final[int] = 8
_TIMEOUT_SECONDS: Final[float] = 120.0
_HEALTH_TIMEOUT_SECONDS: Final[float] = 10.0
#: The service's refusals of a request's content (`embed_server.py`: ``texts_invalid``, ``body_invalid``; ``body_size``).
_TEXT_STATUSES: Final[frozenset[int]] = frozenset({400, 413})


class EmbedderUnavailable(RuntimeError):
    """The service cannot be used now; ``reason`` is a short code for the log and the tests, the message says why."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(f"{reason}: {detail}")
        self.reason = reason


class _HttpFailure(Exception):
    """The service answered with an HTTP error status (it is there, but this request failed)."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"HTTP {status}: {detail}")
        self.status = status


@dataclass(frozen=True, slots=True)
class Encoded:
    """What one call gave for its texts, by the digest of each text: a vector, a token count past the limit, or the reason a text failed alone."""

    vectors: Mapping[str, EncodedVector] = field(default_factory=dict)
    over_limit: Mapping[str, int] = field(default_factory=dict)
    failed: Mapping[str, str] = field(default_factory=dict)


class TextEmbedder(Protocol):
    def check_identity(self) -> None: ...

    def encode(self, texts: Sequence[str]) -> Encoded: ...


Opener = Callable[[urllib.request.Request, float], Any]


def _open(request: urllib.request.Request, timeout: float) -> Any:
    return urllib.request.urlopen(request, timeout=timeout)  # noqa: S310 -- an internal, configured address


class HttpEmbedder:
    """The client of ``bge-embed``: ``check_identity()`` before a round, ``encode(texts)`` for it."""

    def __init__(self, url: str, *, timeout: float = _TIMEOUT_SECONDS, batch: int = BATCH_TEXTS, opener: Opener = _open) -> None:
        if not url.strip():
            raise ValueError("the embedder needs an address")
        if batch < 1:
            raise ValueError("a batch holds at least one text")
        self._url = url.strip().rstrip("/")
        self._timeout = timeout
        self._batch = batch
        self._open = opener

    @classmethod
    def from_environment(cls, environ: Mapping[str, str]) -> HttpEmbedder | None:
        value = environ.get(EMBED_URL_ENV, "").strip()
        return cls(value) if value else None

    @property
    def url(self) -> str:
        return self._url

    # -- identity ------------------------------------------------------------------------------------------------------

    def check_identity(self) -> None:
        """Raises :class:`EmbedderUnavailable` unless the service names this profile, this model revision and 1024 dimensions."""
        request = urllib.request.Request(self._url + "/healthz", method="GET")
        body = self._call(request, _HEALTH_TIMEOUT_SECONDS)
        if not isinstance(body, dict):
            raise EmbedderUnavailable("identity_unreadable", "/healthz answered something that is not an object")
        profile, model, dimensions = body.get("profile"), body.get("model"), body.get("dimensions")
        if profile != EMBEDDING_PROFILE or not isinstance(model, str) or not model.endswith("@" + MODEL_REVISION) or dimensions != DIMENSIONS:
            raise EmbedderUnavailable(
                "identity_refused",
                f"the service at {self._url} is profile {profile!r}, model {model!r}, {dimensions!r} dimensions; the precedents need "
                f"{EMBEDDING_PROFILE!r} at revision {MODEL_REVISION}, {DIMENSIONS} dimensions (the temporary int8 norm-embed is not it)")

    # -- encoding ------------------------------------------------------------------------------------------------------

    def encode(self, texts: Sequence[str]) -> Encoded:
        """The vectors of ``texts`` (deduplicated by digest), in requests of at most ``batch`` texts."""
        by_digest: dict[str, str] = {}
        for value in texts:
            by_digest.setdefault(input_sha256(value), value)
        vectors: dict[str, EncodedVector] = {}
        over_limit: dict[str, int] = {}
        failed: dict[str, str] = {}
        digests = list(by_digest)
        for start in range(0, len(digests), self._batch):
            chunk = digests[start:start + self._batch]
            try:
                self._encode_batch(chunk, by_digest, vectors, over_limit, failed)
            except _HttpFailure as batch_failure:
                if len(chunk) == 1:
                    failed[chunk[0]] = str(batch_failure)
                    continue
                for digest in chunk:     # one text may be what the service fails on: the others are not to pay for it
                    try:
                        self._encode_batch([digest], by_digest, vectors, over_limit, failed)
                    except _HttpFailure as alone:
                        failed[digest] = str(alone)
        return Encoded(vectors, over_limit, failed)

    def _encode_batch(
        self, digests: list[str], by_digest: Mapping[str, str],
        vectors: dict[str, EncodedVector], over_limit: dict[str, int], failed: dict[str, str],
    ) -> None:
        payload = json.dumps({"texts": [by_digest[digest] for digest in digests]}, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            self._url + "/v1/embed", data=payload, method="POST", headers={"Content-Type": "application/json"})
        body = self._call(request, self._timeout)
        answered = body.get("vectors") if isinstance(body, dict) else None
        counts = body.get("token_counts") if isinstance(body, dict) else None
        if not isinstance(answered, list) or len(answered) != len(digests):
            raise EmbedderUnavailable("answer_malformed", f"{len(digests)} texts were sent and the answer is not {len(digests)} vectors")
        if not isinstance(counts, list) or len(counts) != len(digests):
            raise EmbedderUnavailable(
                "token_counts_missing", "the service answers no token count for each text: it is older than FORK-L3 and cannot say which text it cut")
        for digest, values, count in zip(digests, answered, counts, strict=True):
            if not isinstance(count, int) or isinstance(count, bool) or count < 1:
                raise EmbedderUnavailable("answer_malformed", f"a token count is {count!r}, not a positive whole number")
            if count > MAX_TOKENS:
                over_limit[digest] = count
                continue
            if not isinstance(values, list):
                failed[digest] = "the vector is not a list of numbers"
                continue
            try:
                vectors[digest] = vector_from_values(digest, values)
            except ValueError as exc:
                failed[digest] = str(exc)

    def _call(self, request: urllib.request.Request, timeout: float) -> Any:
        try:
            with self._open(request, timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            # A failure the texts may cause (the encoder failed, a text or the body refused): the batch is asked again text by text, so one text
            # cannot hold the queue. Anything else (a wrong path, a method refused) is the address that is wrong, and no text is to blame.
            if exc.code >= 500 or exc.code in _TEXT_STATUSES:
                raise _HttpFailure(exc.code, _detail(exc)) from None
            raise EmbedderUnavailable("request_refused", f"HTTP {exc.code} from {request.full_url}: {_detail(exc)}") from None
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:  # a dropped or cut answer is no answer
            raise EmbedderUnavailable("no_answer", f"{request.full_url}: {type(exc).__name__}: {exc}") from None
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise EmbedderUnavailable("answer_malformed", f"{request.full_url} answered something that is not JSON") from None


def _detail(error: urllib.error.HTTPError) -> str:
    try:
        return error.read().decode("utf-8", "replace")[:200]
    except Exception:  # noqa: BLE001 - the status alone is enough
        return ""
