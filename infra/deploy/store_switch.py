"""The text of the store switch, and the judgement of what compose makes of it (`FORK-LS3`, ``switch-store.sh``).

Run by ``infra/deploy/switch-store.sh`` with the host's ``python3 -I``; the standard library only. Nothing here
prints a value of the env file: a finding names a variable or a service, never what it holds.

    store_switch.py switch <env> <out> <stamp>   <out> := <env> with the switch block appended
    store_switch.py back <env> <out>             <out> := <env> without the switch block
    store_switch.py judge <current.json> <switched.json> <env>
                                                 the two renders of ``docker compose config --format json``: the
                                                 in-stack store leaves the project, ``api`` and ``worker`` get the
                                                 target's five values, and nothing else changes

**The block** is appended, not edited in: compose and every script take the last line of a name, so the block wins
over the in-stack lines above it while those lines stay as they were, and removing the block gives the file back byte
for byte. The values are the commented lines ``# S3_...=`` the owner wrote in for the move (`R-159m`), copied as they
are written (quotes included). A ``# S3_TENANT=`` is joined to a key that has none as ``<tenant>:<key>``, Cloud.ru's
form; ``object_move.env_from`` joins it the same way, so the copy, the rehearsal and the switched site use one key.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

NAMES = ("S3_ENDPOINT_URL", "S3_REGION", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY", "S3_BUCKET")
OPEN = "# >>> FORK-LS3 external store"
CLOSE = "# <<< FORK-LS3 external store"
STORE_SERVICES = ("s3", "s3-init")
STORE_USERS = ("api", "worker")


class SwitchRefused(Exception):
    pass


def _unquote(raw: str) -> str:
    match = re.fullmatch(r"""(["'])(.*)\1""", raw)
    return match.group(2) if match else raw


def commented_raw(text: str, name: str) -> str:
    """The text after ``# NAME=`` on the last such line, trailing blanks dropped; "" when there is none."""
    found = re.findall(rf"^[ \t]*#[ \t]*{name}=(.*)$", text, re.M)
    return found[-1].rstrip() if found else ""


def target_raw(text: str) -> dict[str, str]:
    """The five values as they will be written into the live lines: raw, with the tenant joined to the key."""
    values = {name: commented_raw(text, name) for name in NAMES}
    missing = [name for name, raw in values.items() if not _unquote(raw)]
    if missing:
        raise SwitchRefused(f"the commented line of {', '.join(missing)} is missing or empty")
    tenant = _unquote(commented_raw(text, "S3_TENANT"))
    key = values["S3_ACCESS_KEY_ID"]
    if tenant and ":" not in _unquote(key):
        quoted = re.fullmatch(r"""(["'])(.*)\1""", key)
        values["S3_ACCESS_KEY_ID"] = f"{quoted.group(1)}{tenant}:{quoted.group(2)}{quoted.group(1)}" if quoted \
            else f"{tenant}:{key}"
    return values


def target_values(text: str) -> dict[str, str]:
    """The five values as compose should hand them to ``api`` and ``worker``."""
    return {name: _unquote(raw) for name, raw in target_raw(text).items()}


def switched(text: str, stamp: str) -> str:
    if OPEN in text:
        raise SwitchRefused("the env file already carries the switch block")
    lines = [f"{OPEN} (switch-store.sh, {stamp}): the site's objects are in the external bucket.",
             "# `switch-store.sh back` removes this block and the file is again what it was before.",
             "ALPHA_S3_MODE=external"]
    lines += [f"{name}={raw}" for name, raw in target_raw(text).items()]
    lines.append(CLOSE)
    return (text if text.endswith("\n") or not text else text + "\n") + "\n".join(lines) + "\n"


def without_block(text: str) -> str:
    starts = [m.start() for m in re.finditer(rf"^{re.escape(OPEN)}", text, re.M)]
    if len(starts) != 1:
        raise SwitchRefused(f"the env file carries {len(starts)} switch blocks, not one")
    end = re.compile(rf"^{re.escape(CLOSE)}\n", re.M).search(text, starts[0])
    if end is None:
        raise SwitchRefused("the switch block has no closing line")
    return text[:starts[0]] + text[end.end():]


def judge(current: dict, after: dict, expected: dict[str, str]) -> list[str]:
    """What differs from the plan, by name. Empty when the switch renders as planned."""
    findings: list[str] = []
    services, moved = current.get("services", {}), after.get("services", {})
    if [s for s in STORE_SERVICES if s not in services]:
        findings.append("the env as it is does not run the in-stack store (s3, s3-init): it is not the local mode")
    findings += [f"{s} is still a service of the switched stack" for s in STORE_SERVICES if s in moved]
    # A volume only the in-stack store mounts leaves the render with it (`s3-data`); compose omits a volume no
    # service uses. That removes nothing: a deploy runs no `down -v`, and the kept volume is the way back.
    def mounted(service: dict) -> set[str]:
        return {v.get("source") for v in service.get("volumes") or [] if isinstance(v, dict) and v.get("type") == "volume"}
    store_only = set().union(*(mounted(services.get(s, {})) for s in STORE_SERVICES)) - set().union(
        *(mounted(s) for n, s in services.items() if n not in STORE_SERVICES))
    for top in sorted((set(current) | set(after)) - {"services"}):
        before_top, after_top = current.get(top), after.get(top)
        if top == "volumes" and isinstance(before_top, dict):
            before_top = {k: v for k, v in before_top.items() if k not in store_only}
        if before_top != after_top:
            findings.append(f"the top-level '{top}' changes")
    for name in sorted(set(services) | set(moved)):
        if name in STORE_SERVICES:
            continue
        if name not in services or name not in moved:
            findings.append(f"the service {name} appears or disappears")
            continue
        before, then = dict(services[name]), dict(moved[name])
        if name in STORE_USERS:
            env_before = dict(before.pop("environment", {}) or {})
            env_after = dict(then.pop("environment", {}) or {})
            findings += [f"{name} gets a {var} that is not the target's" for var in NAMES
                         if env_after.get(var) != expected[var]]
            findings += [f"{name}'s {var} changes" for var in sorted(set(env_before) | set(env_after))
                         if var not in NAMES and env_before.get(var) != env_after.get(var)]
            deps_before = dict(before.pop("depends_on", {}) or {})
            deps_after = dict(then.pop("depends_on", {}) or {})
            for dep in sorted(set(deps_before) | set(deps_after)):
                want = dict(deps_before.get(dep, {}), required=False) if dep in STORE_SERVICES else deps_before.get(dep)
                if deps_after.get(dep) != want:
                    findings.append(f"{name}'s dependency on {dep} is not what the overlay makes of it")
        if before != then:
            keys = sorted(k for k in set(before) | set(then) if before.get(k) != then.get(k))
            findings.append(f"the service {name} changes in: {', '.join(keys)}")
    if not expected["S3_ENDPOINT_URL"].startswith("https://"):
        findings.append("the target endpoint is not https://")
    return findings


def main(argv: list[str]) -> int:
    try:
        if len(argv) == 4 and argv[0] == "switch":
            text = Path(argv[1]).read_text(encoding="utf-8")
            Path(argv[2]).write_text(switched(text, argv[3]), encoding="utf-8")
            return 0
        if len(argv) == 3 and argv[0] == "back":
            Path(argv[2]).write_text(without_block(Path(argv[1]).read_text(encoding="utf-8")), encoding="utf-8")
            return 0
        if len(argv) == 4 and argv[0] == "judge":
            current = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
            after = json.loads(Path(argv[2]).read_text(encoding="utf-8"))
            findings = judge(current, after, target_values(Path(argv[3]).read_text(encoding="utf-8")))
            for finding in findings:
                print(f"  {finding}")
            if not findings:
                print("  the in-stack store leaves the project; api and worker get the target's five values; "
                      "nothing else changes")
            return 3 if findings else 0
    except SwitchRefused as refusal:
        print(f"store_switch.py: {refusal}", file=sys.stderr)
        return 3
    print("usage: store_switch.py switch <env> <out> <stamp> | back <env> <out> | judge <current> <switched> <env>",
          file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
