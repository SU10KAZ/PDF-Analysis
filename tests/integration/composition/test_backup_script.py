"""`FORK-L6-OFFDISK-BACKUPS` -- every refusal `infra/deploy/backup.sh` makes, each shown able to fail, and what a copy
and a drill do in which order.

The shape is `test_reset_script_refusals.py`'s. For every guard, an invocation that should trip it exits 3, names the
reason and -- for the guards that run before anything is reached -- makes no `docker` and no `restic` call; a mutant copy
of the script with exactly that guard block deleted no longer gives that refusal.

Nothing here reaches a stack or a repository: `docker` is a stub on `PATH` and restic is a stub named by `BACKUP_RESTIC`.
Both record their arguments; the restic stub also records the secrets it was handed in its environment, so the test can
show they arrive there and nowhere else. The copy and drill against a real PostgreSQL, MinIO and restic are recorded in
`docs/program/tasks/FORK-L6-OFFDISK-BACKUPS.md`.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "infra/deploy/backup.sh"
UNITS = ROOT / "infra/deploy/systemd"

REFUSED = 3
FAILED = 4

PASSWORD = "a-restic-password-of-the-backup-cases-0001"
SECRET = "a-secret-key-of-the-backup-cases"
KEY_ID = "tenant-id:key-id"
REPOSITORY = "s3:https://s3.cloud.ru/auditmanager/backups"

DOCKER_STUB = r'''#!{python}
import json, os, sys
argv = sys.argv[1:]
config = json.load(open(os.environ["STUB_CONFIG"]))
with open(os.environ["DOCKER_LOG"], "a") as log:
    log.write(json.dumps(argv) + "\n")
line = " ".join(argv)

def mount(target):
    for i, item in enumerate(argv):
        if item == "-v" and argv[i + 1].endswith(":" + target):
            return argv[i + 1][: -len(":" + target)]
    raise SystemExit("no mount " + target)

if "pg_dump" in argv:
    sys.stdout.write("PGDMP" + "x" * 64)
    sys.exit(config.get("pg_dump_status", 0))
if "pg_restore" in argv:
    sys.stdin.read()
    sys.exit(config.get("pg_restore_status", 0))
if "pg_isready" in argv:
    sys.exit(0)
if "psql" in argv and "alembic_version" in line:
    print(config.get("head", "0073_ird_section")); sys.exit(0)
if "psql" in argv and "information_schema" in line:
    print("172"); sys.exit(0)
if "object_attrs.py" in line:
    dump = mount("/dump")
    rows = config.get("attrs", 2)
    with open(os.path.join(dump, "objects.attrs"), "w") as f:
        for n in range(rows):
            f.write("\t".join([f"blobs/{n}", f"id{n}", "document", "0" * 64, "3", "application/pdf"]) + "\n")
    sys.exit(0)
if "mirror" in line:
    out = mount("/out")
    for n in range(config.get("mirrored", 2)):
        os.makedirs(os.path.join(out, "blobs"), exist_ok=True)
        open(os.path.join(out, "blobs", str(n)), "w").write("abc")
    sys.exit(0)
if "wc -l" in line:
    print(config.get("live", 2)); sys.exit(0)
if "stat --recursive" in line:
    print("{}"); sys.exit(0)
if argv[:2] == ["run", "-d"]:
    print("a-drill-container-id"); sys.exit(0)
sys.exit(0)
'''

RESTIC_STUB = r'''#!{python}
import hashlib, json, os, sys
argv = sys.argv[1:]
config = json.load(open(os.environ["STUB_CONFIG"]))
with open(os.environ["RESTIC_LOG"], "a") as log:
    log.write(json.dumps({"argv": argv, "env": {k: os.environ.get(k) for k in (
        "RESTIC_REPOSITORY", "RESTIC_PASSWORD", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY")}}) + "\n")
rest = list(argv)
while rest and rest[0].startswith("-"):
    rest = rest[2:] if rest[0] == "-o" else rest[1:]
command = rest[0] if rest else ""
if command == "cat":
    sys.exit(config.get("cat_status", 0))
if command == "backup":
    print(json.dumps({"message_type": "summary", "data_added": 123, "snapshot_id": "abc123def"}, separators=(",", ":")))
    sys.exit(0)
if command == "snapshots":
    print(json.dumps([{"short_id": "abc123de", "paths": ["/somewhere/staging"]}], separators=(",", ":")))
    sys.exit(0)
if command == "stats":
    print(json.dumps({"total_size": 1000}, separators=(",", ":"))); sys.exit(0)
if command == "restore":
    target = argv[argv.index("--target") + 1]
    os.makedirs(os.path.join(target, "objects"), exist_ok=True)
    open(os.path.join(target, "database.dump"), "w").write("PGDMP")
    body = b"abc"
    open(os.path.join(target, "objects", "one"), "wb").write(body)
    sha = hashlib.sha256(body).hexdigest() if config.get("sha_ok", True) else "0" * 64
    open(os.path.join(target, "objects.attrs"), "w").write("\t".join(["one", "id", "document", sha, "3", "application/pdf"]) + "\n")
    json.dump({"migration_head": config.get("manifest_head", "0073_ird_section"), "taken_at": "2026-11-28T00:00:00Z"},
              open(os.path.join(target, "manifest.json"), "w"), indent=2)
    sys.exit(0)
sys.exit(0)
'''


def environment_text(**overrides: str | None) -> str:
    values: dict[str, str | None] = {
        "ALPHA_INSTANCE": "an-instance",
        "POSTGRES_DB": "the_database",
        "POSTGRES_USER": "the_owner",
        "S3_BUCKET": "the-bucket",
        "ALPHA_BACKUP_REPOSITORY": REPOSITORY,
        "ALPHA_BACKUP_ACCESS_KEY_ID": KEY_ID,
        "ALPHA_BACKUP_SECRET_ACCESS_KEY": SECRET,
        "ALPHA_BACKUP_REGION": "ru-central-1",
        "ALPHA_BACKUP_PASSWORD": PASSWORD,
        "ALPHA_BACKUP_MIN_FREE_GIB": "0",
    }
    values.update(overrides)
    return "".join(f"{k}={v}\n" for k, v in values.items() if v is not None)


class Rig:
    def __init__(self, root: Path, script_text: str | None = None, *, with_compose: bool = True) -> None:
        self.root = root
        deploy = root / "infra/deploy"
        deploy.mkdir(parents=True)
        self.script = deploy / "backup.sh"
        self.script.write_text(script_text if script_text is not None else SCRIPT.read_text(encoding="utf-8"))
        self.script.chmod(0o755)
        shutil.copy(ROOT / "infra/deploy/object_attrs.py", deploy / "object_attrs.py")
        shutil.copytree(UNITS, deploy / "systemd")
        if with_compose:
            (deploy / "compose.server.yml").write_text(
                "services:\n  postgres:\n    image: ${ALPHA_INSTANCE:?ALPHA_INSTANCE is unset.}-postgres-pgvector:17.11-test\n")
        self.backups = root / "backups"
        self.env = root / "alpha.env"
        self.env.write_text(environment_text(ALPHA_BACKUP_DIR=str(self.backups)))
        self.bin = root / "bin"
        self.bin.mkdir()
        for name, body in (("docker", DOCKER_STUB), ("restic", RESTIC_STUB)):
            path = self.bin / name
            path.write_text(body.replace("{python}", sys.executable))
            path.chmod(0o755)
        systemctl = self.bin / "systemctl"
        systemctl.write_text("#!/bin/sh\nexit 0\n")
        systemctl.chmod(0o755)
        self.config = root / "stub.json"
        self.configure()
        self.docker_log = root / "docker.log"
        self.restic_log = root / "restic.log"

    def configure(self, **values: object) -> None:
        self.config.write_text(json.dumps(values))

    def write_env(self, **overrides: str | None) -> None:
        overrides.setdefault("ALPHA_BACKUP_DIR", str(self.backups))
        self.env.write_text(environment_text(**overrides))

    def run(self, *args: str, restic: str | None = None, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        env = {
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "HOME": str(self.root),
            "STUB_CONFIG": str(self.config),
            "DOCKER_LOG": str(self.docker_log),
            "RESTIC_LOG": str(self.restic_log),
            "BACKUP_RESTIC": restic or str(self.bin / "restic"),
            **(extra_env or {}),
        }
        return subprocess.run([str(self.script), *args, "--env-file", str(self.env)],
                              capture_output=True, text=True, env=env, check=False, timeout=60)

    def docker_calls(self) -> list[list[str]]:
        return [json.loads(x) for x in self.docker_log.read_text().splitlines()] if self.docker_log.exists() else []

    def restic_calls(self) -> list[dict]:
        return [json.loads(x) for x in self.restic_log.read_text().splitlines()] if self.restic_log.exists() else []


def without_guard(name: str) -> str:
    text = SCRIPT.read_text(encoding="utf-8")
    pattern = re.compile(rf"^# >>> guard: {re.escape(name)}\n.*?^# <<< guard: {re.escape(name)}\n", re.M | re.S)
    mutant, count = pattern.subn("", text)
    assert count == 1, f"guard {name} is not delimited exactly once"
    return mutant


def test_every_guard_is_delimited() -> None:
    names = re.findall(r"^# >>> guard: (\S+)$", SCRIPT.read_text(encoding="utf-8"), re.M)
    assert sorted(names) == sorted(set(names))
    assert set(names) == {case[0] for case in EARLY_CASES} | {"free-space", "one-at-a-time", "copy-verified", "install-as-root"}


#: (guard, arguments, env overrides, the words of the refusal, whether the rig has a compose file, restic override)
EARLY_CASES: tuple[tuple[str, tuple[str, ...], dict[str, str | None], str, bool, str | None], ...] = (
    ("known-options", ("run", "--dryrun"), {}, "unrecognised argument: --dryrun", True, None),
    ("env-file-present", ("run",), {"__no_env__": "1"}, "is missing or unreadable", True, None),
    ("instance-configured", ("run",), {"ALPHA_INSTANCE": None}, "names no ALPHA_INSTANCE", True, None),
    ("store-is-in-stack", ("run",), {"ALPHA_S3_MODE": "external"}, "ALPHA_S3_MODE is 'external'", True, None),
    ("backup-configured", ("run",), {"ALPHA_BACKUP_PASSWORD": None}, "ALPHA_BACKUP_PASSWORD unset", True, None),
    ("repository-is-a-prefix", ("run",), {"ALPHA_BACKUP_REPOSITORY": "s3:https://s3.cloud.ru/auditmanager"},
     "not an S3 bucket prefix", True, None),
    ("password-strong", ("run",), {"ALPHA_BACKUP_PASSWORD": "short"}, "shorter than 24 characters", True, None),
    ("retention-numeric", ("run",), {"ALPHA_BACKUP_KEEP_DAILY": "seven"}, "are whole numbers", True, None),
    ("compose-file-present", ("run",), {}, "compose.server.yml is missing", False, None),
    ("restic-present", ("run",), {}, "restic is not installed", True, "/nonexistent/restic"),
)


@pytest.mark.parametrize("case", EARLY_CASES, ids=[c[0] for c in EARLY_CASES])
def test_an_early_guard_refuses_before_anything_is_reached_and_is_shown_able_to_fail(tmp_path: Path, case) -> None:
    guard, args, overrides, words, with_compose, restic = case

    def attempt(root: Path, text: str | None) -> tuple[subprocess.CompletedProcess[str], Rig]:
        rig = Rig(root, text, with_compose=with_compose)
        if overrides.get("__no_env__"):
            rig.env.unlink()
        elif overrides:
            rig.write_env(**overrides)
        return rig.run(*args, restic=restic), rig

    result, rig = attempt(tmp_path / "real", None)
    assert result.returncode == REFUSED, result.stderr
    assert words in result.stderr
    assert rig.docker_calls() == [] and rig.restic_calls() == []

    mutant, _ = attempt(tmp_path / "mutant", without_guard(guard))
    assert words not in mutant.stderr


def test_low_disk_refuses_before_anything_is_dumped(tmp_path: Path) -> None:
    for root, text in ((tmp_path / "real", None), (tmp_path / "mutant", without_guard("free-space"))):
        rig = Rig(root, text)
        rig.write_env(ALPHA_BACKUP_MIN_FREE_GIB="99999999")
        result = rig.run("run")
        if text is None:
            assert result.returncode == REFUSED and "GiB free" in result.stderr
            assert rig.docker_calls() == []
        else:
            assert "GiB free" not in result.stderr


def test_a_second_run_refuses_while_the_lock_is_held(tmp_path: Path) -> None:
    for root, text in ((tmp_path / "real", None), (tmp_path / "mutant", without_guard("one-at-a-time"))):
        rig = Rig(root, text)
        (rig.backups / "state").mkdir(parents=True)
        with open(rig.backups / "state/lock", "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = rig.run("run")
        if text is None:
            assert result.returncode == REFUSED and "holds" in result.stderr
            assert rig.docker_calls() == []
        else:
            assert "holds" not in result.stderr


def test_a_copy_runs_in_order_and_records_it(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    result = rig.run("run")
    assert result.returncode == 0, result.stderr
    calls = [" ".join(c) for c in rig.docker_calls()]
    first = lambda word: next(i for i, c in enumerate(calls) if word in c)  # noqa: E731
    assert first("pg_dump") < first("pg_restore") < first("mirror") < first("object_attrs.py")
    assert "--compress=0" in calls[first("pg_dump")]
    commands = [c["argv"] for c in rig.restic_calls()]
    verbs = [next(a for a in argv if not a.startswith("-") and "=" not in a) for argv in commands]
    assert verbs[-2:] == ["backup", "forget"]
    assert "--prune" in commands[-1] and "--keep-daily" in commands[-1]
    record = json.loads((rig.backups / "state/last-backup.json").read_text())
    assert record["snapshot"] == "abc123def" and record["objects"] == 2 and record["migration_head"] == "0073_ird_section"
    manifest = json.loads((rig.backups / "staging/manifest.json").read_text())
    assert manifest["instance"] == "an-instance" and manifest["objects"] == 2


def test_the_secrets_reach_restic_through_its_environment_only(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    result = rig.run("run")
    assert result.returncode == 0, result.stderr
    for call in rig.restic_calls():
        assert call["env"] == {"RESTIC_REPOSITORY": REPOSITORY, "RESTIC_PASSWORD": PASSWORD,
                               "AWS_ACCESS_KEY_ID": KEY_ID, "AWS_SECRET_ACCESS_KEY": SECRET}
        assert not any(PASSWORD in a or SECRET in a for a in call["argv"])
    assert not any(PASSWORD in a or SECRET in a for call in rig.docker_calls() for a in call)
    assert PASSWORD not in result.stdout + result.stderr and SECRET not in result.stdout + result.stderr
    status = rig.run("status")
    assert PASSWORD not in status.stdout and SECRET not in status.stdout


@pytest.mark.parametrize("stub", [{"mirrored": 1}, {"attrs": 1}, {"live": 3}], ids=["short-mirror", "short-attrs", "grown-bucket"])
def test_an_incomplete_copy_is_never_sent_and_the_guard_is_shown_able_to_fail(tmp_path: Path, stub: dict) -> None:
    rig = Rig(tmp_path / "real")
    rig.configure(**stub)
    result = rig.run("run")
    assert result.returncode == FAILED and "the copy is incomplete" in result.stderr
    assert not any("backup" in c["argv"] for c in rig.restic_calls())
    assert json.loads((rig.backups / "state/last-failure.json").read_text())["command"] == "run"

    mutant = Rig(tmp_path / "mutant", without_guard("copy-verified"))
    mutant.configure(**stub)
    assert mutant.run("run").returncode == 0
    assert any("backup" in c["argv"] for c in mutant.restic_calls())


def test_a_dump_that_does_not_read_back_is_never_sent(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.configure(pg_restore_status=1)
    result = rig.run("run")
    assert result.returncode == FAILED and "could not be read back" in result.stderr
    assert not (rig.backups / "staging/database.dump").exists()
    assert not any("backup" in c["argv"] for c in rig.restic_calls())


def test_an_uninitialised_repository_refuses_before_the_dump(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.configure(cat_status=1)
    result = rig.run("run")
    assert result.returncode == REFUSED and "backup.sh init" in result.stderr
    assert rig.docker_calls() == []


def test_a_drill_restores_checks_and_removes_its_container_by_id(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    result = rig.run("drill")
    assert result.returncode == 0, result.stderr
    calls = rig.docker_calls()
    started = next(c for c in calls if c[:2] == ["run", "-d"])
    assert "--network" in started and started[started.index("--network") + 1] == "none"
    assert started[-1] == "an-instance-postgres-pgvector:17.11-test"
    assert ["rm", "-f", "-v", "a-drill-container-id"] in calls
    record = json.loads((rig.backups / "state/last-drill.json").read_text())
    assert record["result"] == "restored and verified" and record["objects_verified"] == 1
    assert not list(rig.backups.glob("drill-*"))
    assert any("check" in c["argv"] for c in rig.restic_calls())


@pytest.mark.parametrize("stub,words", [({"sha_ok": False}, "do not match their recorded sha256"),
                                        ({"manifest_head": "0070_other"}, "the copy's manifest says"),
                                        ({"pg_restore_status": 1}, "pg_restore of the copy")],
                         ids=["object-damaged", "wrong-head", "restore-fails"])
def test_a_failed_drill_says_why_and_still_cleans_up(tmp_path: Path, stub: dict, words: str) -> None:
    rig = Rig(tmp_path)
    rig.configure(**stub)
    result = rig.run("drill")
    assert result.returncode == FAILED and words in result.stderr
    assert not list(rig.backups.glob("drill-*"))
    assert not (rig.backups / "state/last-drill.json").exists()
    if stub.get("sha_ok") is False:
        assert not any(c[:2] == ["run", "-d"] for c in rig.docker_calls())
    else:
        assert ["rm", "-f", "-v", "a-drill-container-id"] in rig.docker_calls()


def test_install_writes_the_four_units_with_nothing_left_to_fill(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.write_env(ALPHA_BACKUP_SCHEDULE="*-*-* 01:15:00")
    target = tmp_path / "systemd"
    result = rig.run("install", extra_env={"BACKUP_SYSTEMD_DIR": str(target)})
    assert result.returncode == 0, result.stderr
    names = sorted(p.name for p in target.iterdir())
    assert names == ["auditmanager-backup-drill.service", "auditmanager-backup-drill.timer",
                     "auditmanager-backup.service", "auditmanager-backup.timer"]
    for path in target.iterdir():
        assert "@" not in path.read_text()
    assert "OnCalendar=*-*-* 01:15:00" in (target / "auditmanager-backup.timer").read_text()
    assert f"--env-file {rig.env}" in (target / "auditmanager-backup.service").read_text()
    assert "backup.sh drill" in (target / "auditmanager-backup-drill.service").read_text()


@pytest.mark.skipif(os.geteuid() == 0, reason="the guard refuses a non-root install")
def test_install_without_root_refuses_and_the_guard_is_shown_able_to_fail(tmp_path: Path) -> None:
    rig = Rig(tmp_path / "real")
    result = rig.run("install")
    assert result.returncode == REFUSED and "run it as root" in result.stderr
    mutant = Rig(tmp_path / "mutant", without_guard("install-as-root"))
    assert "run it as root" not in mutant.run("install").stderr
