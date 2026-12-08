"""`FORK-LS3` -- `infra/deploy/switch-store.sh` and `store_switch.py`: the switch of the object store, and the way back.

A stub `docker` on `PATH` answers `ps` and `inspect` from the test and hands `compose ... config` to the real CLI, so
what compose makes of the switch is the real render of `compose.server.yml` and the overlay (it reads files and starts
nothing). Each refusal is exit 3 with the env file untouched, and the same invocation against a copy with that one
guard block deleted no longer gives that refusal. No value of the env file may appear in the output.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
DEPLOY = ROOT / "infra/deploy"
SCRIPT = DEPLOY / "switch-store.sh"
HELPER = DEPLOY / "store_switch.py"
EXAMPLE = DEPLOY / "env/alpha.env.example"
DOCKER = shutil.which("docker")
SECRET = "a-target-secret-value"
KEY = "a-target-key"
TARGET = (
    "\n# FORK-LS3: the new object store, not yet switched on\n"
    "# S3_ENDPOINT_URL=https://s3.cloud.ru\n# S3_BUCKET=auditmanager\n# S3_REGION=ru-central-1\n"
    f"# S3_TENANT=a-tenant\n# S3_ACCESS_KEY_ID={KEY}\n# S3_SECRET_ACCESS_KEY=\"{SECRET}\"\n"
)

STUB = r'''#!/usr/bin/env python3
import json, os, sys
argv = sys.argv[1:]
with open(os.environ["STUB_LOG"], "a") as log:
    log.write(json.dumps(argv) + "\n")
if "config" in argv:
    os.execv(os.environ["STUB_REAL_DOCKER"], ["docker", *argv])
if argv[:2] == ["volume", "inspect"]:
    sys.exit(0 if os.environ.get("STUB_VOLUME", "kept") == "kept" else 1)
if argv[:1] == ["inspect"]:
    print(os.environ.get("STUB_FINISHED", "0001-01-01T00:00:00Z"))
    sys.exit(0)
if "ps" in argv:
    if os.environ.get("STUB_PS_FAILS"):
        print("Cannot connect to the Docker daemon", file=sys.stderr)
        sys.exit(1)
    sys.stdout.write(os.environ.get("STUB_IDS" if "-aq" in argv else "STUB_RUNNING", ""))
    sys.exit(0)
sys.exit(0)
'''

pytestmark = pytest.mark.skipif(DOCKER is None, reason="needs the docker CLI for `docker compose config` (reads files, starts nothing)")


def _without(path: Path, guard: str) -> str:
    text = path.read_text(encoding="utf-8")
    pattern = re.compile(rf"^[ \t]*# >>> guard: {re.escape(guard)}\n.*?^[ \t]*# <<< guard: {re.escape(guard)}\n",
                         re.S | re.M)
    text, count = pattern.subn("", text)
    assert count == 1, guard
    return text


class Stand:
    def __init__(self, root: Path, env_text: str, *, script: str | None = None) -> None:
        root.mkdir(parents=True, exist_ok=True)
        self.deploy = root / "deploy"
        (self.deploy / "env").mkdir(parents=True)
        (self.deploy / "switch-store.sh").write_text(script or SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
        for name in ("store_switch.py", "compose.server.yml", "compose.s3-external.yml"):
            shutil.copy2(DEPLOY / name, self.deploy / name)
        self.env = self.deploy / "env/alpha.env"
        self.env.write_text(env_text, encoding="utf-8")
        self.env.chmod(0o600)
        self.dumps = root / "dumps"
        self.tmp = root / "tmp"
        self.tmp.mkdir()
        bin_dir = root / "bin"
        bin_dir.mkdir()
        (bin_dir / "docker").write_text(STUB, encoding="utf-8")
        (bin_dir / "docker").chmod(0o755)
        self.base_env = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "STUB_LOG": str(root / "docker.log"),
                         "STUB_REAL_DOCKER": DOCKER or "", "ALPHA_ENV_FILE": str(self.env),
                         "ALPHA_DUMP_ROOT": str(self.dumps), "TMPDIR": str(self.tmp), "HOME": str(root)}

    def run(self, command: str, **stub: str) -> subprocess.CompletedProcess[str]:
        env = dict(self.base_env, **{f"STUB_{k.upper()}": v for k, v in stub.items()})
        return subprocess.run(["bash", str(self.deploy / "switch-store.sh"), command], env=env,
                              capture_output=True, text=True, timeout=120)

    def proof(self, stamp: str = "20261208T100000Z", *, last: str = "EQUAL", final: bool = True) -> Path:
        report = self.dumps / f"move-{stamp}"
        report.mkdir(parents=True)
        (report / "verify-differences.txt").write_text("", encoding="utf-8")
        (report / "output.txt").write_text(f"source: 1 objects\ntarget: 1 objects\n{last}\n", encoding="utf-8")
        if not final:
            (report / "NOT-FINAL").write_text("NOT FINAL\n", encoding="utf-8")
        return report

    def render(self, *files: str) -> dict:
        command = [DOCKER or "docker", "compose", "--env-file", str(self.env)]
        for name in files:
            command += ["--file", str(self.deploy / name)]
        # The stand's own environment: compose takes a name from the caller's environment before the env file.
        done = subprocess.run([*command, "config", "--format", "json"], env=self.base_env, capture_output=True,
                              text=True, timeout=60)
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)


LOCAL = EXAMPLE.read_text(encoding="utf-8") + TARGET
SWITCHED = LOCAL + ("# >>> FORK-LS3 external store (switch-store.sh, 20261208T000000Z): a block as the switch writes it.\n"
                    "ALPHA_S3_MODE=external\n# <<< FORK-LS3 external store\n")
STOPPED_BEFORE = {"ids": "c1\nc2\n", "finished": "2026-12-08T09:59:58.123456789Z"}


def _no_values(result: subprocess.CompletedProcess[str]) -> None:
    assert SECRET not in result.stdout + result.stderr and KEY not in result.stdout + result.stderr


def test_plan_judges_the_real_render_and_changes_nothing(tmp_path: Path) -> None:
    stand = Stand(tmp_path, LOCAL)
    result = stand.run("plan")
    assert result.returncode == 0, result.stderr
    assert "PLAN OK" in result.stdout and "nothing else changes" in result.stdout and "byte for byte" in result.stdout
    assert stand.env.read_text(encoding="utf-8") == LOCAL
    assert sorted(p.name for p in stand.env.parent.iterdir()) == ["alpha.env"]
    assert list(stand.tmp.iterdir()) == [], "the renders hold the file's values and must not stay"
    _no_values(result)


def test_external_appends_the_block_and_back_gives_the_file_byte_for_byte(tmp_path: Path) -> None:
    stand = Stand(tmp_path, LOCAL)
    stand.proof()
    result = stand.run("external", **STOPPED_BEFORE)
    assert result.returncode == 0, result.stderr
    assert "SWITCHED" in result.stdout
    _no_values(result)
    text = stand.env.read_text(encoding="utf-8")
    assert text.startswith(LOCAL)
    block = text[len(LOCAL):]
    assert "ALPHA_S3_MODE=external\n" in block and f"S3_ACCESS_KEY_ID=a-tenant:{KEY}\n" in block
    assert f'S3_SECRET_ACCESS_KEY="{SECRET}"\n' in block, "a value is copied as it is written, quotes included"
    assert stat.S_IMODE(stand.env.stat().st_mode) == 0o600
    (before,) = stand.env.parent.glob("alpha.before-external-*.env")
    assert before.read_text(encoding="utf-8") == LOCAL and stat.S_IMODE(before.stat().st_mode) == 0o600
    api = stand.render("compose.server.yml", "compose.s3-external.yml")["services"]["api"]["environment"]
    assert api["S3_ACCESS_KEY_ID"] == f"a-tenant:{KEY}" and api["S3_SECRET_ACCESS_KEY"] == SECRET
    assert api["S3_ENDPOINT_URL"] == "https://s3.cloud.ru"

    again = stand.run("plan")
    assert again.returncode == 3 and "already carries the switch block" in again.stderr

    back = stand.run("back")
    assert back.returncode == 0, back.stderr
    assert "again byte for byte" in back.stdout
    assert stand.env.read_text(encoding="utf-8") == LOCAL
    (switched,) = stand.env.parent.glob("alpha.before-back-*.env")
    assert switched.read_text(encoding="utf-8") == text
    assert not list(stand.env.parent.glob(".alpha.switching-*")), "the rename leaves no half file"


def test_back_says_so_when_the_file_was_changed_after_the_switch(tmp_path: Path) -> None:
    stand = Stand(tmp_path, LOCAL)
    stand.proof()
    assert stand.run("external", **STOPPED_BEFORE).returncode == 0
    stand.env.write_text("EDITED=1\n" + stand.env.read_text(encoding="utf-8"), encoding="utf-8")
    back = stand.run("back")
    assert back.returncode == 0 and "NOT the copy taken before the switch" in back.stdout
    assert stand.env.read_text(encoding="utf-8") == "EDITED=1\n" + LOCAL


# (guard, env text, command, stub answers, files to lay out, what the refusal says)
REFUSALS = [
    ("env-is-local", LOCAL + "ALPHA_S3_MODE=external\n", "plan", {}, None, "switched by hand"),
    ("env-is-local", LOCAL + "S3_ENDPOINT_URL=https://elsewhere\n", "plan", {}, None, "not the in-stack store"),
    ("target-configured", LOCAL.replace("# S3_REGION=ru-central-1\n", ""), "plan", {}, None, "'# S3_REGION='"),
    ("target-is-tls", LOCAL.replace("https://s3.cloud.ru", "http://s3.cloud.ru"), "plan", {}, None, "not https://"),
    ("renders-as-planned", LOCAL.replace(f'"{SECRET}"', "a$POSTGRES_DB"), "plan", {}, None, "not the planned one"),
    ("move-proven", LOCAL, "external", STOPPED_BEFORE, "none", "no verify report"),
    ("move-proven", LOCAL, "external", STOPPED_BEFORE, "not-final", "while the site was running"),
    ("move-proven", LOCAL, "external", STOPPED_BEFORE, "not-equal", "did not end EQUAL"),
    ("move-proven", LOCAL, "external", dict(STOPPED_BEFORE, running="api\nproxy\n"), "proof", "api runs"),
    ("move-proven", LOCAL, "external", dict(STOPPED_BEFORE, finished="2026-12-08T10:00:01Z"), "proof",
     "stopped after the verify"),
    ("move-proven", LOCAL, "external", dict(STOPPED_BEFORE, ps_fails="1"), "proof", "whether the site runs is unknown"),
    ("env-is-switched", LOCAL, "back", {}, None, "carries no switch block"),
    ("in-stack-volume-kept", SWITCHED, "back", {"volume": "gone"}, None, "is gone (R-160m)"),
]


def _lay_out(stand: Stand, files: str | None) -> None:
    if files == "proof":
        stand.proof()
    elif files == "not-final":
        stand.proof(final=False)
    elif files == "not-equal":
        stand.proof(last="NOT EQUAL: missing 1, target-only 0, differ 0")


@pytest.mark.parametrize("guard,env_text,command,stub,files,says", REFUSALS,
                         ids=[f"{r[0]}-{r[5][:24]}" for r in REFUSALS])
def test_each_refusal_leaves_the_file_and_its_guard_is_what_says_it(
        tmp_path: Path, guard: str, env_text: str, command: str, stub: dict[str, str], files: str | None,
        says: str) -> None:
    whole = Stand(tmp_path / "whole", env_text)
    _lay_out(whole, files)
    result = whole.run(command, **stub)
    assert result.returncode == 3 and says in result.stderr, (result.stdout, result.stderr)
    assert whole.env.read_text(encoding="utf-8") == env_text
    assert sorted(p.name for p in whole.env.parent.iterdir()) == ["alpha.env"]
    _no_values(result)
    mutant = Stand(tmp_path / "mutant", env_text, script=_without(SCRIPT, guard))
    _lay_out(mutant, files)
    after = mutant.run(command, **stub)
    assert says not in after.stderr, after.stderr


def test_every_guard_of_the_script_has_a_case_here() -> None:
    guards = re.findall(r"# >>> guard: ([a-z0-9-]+)", SCRIPT.read_text(encoding="utf-8"))
    assert sorted(set(guards)) == sorted({r[0] for r in REFUSALS}) and len(guards) == len(set(guards))


def test_unknown_words_are_refused(tmp_path: Path) -> None:
    stand = Stand(tmp_path, LOCAL)
    assert stand.run("delete").returncode == 2
    result = subprocess.run(["bash", str(stand.deploy / "switch-store.sh"), "plan", "--force"],
                            env=stand.base_env, capture_output=True, text=True, timeout=60)
    assert result.returncode == 3
    assert stand.env.read_text(encoding="utf-8") == LOCAL


def _helper() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("store_switch", HELPER)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["store_switch"] = module
    spec.loader.exec_module(module)
    return module


def _object_move_env(text: str) -> dict[str, str]:
    """What `move-objects.sh` hands `object_move.env_from`: the commented values, quotes stripped."""
    spec = importlib.util.spec_from_file_location("object_move_for_switch", DEPLOY / "object_move.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["object_move_for_switch"] = module
    spec.loader.exec_module(module)
    helper = _helper()
    environ = {f"DST_{name}": helper._unquote(helper.commented_raw(text, name))
               for name in (*helper.NAMES, "S3_TENANT")}
    return module.env_from("DST_", "target", environ)


@pytest.mark.parametrize("key,tenant,expected", [
    ("key", "tenant", "tenant:key"), ('"key"', "tenant", "tenant:key"), ("'key'", "tenant", "tenant:key"),
    ("t:key", "tenant", "t:key"), ("key", "", "key"),
])
def test_the_switch_and_the_copier_build_one_key(key: str, tenant: str, expected: str) -> None:
    text = TARGET.replace(f"# S3_ACCESS_KEY_ID={KEY}", f"# S3_ACCESS_KEY_ID={key}").replace(
        "# S3_TENANT=a-tenant", f"# S3_TENANT={tenant}")
    helper = _helper()
    assert helper.target_values(text)["S3_ACCESS_KEY_ID"] == expected
    assert _object_move_env(text)["S3_ACCESS_KEY_ID"] == expected
    assert helper.target_values(text) == _object_move_env(text)


def test_the_block_comes_off_whole_and_a_broken_one_is_refused() -> None:
    helper = _helper()
    text = "A=1\n" + TARGET
    switched = helper.switched(text, "20261208T000000Z")
    assert helper.without_block(switched) == text
    with pytest.raises(helper.SwitchRefused):
        helper.switched(switched, "x")
    with pytest.raises(helper.SwitchRefused):
        helper.without_block(switched + switched[len(text):])
    with pytest.raises(helper.SwitchRefused):
        helper.without_block(switched.replace(helper.CLOSE, "# gone"))


def test_the_script_parses() -> None:
    assert subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True).returncode == 0
