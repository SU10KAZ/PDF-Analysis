"""`FORK-L9C` on the stack (`R-159u`) -- every refusal `infra/deploy/legacy-import.sh` makes, each shown able to fail, and what
the one-off container is given.

The shape is `test_backup_script.py`'s. For every guard an invocation that should trip it exits 3, names the reason and makes
no `docker` call; a mutant copy of the script with exactly that guard block deleted no longer gives that refusal. `docker` is a
stub on `PATH` that records its arguments, so nothing here reaches a stack. The loader itself is held by
`tests/unit/scripts/test_legacy_import_load.py` and `tests/integration/legacy_import/test_loader.py`; the wrapper against a real
stack is recorded in `docs/program/tasks/FORK-L9C-LEGACY-LOADER.md`.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "infra/deploy/legacy-import.sh"
REFUSED = 3
OBJECT = "213_An_Object"

DOCKER_STUB = r'''#!{python}
import json, os, sys
with open(os.environ["DOCKER_LOG"], "a") as log:
    log.write(json.dumps({"argv": sys.argv[1:], "stdin_tty": sys.stdin.isatty(), "stdin_bytes": len(sys.stdin.buffer.read())}) + "\n")
sys.exit(int(os.environ.get("STUB_STATUS", "0")))
'''

RECORD = """{
  "kind": "copy",
  "stamp": "20261130T100000Z",
  "state": "open",
  "purpose": "import",
  "dump": {"file": "db.dump", "size": 10, "sha256": "%s"},
  "attestation": {"dump_sha256": "%s", "restore_report_sha256": "%s", "attested_at": "2026-11-30T10:05:00Z"},
  "closed_at": null
}
""" % ("a" * 64, "a" * 64, "b" * 64)


class Rig:
    def __init__(self, root: Path, script_text: str | None = None, *, with_compose: bool = True, with_loader: bool = True) -> None:
        self.root = root
        deploy = root / "infra/deploy"
        deploy.mkdir(parents=True)
        self.script = deploy / "legacy-import.sh"
        self.script.write_text(script_text if script_text is not None else SCRIPT.read_text(encoding="utf-8"))
        self.script.chmod(0o755)
        if with_compose:
            (deploy / "compose.server.yml").write_text("services: {}\n")
        loader = root / "scripts/legacy_import"
        loader.mkdir(parents=True)
        if with_loader:
            for name in ("load.py", "inventory.py"):
                (loader / name).write_text("# stub\n")
        self.objects = root / "old/objects"
        (self.objects / OBJECT).mkdir(parents=True)
        self.log_file = root / "old/decisions_log.json"
        self.log_file.write_text("[]\n")
        self.env = root / "alpha.env"
        self.env.write_text("ALPHA_INSTANCE=an-instance\n")
        self.record = root / "copy/record.json"
        self.record.parent.mkdir()
        self.record.write_text(RECORD)
        self.out = root / "out"
        self.bin = root / "bin"
        self.bin.mkdir()
        docker = self.bin / "docker"
        docker.write_text(DOCKER_STUB.replace("{python}", sys.executable))
        docker.chmod(0o755)
        self.docker_log = root / "docker.log"

    def sources(self) -> tuple[str, ...]:
        return ("--object", OBJECT, "--objects-root", str(self.objects), "--decisions-log", str(self.log_file))

    def run(self, *args: str, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        env = {"PATH": f"{self.bin}:{os.environ['PATH']}", "HOME": str(self.root), "DOCKER_LOG": str(self.docker_log),
               "STAND_COPY_RECORD": str(self.record), "LEGACY_IMPORT_OUTPUT_DIR": str(self.out), **(extra_env or {})}
        return subprocess.run([str(self.script), *args, "--env-file", str(self.env)], capture_output=True, text=True, env=env,
                              check=False, timeout=60)

    def calls(self) -> list[dict]:
        return [json.loads(x) for x in self.docker_log.read_text().splitlines()] if self.docker_log.exists() else []


def without_guard(name: str) -> str:
    text = SCRIPT.read_text(encoding="utf-8")
    pattern = re.compile(rf"^# >>> guard: {re.escape(name)}\n.*?^# <<< guard: {re.escape(name)}\n", re.M | re.S)
    mutant, count = pattern.subn("", text)
    assert count == 1, f"guard {name} is not delimited exactly once"
    return mutant


def _no_env(rig: Rig) -> None:
    rig.env.unlink()


def _no_instance(rig: Rig) -> None:
    rig.env.write_text("POSTGRES_DB=x\n")


def _no_log(rig: Rig) -> None:
    rig.log_file.unlink()


def _no_record(rig: Rig) -> None:
    rig.record.unlink()


def _record(**changes: str):
    def change(rig: Rig) -> None:
        text = RECORD
        for name, value in changes.items():
            text = re.sub(rf'^  "{name}": .*$', f'  "{name}": {value},', text, flags=re.M)
        rig.record.write_text(text)
    return change


def _read_only_out(rig: Rig) -> None:
    rig.out.mkdir()
    rig.out.chmod(0o500)


APPLY = ("--apply", "--admin-login", "an-admin")

#: (case id, guard, setup, extra arguments or None for "the sources and these", the words, rig options)
CASES = (
    ("unknown-option", "known-options", None, ("--dryrun",), "unrecognised argument: --dryrun", {}),
    ("no-sources", "sources-named", None, None, "are all required", {}),
    ("object-is-a-path", "object-is-a-name", None, ("--object", "../other"), "not a path", {}),
    ("no-such-object", "sources-present", None, ("--object", "999_Absent"), "holds no folder '999_Absent'", {}),
    ("no-decisions-log", "sources-present", _no_log, (), "decisions log", {}),
    ("no-env-file", "env-file-present", _no_env, (), "is missing or unreadable", {}),
    ("no-instance", "instance-configured", _no_instance, (), "names no ALPHA_INSTANCE", {}),
    ("no-compose-file", "compose-file-present", None, (), "compose.server.yml is missing", {"with_compose": False}),
    ("no-loader", "loader-present", None, (), "lacks load.py", {"with_loader": False}),
    ("apply-without-admin", "apply-names-the-administrator", None, ("--apply",), "needs --admin-login", {}),
    ("apply-without-a-copy", "apply-follows-the-copy", _no_record, APPLY, "no readable copy record", {}),
    ("apply-under-a-waiver", "apply-follows-the-copy", _record(kind='"test_data_waiver"'), APPLY, "not a full copy", {}),
    ("apply-under-a-closed-copy", "apply-follows-the-copy", _record(state='"closed"'), APPLY, "it is not open", {}),
    ("apply-under-a-publish-copy", "apply-follows-the-copy", _record(purpose='"publish"'), APPLY, "not attested for an import", {}),
    ("apply-under-an-unattested-copy", "apply-follows-the-copy", _record(attestation="null"), APPLY, "it is not attested", {}),
)


@pytest.mark.parametrize("case", CASES, ids=[c[0] for c in CASES])
def test_a_guard_refuses_before_any_docker_call_and_is_shown_able_to_fail(tmp_path: Path, case) -> None:
    _, guard, setup, extra, words, options = case

    def attempt(root: Path, text: str | None) -> tuple[subprocess.CompletedProcess[str], Rig]:
        rig = Rig(root, text, **options)
        if setup is not None:
            setup(rig)
        args = () if extra is None else (*rig.sources(), *extra)
        return rig.run(*args), rig

    result, rig = attempt(tmp_path / "real", None)
    assert result.returncode == REFUSED, result.stderr
    assert words in result.stderr
    assert rig.calls() == []

    mutant, _ = attempt(tmp_path / "mutant", without_guard(guard))
    assert words not in mutant.stderr


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes into a read-only directory")
def test_an_output_directory_that_cannot_be_written_refuses_and_the_guard_is_shown_able_to_fail(tmp_path: Path) -> None:
    rig = Rig(tmp_path / "real")
    _read_only_out(rig)
    result = rig.run(*rig.sources())
    assert result.returncode == REFUSED and "not a writable directory" in result.stderr and rig.calls() == []
    mutant = Rig(tmp_path / "mutant", without_guard("output-dir-writable"))
    _read_only_out(mutant)
    assert "not a writable directory" not in mutant.run(*mutant.sources()).stderr


def test_every_guard_is_delimited_and_has_a_case() -> None:
    names = re.findall(r"^# >>> guard: (\S+)$", SCRIPT.read_text(encoding="utf-8"), re.M)
    assert sorted(names) == sorted(set(names))
    assert set(names) == {case[1] for case in CASES} | {"output-dir-writable"}


def _mounts(argv: list[str]) -> dict[str, str]:
    return {argv[i + 1].split(":", 1)[1]: argv[i + 1].split(":", 1)[0] for i, item in enumerate(argv) if item == "-v"}


def test_the_plan_runs_the_loader_in_the_api_image_with_the_old_data_read_only(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    result = rig.run(*rig.sources())
    assert result.returncode == 0, result.stderr
    assert "plan only (dry run)" in result.stdout
    (call,) = rig.calls()
    argv = call["argv"]
    assert argv[:5] == ["compose", "--env-file", str(rig.env), "--file", str(rig.script.parent / "compose.server.yml")]
    assert "run" in argv and "--rm" in argv and "--no-deps" in argv and "-T" in argv
    assert argv[argv.index("--user") + 1] == f"{os.getuid()}:{os.getgid()}"
    mounts = _mounts(argv)
    assert mounts["/app/scripts/legacy_import/load.py:ro"].endswith("scripts/legacy_import/load.py")
    assert mounts["/app/scripts/legacy_import/inventory.py:ro"].endswith("scripts/legacy_import/inventory.py")
    assert mounts["/legacy/objects:ro"] == str(rig.objects)
    assert mounts["/legacy/decisions_log.json:ro"] == str(rig.log_file)
    assert mounts["/legacy/out"] == str(rig.out)
    assert not any("copy-record" in target for target in mounts)
    tail = argv[argv.index("--entrypoint"):]
    assert tail == ["--entrypoint", "python", "api", "/app/scripts/legacy_import/load.py", "--object", OBJECT,
                    "--objects-root", "/legacy/objects", "--decisions-log", "/legacy/decisions_log.json", "--output-dir", "/legacy/out"]
    assert "--apply" not in argv
    assert call["stdin_tty"] is False and call["stdin_bytes"] == 0
    assert "DATABASE_URL" not in " ".join(argv), "the stack's own application role is used; nothing overrides it"


def test_a_load_under_the_open_attested_copy_passes_the_record_and_the_administrator(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    result = rig.run(*rig.sources(), *APPLY)
    assert result.returncode == 0, result.stderr
    assert "LOAD" in result.stdout and "under the copy \"20261130T100000Z\"" in result.stdout
    (call,) = rig.calls()
    argv = call["argv"]
    assert _mounts(argv)["/legacy/copy-record.json:ro"] == str(rig.record)
    assert argv[-5:] == ["--apply", "--copy-record", "/legacy/copy-record.json", "--admin-login", "an-admin"]


def test_the_loaders_exit_status_is_this_scripts(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    result = rig.run(*rig.sources(), extra_env={"STUB_STATUS": "2"})
    assert result.returncode == 2 and "the loader exited 2" in result.stdout
