"""`FORK-LS3` (`R-159m`) -- `ALPHA_S3_MODE`: where the objects of a deployment live.

`local` (the default, and what an unset or empty value means) is the stack as it was: the in-stack MinIO, the key
that is its root pair, and compose calls that carry the one base file. `external` says the objects live in a
store outside the stack: `compose.s3-external.yml` joins every compose call, `s3` and `s3-init` are neither built
nor started nor asked for a container, and two guards stand where compose's own `depends_on` stood:

* ``external-store-configured`` refuses **before anything is built** an environment whose five `S3_*` values cannot
  be an external store's (an endpoint that is not `https://`, no region, a key that is still the MinIO root pair,
  the overlay missing from the clone);
* ``external-store-answers`` refuses **before the migration and before `up`** when the product's own client, in the
  image just built, does not reach the bucket. The previous containers are still serving at that point.

Every refusal is shown able to fail the repository's way: exit 3, the word, no `docker` call (or no `up`); and the
same invocation against a copy of `deploy.sh` with exactly that guard block deleted goes on.

The harness is `test_deploy_script_refusals.py`'s, loaded from that file. Its stub `docker` finds the compose
sub-command at a fixed position, which holds for one `--file`; here the stub skips every `--env-file` and `--file`
pair instead, and answers the store's question from the environment. Nothing here reaches a daemon or a network.

The last class asks the real `docker compose config` (it reads two files and starts nothing) what the overlay
means, because the meaning of `required: false` beside a profile is compose's and not this file's to assert.
"""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
OVERLAY = ROOT / "infra/deploy/compose.s3-external.yml"
BASE = ROOT / "infra/deploy/compose.server.yml"
EXAMPLE = ROOT / "infra/deploy/env/alpha.env.example"
OVERLAY_NAME = "compose.s3-external.yml"

_spec = importlib.util.spec_from_file_location(
    "deploy_refusals_harness_s3_mode", ROOT / "tests/integration/composition/test_deploy_script_refusals.py"
)
assert _spec is not None and _spec.loader is not None
harness = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(harness)

serving = harness.serving
free_port = harness.free_port
REFUSED = harness.REFUSED
DEPLOY = harness.DEPLOY
SECRETS = harness.EDITED_SECRETS

SUB_ANCHOR = '    sub = argv[5] if len(argv) > 5 else ""\n    rest = argv[6:]\n'
SUB_BY_SKIPPING = '''    index = 1
    while index < len(argv) and argv[index] in ("--env-file", "--file"):
        index += 2
    sub = argv[index] if index < len(argv) else ""
    rest = argv[index + 1:]
'''
RUN_ANCHOR = '    if sub == "run":\n        joined = " ".join(rest)\n'
STORE_BRANCH = '''        if "S3BlobStore" in joined:
            sys.stdout.write(setting("STUB_STORE_OUTPUT", "STORAGE-ACCESS OK") + "\\n")
            sys.exit(int(setting("STUB_STORE_STATUS", "0")))
'''

EXTERNAL = {
    "ALPHA_S3_MODE": "external",
    "S3_ENDPOINT_URL": "https://store.example",
    "S3_REGION": "a-region-1",
    "S3_ACCESS_KEY_ID": "a-tenant:an-external-key",
    "S3_SECRET_ACCESS_KEY": "an-external-secret",
}


@pytest.fixture(autouse=True)
def _docker_that_reads_any_number_of_files(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = harness.DOCKER_STUB
    assert stub.count(SUB_ANCHOR) == 1 and stub.count(RUN_ANCHOR) == 1, "the harness's docker stub changed shape"
    stub = stub.replace(SUB_ANCHOR, SUB_BY_SKIPPING, 1).replace(RUN_ANCHOR, RUN_ANCHOR + STORE_BRANCH, 1)
    monkeypatch.setattr(harness, "DOCKER_STUB", stub)


def _env(port: int, **settings: str | None) -> str:
    """The harness's environment with the database lines coherent and the store's lines as given. A name given as
    ``None`` is left out. With no setting it is the harness's own coherent environment: the in-stack store."""
    lines = harness._env_text(SECRETS, port=port, coherent=False).splitlines()
    lines.append(
        f"MIGRATOR_DATABASE_URL=postgresql+psycopg://{harness.PG_USER}:{SECRETS['POSTGRES_PASSWORD']}"
        f"@postgres:5432/{harness.DATABASE}"
    )
    store = {"S3_ACCESS_KEY_ID": SECRETS["MINIO_ROOT_USER"], "S3_SECRET_ACCESS_KEY": SECRETS["MINIO_ROOT_PASSWORD"]}
    store.update(settings)  # type: ignore[arg-type]
    lines += [f"{name}={value}" for name, value in store.items() if value is not None]
    return "\n".join(lines) + "\n"


def _ready(
    tmp_path: Path, port: int, env: str, *, script: Path | None = None, with_overlay: bool = True
) -> tuple[Path, Path]:
    env_file = tmp_path / "alpha.env"
    env_file.write_text(env, encoding="utf-8")
    staged = harness._stage(tmp_path / "ready", script=script)
    if with_overlay:
        shutil.copy2(OVERLAY, staged.parent / OVERLAY_NAME)
    return staged, env_file


def _calls(log: Path) -> list[list[str]]:
    return [line.split() for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


def _compose(call: list[str]) -> tuple[list[str], str, list[str]] | None:
    """``(files, sub-command, the rest)`` of a compose call, or None for any other docker call."""
    if call[:1] != ["compose"]:
        return None
    files, index = [], 1
    while index < len(call) and call[index] in ("--env-file", "--file"):
        if call[index] == "--file":
            files.append(call[index + 1])
        index += 2
    return files, (call[index] if index < len(call) else ""), call[index + 1:]


def _compose_calls(log: Path) -> list[tuple[list[str], str, list[str]]]:
    return [parsed for parsed in map(_compose, _calls(log)) if parsed is not None]


def _asked_for_a_container(log: Path) -> set[str]:
    return {rest[-1] for _, sub, rest in _compose_calls(log) if sub == "ps"}


# --- the default ---------------------------------------------------------------------------------------------


class TestTheDefaultIsTheStackItWas:
    @pytest.mark.parametrize("mode", [None, "", "local"], ids=["unset", "empty", "local"])
    def test_every_compose_call_carries_the_one_base_file_and_the_in_stack_store_is_judged(
        self, tmp_path: Path, serving: tuple[int, type], mode: str | None
    ) -> None:
        """Mutation: add the overlay in local mode -- a second ``--file`` appears in every call."""
        port, _ = serving
        script, env_file = _ready(tmp_path, port, _env(port, ALPHA_S3_MODE=mode))
        completed, log = harness._run(script, tmp_path=tmp_path, env_file=env_file)
        assert completed.returncode == 0, (completed.stdout, completed.stderr)
        calls = _compose_calls(log)
        assert calls and {tuple(files) for files, _, _ in calls} == {(str(script.parent / "compose.server.yml"),)}
        assert OVERLAY_NAME not in log.read_text(encoding="utf-8")
        assert "s3" in _asked_for_a_container(log)
        assert not any("S3BlobStore" in " ".join(rest) for _, _, rest in calls), "the external store was asked"

    def test_a_key_that_is_not_the_minio_root_pair_is_still_refused(self, tmp_path: Path, free_port: int) -> None:
        env = _env(free_port, S3_ACCESS_KEY_ID="a-tenant:an-external-key", S3_SECRET_ACCESS_KEY="an-external-secret")
        script, env_file = _ready(tmp_path, free_port, env)
        completed, log = harness._run(script, tmp_path=tmp_path, env_file=env_file)
        assert completed.returncode == REFUSED, (completed.stdout, completed.stderr)
        assert "S3_ACCESS_KEY_ID does not match MINIO_ROOT_USER" in completed.stderr
        assert "S3_SECRET_ACCESS_KEY does not match MINIO_ROOT_PASSWORD" in completed.stderr
        assert not log.exists(), "the refusal came after docker was touched"


def test_a_mode_this_script_does_not_know_is_refused_and_not_read_as_the_default(tmp_path: Path, free_port: int) -> None:
    script, env_file = _ready(tmp_path, free_port, _env(free_port, **{**EXTERNAL, "ALPHA_S3_MODE": "cloud"}))
    completed, log = harness._run(script, tmp_path=tmp_path, env_file=env_file)
    assert completed.returncode == REFUSED, (completed.stdout, completed.stderr)
    assert "ALPHA_S3_MODE is 'cloud', which is neither local nor external" in completed.stderr
    assert not log.exists(), "the refusal came after docker was touched"


# --- the external store ----------------------------------------------------------------------------------------


class TestAnExternalStore:
    def test_a_good_deployment_runs_to_the_end_without_the_in_stack_store(
        self, tmp_path: Path, serving: tuple[int, type]
    ) -> None:
        port, _ = serving
        script, env_file = _ready(tmp_path, port, _env(port, **EXTERNAL))
        completed, log = harness._run(script, tmp_path=tmp_path, env_file=env_file)
        assert completed.returncode == 0, (completed.stdout, completed.stderr)
        assert "REFUSED" not in completed.stderr, completed.stderr
        calls = _compose_calls(log)
        base, overlay = str(script.parent / "compose.server.yml"), str(script.parent / OVERLAY_NAME)
        # `apply-grants.sh` is a script of its own: it talks to `postgres` alone (`exec ... psql`) and builds its own call
        # from the base file. Every call that builds, starts, runs or asks for a container carries the overlay.
        without = {(sub, rest[1]) for files, sub, rest in calls if files[:2] != [base, overlay]}
        assert without == {("exec", "postgres")}, without
        assert {sub for files, sub, _ in calls if files[:2] == [base, overlay]} >= {"build", "run", "up", "ps"}
        asked = _asked_for_a_container(log)
        assert "s3" not in asked and "s3-init" not in asked, asked
        assert {"postgres", "api", "worker", "web", "proxy"} <= asked, asked
        assert not any(call[:1] == ["inspect"] and call[-1] == "container-of-s3" for call in _calls(log))

    def test_the_store_is_asked_after_the_build_and_before_the_migration_and_up(
        self, tmp_path: Path, serving: tuple[int, type]
    ) -> None:
        port, _ = serving
        script, env_file = _ready(tmp_path, port, _env(port, **EXTERNAL))
        completed, log = harness._run(script, tmp_path=tmp_path, env_file=env_file)
        assert completed.returncode == 0, (completed.stdout, completed.stderr)
        steps = [
            "store" if sub == "run" and "S3BlobStore" in " ".join(rest)
            else "migrate" if sub == "run" and rest[-1:] == ["migrate"]
            else sub
            for _, sub, rest in _compose_calls(log)
        ]
        assert steps.count("store") == 1, steps
        assert steps.index("build") < steps.index("store") < steps.index("migrate") < steps.index("up"), steps
        question = next(rest for _, sub, rest in _compose_calls(log) if sub == "run" and "S3BlobStore" in " ".join(rest))
        assert question[:6] == ["--rm", "--no-deps", "-T", "--entrypoint", "python", "api"], question
        assert "check_access()" in " ".join(question), question

    def test_the_database_lines_are_judged_in_this_mode_too(self, tmp_path: Path, free_port: int) -> None:
        env = _env(free_port, **EXTERNAL).replace(SECRETS["POSTGRES_PASSWORD"] + "@", "a-stale-password@")
        script, env_file = _ready(tmp_path, free_port, env)
        completed, log = harness._run(script, tmp_path=tmp_path, env_file=env_file)
        assert completed.returncode == REFUSED, (completed.stdout, completed.stderr)
        assert "MIGRATOR_DATABASE_URL's password does not match POSTGRES_PASSWORD" in completed.stderr
        assert "does not match MINIO_ROOT" not in completed.stderr, completed.stderr
        assert not log.exists(), "the refusal came after docker was touched"

    def test_a_failed_up_asks_the_one_shots_that_exist(self, tmp_path: Path, serving: tuple[int, type]) -> None:
        port, _ = serving
        script, env_file = _ready(tmp_path, port, _env(port, **EXTERNAL))
        _, log = harness._run(script, tmp_path=tmp_path, env_file=env_file, stub={"STUB_UP_STATUS": "1"})
        asked = {rest[-1] for _, sub, rest in _compose_calls(log) if sub == "ps" and "--all" in rest}
        assert asked == {"migrate", "release-notes"}, asked


CONFIGURED_CASES = {
    "the in-stack endpoint": ({"S3_ENDPOINT_URL": "http://s3:9000"}, "S3_ENDPOINT_URL is 'http://s3:9000', which is not an https:// address"),
    "no endpoint": ({"S3_ENDPOINT_URL": None}, "S3_ENDPOINT_URL is '<unset>', which is not an https:// address"),
    "a bare scheme": ({"S3_ENDPOINT_URL": "https://"}, "which is not an https:// address"),
    "no region": ({"S3_REGION": ""}, "S3_REGION is unset or empty"),
    "no key": ({"S3_ACCESS_KEY_ID": ""}, "S3_ACCESS_KEY_ID is unset or empty"),
    "no secret": ({"S3_SECRET_ACCESS_KEY": None}, "S3_SECRET_ACCESS_KEY is unset or empty"),
    "the minio root user": ({"S3_ACCESS_KEY_ID": SECRETS["MINIO_ROOT_USER"]}, "S3_ACCESS_KEY_ID is still MINIO_ROOT_USER"),
    "the minio root password": (
        {"S3_SECRET_ACCESS_KEY": SECRETS["MINIO_ROOT_PASSWORD"]}, "S3_SECRET_ACCESS_KEY is still MINIO_ROOT_PASSWORD"),
}


class TestTheExternalStoreIsDescribedBeforeAnythingIsBuilt:
    @pytest.mark.parametrize("case", sorted(CONFIGURED_CASES))
    def test_an_environment_that_cannot_be_an_external_stores_is_refused(
        self, tmp_path: Path, free_port: int, case: str
    ) -> None:
        change, words = CONFIGURED_CASES[case]
        script, env_file = _ready(tmp_path, free_port, _env(free_port, **{**EXTERNAL, **change}))
        completed, log = harness._run(script, tmp_path=tmp_path, env_file=env_file)
        assert completed.returncode == REFUSED, (completed.stdout, completed.stderr)
        assert "does not describe an external object store" in completed.stderr, completed.stderr
        assert words in completed.stderr, completed.stderr
        assert "Nothing was built." in completed.stderr
        assert not log.exists(), "the refusal came after docker was touched"
        for secret in ("an-external-secret", SECRETS["MINIO_ROOT_PASSWORD"]):
            assert secret not in completed.stdout + completed.stderr, "a refusal printed a secret"

    def test_a_clone_without_the_overlay_is_a_sentence_and_not_a_compose_error(self, tmp_path: Path, free_port: int) -> None:
        script, env_file = _ready(tmp_path, free_port, _env(free_port, **EXTERNAL), with_overlay=False)
        completed, log = harness._run(script, tmp_path=tmp_path, env_file=env_file)
        assert completed.returncode == REFUSED, (completed.stdout, completed.stderr)
        assert f"{OVERLAY_NAME} is missing or unreadable" in completed.stderr, completed.stderr
        assert not log.exists(), "the refusal came after docker was touched"

    def test_without_the_guard_the_in_stack_values_go_on_to_the_build(self, tmp_path: Path, serving: tuple[int, type]) -> None:
        """Shown able to fail: delete the block and the same environment is built and brought up."""
        port, _ = serving
        cut = harness._mutant(tmp_path, "external-store-configured")
        env = _env(port, **{**EXTERNAL, "S3_ENDPOINT_URL": "http://s3:9000"})
        script, env_file = _ready(tmp_path, port, env, script=cut)
        completed, log = harness._run(script, tmp_path=tmp_path, env_file=env_file)
        assert "does not describe an external object store" not in completed.stderr, completed.stderr
        assert "up" in [sub for _, sub, _ in _compose_calls(log)]


ANSWERS = {
    "the client raised": {"STUB_STORE_STATUS": "1", "STUB_STORE_OUTPUT": "StorageUnavailableError: the object store did not answer"},
    "a zero without the word": {"STUB_STORE_STATUS": "0", "STUB_STORE_OUTPUT": "nothing was asked"},
    "the word and a failure": {"STUB_STORE_STATUS": "1", "STUB_STORE_OUTPUT": "STORAGE-ACCESS OK"},
}


class TestTheExternalStoreAnswersBeforeAnythingIsReplaced:
    @pytest.mark.parametrize("case", sorted(ANSWERS))
    def test_a_store_that_does_not_answer_stops_the_deploy_before_the_migration(
        self, tmp_path: Path, serving: tuple[int, type], case: str
    ) -> None:
        port, _ = serving
        script, env_file = _ready(tmp_path, port, _env(port, **EXTERNAL))
        completed, log = harness._run(script, tmp_path=tmp_path, env_file=env_file, stub=ANSWERS[case])
        assert completed.returncode == REFUSED, (completed.stdout, completed.stderr)
        assert "[external_store_unreachable]" in completed.stderr, completed.stderr
        assert "the previous containers are still serving" in completed.stderr
        assert ANSWERS[case]["STUB_STORE_OUTPUT"] in completed.stdout, "the store's own answer was not shown"
        subs = [(sub, rest[-1:]) for _, sub, rest in _compose_calls(log)]
        assert ("build", []) in subs or any(sub == "build" for sub, _ in subs), subs
        assert not any(sub == "up" for sub, _ in subs), subs
        assert ("run", ["migrate"]) not in subs, subs
        assert not harness._reloaded(log), "the proxy was reloaded on a refused deploy"

    def test_without_the_guard_a_silent_store_is_migrated_and_brought_up(self, tmp_path: Path, serving: tuple[int, type]) -> None:
        """Shown able to fail: delete the block and the same answer no longer stops anything."""
        port, _ = serving
        cut = harness._mutant(tmp_path, "external-store-answers")
        script, env_file = _ready(tmp_path, port, _env(port, **EXTERNAL), script=cut)
        completed, log = harness._run(script, tmp_path=tmp_path, env_file=env_file, stub=ANSWERS["the client raised"])
        assert "[external_store_unreachable]" not in completed.stderr, completed.stderr
        assert "up" in [sub for _, sub, _ in _compose_calls(log)]


# --- the overlay, and the example ------------------------------------------------------------------------------


def _code(path: Path) -> list[str]:
    return [line.rstrip() for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")]


class TestTheOverlaySaysTwoThingsAndNothingElse:
    def test_its_text_is_the_two_profiles_and_the_two_relaxed_dependencies(self) -> None:
        relaxed = [
            "    depends_on:",
            "      s3:",
            "        condition: service_healthy",
            "        required: false",
            "      s3-init:",
            "        condition: service_completed_successfully",
            "        required: false",
        ]
        assert _code(OVERLAY) == [
            "services:",
            "  s3:", "    profiles: [s3-local-off]",
            "  s3-init:", "    profiles: [s3-local-off]",
            "  api:", *relaxed,
            "  worker:", *relaxed,
        ]

    def test_nothing_in_the_deployment_activates_its_profile(self) -> None:
        """The profile exists to be off. A script or a file that named it would start a second store."""
        named = sorted(
            str(path.relative_to(ROOT))
            for path in (ROOT / "infra").rglob("*")
            if path.is_file() and path.suffix in {".sh", ".yml", ".yaml", ".py", ".example", ".service", ".timer", ".md"}
            and "s3-local-off" in path.read_text(encoding="utf-8", errors="replace")
        )
        assert named == ["infra/deploy/compose.s3-external.yml"], named

    def test_the_base_file_did_not_change_for_it(self) -> None:
        """`local` is inert because the base file knows nothing of the mode: it reads no `ALPHA_S3_MODE` and names no
        profile for the store. `tests/contract/test_compose_flag_forwarding.py` pins the profiles of the base file, and
        :class:`TestWhatComposeMakesOfTheOverlay` reads its dependencies as compose does."""
        base = BASE.read_text(encoding="utf-8")
        assert "ALPHA_S3_MODE" not in base and "s3-local-off" not in base

    def test_the_example_ships_the_default_and_says_what_the_other_value_needs(self) -> None:
        text = EXAMPLE.read_text(encoding="utf-8")
        assert re.findall(r"^ALPHA_S3_MODE=(.*)$", text, re.M) == ["local"]
        assert re.findall(r"^S3_ENDPOINT_URL=(.*)$", text, re.M) == ["http://s3:9000"]


def _docker_compose_config(files: list[Path], env_file: Path) -> dict:
    command = ["docker", "compose", "--env-file", str(env_file)]
    for file in files:
        command += ["--file", str(file)]
    done = subprocess.run([*command, "config", "--format", "json"], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.mark.skipif(shutil.which("docker") is None, reason="needs the docker CLI for `docker compose config` (reads files, starts nothing)")
class TestWhatComposeMakesOfTheOverlay:
    def test_the_store_leaves_the_project_and_every_other_service_is_what_it_was(self) -> None:
        base = _docker_compose_config([BASE], EXAMPLE)
        external = _docker_compose_config([BASE, OVERLAY], EXAMPLE)
        assert sorted(set(base["services"]) - set(external["services"])) == ["s3", "s3-init"]
        assert set(external["services"]) <= set(base["services"])
        for name, service in external["services"].items():
            before = dict(base["services"][name])
            after = dict(service)
            before_deps, after_deps = before.pop("depends_on", {}), after.pop("depends_on", {})
            assert after == before, name
            for dependency, terms in before_deps.items():
                expected = dict(terms, required=False) if dependency in ("s3", "s3-init") else terms
                assert after_deps[dependency] == expected, (name, dependency)
            assert set(after_deps) == set(before_deps), name

    def test_only_the_api_and_the_worker_waited_for_the_store(self) -> None:
        base = _docker_compose_config([BASE], EXAMPLE)
        waiting = sorted(name for name, service in base["services"].items()
                         if {"s3", "s3-init"} & set(service.get("depends_on", {})) and name != "s3-init")
        assert waiting == ["api", "worker"], waiting
