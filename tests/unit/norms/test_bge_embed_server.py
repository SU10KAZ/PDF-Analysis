"""`FORK-L2-RESIDENT-EMBEDDER`: `infra/norms-worker/embed_server.py` speaks `norm-embed`'s protocol over the corpus' encoder.

A fake encoder stands in for ``BgeM3Encoder`` (the model lives only in the norms-worker image). What is held: the worker's own
client (``auditmanager.norms.semantic.embed_text``) gets a unit vector from it unchanged; a body the protocol refuses is a 4xx,
never a vector; an encoder failure is a 500; the self-check refuses a model whose similar texts are not nearer.
"""

from __future__ import annotations

import importlib.util
import json
import math
import struct
import sys
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from auditmanager.norms.semantic import embed_text

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("embed_server", ROOT / "infra/norms-worker/embed_server.py")
assert spec and spec.loader
server = importlib.util.module_from_spec(spec)
sys.modules["embed_server"] = server
spec.loader.exec_module(server)


def _unit(seed: float) -> list[float]:
    raw = [math.sin(seed * (i + 1)) for i in range(server.DIMENSIONS)]
    norm = math.sqrt(sum(v * v for v in raw))
    return [v / norm for v in raw]


class FakeEncoder:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[list[str]] = []
        self.fail = fail

    def encode(self, texts: list[str]) -> list[bytes]:
        self.calls.append(texts)
        if self.fail:
            raise RuntimeError("model gone")
        return [struct.pack(f"<{server.DIMENSIONS}f", *_unit(len(t) / 10)) for t in texts]

    def count_tokens(self, text: str) -> int:
        return 2 + len(text) * 100   # two special tokens; "ccccc..." of six characters is over 512


def _unpack(packed: bytes) -> list[float]:
    return list(struct.unpack(f"<{server.DIMENSIONS}f", packed))


@pytest.fixture
def running() -> Iterator[tuple[str, FakeEncoder]]:
    encoder = FakeEncoder()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.handler(server.Service(encoder, _unpack), {"model": "fake"}))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}", encoder
    finally:
        httpd.shutdown()


def _post(url: str, body: bytes) -> tuple[int, dict]:
    request = urllib.request.Request(url + "/v1/embed", data=body, method="POST", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_the_workers_own_client_gets_a_unit_vector(running: tuple[str, FakeEncoder]) -> None:
    url, encoder = running
    vector = embed_text(url, "минимальный катет сварного шва")
    assert len(vector) == 1024 and abs(math.sqrt(sum(v * v for v in vector)) - 1.0) < 1e-6
    assert encoder.calls == [["минимальный катет сварного шва"]]


@pytest.mark.parametrize("body", [b"not json", b'{"texts": []}', b'{"texts": [" "]}', b'{"texts": [1]}',
                                  json.dumps({"texts": ["a"] * 33}).encode()])
def test_a_body_the_protocol_refuses_is_a_4xx(running: tuple[str, FakeEncoder], body: bytes) -> None:
    url, encoder = running
    status, answer = _post(url, body)
    assert status == 400 and "vectors" not in answer
    assert encoder.calls == []


def test_a_batch_is_one_call_in_order(running: tuple[str, FakeEncoder]) -> None:
    url, encoder = running
    status, answer = _post(url, json.dumps({"texts": ["a", "bb", "ccc"]}).encode())
    assert status == 200 and len(answer["vectors"]) == 3 and encoder.calls == [["a", "bb", "ccc"]]
    assert answer["token_counts"] == [102, 202, 302]


def test_a_text_over_the_token_limit_is_answered_with_its_own_count(running: tuple[str, FakeEncoder]) -> None:
    """`FORK-L3`: the server still truncates (the norms client reads the vectors only), and says how long each text was, so the
    precedents' encode pass can set a text over 512 tokens aside (`ADR-0029` decision 8)."""
    url, _ = running
    status, answer = _post(url, json.dumps({"texts": ["a", "cccccc"]}).encode())
    assert status == 200 and len(answer["vectors"]) == 2 and answer["token_counts"] == [102, 602]


def test_an_encoder_failure_is_a_500_never_a_vector() -> None:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.handler(server.Service(FakeEncoder(fail=True), _unpack), {}))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        status, answer = _post(f"http://127.0.0.1:{httpd.server_address[1]}", b'{"texts": ["a"]}')
    finally:
        httpd.shutdown()
    assert status == 500 and answer["error"] == "embed_failed"


def test_the_self_check_refuses_a_model_whose_similar_texts_are_not_nearer() -> None:
    class Backwards:
        def encode(self, texts: list[str]) -> list[bytes]:
            first = _unit(1.0)
            return [struct.pack(f"<{server.DIMENSIONS}f", *v) for v in (first, [-x for x in first], first)]

    with pytest.raises(SystemExit, match="not nearer"):
        server.self_check(server.Service(Backwards(), _unpack))


def test_the_precedents_client_reads_this_server_whole() -> None:
    """`FORK-L3`: the precedents' client against this server (not a stand-in for either side): the identity ``main`` serves is accepted, the
    vectors are the encoder's float32 values held to the stand's bytes, and a text over 512 tokens is set aside by the count this server gives."""
    import hashlib

    from auditmanager.norms.embedding.profile import EMBEDDING_PROFILE, MODEL_REPOSITORY, MODEL_REVISION
    from auditmanager.precedents.vectors.embedder import HttpEmbedder
    from auditmanager.precedents.vectors.intents import input_sha256

    identity = {"model": f"{MODEL_REPOSITORY}@{MODEL_REVISION}", "profile": EMBEDDING_PROFILE, "dimensions": server.DIMENSIONS, "threads": 1}
    encoder = FakeEncoder()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.handler(server.Service(encoder, _unpack), identity))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        embedder = HttpEmbedder(f"http://127.0.0.1:{httpd.server_address[1]}", batch=2)
        embedder.check_identity()
        encoded = embedder.encode(["a", "bb", "cccccc"])
    finally:
        httpd.shutdown()
    assert encoder.calls == [["a", "bb"], ["cccccc"]], "batches of the client's size, each text once"
    assert set(encoded.over_limit) == {input_sha256("cccccc")} and encoded.over_limit[input_sha256("cccccc")] == 602
    expected = struct.unpack(f"<{server.DIMENSIONS}f", struct.pack(f"<{server.DIMENSIONS}f", *_unit(0.2)))
    vector = encoded.vectors[input_sha256("bb")]
    assert vector.values == expected, "the float32 values the encoder packed, exactly"
    assert vector.embedding_sha256 == hashlib.sha256(struct.pack(f"!{server.DIMENSIONS}f", *expected)).hexdigest()
    assert not encoded.failed


def test_the_precedents_client_refuses_a_server_of_another_identity(running: tuple[str, FakeEncoder]) -> None:
    from auditmanager.precedents.vectors.embedder import EmbedderUnavailable, HttpEmbedder

    url, encoder = running   # identity {"model": "fake"}: what the int8 norm-embed would not pass either
    with pytest.raises(EmbedderUnavailable):
        HttpEmbedder(url).check_identity()
    assert encoder.calls == []
