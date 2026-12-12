#!/usr/bin/env python3
"""Run the announcement conditions conformance corpus.

Each case in announcements/ is an announcements file and the problems
`sb announcements check` must report for it, by problem code
(announcements.v1.md, "Problem codes"). This runner checks each case's file
against announcements.v1.schema.json: the schema must reject the file exactly
when an expected problem is one the schema states.

With --sb, it also builds a throwaway Saltbox tree for each case, runs sb's
check on the case's file there, reads the code each problem line ends with,
and compares the result with the expected problems. Without an sb that has
the codes, sb's half skips every case and the run passes or fails on the
schema's half alone.
"""

from __future__ import annotations

import argparse
import json
import os
import re

# Runs sb with a fixed argument list and no shell.
import subprocess  # nosec B404
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import jsonschema
import yaml

HERE = Path(__file__).resolve().parent
CASES = HERE / "announcements"
SCHEMA = HERE.parent / "announcements.v1.schema.json"
# The sb sb's half needs: the first with the problem codes, the same release as
# `sb announcements resolve --json`.
SB_NEEDED = "the first sb release after 1.0.0-rc.4"

# The codes of announcements.v1.md, "Problem codes", each with whether the
# JSON Schema states its rule. sb ends each problem line with its code.
CODES: dict[str, bool] = {
    "ANN-F001": False,
    "ANN-F002": False,
    "ANN-F003": True,
    "ANN-F004": True,
    "ANN-F005": False,
    "ANN-F010": True,
    "ANN-F011": True,
    "ANN-E001": True,
    "ANN-E002": True,
    "ANN-E003": False,
    "ANN-E004": True,
    "ANN-E010": True,
    "ANN-E020": False,
    "ANN-E021": False,
    "ANN-E030": True,
    "ANN-E031": False,
    "ANN-C001": True,
    "ANN-C002": True,
    "ANN-C003": True,
    "ANN-C004": True,
    "ANN-C005": True,
    "ANN-C006": True,
    "ANN-C007": False,
    "ANN-C010": True,
    "ANN-C020": True,
    "ANN-C021": True,
    "ANN-C022": True,
    "ANN-C023": True,
    "ANN-C024": True,
    "ANN-C025": True,
    "ANN-C026": True,
    "ANN-C027": True,
    "ANN-C030": False,
    "ANN-C031": False,
    "ANN-C032": False,
    "ANN-C040": False,
    "ANN-C050": False,
    "ANN-C060": True,
}
SCHEMA_CODES = {code for code, schema in CODES.items() if schema}

# A problem's place, for the codes that have one, read from the start of the
# text before its code: a condition's path, a field or key, or a YAML path.
LOADER = r"error parsing announcement YAML: .+?:\d+:\d+: "
PLACES: dict[str, re.Pattern[str]] = {
    "ANN-F002": re.compile(LOADER + r"(?:(?P<at>\S+): )?duplicate key "),
    "ANN-F004": re.compile(LOADER + r"(?:(?P<at>announcements\S*): )?"),
    "ANN-E001": re.compile(r"`(?P<at>date|title|message)` "),
    "ANN-E004": re.compile(
        r"`(?P<at>.*)` isn't an entry key|merge keys \(`(?P<merge><<)`\)"
    ),
    "ANN-E010": re.compile(r"`(?P<at>required_folder|required_file)` "),
}
CONDITION = re.compile(r"(?P<at>conditions[\w.\[\]]*): ")

PROBLEM = re.compile(
    r"  (?:entry (?P<entry>\d+) \((?:.*?)\): )?(?P<text>.*) \[(?P<code>ANN-[FEC]\d{3})\]"
)
COUNT = re.compile(r"  (?:no problems|(\d+) problems?)")

# Where a case's role metadata goes in the throwaway tree: the Saltbox
# checkout is <work>/saltbox, the Sandbox one <work>/appdata/sandbox.
ROLE_PLACES = {
    "saltbox": ("saltbox", "roles"),
    "saltbox_resources": ("saltbox", "resources/roles"),
    "saltbox_retired": ("saltbox", "roles_retired"),
    "sandbox": ("appdata/sandbox", "roles"),
    "sandbox_retired": ("appdata/sandbox", "roles_retired"),
}
CASE_KEYS = {"repo", "own", "roles", "file", "expect"}


@dataclass(frozen=True, order=True)
class Found:
    """One problem: its code, its entry (0 for the file) and its place."""

    code: str
    entry: int
    at: str

    def __str__(self) -> str:
        where = f"entry {self.entry}" if self.entry else "file"
        return f"{self.code} {where}" + (f" at {self.at}" if self.at else "")


def place(code: str, text: str) -> str | None:
    """Return a problem's place as its text gives it: empty for a code without one."""
    pattern = CONDITION if code.startswith("ANN-C") else PLACES.get(code)
    if pattern is None:
        return ""
    match = pattern.match(text)
    if match is None:
        return None
    return match.group("at") or match.groupdict().get("merge") or ""


def parse_output(stdout: str) -> tuple[list[Found], list[str], int | None]:
    """Return the problems sb printed, the lines it printed that aren't one, and its count."""
    found: list[Found] = []
    unread: list[str] = []
    count = None
    for line in stdout.splitlines()[1:]:
        if line.startswith("  note: "):
            continue
        counted = COUNT.fullmatch(line)
        if counted:
            count = int(counted.group(1) or 0)
            continue
        problem = PROBLEM.fullmatch(line)
        if problem is None or problem.group("code") not in CODES:
            unread.append(line)
            continue
        code = problem.group("code")
        entry = int(problem.group("entry") or 0)
        at = place(code, problem.group("text"))
        if at is None or (entry == 0) != code.startswith("ANN-F"):
            unread.append(line)
            continue
        found.append(Found(code, entry, at))
    return found, unread, count


def expected(case: dict[str, Any]) -> list[Found]:
    problems = []
    for item in case.get("expect") or []:
        if item["code"] not in CODES:
            raise ValueError(f"unknown code {item['code']}")
        problems.append(
            Found(item["code"], int(item.get("entry") or 0), str(item.get("at") or ""))
        )
    return problems


def write_roles(work: Path, roles: dict[str, Any]) -> None:
    """Write a case's role metadata, each as JSON (YAML whose strings are double-quoted)."""
    for place, by_role in roles.items():
        checkout, directory = ROLE_PLACES[place]
        for role, metadata in (by_role or {}).items():
            base = work / checkout / directory
            if directory.endswith("roles_retired"):
                path = base / f"{role}.yml"
            elif metadata is None:
                # A role folder without a metadata file.
                (base / role).mkdir(parents=True, exist_ok=True)
                continue
            else:
                path = base / role / "meta" / "saltbox_role.yml"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(metadata) + "\n", encoding="utf-8")


def sb_env(work: Path) -> dict[str, str]:
    """The environment for sb: sb's settings only from here. SB_SALTBOX_DIR names a root
    under work, SB_CONFIG a theme file that doesn't exist (so not the one under the appdata
    folder), and SB_LOG_DIR, unless the caller sets it, a log folder under work, so a root
    run never logs to the host's log directory."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("SB_")}
    env.update(
        {
            "SB_SALTBOX_DIR": str(work / "saltbox"),
            "SB_CONFIG": str(work / "sb-config.toml"),
            "SB_LOG_DIR": os.environ.get("SB_LOG_DIR") or str(work / "log"),
            "NO_COLOR": "1",
        }
    )
    return env


def sb_missing(sb: str) -> str | None:
    """Why sb can't run sb's half, or None. `announcements check --help` doesn't name the
    codes, and sb-go has a `--repo` flag too, so the probe is the command that came with
    them: its help for `announcements resolve` must name the command and --json. An sb
    from before it refuses the subcommand (exit 2), and sb-go prints the help of
    `announcements`, which has neither. Help runs as any user: sb relaunches through sudo
    only to run a command."""
    with tempfile.TemporaryDirectory(prefix="announcements-corpus-sb-") as temp:
        try:
            completed = subprocess.run(  # nosec B603
                [sb, "announcements", "resolve", "--help"],
                env=sb_env(Path(temp)),
                cwd=temp,
                capture_output=True,
                text=True,
                check=False,
                timeout=120,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            return f"can't run {sb}: {error}; sb's half needs {SB_NEEDED}"
    text = completed.stdout
    if (
        completed.returncode != 0
        or "announcements resolve" not in text
        or "--json" not in text
    ):
        return (
            f"{sb} has no `announcements resolve --json`, so no problem codes; "
            f"sb's half needs {SB_NEEDED}"
        )
    return None


def run_sb(sb: str, case: dict[str, Any]) -> subprocess.CompletedProcess[str]:
    """Run sb's check on the case's file in a throwaway Saltbox tree."""
    with tempfile.TemporaryDirectory(prefix="announcements-corpus-") as temp:
        work = Path(temp)
        saltbox = work / "saltbox"
        sandbox = work / "appdata" / "sandbox"
        (saltbox / "inventories" / "host_vars").mkdir(parents=True)
        sandbox.mkdir(parents=True)
        # The Sandbox checkout is <server_appdata_path>/sandbox: keep it in the tree.
        (saltbox / "inventories" / "host_vars" / "localhost.yml").write_text(
            f"server_appdata_path: {json.dumps(str(work / 'appdata'))}\n",
            encoding="utf-8",
        )
        write_roles(work, case.get("roles") or {})
        repo = case.get("repo", "saltbox")
        if repo not in ("saltbox", "sandbox"):
            raise ValueError(f"repo must be saltbox or sandbox, not {repo!r}")
        if case.get("own", True):
            target = (saltbox if repo == "saltbox" else sandbox) / "announcements.yml"
        else:
            (work / "elsewhere").mkdir()
            target = work / "elsewhere" / "announcements.yml"
        target.write_text(case["file"], encoding="utf-8")
        try:
            return subprocess.run(  # nosec B603
                [sb, "announcements", "check", str(target), "--repo", repo],
                env=sb_env(work),
                cwd=work,
                capture_output=True,
                text=True,
                check=False,
                timeout=120,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise RuntimeError(f"can't run {sb}: {error}") from error


def sb_problems(sb: str, case: dict[str, Any], want: list[Found]) -> list[str]:
    """Compare sb's check of a case with its expected problems."""
    completed = run_sb(sb, case)
    found, unread, count = parse_output(completed.stdout)
    problems = [
        f"sb printed a line without a known code, its scope or its place: {line}"
        for line in unread
    ]
    missing = Counter(want) - Counter(found)
    extra = Counter(found) - Counter(want)
    problems += [
        f"expected {problem}, sb didn't report it"
        for problem in sorted(missing.elements())
    ]
    problems += [
        f"sb reported {problem}, not expected" for problem in sorted(extra.elements())
    ]
    total = len(found) + len(unread)
    if count != total:
        problems.append(f"sb counted {count} problems, printed {total}")
    status = 1 if want else 0
    if completed.returncode != status:
        problems.append(f"sb exited {completed.returncode}, expected {status}")
    if problems:
        problems.append(
            "sb's output:\n" + (completed.stdout + completed.stderr).rstrip()
        )
    return problems


def schema_problems(
    check: jsonschema.Draft202012Validator, case: dict[str, Any], want: list[Found]
) -> list[str]:
    """Check that the JSON Schema rejects the case's file exactly when it should."""
    try:
        data = yaml.safe_load(case["file"])
    # PyYAML's constructors raise ValueError, KeyError or AttributeError for
    # a value that doesn't fit its tag, written or implicit (ANN-F004).
    except (yaml.YAMLError, ValueError, KeyError, AttributeError):
        if any(p.code in ("ANN-F001", "ANN-F004") for p in want):
            return []
        return [
            "the file doesn't load as YAML, and no ANN-F001 or ANN-F004 is expected"
        ]
    # A merge key's ANN-E004 is this page's: the loader merges it first, so
    # the entry the schema sees has no `<<` key. A quoted "<<" key stays.
    stated = {
        p.code
        for p in want
        if not (p.code == "ANN-E004" and p.at == "<<" and not quoted_merge(data, p))
    }
    should = sorted(stated & SCHEMA_CODES)
    errors = list(check.iter_errors(data))
    if should and not errors:
        return [f"the schema accepts the file, but {', '.join(should)} is the schema's"]
    if errors and not should:
        error = errors[0]
        where = "/".join(map(str, error.absolute_path)) or "the file"
        return [f"the schema rejects the file: {where}: {error.message}"]
    return []


def quoted_merge(data: object, problem: Found) -> bool:
    """Return whether the problem's entry, as loaded, keeps a `<<` key."""
    entries = data.get("announcements") if isinstance(data, dict) else None
    if not isinstance(entries, list) or not 0 < problem.entry <= len(entries):
        return False
    entry = entries[problem.entry - 1]
    return isinstance(entry, dict) and "<<" in entry


def validator() -> jsonschema.Draft202012Validator:
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    return jsonschema.Draft202012Validator(
        schema, format_checker=jsonschema.Draft202012Validator.FORMAT_CHECKER
    )


def load_case(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        case = yaml.safe_load(handle)
    if not isinstance(case, dict) or not isinstance(case.get("file"), str):
        raise TypeError("a case is a mapping with file: as text")
    unknown = set(case) - CASE_KEYS
    if unknown:
        raise ValueError(f"unknown keys {', '.join(sorted(unknown))}")
    return case


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("cases", nargs="*", type=Path, help="case files (default: all)")
    parser.add_argument("--sb-binary", default="sb", help="sb, for --sb")
    parser.add_argument(
        "--sb", action="store_true", help="also check every case through sb, as root"
    )
    args = parser.parse_args()

    sb = args.sb_binary
    if os.sep in sb:
        sb = str(Path(sb).resolve())
    # Without an sb that has the codes, sb's half skips every case, so CI stays green
    # until it is released. With one, it runs as root: as another user, sb relaunches
    # itself through sudo, which keeps none of the SB_ variables, so it would read the
    # host's checkouts.
    sb_skip = sb_missing(sb) if args.sb else None
    run_sb_half = args.sb and not sb_skip
    if run_sb_half and os.geteuid() != 0:
        parser.error("--sb runs sb, which must run as root here")
    check = validator()
    cases = args.cases or sorted(CASES.glob("*.yml"))
    if sb_skip:
        print(f"SKIP every case (sb): {sb_skip}")
    failed = 0
    for path in cases:
        try:
            case = load_case(path)
            want = expected(case)
            problems = schema_problems(check, case, want)
            if run_sb_half:
                problems += sb_problems(sb, case, want)
        except (TypeError, ValueError, KeyError, RuntimeError, yaml.YAMLError) as error:
            problems = [f"the case can't run: {error}"]
        if problems:
            failed += 1
            print(f"FAIL {path.name}")
            for problem in problems:
                print("  " + problem.replace("\n", "\n    "))
        else:
            print(f"ok   {path.name}")
    print(f"{len(cases) - failed} of {len(cases)} cases passed")
    if sb_skip:
        print(f"sb's half skipped {len(cases)} of {len(cases)} cases")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
