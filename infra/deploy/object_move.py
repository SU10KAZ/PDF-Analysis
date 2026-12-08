"""Copy every object of the in-stack store into the external bucket and prove the copy (`FORK-LS3`).

Run by ``infra/deploy/move-objects.sh`` inside the ``api`` image, the one place this stack is
guaranteed an interpreter with ``boto3``. The source is the store the ``api`` service is configured
for (its ``S3_*`` environment, the in-stack MinIO while ``ALPHA_S3_MODE=local``); the target comes
in ``DST_S3_*``. Nothing here prints a key or a secret.

**Why not ``mc mirror``.** It drops the content type and the four user-metadata keys, and the
storage adapter refuses an object without them (`infra/deploy/object_attrs.py`). This copies an
object with all five attributes, the way ``S3BlobStore.publish`` wrote them.

**What proves a copy.** The source bytes are hashed while they are read and must equal the
object's recorded ``content-sha256`` and ``content-size``; every request that carries bytes to the
target sends their ``Content-MD5``, which the target checks before it stores anything (the run
proves the target does check it before the first copy: ``target-checks-md5``); the target object
is then read back by ``HEAD`` and its size, type and metadata must equal the source's. An ETag is
never compared: a multipart copy changes it.

**The move fingerprint** (defined in `docs/program/tasks/FORK-LS3-OBJECT-STORAGE.md`): the sorted
lines ``key, size, content-sha256, content-type, blob-id, blob-role, content-size`` of every object,
and the SHA-256 of that text. ``verify`` takes it from both sides and they must be equal.

**It never deletes an object.** The target key reaches other buckets (`R-160l`), so a mistake here
must not be able to remove anything: the only delete-like call is the abort of this tool's own
unfinished multipart upload. A target key the source does not have is reported, never removed.

Commands (each writes its report into ``/out``):

``fingerprint``  the fingerprint of the source and of the target, written to ``/out``.
``copy``         copy every object whose target copy is absent or differs; equal ones are skipped,
                 so a broken run is resumed by running it again.
``verify``       the two fingerprints, equal or not; ``--read-back N`` also reads ``N`` target
                 objects in full (``all`` for every one) and hashes their bytes.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import os
import random
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

import boto3
from botocore.client import Config
from botocore.exceptions import ClientError

#: The four user-metadata keys ``S3BlobStore`` writes (``src/auditmanager/storage/s3.py``).
USER_META_KEYS = ("blob-id", "blob-role", "content-sha256", "content-size")
#: Objects up to this size go in one request; larger ones in parts of this size.
DEFAULT_PART_BYTES = 16 * 1024 * 1024
MIN_PART_BYTES = 5 * 1024 * 1024
#: The prefix of the probe ``target-checks-md5`` sends; a target that checks Content-MD5 stores nothing.
PROBE_PREFIX = "_move-check/"
NAMES = ("S3_ENDPOINT_URL", "S3_REGION", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY", "S3_BUCKET")
OUT = Path(os.environ.get("MOVE_OUT", "/out"))


class MoveRefused(Exception):
    """A premise does not hold; nothing was written to the target."""


class MoveFailed(Exception):
    """A copy was attempted and is not proved."""


@dataclass(frozen=True)
class Side:
    name: str
    client: Any
    bucket: str
    endpoint: str


@dataclass(frozen=True)
class Entry:
    """One object as the fingerprint sees it."""

    key: str
    size: int
    content_type: str
    meta: tuple[str, str, str, str]  # USER_META_KEYS, in that order; "" when absent

    @property
    def sha256(self) -> str:
        return self.meta[2]

    def line(self) -> str:
        blob_id, role, sha, recorded_size = self.meta
        return "\t".join((self.key, str(self.size), sha, self.content_type, blob_id, role, recorded_size))


def client_for(env: dict[str, str], *, attempts: int = 5) -> Any:
    return boto3.client(
        "s3", endpoint_url=env["S3_ENDPOINT_URL"], region_name=env["S3_REGION"],
        aws_access_key_id=env["S3_ACCESS_KEY_ID"], aws_secret_access_key=env["S3_SECRET_ACCESS_KEY"],
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                      connect_timeout=10, read_timeout=120,
                      retries={"max_attempts": attempts, "mode": "standard"},
                      max_pool_connections=32,
                      # The body goes as it is, with the Content-MD5 this tool computes. botocore's default
                      # (`when_supported`) sends every upload as `aws-chunked` with a CRC32 trailer; with a
                      # Content-MD5 beside it, Cloud.ru refused nearly every object over a few MB with
                      # `InvalidDigest` or cut the connection (the first run, 2026-12-07: 1 512 of 32 706).
                      request_checksum_calculation="when_required"),
    )


def env_from(prefix: str, name: str, environ: dict[str, str] | None = None) -> dict[str, str]:
    """The five values of one side; a ``<prefix>S3_TENANT`` is joined to a key without one as ``<tenant>:<key>``,
    Cloud.ru's form (`R-159m`) and the form ``switch-store.sh`` writes into the live line."""
    source = os.environ if environ is None else environ
    env = {n: source.get(prefix + n, "") for n in NAMES}
    missing = [prefix + n for n, v in env.items() if not v]
    if missing:
        raise MoveRefused(f"the {name} is not configured: {', '.join(missing)} empty or unset")
    tenant = source.get(prefix + "S3_TENANT", "")
    if tenant and ":" not in env["S3_ACCESS_KEY_ID"]:
        env["S3_ACCESS_KEY_ID"] = f"{tenant}:{env['S3_ACCESS_KEY_ID']}"
    return env


def side_from_env(prefix: str, name: str, environ: dict[str, str] | None = None) -> Side:
    env = env_from(prefix, name, environ)
    return Side(name, client_for(env), env["S3_BUCKET"], env["S3_ENDPOINT_URL"].rstrip("/"))


def _entry(key: str, head: dict[str, Any]) -> Entry:
    meta = {k.lower(): v for k, v in (head.get("Metadata") or {}).items()}
    return Entry(key, int(head["ContentLength"]), str(head.get("ContentType") or ""),
                 tuple(meta.get(k, "") for k in USER_META_KEYS))  # type: ignore[arg-type]


def list_keys(side: Side) -> list[str]:
    keys: list[str] = []
    for page in side.client.get_paginator("list_objects_v2").paginate(Bucket=side.bucket):
        for item in page.get("Contents") or []:
            key = item["Key"]
            if "\t" in key or "\n" in key:
                raise MoveRefused(f"{side.name}: a key with a tab or a newline: {key!r}")
            keys.append(key)
    return keys


def head(side: Side, key: str) -> Entry | None:
    try:
        return _entry(key, side.client.head_object(Bucket=side.bucket, Key=key))
    except ClientError as error:
        if str(error.response.get("Error", {}).get("Code")) in ("404", "NoSuchKey", "NotFound"):
            return None
        raise


def census(side: Side, jobs: int, keys: Iterable[str] | None = None) -> dict[str, Entry]:
    """Every object of ``side`` with its attributes (one HEAD per object, ``jobs`` at a time)."""
    wanted = list_keys(side) if keys is None else list(keys)
    found: dict[str, Entry] = {}
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        for key, entry in zip(wanted, pool.map(lambda k: head(side, k), wanted)):
            if entry is not None:
                found[key] = entry
    return found


def fingerprint(entries: dict[str, Entry]) -> tuple[str, str]:
    text = "".join(f"{entries[k].line()}\n" for k in sorted(entries))
    return hashlib.sha256(text.encode("utf-8")).hexdigest(), text


def require_distinct(source: Side, target: Side) -> None:
    # >>> guard: distinct-stores
    if source.endpoint == target.endpoint and source.bucket == target.bucket:
        raise MoveRefused("the source and the target are the same bucket; nothing was copied")
    # <<< guard: distinct-stores
    return None


def require_target_writable_once(target: Side) -> str:
    """The target's versioning answer; ``Enabled`` is refused (the erasure tools refuse it, `R-160k`)."""
    status = str(target.client.get_bucket_versioning(Bucket=target.bucket).get("Status") or "")
    # >>> guard: target-not-versioned
    if status not in ("", "Suspended"):
        raise MoveRefused(f"the target bucket's versioning is {status}: the product's erasure tools refuse it "
                          "(R-160k). Nothing was copied.")
    # <<< guard: target-not-versioned
    return status


def require_md5_checked(target: Side) -> None:
    """Send one probe whose Content-MD5 is wrong; the target must refuse it and store nothing."""
    key = f"{PROBE_PREFIX}{uuid.uuid4().hex}"
    body = b"move-check " + uuid.uuid4().bytes
    wrong = base64.b64encode(hashlib.md5(body + b"x").digest()).decode()  # noqa: S324 - the S3 Content-MD5
    accepted = False
    try:
        target.client.put_object(Bucket=target.bucket, Key=key, Body=body, ContentMD5=wrong)
        accepted = True
    except ClientError as error:
        code = str(error.response.get("Error", {}).get("Code"))
        if code not in ("BadDigest", "InvalidDigest"):
            raise
    # >>> guard: target-checks-md5
    if accepted:
        raise MoveRefused(f"the target stored a body whose Content-MD5 was wrong (probe {key}): it does not check "
                          "what it receives, so a copy could not be proved. Nothing else was copied.")
    # <<< guard: target-checks-md5


def _md5(data: bytes) -> str:
    return base64.b64encode(hashlib.md5(data).digest()).decode()  # noqa: S324 - the S3 Content-MD5


def _read_exact(stream: Any, size: int) -> bytes:
    chunks, left = [], size
    while left > 0:
        chunk = stream.read(left)
        if not chunk:
            break
        chunks.append(chunk)
        left -= len(chunk)
    return b"".join(chunks)


def copy_one(source: Side, target: Side, entry: Entry, part_bytes: int) -> None:
    """Copy one object with its five attributes; raise ``MoveFailed`` unless the copy is proved."""
    response = source.client.get_object(Bucket=source.bucket, Key=entry.key)
    read = _entry(entry.key, response)
    if read != entry:
        raise MoveFailed(f"{entry.key}: the source object changed while it was copied")
    body = response["Body"]
    digest, total = hashlib.sha256(), 0
    extra = {"ContentType": entry.content_type} if entry.content_type else {}
    metadata = {k: v for k, v in zip(USER_META_KEYS, entry.meta) if v}
    if entry.size <= part_bytes:
        data = _read_exact(body, entry.size + 1)
        digest.update(data)
        total = len(data)
        if total == entry.size:
            target.client.put_object(Bucket=target.bucket, Key=entry.key, Body=data, ContentMD5=_md5(data),
                                     Metadata=metadata, **extra)
    else:
        upload = target.client.create_multipart_upload(Bucket=target.bucket, Key=entry.key,
                                                       Metadata=metadata, **extra)["UploadId"]
        try:
            parts = []
            while True:
                data = _read_exact(body, part_bytes)
                if not data:
                    break
                digest.update(data)
                total += len(data)
                number = len(parts) + 1
                etag = target.client.upload_part(Bucket=target.bucket, Key=entry.key, UploadId=upload,
                                                 PartNumber=number, Body=data, ContentMD5=_md5(data))["ETag"]
                parts.append({"PartNumber": number, "ETag": etag})
            if total == entry.size:
                target.client.complete_multipart_upload(Bucket=target.bucket, Key=entry.key, UploadId=upload,
                                                        MultipartUpload={"Parts": parts})
            else:
                target.client.abort_multipart_upload(Bucket=target.bucket, Key=entry.key, UploadId=upload)
        except BaseException:
            target.client.abort_multipart_upload(Bucket=target.bucket, Key=entry.key, UploadId=upload)
            raise
    body.close()
    # >>> guard: source-bytes-match
    if total != entry.size or (entry.sha256 and digest.hexdigest() != entry.sha256) \
            or (entry.meta[3] and entry.meta[3] != str(total)):
        raise MoveFailed(f"{entry.key}: the source bytes ({total} bytes, sha256 {digest.hexdigest()[:12]}) do not "
                         f"match what the object records ({entry.size} bytes, sha256 {entry.sha256[:12]})")
    # <<< guard: source-bytes-match
    copied = head(target, entry.key)
    # >>> guard: target-copy-matches
    if copied != entry:
        raise MoveFailed(f"{entry.key}: the target copy does not carry the source's size, type and metadata")
    # <<< guard: target-copy-matches


def _write(name: str, text: str) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / name
    path.write_text(text, encoding="utf-8")
    return path


def _say(line: str) -> None:
    print(line, flush=True)


def cmd_fingerprint(source: Side, target: Side, args: argparse.Namespace) -> int:
    for side in (source, target):
        entries = census(side, args.jobs)
        digest, text = fingerprint(entries)
        _write(f"fingerprint-{side.name}.tsv", text)
        _say(f"{side.name}: {len(entries)} objects, {sum(e.size for e in entries.values())} bytes, "
             f"fingerprint {digest}")
    return 0


def cmd_copy(source: Side, target: Side, args: argparse.Namespace) -> int:
    require_distinct(source, target)
    versioning = require_target_writable_once(target)
    require_md5_checked(target)
    _say(f"target versioning: {versioning or 'never enabled'}; the target checks Content-MD5")
    started = time.monotonic()
    wanted = census(source, args.jobs)
    present = census(target, args.jobs)
    extra = sorted(set(present) - set(wanted))
    todo = [e for k, e in sorted(wanted.items()) if present.get(k) != e]
    unrecorded = sorted(k for k, e in wanted.items() if not e.sha256)
    _say(f"source: {len(wanted)} objects; already equal in the target: {len(wanted) - len(todo)}; "
         f"to copy: {len(todo)} ({sum(e.size for e in todo)} bytes); "
         f"in the target only: {len(extra)}; without content-sha256: {len(unrecorded)}")
    _write("target-only.txt", "".join(f"{k}\n" for k in extra))
    _write("unrecorded.txt", "".join(f"{k}\n" for k in unrecorded))
    failed: list[str] = []
    done, moved, lock = 0, 0, threading.Lock()
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures = {pool.submit(copy_one, source, target, e, args.part_bytes): e for e in todo}
        for future in as_completed(futures):
            entry = futures[future]
            ok = True
            try:
                future.result()
            except (MoveFailed, ClientError, OSError) as error:
                failed.append(f"{entry.key}\t{error}")
                ok = False
            with lock:
                done += 1
                moved += entry.size if ok else 0
                if done % 500 == 0:
                    _say(f"  {done}/{len(todo)} objects, {moved} bytes copied, {len(failed)} failed, "
                         f"{time.monotonic() - started:.0f} s")
    _write("copy-failed.txt", "".join(f"{line}\n" for line in sorted(failed)))
    _say(f"copied: {len(todo) - len(failed)}; failed: {len(failed)}; {time.monotonic() - started:.0f} s")
    if failed:
        _say("FAILED: see copy-failed.txt; run copy again to retry the rest")
        return 1
    return 0


def cmd_verify(source: Side, target: Side, args: argparse.Namespace) -> int:
    require_distinct(source, target)
    wanted, present = census(source, args.jobs), census(target, args.jobs)
    a, text_a = fingerprint(wanted)
    b, text_b = fingerprint(present)
    _write("fingerprint-source.tsv", text_a)
    _write("fingerprint-target.tsv", text_b)
    missing = sorted(set(wanted) - set(present))
    extra = sorted(set(present) - set(wanted))
    differ = sorted(k for k in set(wanted) & set(present) if wanted[k] != present[k])
    _write("verify-differences.txt", "".join(
        [f"missing\t{k}\n" for k in missing] + [f"target-only\t{k}\n" for k in extra]
        + [f"differs\t{k}\n" for k in differ]))
    _say(f"source: {len(wanted)} objects, fingerprint {a}")
    _say(f"target: {len(present)} objects, fingerprint {b}")
    bad_bytes = read_back(target, present, args.read_back, args.jobs)
    # >>> guard: fingerprints-equal
    if a != b or bad_bytes:
        _say(f"NOT EQUAL: missing {len(missing)}, target-only {len(extra)}, differ {len(differ)}, "
             f"bytes that do not match their sha256 {len(bad_bytes)} (verify-differences.txt)")
        return 1
    # <<< guard: fingerprints-equal
    _say("EQUAL")
    return 0


def read_back(target: Side, present: dict[str, Entry], how: str, jobs: int) -> list[str]:
    keys = sorted(present)
    if how != "all":
        keys = random.sample(keys, min(int(how), len(keys))) if keys else []
    def check(key: str) -> str | None:
        digest, size = hashlib.sha256(), 0
        body = target.client.get_object(Bucket=target.bucket, Key=key)["Body"]
        for chunk in body.iter_chunks(1024 * 1024):
            digest.update(chunk)
            size += len(chunk)
        entry = present[key]
        ok = size == entry.size and (not entry.sha256 or digest.hexdigest() == entry.sha256)
        return None if ok else key
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        bad = [k for k in pool.map(check, keys) if k is not None]
    _say(f"read back in full: {len(keys)} objects, {len(bad)} do not match their sha256")
    _write("read-back-bad.txt", "".join(f"{k}\n" for k in bad))
    return bad


COMMANDS: dict[str, Callable[[Side, Side, argparse.Namespace], int]] = {
    "fingerprint": cmd_fingerprint, "copy": cmd_copy, "verify": cmd_verify,
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="object_move")
    parser.add_argument("command", choices=sorted(COMMANDS))
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--part-mib", type=int, default=DEFAULT_PART_BYTES // (1024 * 1024))
    parser.add_argument("--read-back", default="0", help="a number of target objects to read in full, or 'all'")
    args = parser.parse_args(argv)
    args.part_bytes = args.part_mib * 1024 * 1024
    if not 1 <= args.jobs <= 16 or args.part_bytes < MIN_PART_BYTES or not (
            args.read_back == "all" or args.read_back.isdigit()):
        parser.error("--jobs is 1..16, --part-mib at least 5, --read-back a number or 'all'")
    try:
        source = side_from_env("", "source")
        target = side_from_env("DST_", "target")
        return COMMANDS[args.command](source, target, args)
    except MoveRefused as refusal:
        print(f"object_move: refused: {refusal}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
