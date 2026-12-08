"""`FORK-LS3` -- `infra/deploy/move-objects.sh`, the wrapper that runs the object copy in a one-off `api` container.

A stub `docker` on `PATH` records every call and the target names it was given; nothing reaches a daemon. Each
refusal is exit 3 with no `compose run`, and the same invocation against a copy of the script with that one guard
block deleted reaches `compose run`. The target's values must reach the container as environment and never appear
on a command line or in the output.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "infra/deploy/move-objects.sh"
SECRET = "a-target-secret-value"
KEY = "a-target-key"

DOCKER = r'''#!/usr/bin/env python3
import json, os, sys
argv = sys.argv[1:]
with open(os.environ["STUB_LOG"], "a") as log:
    log.write(json.dumps({"argv": argv, "dst": {k: v for k, v in os.environ.items() if k.startswith("DST_")}}) + "\n")
if "ps" in argv:
    sys.stdout.write(os.environ.get("STUB_RUNNING", ""))
    sys.exit(0)
if "run" in argv:
    print("object_move ran")
    if os.environ.get("STUB_RUN_STATUS", "0") != "0":
        print("object_move: refused: a reason", file=sys.stderr)
    sys.exit(int(os.environ.get("STUB_RUN_STATUS", "0")))
'''

LIVE = "ALPHA_INSTANCE=newauditmanager\nS3_ENDPOINT_URL=http://s3:9000\nS3_BUCKET=local-bucket\n"
TARGET = (
    "# FORK-LS3: новое объектное хранилище, ещё НЕ включено\n"
    "# S3_ENDPOINT_URL=https://s3.cloud.ru\n# S3_BUCKET=auditmanager\n# S3_REGION=ru-central-1\n"
    f"# S3_TENANT=a-tenant\n# S3_ACCESS_KEY_ID={KEY}\n# S3_SECRET_ACCESS_KEY=\"{SECRET}\"\n"
)


def _stage(tmp_path: Path, script_text: str | None = None) -> Path:
    deploy = tmp_path / "deploy"
    deploy.mkdir()
    (deploy / "move-objects.sh").write_text(script_text or SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
    (deploy / "compose.server.yml").write_text("services: {}\n", encoding="utf-8")
    shutil.copy2(ROOT / "infra/deploy/object_move.py", deploy / "object_move.py")
    shutil.copy2(ROOT / "infra/deploy/store_rehearsal.py", deploy / "store_rehearsal.py")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "docker").write_text(DOCKER, encoding="utf-8")
    (bin_dir / "docker").chmod(0o755)
    return deploy / "move-objects.sh"


def _run(tmp_path: Path, env_text: str, *args: str, script_text: str | None = None,
         running: str = "", run_status: int = 0) -> tuple[subprocess.CompletedProcess[str], list[dict]]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    script = _stage(tmp_path, script_text)
    env_file = tmp_path / "alpha.env"
    env_file.write_text(env_text, encoding="utf-8")
    log = tmp_path / "docker.log"
    env = {"PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "STUB_LOG": str(log), "STUB_RUNNING": running,
           "STUB_RUN_STATUS": str(run_status),
           "ALPHA_ENV_FILE": str(env_file), "ALPHA_DUMP_ROOT": str(tmp_path / "dumps"), "HOME": str(tmp_path)}
    result = subprocess.run(["bash", str(script), *args], env=env, capture_output=True, text=True, timeout=60)
    calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    return result, calls


def _ran(calls: list[dict]) -> list[dict]:
    return [c for c in calls if "run" in c["argv"]]


def _without(guard: str) -> str:
    text = SCRIPT.read_text(encoding="utf-8")
    pattern = re.compile(rf"^[ \t]*# >>> guard: {re.escape(guard)}\n.*?^[ \t]*# <<< guard: {re.escape(guard)}\n",
                         re.S | re.M)
    text, count = pattern.subn("", text)
    assert count == 1
    return text


def test_copy_runs_the_module_in_an_api_container_with_the_target_as_environment_only(tmp_path: Path) -> None:
    result, calls = _run(tmp_path, LIVE + TARGET, "copy", "--jobs", "6")
    assert result.returncode == 0, result.stderr
    (run,) = _ran(calls)
    argv = run["argv"]
    assert argv[argv.index("--entrypoint") + 1:argv.index("--entrypoint") + 5] == [
        "python", "api", "/move/object_move.py", "copy"]
    assert argv[-2:] == ["--jobs", "6"] and "--no-deps" in argv
    assert run["dst"]["DST_S3_SECRET_ACCESS_KEY"] == SECRET  # quotes dropped
    assert run["dst"]["DST_S3_ACCESS_KEY_ID"] == KEY and run["dst"]["DST_S3_TENANT"] == "a-tenant"
    assert run["dst"]["DST_S3_BUCKET"] == "auditmanager"
    everything = " ".join(argv) + result.stdout + result.stderr
    assert SECRET not in everything and KEY not in everything
    assert "target bucket auditmanager at https://s3.cloud.ru" in result.stdout
    (report,) = list((tmp_path / "dumps").iterdir())
    assert (report / "output.txt").read_text() == "object_move ran\n"


def test_a_failing_module_fails_the_script(tmp_path: Path) -> None:
    result, calls = _run(tmp_path, LIVE + TARGET, "copy", run_status=1)
    assert result.returncode == 1 and _ran(calls)
    (report,) = list((tmp_path / "dumps").iterdir())
    assert "object_move: refused: a reason" in (report / "output.txt").read_text(), "a refusal must reach the report"


REFUSALS = {
    "source-is-in-stack": [
        (LIVE + "ALPHA_S3_MODE=external\n" + TARGET, ("copy",)),
        (LIVE.replace("http://s3:9000", "https://elsewhere") + TARGET, ("copy",)),
    ],
    "target-configured": [(LIVE + TARGET.replace("# S3_REGION=ru-central-1\n", ""), ("copy",))],
    "target-is-tls": [(LIVE + TARGET.replace("https://s3.cloud.ru", "http://s3.cloud.ru"), ("copy",))],
}


@pytest.mark.parametrize("guard,env_text,args",
                         [(g, e, a) for g, cases in REFUSALS.items() for e, a in cases])
def test_each_refusal_stops_before_the_container_and_its_guard_is_what_stops_it(
        tmp_path: Path, guard: str, env_text: str, args: tuple[str, ...]) -> None:
    result, calls = _run(tmp_path / "whole", env_text, *args)
    assert result.returncode == 3 and "REFUSED" in result.stderr and not _ran(calls)
    mutant, mutant_calls = _run(tmp_path / "mutant", env_text, *args, script_text=_without(guard))
    assert _ran(mutant_calls), mutant.stderr


def test_verify_refuses_while_the_site_runs_unless_told_it_is_a_rehearsal(tmp_path: Path) -> None:
    result, calls = _run(tmp_path / "a", LIVE + TARGET, "verify", running="api\nproxy\n")
    assert result.returncode == 3 and "api still runs" in result.stderr and not _ran(calls)
    result, calls = _run(tmp_path / "b", LIVE + TARGET, "verify", "--while-running", running="api\nworker\n")
    assert result.returncode == 0 and _ran(calls)
    (report,) = list((tmp_path / "b/dumps").iterdir())
    assert (report / "NOT-FINAL").exists()
    result, calls = _run(tmp_path / "c", LIVE + TARGET, "verify", running="proxy\npostgres\n")
    assert result.returncode == 0 and _ran(calls)
    mutant, calls = _run(tmp_path / "d", LIVE + TARGET, "verify", running="worker\n", script_text=_without("site-stopped"))
    assert mutant.returncode == 0 and _ran(calls)


def test_rehearse_runs_the_rehearsal_module_with_the_target_as_environment_and_no_command_word(
        tmp_path: Path) -> None:
    result, calls = _run(tmp_path, LIVE + TARGET, "rehearse", "--sample", "20", "--rounds", "2")
    assert result.returncode == 0, result.stderr
    (run,) = _ran(calls)
    argv = run["argv"]
    at = argv.index("--entrypoint")
    assert argv[at + 1:] == ["python", "api", "/move/store_rehearsal.py", "--sample", "20", "--rounds", "2"]
    assert "/move/store_rehearsal.py" in " ".join(argv[:at]), "the module must be mounted"
    assert run["dst"]["DST_S3_TENANT"] == "a-tenant" and run["dst"]["DST_S3_SECRET_ACCESS_KEY"] == SECRET
    assert SECRET not in " ".join(argv) + result.stdout + result.stderr
    result, calls = _run(tmp_path / "bare", LIVE + TARGET, "rehearse")
    assert result.returncode == 0 and _ran(calls)[0]["argv"][-1] == "/move/store_rehearsal.py"


def test_copy_and_fingerprint_do_not_ask_whether_the_site_runs(tmp_path: Path) -> None:
    for command in ("copy", "fingerprint", "rehearse"):
        result, calls = _run(tmp_path / command, LIVE + TARGET, command, running="api\nworker\n")
        assert result.returncode == 0 and _ran(calls)


def test_unknown_words_are_refused(tmp_path: Path) -> None:
    result, calls = _run(tmp_path / "a", LIVE + TARGET, "delete")
    assert result.returncode == 2 and not calls
    result, calls = _run(tmp_path / "b", LIVE + TARGET, "copy", "--force")
    assert result.returncode == 3 and not calls


def test_every_guard_of_the_script_has_a_case_here() -> None:
    guards = re.findall(r"# >>> guard: ([a-z0-9-]+)", SCRIPT.read_text(encoding="utf-8"))
    assert sorted(guards) == sorted([*REFUSALS, "site-stopped"])


def test_the_script_parses() -> None:
    assert subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True).returncode == 0
