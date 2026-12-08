"""`FORK-LS3` step 4 -- `infra/deploy/store_rehearsal.py`, the product's own client against the target.

Against a real S3 service (the in-stack MinIO image), one fresh bucket per test as the target, its objects published
by ``S3BlobStore`` itself. The sample production reads from PostgreSQL is handed in. Each guard is shown able to
fire: the same run against the module with that one guard block deleted goes on.
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
import re
import secrets
import sys
import types
from pathlib import Path
from typing import Any, Iterator

import boto3
import pytest
from botocore.client import Config

from auditmanager.storage import ROLE_SOURCE_DOCUMENT, S3BlobStore, S3StorageSettings
from auditmanager.storage.models import derive_blob_id

ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "infra/deploy/store_rehearsal.py"
GUARDS = re.findall(r"# >>> guard: ([a-z0-9-]+)", MODULE.read_text(encoding="utf-8"))
NAMES = ("S3_ENDPOINT_URL", "S3_REGION", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY")


def _object_move() -> types.ModuleType:
    if "object_move" not in sys.modules:
        spec = importlib.util.spec_from_file_location("object_move", ROOT / "infra/deploy/object_move.py")
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        sys.modules["object_move"] = module
        spec.loader.exec_module(module)
    return sys.modules["object_move"]


def load(without: str | None = None) -> types.ModuleType:
    _object_move()
    text = MODULE.read_text(encoding="utf-8")
    if without is not None:
        pattern = re.compile(rf"^[ \t]*# >>> guard: {re.escape(without)}\n.*?^[ \t]*# <<< guard: {re.escape(without)}\n",
                             re.S | re.M)
        text, count = pattern.subn("", text)
        assert count == 1, f"guard {without} not found exactly once"
    module = types.ModuleType(f"store_rehearsal_{without or 'whole'}")
    module.__file__ = str(MODULE)
    sys.modules[module.__name__] = module
    exec(compile(text, str(MODULE), "exec"), module.__dict__)  # noqa: S102 - the module under test
    return module


def _service() -> dict[str, str]:
    missing = [n for n in NAMES if not os.environ.get(n)]
    assert not missing, f"the S3 service is not configured: {missing}"
    return {n: os.environ[n] for n in NAMES}


class Target:
    def __init__(self, out: Path) -> None:
        env = _service()
        self.client = boto3.client("s3", endpoint_url=env["S3_ENDPOINT_URL"], region_name=env["S3_REGION"],
                                   aws_access_key_id=env["S3_ACCESS_KEY_ID"],
                                   aws_secret_access_key=env["S3_SECRET_ACCESS_KEY"],
                                   config=Config(signature_version="s3v4", s3={"addressing_style": "path"}))
        self.bucket = f"rehearse-{secrets.token_hex(4)}"
        self.out = out
        self.client.create_bucket(Bucket=self.bucket)
        self.store = S3BlobStore(S3StorageSettings.from_env({**env, "S3_BUCKET": self.bucket}))

    def publish(self, data: bytes) -> tuple[str, int, str]:
        sha = hashlib.sha256(data).hexdigest()
        blob = self.store.put_blob(data, declared_sha256=sha, declared_size=len(data), role=ROLE_SOURCE_DOCUMENT,
                                   media_type="application/pdf")
        return str(blob.blob_id), blob.size, blob.sha256

    def keys(self) -> list[str]:
        return sorted(o["Key"] for o in self.client.list_objects_v2(Bucket=self.bucket).get("Contents") or [])

    def uploads(self) -> list[str]:
        return [u["Key"] for u in self.client.list_multipart_uploads(Bucket=self.bucket).get("Uploads") or []]

    def drop(self) -> None:
        answer = self.client.list_object_versions(Bucket=self.bucket)
        for item in (answer.get("Versions") or []) + (answer.get("DeleteMarkers") or []):
            self.client.delete_object(Bucket=self.bucket, Key=item["Key"], VersionId=item["VersionId"])
        for upload in self.client.list_multipart_uploads(Bucket=self.bucket).get("Uploads") or []:
            self.client.abort_multipart_upload(Bucket=self.bucket, Key=upload["Key"], UploadId=upload["UploadId"])
        self.client.delete_bucket(Bucket=self.bucket)


@pytest.fixture
def target(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Target]:
    t = Target(tmp_path / "out")
    for name, value in _service().items():
        monkeypatch.setenv("DST_" + name, value)
    monkeypatch.setenv("DST_S3_BUCKET", t.bucket)
    monkeypatch.delenv("DST_S3_TENANT", raising=False)
    try:
        yield t
    finally:
        t.drop()


def run(module: types.ModuleType, target: Target, sample: list[tuple[str, int, str]], *argv: str) -> int:
    module.OUT = target.out
    return module.main(["--sample", "50", "--rounds", "1", "--write-mib", "6", "--seed", "s", *argv],
                       sample_source=lambda seed, count: sample[:count])


def _sample(target: Target) -> list[tuple[str, int, str]]:
    return [target.publish(os.urandom(size)) for size in (1024, 70 * 1024, 6 * 1024 * 1024)]


def test_a_rehearsal_reads_the_sample_writes_as_the_product_and_leaves_nothing(
        target: Target, capsys: pytest.CaptureFixture[str]) -> None:
    sample = _sample(target)
    before = target.keys()
    assert run(load(), target, sample) == 0
    said = capsys.readouterr().out
    assert "STORAGE-ACCESS OK" in said and "PASSED" in said and "left in the target by this rehearsal: 0" in said
    reads = (target.out / "rehearse-reads.tsv").read_text().splitlines()
    assert [line.split("\t")[2:5:2] for line in reads] == [["read", "ok"], ["window", "ok"]] * 3
    writes = [line.split("\t") for line in (target.out / "rehearse-writes.tsv").read_text().splitlines()]
    assert [w[0] for w in writes] == [f"{kind}-{step}" for kind in ("small", "put", "stream")
                                      for step in ("stage", "verify", "discard")] + [
        "multipart-begin", "multipart-part", "multipart-part", "multipart-part", "multipart-abort"]
    assert all(w[3] == "ok" for w in writes), writes
    assert target.keys() == before and target.uploads() == [], "the rehearsal must leave only what was there"


def test_a_read_that_fails_is_counted_by_its_type_and_fails_the_run(target: Target) -> None:
    good = _sample(target)[0]
    absent = derive_blob_id(sha256="0" * 64, size=5)
    sample = [good, (str(absent), 5, "0" * 64), (good[0], good[1], "f" * 64)]
    assert run(load(), target, sample) == 1
    outcomes = [line.split("\t") for line in (target.out / "rehearse-reads.tsv").read_text().splitlines()]
    reads = [o[4] for o in outcomes if o[2] == "read"]
    assert reads == ["ok", "BlobNotFoundError", "RowMismatch"], outcomes


def test_a_store_that_does_not_answer_stops_the_rehearsal_before_any_read(
        target: Target, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("DST_S3_ENDPOINT_URL", "http://127.0.0.1:9")
    assert run(load(), target, _sample(target)) == 1
    assert "STORAGE-ACCESS FAILED" in capsys.readouterr().out
    assert not (target.out / "rehearse-reads.tsv").exists()


def test_the_key_carries_the_tenant_in_the_form_the_switch_writes() -> None:
    module = _object_move()
    base = {"DST_S3_ENDPOINT_URL": "https://e", "DST_S3_REGION": "r", "DST_S3_SECRET_ACCESS_KEY": "s",
            "DST_S3_BUCKET": "b", "DST_S3_ACCESS_KEY_ID": "key"}
    assert module.env_from("DST_", "target", {**base, "DST_S3_TENANT": "tenant"})["S3_ACCESS_KEY_ID"] == "tenant:key"
    assert module.env_from("DST_", "target", {**base, "DST_S3_ACCESS_KEY_ID": "t:key",
                                              "DST_S3_TENANT": "other"})["S3_ACCESS_KEY_ID"] == "t:key"
    assert module.env_from("DST_", "target", base)["S3_ACCESS_KEY_ID"] == "key"


def test_an_empty_sample_is_a_failure_and_the_guard_is_what_says_so(
        target: Target, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(load(), target, []) == 1
    assert "no available Blob" in capsys.readouterr().out
    assert run(load(without="sample-not-empty"), target, []) == 0


def test_what_the_rehearsal_leaves_is_a_failure_and_the_guard_is_what_says_so(
        target: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    sample = _sample(target)
    monkeypatch.setattr(S3BlobStore, "discard_temporary", lambda self, temporary: None)
    assert run(load(), target, sample) == 1
    assert (target.out / "rehearse-left.txt").read_text().count("rehearse-") == 3
    assert run(load(without="rehearsal-leaves-nothing"), target, sample) == 0


def test_every_guard_of_the_module_has_a_case_here() -> None:
    assert sorted(GUARDS) == ["rehearsal-leaves-nothing", "sample-not-empty"]
