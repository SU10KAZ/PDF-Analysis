"""No shell script of this repository keeps its own data in `LINES` or `COLUMNS`.

Both names are bash's. With `checkwinsize` (on by default since bash 5.0) a shell that has a terminal rewrites them with the
window's size after every external command, so a script that assigns one of them works under a test or a timer and breaks when a
person runs it by hand. `scripts/stand-copy/restore-test.sh` did exactly that on the fork server on 2026-11-30: it compared a
database fingerprint with the SHA-256 of "9", the height of the operator's window, and refused a sound copy
(`tests/integration/composition/test_stand_copy_refusals.py` holds the behaviour; this file holds the name, everywhere).
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIRECTORIES = ("infra", "scripts", "tools")

#: An assignment to, a declaration of, or a `read` into one of the two names. `$LINES` and `${COLUMNS}` are reads and are allowed.
ASSIGNMENT = re.compile(r"""(?<![A-Za-z0-9_$\{])(LINES|COLUMNS)(\+?=|\[)""")
DECLARATION = re.compile(r"""\b(local|declare|typeset|readonly|export|read|mapfile|readarray)\b[^#;|&]*?(?<![A-Za-z0-9_$\{])(LINES|COLUMNS)\b""")


def offences(text: str) -> list[str]:
    found = []
    for number, line in enumerate(text.splitlines(), start=1):
        code = line.split("#", 1)[0] if line.lstrip().startswith("#") else line
        if ASSIGNMENT.search(code) or DECLARATION.search(code):
            found.append(f"{number}: {line.strip()}")
    return found


def test_no_shell_script_assigns_bashs_own_lines_or_columns() -> None:
    problems = []
    scripts = [path for directory in SCRIPT_DIRECTORIES for path in sorted((ROOT / directory).rglob("*.sh"))]
    assert len(scripts) > 20, "the shell scripts were not found"
    for path in scripts:
        problems += [f"{path.relative_to(ROOT)}:{offence}" for offence in offences(path.read_text(encoding="utf-8"))]
    assert problems == []


def test_the_check_sees_every_way_of_writing_to_the_names() -> None:
    for line in ('LINES="$(psql)"', '    || ! LINES="$(x)"', "COLUMNS=80 some-command", "local LINES", "read -r LINES < file",
                 "LINES+=(more)", "declare -a COLUMNS"):
        assert offences(line), line
    for line in ('echo "$LINES"', 'printf "%s" "${COLUMNS:-80}"', "FINGERPRINT_LINES=x", "# LINES=x in a comment", "MY_LINES=1",
                 'stty rows "$LINES"'):
        assert not offences(line), line
