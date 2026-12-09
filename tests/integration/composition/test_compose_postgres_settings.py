"""`FORK-L5-PG-TUNING` -- PostgreSQL's memory settings come from `alpha.env`, and unset they are PostgreSQL's own defaults.

The file is read with the neighbour's reader and interpolation (`test_compose_log_and_memory_limits.py`): no docker here.
What is held: the `postgres` service starts `postgres` with exactly the six `-c` settings, each read from its `ALPHA_PG_*`
variable with PostgreSQL 17's default as the fallback (so a stand that sets none runs as before), and `/dev/shm` from
`ALPHA_PG_SHM_SIZE` with Docker's 64m; the example declares every variable, empty.
"""

from __future__ import annotations

import re

from tests.integration.composition.test_compose_log_and_memory_limits import (  # type: ignore[import-not-found]
    COMPOSE,
    EXAMPLE,
    render,
    services,
)

#: name -> (variable, PostgreSQL 17's default as the server reads it)
SETTINGS = {
    "shared_buffers": ("ALPHA_PG_SHARED_BUFFERS", "128MB"),
    "work_mem": ("ALPHA_PG_WORK_MEM", "4MB"),
    "maintenance_work_mem": ("ALPHA_PG_MAINTENANCE_WORK_MEM", "64MB"),
    "autovacuum_work_mem": ("ALPHA_PG_AUTOVACUUM_WORK_MEM", "-1"),
    "effective_cache_size": ("ALPHA_PG_EFFECTIVE_CACHE_SIZE", "4GB"),
    "max_connections": ("ALPHA_PG_MAX_CONNECTIONS", "100"),
}
FORK = {"ALPHA_PG_SHARED_BUFFERS": "3GB", "ALPHA_PG_WORK_MEM": "32MB", "ALPHA_PG_MAINTENANCE_WORK_MEM": "1GB",
        "ALPHA_PG_AUTOVACUUM_WORK_MEM": "256MB", "ALPHA_PG_EFFECTIVE_CACHE_SIZE": "12GB", "ALPHA_PG_MAX_CONNECTIONS": "100",
        "ALPHA_PG_SHM_SIZE": "1g"}


def _command(env: dict[str, str] | None) -> tuple[list[str], str]:
    postgres = services(render(COMPOSE.read_text(encoding="utf-8"), env))["postgres"]
    return [item.removeprefix("- ") for item in postgres["command"]], str(postgres["shm_size"])  # type: ignore[union-attr]


def _pairs(command: list[str]) -> dict[str, str]:
    assert command[0] == "postgres" and command[1::2] == ["-c"] * len(SETTINGS), command
    return dict(item.split("=", 1) for item in command[2::2])


def test_unset_the_server_runs_with_postgresqls_own_defaults() -> None:
    command, shm = _command({})
    assert _pairs(command) == {name: default for name, (_, default) in SETTINGS.items()}
    assert shm == "64m"


def test_each_setting_reads_its_own_variable() -> None:
    command, shm = _command(FORK)
    assert _pairs(command) == {name: FORK[variable] for name, (variable, _) in SETTINGS.items()}
    assert shm == "1g"
    empty, _ = _command({variable: "" for variable, _ in SETTINGS.values()})
    assert _pairs(empty) == {name: default for name, (_, default) in SETTINGS.items()}, "empty is the rollback"


def test_the_example_declares_every_variable_empty() -> None:
    example = EXAMPLE.read_text(encoding="utf-8")
    for variable in [v for v, _ in SETTINGS.values()] + ["ALPHA_PG_SHM_SIZE"]:
        assert re.search(rf"^{variable}=$", example, re.M), variable
