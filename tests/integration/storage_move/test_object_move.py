"""`FORK-LS3` -- `infra/deploy/object_move.py`, the copy of the in-stack store into the external bucket.

Against a real S3 service (the in-stack MinIO image), two buckets per test: the source and the target. The
service comes from the frozen ``S3_*`` names, as the recovery stand reads them; nothing is skipped when it is
absent. Each guard is shown able to fire: the same run against the module with that one guard block deleted
goes on.
"""

from __future__ import annotations

import hashlib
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

ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / "infra/deploy/object_move.py"
MIB = 1024 * 1024


def load(without: str | None = None) -> types.ModuleType:
    text = MODULE.read_text(encoding="utf-8")
    if without is not None:
        pattern = re.compile(rf"^[ \t]*# >>> guard: {re.escape(without)}\n.*?^[ \t]*# <<< guard: {re.escape(without)}\n",
                             re.S | re.M)
        text, count = pattern.subn("", text)
        assert count == 1, f"guard {without} not found exactly once"
    module = types.ModuleType(f"object_move_{without or 'whole'}")
    module.__file__ = str(MODULE)
    sys.modules[module.__name__] = module  # dataclasses resolve their annotations through it
    exec(compile(text, str(MODULE), "exec"), module.__dict__)  # noqa: S102 - the module under test
    return module


GUARDS = re.findall(r"# >>> guard: ([a-z0-9-]+)", MODULE.read_text(encoding="utf-8"))


def _service() -> dict[str, str]:
    names = ("S3_ENDPOINT_URL", "S3_REGION", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY")
    missing = [n for n in names if not os.environ.get(n)]
    assert not missing, f"the S3 service is not configured: {missing}"
    return {n: os.environ[n] for n in names}


def _client() -> Any:
    env = _service()
    return boto3.client("s3", endpoint_url=env["S3_ENDPOINT_URL"], region_name=env["S3_REGION"],
                        aws_access_key_id=env["S3_ACCESS_KEY_ID"], aws_secret_access_key=env["S3_SECRET_ACCESS_KEY"],
                        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}))


class Stand:
    def __init__(self, client: Any, out: Path) -> None:
        self.client = client
        self.source = f"move-src-{secrets.token_hex(4)}"
        self.target = f"move-dst-{secrets.token_hex(4)}"
        self.out = out
        for bucket in (self.source, self.target):
            client.create_bucket(Bucket=bucket)

    def env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for name, value in _service().items():
            monkeypatch.setenv(name, value)
            monkeypatch.setenv("DST_" + name, value)
        monkeypatch.setenv("S3_BUCKET", self.source)
        monkeypatch.setenv("DST_S3_BUCKET", self.target)
        monkeypatch.delenv("DST_S3_TENANT", raising=False)

    def put(self, key: str, data: bytes, *, sha: str | None = None, ctype: str = "application/pdf",
            meta: dict[str, str] | None = None) -> None:
        metadata = {"blob-id": key.rsplit("/", 1)[-1], "blob-role": "document",
                    "content-sha256": sha if sha is not None else hashlib.sha256(data).hexdigest(),
                    "content-size": str(len(data))}
        if meta is not None:
            metadata = meta
        self.client.put_object(Bucket=self.source, Key=key, Body=data, ContentType=ctype, Metadata=metadata)

    def keys(self, bucket: str) -> list[str]:
        return sorted(o["Key"] for o in self.client.list_objects_v2(Bucket=bucket).get("Contents") or [])

    def versions(self, bucket: str) -> list[str]:
        answer = self.client.list_object_versions(Bucket=bucket)
        return sorted(v["Key"] for v in (answer.get("Versions") or []) + (answer.get("DeleteMarkers") or []))

    def drop(self) -> None:
        for bucket in (self.source, self.target):
            answer = self.client.list_object_versions(Bucket=bucket)
            for item in (answer.get("Versions") or []) + (answer.get("DeleteMarkers") or []):
                self.client.delete_object(Bucket=bucket, Key=item["Key"], VersionId=item["VersionId"])
            for upload in self.client.list_multipart_uploads(Bucket=bucket).get("Uploads") or []:
                self.client.abort_multipart_upload(Bucket=bucket, Key=upload["Key"], UploadId=upload["UploadId"])
            self.client.delete_bucket(Bucket=bucket)


@pytest.fixture
def stand(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Stand]:
    s = Stand(_client(), tmp_path / "out")
    s.env(monkeypatch)
    monkeypatch.setenv("MOVE_OUT", str(s.out))
    try:
        yield s
    finally:
        s.drop()


def run(module: types.ModuleType, stand: Stand, *argv: str) -> int:
    module.OUT = stand.out
    return module.main([*argv, "--jobs", "2", "--part-mib", "5"])


def seed(stand: Stand) -> dict[str, bytes]:
    data = {
        "blobs/aa/bb/01SMALL": b"a small document",
        "blobs/aa/cc/01EMPTY": b"",
        "blobs/dd/ee/01LARGE": os.urandom(11 * MIB + 123),
    }
    for key, body in data.items():
        stand.put(key, body)
    return data


def _head(stand: Stand, bucket: str, key: str) -> tuple[int, str, dict[str, str]]:
    answer = stand.client.head_object(Bucket=bucket, Key=key)
    return answer["ContentLength"], answer["ContentType"], {k.lower(): v for k, v in answer["Metadata"].items()}


def test_every_object_arrives_with_its_bytes_and_five_attributes_and_the_fingerprints_are_equal(
        stand: Stand, capsys: pytest.CaptureFixture[str]) -> None:
    data = seed(stand)
    stand.put("blobs/ff/00/01NOSHA", b"older object", meta={"blob-id": "x", "blob-role": "document"})
    module = load()
    assert run(module, stand, "copy") == 0
    assert stand.keys(stand.target) == stand.keys(stand.source)
    for key, body in data.items():
        assert stand.client.get_object(Bucket=stand.target, Key=key)["Body"].read() == body
        assert _head(stand, stand.target, key) == _head(stand, stand.source, key)
    assert (stand.out / "unrecorded.txt").read_text() == "blobs/ff/00/01NOSHA\n"
    assert run(module, stand, "verify", "--read-back", "all") == 0
    out = capsys.readouterr().out
    assert out.rstrip().endswith("EQUAL")
    prints = re.findall(r"fingerprint ([0-9a-f]{64})", out)
    assert len(prints) == 2 and prints[0] == prints[1]
    assert (stand.out / "fingerprint-source.tsv").read_bytes() == (stand.out / "fingerprint-target.tsv").read_bytes()


def test_a_second_copy_copies_nothing_and_a_changed_object_is_copied_again(
        stand: Stand, capsys: pytest.CaptureFixture[str]) -> None:
    seed(stand)
    module = load()
    assert run(module, stand, "copy") == 0
    capsys.readouterr()
    assert run(module, stand, "copy") == 0
    assert "already equal in the target: 3; to copy: 0 " in capsys.readouterr().out
    stand.put("blobs/aa/bb/01SMALL", b"a changed document")
    assert run(module, stand, "copy") == 0
    assert "to copy: 1 " in capsys.readouterr().out
    assert stand.client.get_object(Bucket=stand.target, Key="blobs/aa/bb/01SMALL")["Body"].read() == b"a changed document"


def test_a_target_object_the_source_lacks_is_reported_never_deleted_and_verify_fails(
        stand: Stand, capsys: pytest.CaptureFixture[str]) -> None:
    seed(stand)
    stand.client.put_object(Bucket=stand.target, Key="foreign/object", Body=b"not ours")
    module = load()
    assert run(module, stand, "copy") == 0
    assert "foreign/object" in stand.keys(stand.target)
    assert (stand.out / "target-only.txt").read_text() == "foreign/object\n"
    assert run(module, stand, "verify") == 1
    assert "target-only\tforeign/object" in (stand.out / "verify-differences.txt").read_text()
    assert run(load(without="fingerprints-equal"), stand, "verify") == 0


def test_the_module_sends_no_delete_but_the_abort_of_its_own_upload() -> None:
    text = MODULE.read_text(encoding="utf-8")
    assert re.findall(r"\.(delete_\w+)\(", text) == []
    assert set(re.findall(r"\.(abort_multipart_upload)\(", text)) == {"abort_multipart_upload"}


def test_source_bytes_that_do_not_match_their_recorded_sha256_are_not_counted_as_copied(stand: Stand) -> None:
    stand.put("blobs/00/11/01BAD", b"the bytes", sha="0" * 64)
    stand.put("blobs/00/22/01GOOD", b"good bytes")
    assert run(load(), stand, "copy") == 1
    assert (stand.out / "copy-failed.txt").read_text().startswith("blobs/00/11/01BAD\t")
    assert run(load(without="source-bytes-match"), stand, "copy") == 0


def test_a_large_object_with_bad_bytes_leaves_no_unfinished_upload(stand: Stand) -> None:
    stand.put("blobs/00/33/01BIGBAD", os.urandom(11 * MIB), sha="0" * 64)
    assert run(load(), stand, "copy") == 1
    assert stand.client.list_multipart_uploads(Bucket=stand.target).get("Uploads") is None


def test_a_versioned_target_is_refused_and_a_suspended_one_is_copied_into(stand: Stand) -> None:
    seed(stand)
    stand.client.put_bucket_versioning(Bucket=stand.target, VersioningConfiguration={"Status": "Enabled"})
    assert run(load(), stand, "copy") == 2
    assert stand.keys(stand.target) == []
    assert run(load(without="target-not-versioned"), stand, "copy") == 0
    stand.client.put_bucket_versioning(Bucket=stand.target, VersioningConfiguration={"Status": "Suspended"})
    assert run(load(), stand, "copy") == 0


def test_in_a_suspended_target_the_md5_probe_leaves_nothing(stand: Stand) -> None:
    stand.client.put_bucket_versioning(Bucket=stand.target, VersioningConfiguration={"Status": "Enabled"})
    stand.client.put_bucket_versioning(Bucket=stand.target, VersioningConfiguration={"Status": "Suspended"})
    stand.put("blobs/aa/bb/01SMALL", b"a small document")
    assert run(load(), stand, "copy") == 0
    assert stand.versions(stand.target) == ["blobs/aa/bb/01SMALL"]


def test_the_same_bucket_as_source_and_target_is_refused(stand: Stand, monkeypatch: pytest.MonkeyPatch) -> None:
    seed(stand)
    monkeypatch.setenv("DST_S3_BUCKET", stand.source)
    assert run(load(), stand, "copy") == 2
    assert run(load(), stand, "verify") == 2


class _Target:
    """The target's client with one call altered; every other call passes through."""

    def __init__(self, inner: Any, *, drop_md5: bool = False, drop_metadata: bool = False) -> None:
        self._inner, self._drop_md5, self._drop_metadata = inner, drop_md5, drop_metadata

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def put_object(self, **kwargs: Any) -> Any:
        if self._drop_md5:
            kwargs.pop("ContentMD5", None)
        if self._drop_metadata:
            kwargs.pop("Metadata", None)
        return self._inner.put_object(**kwargs)


def _altered(module: types.ModuleType, monkeypatch: pytest.MonkeyPatch, **how: bool) -> None:
    real = module.side_from_env

    def side(prefix: str, name: str, environ: Any = None) -> Any:
        made = real(prefix, name, environ)
        return made if prefix == "" else module.Side(made.name, _Target(made.client, **how), made.bucket, made.endpoint)

    monkeypatch.setattr(module, "side_from_env", side)


def test_a_target_that_stores_a_body_with_a_wrong_md5_is_refused_before_any_copy(
        stand: Stand, monkeypatch: pytest.MonkeyPatch) -> None:
    seed(stand)
    module = load()
    _altered(module, monkeypatch, drop_md5=True)
    assert run(module, stand, "copy") == 2
    assert all(k.startswith("_move-check/") for k in stand.keys(stand.target))
    mutant = load(without="target-checks-md5")
    _altered(mutant, monkeypatch, drop_md5=True)
    assert run(mutant, stand, "copy") == 0


def test_a_copy_that_lost_its_metadata_is_not_counted_as_copied(
        stand: Stand, monkeypatch: pytest.MonkeyPatch) -> None:
    stand.put("blobs/aa/bb/01SMALL", b"a small document")
    module = load()
    _altered(module, monkeypatch, drop_metadata=True)
    assert run(module, stand, "copy") == 1
    mutant = load(without="target-copy-matches")
    _altered(mutant, monkeypatch, drop_metadata=True)
    assert run(mutant, stand, "copy") == 0


def test_every_guard_of_the_module_has_a_case_here() -> None:
    here = Path(__file__).read_text(encoding="utf-8")
    assert sorted(GUARDS) == sorted(["distinct-stores", "target-not-versioned", "target-checks-md5",
                                     "source-bytes-match", "target-copy-matches", "fingerprints-equal"])
    for guard in GUARDS:
        assert f'without="{guard}"' in here, guard


def test_the_distinct_stores_guard_is_what_refuses_one_bucket(stand: Stand, monkeypatch: pytest.MonkeyPatch) -> None:
    stand.put("blobs/aa/bb/01SMALL", b"a small document")
    monkeypatch.setenv("DST_S3_BUCKET", stand.source)
    mutant = load(without="distinct-stores")
    assert run(mutant, stand, "verify") == 0


def test_an_upload_goes_as_a_plain_body_with_its_content_md5_and_no_chunked_trailer() -> None:
    """Cloud.ru refused `aws-chunked` uploads that also carried a Content-MD5 (the first run, 2026-12-07)."""
    from botocore.awsrequest import AWSResponse

    module = load()
    client = module.client_for({"S3_ENDPOINT_URL": "https://s3.example.invalid", "S3_REGION": "ru-central-1",
                                 "S3_ACCESS_KEY_ID": "a", "S3_SECRET_ACCESS_KEY": "b"}, attempts=1)
    seen: list[dict[str, Any]] = []

    def answer(request: Any, **_: Any) -> AWSResponse:
        seen.append({k.lower(): v for k, v in request.headers.items()})
        return AWSResponse(request.url, 200, {}, types.SimpleNamespace(stream=lambda **__: iter([b""])))

    client.meta.events.register("before-send.s3.*", answer)
    data = os.urandom(6 * MIB)
    client.put_object(Bucket="b", Key="k", Body=data, ContentMD5=module._md5(data))
    client.upload_part(Bucket="b", Key="k", UploadId="u", PartNumber=1, Body=data, ContentMD5=module._md5(data))
    assert len(seen) == 2
    for headers in seen:
        assert "content-encoding" not in headers and "x-amz-trailer" not in headers, headers
        assert headers["content-md5"] and int(headers["content-length"]) == len(data)
