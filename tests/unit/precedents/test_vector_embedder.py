"""`FORK-L3`: the precedents' client of the resident ``bge-embed`` -- identity, the token limit, the bytes, and how a failure is told apart.

The service is a stand-in opener (no socket): each request is answered from the test's table, so what is proved is the client's reading of an answer.
"""

from __future__ import annotations

import hashlib
import http.client
import io
import json
import struct
import urllib.error
import urllib.request
from typing import Any

import pytest

from auditmanager.precedents.vectors.embedder import EmbedderUnavailable, HttpEmbedder
from auditmanager.precedents.vectors.intents import EMBEDDING_PROFILE, MAX_TOKENS, MODEL_REVISION, input_sha256

IDENTITY = {"status": "ok", "model": f"BAAI/bge-m3@{MODEL_REVISION}", "profile": EMBEDDING_PROFILE, "dimensions": 1024, "threads": 8}


def _unit(axis: int) -> list[float]:
    values = [0.0] * 1024
    values[axis] = 1.0
    return values


class _Answer(io.BytesIO):
    def __enter__(self) -> _Answer:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


class Service:
    """Answers ``/healthz`` with ``identity`` and ``/v1/embed`` by ``embed(texts) -> (status, body)``; records each request's texts."""

    def __init__(self, embed: Any = None, identity: Any = None) -> None:
        self.identity = IDENTITY if identity is None else identity
        self.embed = embed or (lambda texts: (200, {
            "vectors": [_unit(len(text) % 1024) for text in texts], "token_counts": [len(text) for text in texts]}))
        self.batches: list[list[str]] = []

    def __call__(self, request: urllib.request.Request, timeout: float) -> _Answer:
        if request.full_url.endswith("/healthz"):
            return _Answer(json.dumps(self.identity).encode())
        texts = json.loads(request.data)["texts"]  # type: ignore[arg-type]
        self.batches.append(texts)
        status, body = self.embed(texts)
        payload = json.dumps(body).encode()
        if status != 200:
            raise urllib.error.HTTPError(request.full_url, status, "failed", {}, io.BytesIO(payload))  # type: ignore[arg-type]
        return _Answer(payload)


def test_the_vectors_are_held_to_the_night_encoders_bytes() -> None:
    service = Service()
    encoded = HttpEmbedder("http://bge-embed:8080/", opener=service).encode(["ab", "abc"])
    vector = encoded.vectors[input_sha256("ab")]
    assert vector.values[2] == 1.0 and sum(vector.values) == 1.0
    assert vector.embedding_sha256 == hashlib.sha256(struct.pack("!1024f", *_unit(2))).hexdigest(), "the digest of the big-endian float32 bytes"
    assert set(encoded.vectors) == {input_sha256("ab"), input_sha256("abc")} and not encoded.over_limit and not encoded.failed


def test_a_text_is_sent_once_and_the_texts_go_in_batches() -> None:
    service = Service()
    texts = [f"text {number}" for number in range(10)]
    encoded = HttpEmbedder("http://bge-embed:8080", opener=service, batch=4).encode([*texts, texts[0]])
    assert [len(batch) for batch in service.batches] == [4, 4, 2]
    assert len(encoded.vectors) == 10


def test_a_text_past_the_token_limit_is_set_aside_with_its_count_and_not_kept_cut() -> None:
    long_text = "x" * (MAX_TOKENS + 1)
    encoded = HttpEmbedder("http://e", opener=Service()).encode(["short", long_text])
    assert encoded.over_limit == {input_sha256(long_text): MAX_TOKENS + 1}
    assert set(encoded.vectors) == {input_sha256("short")}


@pytest.mark.parametrize(("identity", "why"), [
    ({**IDENTITY, "profile": "norm-embed-int8"}, "another profile"),
    ({**IDENTITY, "model": "BAAI/bge-m3@0000000000000000000000000000000000000000"}, "another revision"),
    ({**IDENTITY, "dimensions": 768}, "another size"),
    ({"status": "ok"}, "the int8 service names no profile"),
])
def test_a_service_that_is_not_the_profiles_encoder_is_refused(identity: dict[str, Any], why: str) -> None:
    with pytest.raises(EmbedderUnavailable) as refused:
        HttpEmbedder("http://e", opener=Service(identity=identity)).check_identity()
    assert refused.value.reason == "identity_refused", why


def test_the_profiles_encoder_is_accepted() -> None:
    HttpEmbedder("http://e", opener=Service()).check_identity()


def test_a_service_that_answers_no_token_counts_is_refused_as_older() -> None:
    old = Service(embed=lambda texts: (200, {"vectors": [_unit(0) for _ in texts]}))
    with pytest.raises(EmbedderUnavailable) as refused:
        HttpEmbedder("http://e", opener=old).encode(["a"])
    assert refused.value.reason == "token_counts_missing"


@pytest.mark.parametrize("failure", [
    urllib.error.URLError(ConnectionRefusedError(111, "refused")),
    http.client.IncompleteRead(b"{\"vectors\": [", 4096),   # the service dropped the answer half-way: not an OSError
    http.client.RemoteDisconnected("Remote end closed connection without response"),
])
def test_no_answer_is_the_service_unavailable_and_counts_against_no_text(failure: Exception) -> None:
    def down(request: urllib.request.Request, timeout: float) -> Any:
        raise failure

    with pytest.raises(EmbedderUnavailable) as refused:
        HttpEmbedder("http://e", opener=down).encode(["a"])
    assert refused.value.reason == "no_answer"


def test_a_failed_batch_is_asked_again_one_text_at_a_time_and_only_the_text_that_fails_alone_counts() -> None:
    def embed(texts: list[str]) -> tuple[int, dict[str, Any]]:
        if "poison" in texts:
            return 500, {"error": "embed_failed", "detail": "RuntimeError: boom"}
        return 200, {"vectors": [_unit(1) for _ in texts], "token_counts": [3 for _ in texts]}

    service = Service(embed=embed)
    encoded = HttpEmbedder("http://e", opener=service).encode(["a", "poison", "b"])
    assert set(encoded.vectors) == {input_sha256("a"), input_sha256("b")}
    assert list(encoded.failed) == [input_sha256("poison")] and "HTTP 500" in encoded.failed[input_sha256("poison")]
    assert len(service.batches) == 4, "the batch, then each of its three texts alone"


def test_a_vector_that_is_not_of_unit_norm_fails_its_text_alone() -> None:
    def embed(texts: list[str]) -> tuple[int, dict[str, Any]]:
        return 200, {"vectors": [[0.5] * 1024 if text == "bad" else _unit(0) for text in texts], "token_counts": [3 for _ in texts]}

    encoded = HttpEmbedder("http://e", opener=Service(embed=embed)).encode(["good", "bad"])
    assert set(encoded.vectors) == {input_sha256("good")}
    assert "norm" in encoded.failed[input_sha256("bad")]


def test_a_path_the_service_does_not_serve_is_a_fault_of_the_address_not_of_a_text() -> None:
    wrong = Service(embed=lambda texts: (404, {"error": "not_found"}))
    with pytest.raises(EmbedderUnavailable) as refused:
        HttpEmbedder("http://e", opener=wrong).encode(["a"])
    assert refused.value.reason == "request_refused"


@pytest.mark.parametrize("status", [400, 413])
def test_a_text_the_service_refuses_fails_alone_and_does_not_hold_the_queue(status: int) -> None:
    def embed(texts: list[str]) -> tuple[int, dict[str, Any]]:
        if "refused" in texts:
            return status, {"error": "texts_invalid"}
        return 200, {"vectors": [_unit(2) for _ in texts], "token_counts": [3 for _ in texts]}

    encoded = HttpEmbedder("http://e", opener=Service(embed=embed)).encode(["a", "refused"])
    assert set(encoded.vectors) == {input_sha256("a")} and f"HTTP {status}" in encoded.failed[input_sha256("refused")]


def test_the_address_comes_from_the_norms_variable_and_blank_is_none() -> None:
    assert HttpEmbedder.from_environment({}) is None
    assert HttpEmbedder.from_environment({"AUDITMANAGER_NORM_EMBED_URL": "  "}) is None
    embedder = HttpEmbedder.from_environment({"AUDITMANAGER_NORM_EMBED_URL": "http://bge-embed:8080/"})
    assert embedder is not None and embedder.url == "http://bge-embed:8080"
