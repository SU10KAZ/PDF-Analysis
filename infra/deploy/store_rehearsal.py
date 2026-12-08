"""The rehearsal of the switch to the external store (`FORK-LS3` step 4): the product's own client, from the api image.

Run by ``infra/deploy/move-objects.sh rehearse`` in a one-off ``api`` container while the site still runs on the
in-stack store. The target comes in ``DST_S3_*`` (the commented block of ``alpha.env``), with a tenant joined to the
key as ``<tenant>:<key>`` -- the form ``switch-store.sh`` writes into the live line. The client is ``S3BlobStore``
built by ``S3StorageSettings.from_env``: the product's settings as they stand (one attempt, a 5 s connect and a 30 s
read timeout), and botocore's default request checksums, as the product sends them. A failed call is counted and
never retried: the counts are the measurement the ``max_attempts`` decision waits for.

In order:

1. ``check_access``, the call of ``deploy.sh``'s guard ``external-store-answers``.
2. A seeded sample of ``available`` Blobs from PostgreSQL (the api's own ``DATABASE_URL``), each read from the
   target in full (``read``: re-hashed against the object's recorded digest, and the size and digest must equal the
   row's) and by a window (``open_stream``, the first 64 KiB, the way a page of a document is fetched).
3. Writes, as the product writes: ``stage_temporary`` of a small body (``small``) and a large one (``put``), each one
   ``PutObject``, and of a
   large stream (boto3's managed upload: multipart above 8 MiB), each read back by ``verify_temporary`` and removed by
   ``discard_temporary``; and the adapter's own multipart upload (``begin_multipart``, two full parts and a short
   one, ``abort_multipart``). Nothing is published: every write stays a temporary of this run's own tokens.
4. The proof that it left nothing: no temporary object and no open multipart upload of any token it used.

Reports in ``/out``: ``rehearse-reads.tsv`` and ``rehearse-writes.tsv`` (one line per call: what, size,
milliseconds, ``ok`` or the error's type); the summary on stdout. Nothing here prints a key or a secret. Exit 0
when every call passed and nothing was left; 1 otherwise; 2 when refused before the first call to the store.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import os
import secrets
import statistics
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any, Callable

import object_move  # beside this file: the target's values, and the plain client that looks for what is left

OUT = Path(os.environ.get("MOVE_OUT", "/out"))
MIB = 1024 * 1024
WINDOW_BYTES = 64 * 1024
MEDIA_TYPE = "application/octet-stream"


class RowMismatch(Exception):
    """The bytes read do not match the database row (its size or its sha256)."""


def product_store(environ: dict[str, str] | None = None) -> tuple[Any, dict[str, str]]:
    """``S3BlobStore`` with the product's settings, built from the target's values as the switch writes them."""
    from auditmanager.storage import S3BlobStore, S3StorageSettings

    env = object_move.env_from("DST_", "target", environ)
    return S3BlobStore(S3StorageSettings.from_env(env)), env


def sample_from_database(seed: str, count: int) -> list[tuple[str, int, str]]:
    """``count`` available Blobs, ordered by a hash of the seed: the same seed gives the same sample."""
    import psycopg

    url = os.environ.get("DATABASE_URL", "").replace("postgresql+psycopg://", "postgresql://", 1)
    if not url:
        raise object_move.MoveRefused("DATABASE_URL is unset in the container; the sample cannot be read")
    with psycopg.connect(url) as connection:
        rows = connection.execute(
            "SELECT blob_id, size_bytes, sha256 FROM blob WHERE state = 'available' "
            "ORDER BY md5(blob_id || %s), blob_id LIMIT %s", (seed, count)).fetchall()
    return [(str(blob_id), int(size), str(sha)) for blob_id, size, sha in rows]


def timed(call: Callable[[], Any]) -> tuple[float, str, Any]:
    """Milliseconds, ``ok`` or the type of the error, and the value. Every failure is a finding, never a skip."""
    started = time.monotonic()
    try:
        value = call()
    except Exception as error:  # noqa: BLE001 - counted by its type; the message may name a key
        return (time.monotonic() - started) * 1000, type(error).__name__, None
    return (time.monotonic() - started) * 1000, "ok", value


def rehearse_reads(store: Any, sample: list[tuple[str, int, str]]) -> list[tuple[str, int, str, float, str]]:
    from auditmanager.storage import BlobId

    rows: list[tuple[str, int, str, float, str]] = []
    for blob_id, size, sha in sample:
        def whole(blob_id: str = blob_id, size: int = size, sha: str = sha) -> None:
            data = store.read(BlobId(blob_id))
            if len(data) != size or hashlib.sha256(data).hexdigest() != sha:
                raise RowMismatch()

        ms, outcome, _ = timed(whole)
        rows.append((blob_id, size, "read", ms, outcome))
        if size == 0:
            continue

        def window(blob_id: str = blob_id, size: int = size, sha: str = sha) -> None:
            last = min(size, WINDOW_BYTES) - 1
            got = sum(len(chunk) for chunk in store.open_stream(
                BlobId(blob_id), expected_sha256=sha, expected_size=size, window=(0, last)))
            if got != last + 1:
                raise RowMismatch()

        ms, outcome, _ = timed(window)
        rows.append((blob_id, size, "window", ms, outcome))
    return rows


def rehearse_writes(store: Any, rounds: int, big: int) -> tuple[list[tuple[str, int, float, str]], list[Any], list[str]]:
    """Every write of the product, ``rounds`` times; returns the calls, the temporaries and the multipart tokens."""
    from auditmanager.storage import ROLE_SOURCE_DOCUMENT, TemporaryBlob
    from auditmanager.storage.public import MULTIPART_PART_BYTES_MAX, new_multipart_token

    calls: list[tuple[str, int, float, str]] = []
    temporaries: list[Any] = []
    multipart: list[str] = []
    for _ in range(rounds):
        for kind, size in (("small", 1024), ("put", big), ("stream", big)):
            data = os.urandom(size)
            sha = hashlib.sha256(data).hexdigest()
            temporary = TemporaryBlob(upload_token=f"rehearse-{secrets.token_hex(12)}", declared_sha256=sha,
                                      declared_size=size, role=ROLE_SOURCE_DOCUMENT, media_type=MEDIA_TYPE)
            temporaries.append(temporary)
            ms, outcome, _ = timed(lambda: store.stage_temporary(
                io.BytesIO(data) if kind == "stream" else data, declared_sha256=sha, declared_size=size,
                role=ROLE_SOURCE_DOCUMENT, media_type=MEDIA_TYPE, upload_token=temporary.upload_token))
            calls.append((f"{kind}-stage", size, ms, outcome))
            if outcome == "ok":
                ms, outcome, _ = timed(lambda: store.verify_temporary(temporary))
                calls.append((f"{kind}-verify", size, ms, outcome))
            ms, outcome, _ = timed(lambda: store.discard_temporary(temporary))
            calls.append((f"{kind}-discard", size, ms, outcome))
        token = new_multipart_token()
        multipart.append(token)
        ms, outcome, _ = timed(lambda: store.begin_multipart(token))
        calls.append(("multipart-begin", 0, ms, outcome))
        part = min(big, MULTIPART_PART_BYTES_MAX)
        for number, size in enumerate((part, part, MIB), start=1):
            data = os.urandom(size)
            ms, outcome, _ = timed(lambda: store.upload_part(token, number, data))
            calls.append(("multipart-part", size, ms, outcome))
        ms, outcome, _ = timed(lambda: store.abort_multipart(token))
        calls.append(("multipart-abort", 0, ms, outcome))
    return calls, temporaries, multipart


def left_behind(store: Any, client: Any, bucket: str, temporaries: list[Any], multipart: list[str]) -> list[str]:
    """Every token of this run that still names an object or an open multipart upload."""
    left = [t.upload_token for t in temporaries if store.temporary_exists(t)]
    left += [token for token in multipart if store.abort_multipart(token)]  # removes what it finds, and says so
    tokens = [t.upload_token for t in temporaries] + multipart
    for page in client.get_paginator("list_multipart_uploads").paginate(Bucket=bucket):
        for upload in page.get("Uploads") or []:
            left += [f"{token} (open upload)" for token in tokens if token in upload["Key"]]
    return sorted(set(left))


def _spread(values: list[float]) -> str:
    if not values:
        return "none"
    ordered = sorted(values)
    p95 = ordered[min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))]
    return f"p50 {statistics.median(ordered):.0f} ms, p95 {p95:.0f} ms, max {ordered[-1]:.0f} ms"


def _failures(outcomes: list[str]) -> str:
    counted = Counter(o for o in outcomes if o != "ok")
    return ", ".join(f"{name} {n}" for name, n in sorted(counted.items())) or "none"


def _write(name: str, text: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(text, encoding="utf-8")


def _say(line: str) -> None:
    print(line, flush=True)


def rehearse(args: argparse.Namespace, sample_source: Callable[[str, int], list[tuple[str, int, str]]]) -> int:
    store, env = product_store()
    ms, outcome, _ = timed(store.check_access)
    if outcome != "ok":
        _say(f"STORAGE-ACCESS FAILED: {outcome} ({ms:.0f} ms); deploy.sh's guard external-store-answers would "
             "refuse the switch. Nothing else was tried.")
        return 1
    _say(f"STORAGE-ACCESS OK ({ms:.0f} ms): the call of deploy.sh's guard external-store-answers")

    sample = sample_source(args.seed, args.sample)
    # >>> guard: sample-not-empty
    if not sample:
        _say("FAILED: the database gave no available Blob to read, so no read was rehearsed")
        return 1
    # <<< guard: sample-not-empty
    reads = rehearse_reads(store, sample)
    _write("rehearse-reads.tsv", "".join(f"{b}\t{s}\t{what}\t{ms:.0f}\t{o}\n" for b, s, what, ms, o in reads))
    for what in ("read", "window"):
        rows = [r for r in reads if r[2] == what]
        ok = [r[3] for r in rows if r[4] == "ok"]
        _say(f"{what}: {len(rows)} calls, {len(ok)} ok, failed: {_failures([r[4] for r in rows])}; {_spread(ok)}")
    _say(f"sample: seed {args.seed}, {len(sample)} Blobs, {sum(s for _, s, _ in sample)} bytes")

    calls, temporaries, multipart = rehearse_writes(store, args.rounds, args.write_mib * MIB)
    _write("rehearse-writes.tsv", "".join(f"{what}\t{size}\t{ms:.0f}\t{o}\n" for what, size, ms, o in calls))
    for what in dict.fromkeys(c[0] for c in calls):
        rows = [c for c in calls if c[0] == what]
        ok = [c for c in rows if c[3] == "ok"]
        speed = ""
        if ok and rows[0][1] >= MIB and what.endswith(("-stage", "-verify", "-part")):
            seconds = sum(c[2] for c in ok) / 1000
            speed = f"; {sum(c[1] for c in ok) / MIB / seconds:.1f} MiB/s" if seconds else ""
        _say(f"{what}: {len(rows)} calls, {len(ok)} ok, failed: {_failures([c[3] for c in rows])}; "
             f"{_spread([c[2] for c in ok])}{speed}")

    left = left_behind(store, object_move.client_for(env), env["S3_BUCKET"], temporaries, multipart)
    _write("rehearse-left.txt", "".join(f"{token}\n" for token in left))
    failed = [r for r in reads if r[4] != "ok"] + [c for c in calls if c[3] != "ok"]
    _say(f"left in the target by this rehearsal: {len(left)}")
    # >>> guard: rehearsal-leaves-nothing
    if left:
        _say("FAILED: the rehearsal left objects or open uploads in the target (rehearse-left.txt); "
             "a verify of the move would show them")
        return 1
    # <<< guard: rehearsal-leaves-nothing
    if failed:
        _say(f"FAILED: {len(failed)} of {len(reads) + len(calls)} calls failed with one attempt (the tsv files)")
        return 1
    _say(f"PASSED: {len(reads) + len(calls)} calls, none failed, with one attempt")
    return 0


def main(argv: list[str] | None = None,
         sample_source: Callable[[str, int], list[tuple[str, int, str]]] = sample_from_database) -> int:
    parser = argparse.ArgumentParser(prog="store_rehearsal")
    parser.add_argument("--sample", type=int, default=200, help="how many available Blobs to read")
    parser.add_argument("--seed", default=time.strftime("%Y%m%dt%H%M%S", time.gmtime()))
    parser.add_argument("--rounds", type=int, default=3, help="how many times every write is rehearsed")
    parser.add_argument("--write-mib", type=int, default=30, help="the size of the large bodies")
    args = parser.parse_args(argv)
    if not 1 <= args.sample <= 5000 or not 1 <= args.rounds <= 20 or not 6 <= args.write_mib <= 256:
        parser.error("--sample is 1..5000, --rounds 1..20, --write-mib 6..256")
    try:
        return rehearse(args, sample_source)
    except object_move.MoveRefused as refusal:
        print(f"store_rehearsal: refused: {refusal}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
