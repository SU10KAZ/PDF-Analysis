"""`FORK-L0-MEASURE` -- what the stack's services take while it works, read from their cgroups. Read-only; no sudo.

Run by the host's ``python3 -I`` from a checkout; the standard library only.

    measure_load.py run --out <dir> [--instance newauditmanager] [--unit pdf-analysis-agent.service]...
                        [--interval 10] [--hours 12]
        every <interval> seconds, until SIGINT/SIGTERM or <hours>: one row per service of the compose project
        <instance> and per systemd unit named (the host's LLM agent runs outside the containers, its model clients
        in its own cgroup), and one row of the host; then the summary
    measure_load.py summary <dir>
        the summary again, from ``samples.tsv``

**The peak is the kernel's, not the sample's.** A cgroup's ``memory.peak`` is the highest ``memory.current`` since the
cgroup was created, so a spike between two samples is still counted; the summary gives it beside the start of the
container (a peak may be older than the window). ``memory.current`` counts the page cache too, which the kernel takes back
before it kills anything; ``anon`` is what cannot be taken back without swap, and is what a memory limit has to clear.
CPU is ``cpu.stat`` ``usage_usec``: cores used between two samples.

Files in <dir>: ``meta.tsv`` (what was measured, the containers' images and start times), ``samples.tsv`` (one row per
cgroup and sample), ``summary.txt``.
"""

from __future__ import annotations

import argparse
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

CGROUP_ROOT = Path("/sys/fs/cgroup/system.slice")
PROC = Path("/proc")
COLUMNS = ("utc", "epoch", "name", "current", "anon", "file", "swap", "peak", "swap_peak", "cpu_usec", "max_events", "oom_kill")
HOST_COLUMNS = ("utc", "epoch", "name", "mem_available", "swap_total", "swap_free", "load1")
MIB = 1024 * 1024


@dataclass(frozen=True)
class Group:
    name: str
    path: Path
    started: str = ""
    image: str = ""


def _read_int(path: Path) -> int:
    try:
        return int(path.read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return -1


def _stat(path: Path, keys: tuple[str, ...]) -> dict[str, int]:
    found = {key: -1 for key in keys}
    try:
        for line in path.read_text().splitlines():
            key, _, value = line.partition(" ")
            if key in found:
                found[key] = int(value)
    except (OSError, ValueError):
        pass
    return found


_INSPECTED: dict[str, tuple[str, str]] = {}


def containers(instance: str, docker: str = "docker") -> list[Group]:
    """The running containers of the compose project ``instance``, by service name, with their cgroups."""
    listing = subprocess.run(
        [docker, "ps", "--no-trunc", "--filter", f"label=com.docker.compose.project={instance}",
         "--format", '{{.ID}}\t{{.Label "com.docker.compose.service"}}'],
        check=True, capture_output=True, text=True).stdout
    groups = []
    for line in sorted(filter(None, listing.splitlines()), key=lambda row: row.split("\t")[1]):
        cid, service = line.split("\t")
        if cid not in _INSPECTED:
            _INSPECTED[cid] = tuple(subprocess.run(  # type: ignore[assignment]
                [docker, "inspect", "--format", "{{.State.StartedAt}}\t{{.Image}}", cid],
                check=True, capture_output=True, text=True).stdout.strip().split("\t"))
        started, image = _INSPECTED[cid]
        groups.append(Group(service, CGROUP_ROOT / f"docker-{cid}.scope", started, image))
    return groups


def units(names: list[str]) -> list[Group]:
    return [Group(name.removesuffix(".service"), CGROUP_ROOT / name) for name in names]


def sample(group: Group, now: float) -> dict[str, object]:
    stat = _stat(group.path / "memory.stat", ("anon", "file"))
    return {
        "utc": datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "epoch": f"{now:.1f}",
        "name": group.name,
        "current": _read_int(group.path / "memory.current"), "anon": stat["anon"], "file": stat["file"],
        "swap": _read_int(group.path / "memory.swap.current"),
        "peak": _read_int(group.path / "memory.peak"), "swap_peak": _read_int(group.path / "memory.swap.peak"),
        "cpu_usec": _stat(group.path / "cpu.stat", ("usage_usec",))["usage_usec"],
        # `max`: how often the group was at its limit and the kernel reclaimed to stay under it; `oom_kill`: processes killed
        **dict(zip(("max_events", "oom_kill"), _stat(group.path / "memory.events", ("max", "oom_kill")).values())),
    }


def host(now: float, proc: Path = PROC) -> dict[str, object]:
    info = {}
    for line in (proc / "meminfo").read_text().splitlines():
        key, _, value = line.partition(":")
        info[key] = int(value.split()[0]) * 1024
    return {"utc": datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "epoch": f"{now:.1f}",
            "name": "host", "mem_available": info["MemAvailable"], "swap_total": info["SwapTotal"],
            "swap_free": info["SwapFree"], "load1": (proc / "loadavg").read_text().split()[0]}


def _row(values: dict[str, object], columns: tuple[str, ...]) -> str:
    return "\t".join(str(values[c]) for c in columns) + "\n"


def run(out: Path, groups_of: Callable[[], list[Group]], interval: float, seconds: float, proc: Path = PROC) -> int:
    out.mkdir(parents=True, exist_ok=True)
    stop = {"now": False}

    def halt(signum: int, frame: object) -> None:
        stop["now"] = True

    signal.signal(signal.SIGINT, halt)
    signal.signal(signal.SIGTERM, halt)
    begun = time.time()
    known: dict[str, Group] = {}
    with (out / "samples.tsv").open("a", encoding="utf-8") as samples, \
            (out / "meta.tsv").open("a", encoding="utf-8") as meta:
        if samples.tell() == 0:
            samples.write("\t".join(COLUMNS) + "\n")
        while not stop["now"] and time.time() - begun < seconds:
            now = time.time()
            for group in groups_of():
                if known.get(group.name) != group:  # a new container (a deploy recreated it) is a new line in meta
                    known[group.name] = group
                    meta.write(f"{group.name}\t{group.path.name}\tstarted={group.started}\timage={group.image}\n")
                    meta.flush()
                samples.write(_row(sample(group, now), COLUMNS))
            samples.write(_row(host(now, proc), HOST_COLUMNS))
            samples.flush()
            deadline = now + interval
            while not stop["now"] and time.time() < deadline:
                time.sleep(min(1.0, max(0.0, deadline - time.time())))
    text = summary(out)
    sys.stdout.write(text)
    return 0


def summary(out: Path) -> str:
    rows = (out / "samples.tsv").read_text(encoding="utf-8").splitlines()[1:]
    groups: dict[str, list[list[str]]] = {}
    hosts: list[list[str]] = []
    for line in rows:
        cells = line.split("\t")
        (hosts if cells[2] == "host" else groups.setdefault(cells[2], [])).append(cells)
    lines = []
    if rows:
        first, last = rows[0].split("\t")[0], rows[-1].split("\t")[0]
        lines.append(f"window: {first} .. {last}, {len({r.split(chr(9))[1] for r in rows})} samples")
    lines.append("name               max current  max anon  max swap  peak*  swap peak*  CPU s  max cores  mean cores"
                 "  at limit*  oom kills*   (MiB)")
    for name in sorted(groups):
        cells = groups[name]
        number = lambda i: [int(c[i]) for c in cells if int(c[i]) >= 0]  # noqa: E731
        cores, used, spent = [], 0.0, 0.0
        for before, after in zip(cells, cells[1:]):
            seconds, usec = float(after[1]) - float(before[1]), int(after[9]) - int(before[9])
            if seconds > 0 and usec >= 0 and int(before[9]) >= 0:  # a recreated container restarts its counter
                cores.append(usec / 1e6 / seconds)
                used += usec / 1e6
                spent += seconds
        lines.append(f"{name:<18} {max(number(3), default=-1) // MIB:>11} {max(number(4), default=-1) // MIB:>9} "
                     f"{max(number(6), default=-1) // MIB:>9} {int(cells[-1][7]) // MIB:>6} {int(cells[-1][8]) // MIB:>11} "
                     f"{used:>6.0f} {max(cores, default=0.0):>10.2f} {used / spent if spent else 0.0:>11.2f}"
                     f" {cells[-1][10]:>10} {cells[-1][11]:>11}")
    if hosts:
        lines.append(f"host: min MemAvailable {min(int(h[3]) for h in hosts) // MIB} MiB, min SwapFree "
                     f"{min(int(h[5]) for h in hosts) // MIB} of {int(hosts[-1][4]) // MIB} MiB, "
                     f"max load1 {max(float(h[6]) for h in hosts):.2f}")
    lines.append("* peak, swap peak, at limit and oom kills: the kernel's counts since the container (or unit) started -- "
                 "see meta.tsv")
    text = "\n".join(lines) + "\n"
    (out / "summary.txt").write_text(text, encoding="utf-8")
    return text


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="measure_load.py")
    commands = parser.add_subparsers(dest="command", required=True)
    go = commands.add_parser("run")
    go.add_argument("--out", type=Path, required=True)
    go.add_argument("--instance", default="newauditmanager")
    go.add_argument("--unit", action="append", default=[])
    go.add_argument("--interval", type=float, default=10.0)
    go.add_argument("--hours", type=float, default=12.0)
    again = commands.add_parser("summary")
    again.add_argument("out", type=Path)
    args = parser.parse_args(argv)
    if args.command == "summary":
        sys.stdout.write(summary(args.out))
        return 0
    if not 1 <= args.interval <= 600 or not 0 < args.hours <= 48:
        parser.error("--interval is 1..600 seconds and --hours 0..48")
    named = units(args.unit)
    return run(args.out, lambda: containers(args.instance) + named, args.interval, args.hours * 3600)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
