"""The resident run-time embedder (`FORK-L2-RESIDENT-EMBEDDER`): the corpus' own model, answering inside a run.

The service ``bge-embed`` of ``infra/deploy/compose.server.yml`` runs this file, mounted read-only, in the norms-worker image -- the
image that holds the frozen ``bge-m3-dense-v1`` runtime (BAAI/bge-m3 at the pinned revision, fp32, CLS pooling, unit norm,
512 tokens) and the ``auditmanager.norms`` package. The vectors come from ``BgeM3Encoder``, **the encoder the corpus was built
with**, so a query and the corpus windows are made by one model; the temporary int8 ``norm-embed`` only approximated it.

Protocol -- the one ``norm-embed`` serves, so the worker's client (``auditmanager.norms.semantic.embed_text``) is unchanged and
only ``AUDITMANAGER_NORM_EMBED_URL`` moves:

* ``POST /v1/embed`` ``{"texts": [str, ...]}`` (1 to ``MAX_TEXTS``) → ``{"vectors": [[1024 floats], ...], "token_counts": [int, ...]}``;
  a text longer than 512 tokens is truncated there, as ``norm-embed`` truncates it, and its own count says so: the norms client reads
  the vectors only, and the precedents' encode pass (`FORK-L3`) sets such a text aside instead of keeping the vector of its first 512
  tokens (`ADR-0029` decision 8);
* ``GET /healthz`` → ``{"status": "ok", "model": ..., "profile": ..., "dimensions": 1024}``.

One inference at a time (a lock): the threads are the container's (``EMBED_THREADS``, the compose service's CPUs), and two
requests at once would only share them. Nothing is logged but the request shape. No database; the stack's network only.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Protocol

DIMENSIONS = 1024
MAX_TEXTS = 32
MAX_BODY_BYTES = 4_000_000
SELF_CHECK = ("катет углового сварного шва", "минимальный катет сварного шва", "лестница жилого дома")


class Encoder(Protocol):
    def encode(self, texts: list[str]) -> list[bytes]: ...

    def count_tokens(self, text: str) -> int: ...


def _unpack(packed: bytes) -> list[float]:
    from auditmanager.norms.embedding import vectors

    vectors.require_unit(packed)
    return list(vectors.unpack(packed))


class Service:
    def __init__(self, encoder: Encoder, unpack: Any = _unpack) -> None:
        self._encoder = encoder
        self._unpack = unpack
        self._lock = threading.Lock()

    def embed(self, texts: list[str]) -> list[list[float]]:
        with self._lock:
            packed = self._encoder.encode(texts)
        if len(packed) != len(texts):
            raise RuntimeError(f"the encoder answered {len(packed)} vectors for {len(texts)} texts")
        rows = [self._unpack(item) for item in packed]
        if any(len(row) != DIMENSIONS for row in rows):
            raise RuntimeError("a vector of the wrong dimension")
        return rows

    def count_tokens(self, texts: list[str]) -> list[int]:
        """Each text's length in the model's tokens, special tokens included and nothing cut (the encoder's own count)."""
        return [int(self._encoder.count_tokens(text)) for text in texts]


def self_check(service: Service) -> None:
    """At start: three vectors of the right shape, and similar texts nearer than unrelated ones."""
    a, b, c = service.embed(list(SELF_CHECK))
    near = sum(x * y for x, y in zip(a, b))
    far = sum(x * y for x, y in zip(a, c))
    if not near > far:
        raise SystemExit(f"self-check: similar texts are not nearer ({near:.3f} <= {far:.3f})")
    print(f"bge-embed self-check ok: near {near:.3f} > far {far:.3f}", flush=True)


def handler(service: Service, identity: dict[str, Any]) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "bge-embed/1"

        def _send(self, status: int, body: dict[str, Any]) -> None:
            payload = json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/healthz":
                self._send(200, {"status": "ok", **identity})
            else:
                self._send(404, {"error": "not_found"})

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/v1/embed":
                self._send(404, {"error": "not_found"})
                return
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 < length <= MAX_BODY_BYTES:
                self._send(413, {"error": "body_size"})
                return
            try:
                texts = json.loads(self.rfile.read(length).decode("utf-8")).get("texts")
            except (ValueError, AttributeError):
                self._send(400, {"error": "body_invalid"})
                return
            if (not isinstance(texts, list) or not 1 <= len(texts) <= MAX_TEXTS
                    or any(not isinstance(item, str) or not item.strip() for item in texts)):
                self._send(400, {"error": "texts_invalid"})
                return
            try:
                self._send(200, {"vectors": service.embed(texts), "token_counts": service.count_tokens(texts)})
            except Exception as error:  # noqa: BLE001 -- answered as a failure, never as a vector
                self._send(500, {"error": "embed_failed", "detail": f"{type(error).__name__}: {error}"[:200]})

        def log_message(self, fmt: str, *args: Any) -> None:
            sys.stderr.write("bge-embed %s %s\n" % (self.command, self.path))

    return Handler


def main() -> None:
    from auditmanager.norms.embedding.encoder import BgeM3Encoder
    from auditmanager.norms.embedding.profile import EMBEDDING_PROFILE, MODEL_REPOSITORY, MODEL_REVISION

    threads = int(os.environ.get("EMBED_THREADS", "8"))
    service = Service(BgeM3Encoder.load(threads=threads))
    self_check(service)
    identity = {"model": f"{MODEL_REPOSITORY}@{MODEL_REVISION}", "profile": EMBEDDING_PROFILE, "dimensions": DIMENSIONS,
                "threads": threads}
    port = int(os.environ.get("EMBED_PORT", "8080"))
    ThreadingHTTPServer(("0.0.0.0", port), handler(service, identity)).serve_forever()  # noqa: S104 -- the stack's network only


if __name__ == "__main__":
    main()
