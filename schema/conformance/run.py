#!/usr/bin/env python3
"""Run the role metadata conformance corpus.

Each case in roles/ is an invented localhost.yml and the instances and appdata
locations it must give. This runner resolves every case through Ansible, with
the saltbox_role_defaults plugin and the role_var lookup of the Saltbox tree
under test, and compares the results with the expected values. It first checks
every role metadata file, retired ones included, against the JSON Schema.

sb's half of the corpus (sb announcements resolve --json, spec D18) doesn't
exist yet: see run_sb() below.
"""

from __future__ import annotations

import argparse
import configparser
import json
import os
import shutil

# Runs ansible-playbook with a fixed argument list and no shell.
import subprocess  # nosec B404
import sys
import tempfile
from pathlib import Path
from typing import Any

import jsonschema
import yaml

HERE = Path(__file__).resolve().parent
DEFAULT_SALTBOX = HERE.parent.parent
SCHEMA = HERE.parent / "saltbox_role.v1.schema.json"
PLUGIN = Path("vars_plugins") / "saltbox_role_defaults.py"
CONFIG_PLUGIN = Path("vars_plugins") / "saltbox_config.py"
CONFIGS = ("test", "saltbox")


def load_yaml(path: Path) -> Any:
    with path.open(encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def walk_tasks(tasks: Any) -> list[dict[str, Any]]:
    """Return every task in a task list, blocks included."""
    found: list[dict[str, Any]] = []
    if not isinstance(tasks, list):
        return found
    for task in tasks:
        if not isinstance(task, dict):
            continue
        found.append(task)
        for key in ("block", "rescue", "always"):
            found.extend(walk_tasks(task.get(key)))
    return found


def include_vars(roles_paths: list[Path], parent: str, child: str) -> dict[str, Any]:
    """Return the vars of the one include_role task in parent's tasks that includes child."""
    for roles_path in roles_paths:
        tasks_dir = roles_path / parent / "tasks"
        if not tasks_dir.is_dir():
            continue
        matches = []
        for path in sorted(tasks_dir.rglob("*.yml")):
            for task in walk_tasks(load_yaml(path)):
                include = task.get("ansible.builtin.include_role") or task.get(
                    "include_role"
                )
                if isinstance(include, dict) and include.get("name") == child:
                    matches.append(task.get("vars") or {})
        if len(matches) != 1:
            raise SystemExit(
                f"role {parent} includes role {child} {len(matches)} times, not once"
            )
        return dict(matches[0])
    raise SystemExit(
        f"role {parent} has no tasks in {', '.join(map(str, roles_paths))}"
    )


def jinja(expression: str) -> str:
    return "{{ " + expression + " }}"


def locations(role: str) -> str:
    """Jinja giving {instance: appdata location} for the instances of a role."""
    multi = f"lookup('vars', '{role}_instances', default='-') != '-'"
    names = (
        f"lookup('vars', '{role}_instances') if {multi} "
        f"else [lookup('vars', '{role}_name')]"
    )
    return (
        "{% set ns = namespace(items=[]) %}"
        f"{{% for i in ({names}) %}}"
        "{% set ns.items = ns.items + [[i, lookup('role_var', '_paths_location', "
        f"role='{role}', instance=i, default='')]] %}}"
        "{% endfor %}{{ dict(ns.items) }}"
    )


def build_playbook(
    expect: dict[str, Any], roles_paths: list[Path], output: Path
) -> list[dict[str, Any]]:
    """Return a play that resolves every role and sidecar in expect into output."""
    tasks: list[dict[str, Any]] = [
        {"name": "Start the results", "ansible.builtin.set_fact": {"corpus": {}}}
    ]
    for role, expected in sorted(expect.items()):
        tasks.append(
            {
                "name": f"Resolve {role}",
                "vars": {"resolved": locations(role)},
                "ansible.builtin.set_fact": {
                    "corpus": jinja(
                        f"corpus | combine({{'{role}': {{'instances': resolved}}}})"
                    )
                },
            }
        )
        # A sidecar is resolved as the include does it: with the include's vars and the
        # parent's instance set, for each instance of the parent.
        for child in sorted((expected or {}).get("sidecars") or {}):
            passed = include_vars(roles_paths, role, child)
            tasks.append(
                {
                    "name": f"Resolve {role}'s {child}",
                    "loop": jinja(f"corpus['{role}'].instances | list"),
                    "vars": {
                        **passed,
                        f"{role}_name": "{{ item }}",
                        "role_name": role,
                        "traefik_role_var": "{{ item }}",
                        "resolved": locations(child),
                    },
                    "ansible.builtin.set_fact": {
                        "corpus": jinja(
                            f"corpus | combine({{'{role}': {{'sidecars': {{'{child}': resolved}}}}}}"
                            ", recursive=true)"
                        )
                    },
                }
            )
    tasks.append(
        {
            "name": "Write the results",
            "ansible.builtin.copy": {
                "content": "{{ corpus | to_nice_json }}",
                "dest": str(output),
                "mode": "0600",
            },
        }
    )
    play = {
        "name": "Resolve",
        "hosts": "localhost",
        "gather_facts": False,
        "tasks": tasks,
    }
    return [play]


def validator() -> jsonschema.Draft202012Validator:
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    return jsonschema.Draft202012Validator(schema)


def metadata_problems(
    check: jsonschema.Draft202012Validator, where: str, data: Any, retired: bool
) -> list[str]:
    """Check one metadata file; retired says whether it is roles_retired/<role>.yml."""
    problems = []
    for error in check.iter_errors(data):
        path = "/".join(map(str, error.absolute_path)) or "the file"
        problems.append(f"{where}: {path}: {error.message}")
    has_retired = isinstance(data, dict) and "retired" in data
    if retired and not has_retired:
        problems.append(f"{where}: a retired role's metadata needs retired:")
    if not retired and has_retired:
        problems.append(f"{where}: retired: belongs only in roles_retired/<role>.yml")
    return problems


def schema_problems(roles_paths: list[Path]) -> list[str]:
    """Check every role metadata file, and each repository's roles_retired/, against
    the JSON Schema."""
    check = validator()
    problems = []
    for roles_path in roles_paths:
        for path in sorted(roles_path.glob("*/meta/saltbox_role.yml")):
            problems += metadata_problems(check, str(path), load_yaml(path), False)
        for path in sorted((roles_path.parent / "roles_retired").glob("*.yml")):
            problems += metadata_problems(check, str(path), load_yaml(path), True)
            if (roles_path / path.stem).is_dir():
                problems.append(f"{path}: {path.stem} is also in {roles_path}")
    return problems


def retired_problems(case: dict[str, Any]) -> list[str]:
    """Check a case's retired: files, each the content of roles_retired/<role>.yml."""
    check = validator()
    problems = []
    for role, data in sorted((case.get("retired") or {}).items()):
        problems += metadata_problems(check, f"retired {role}", data, True)
    return problems


def saltbox_config(saltbox: Path) -> configparser.ConfigParser:
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(saltbox / "ansible.cfg", encoding="utf-8")
    return parser


def prepare(
    work: Path, saltbox: Path, extra_roles: list[Path], localhost: Any, config: str
) -> dict[str, str]:
    """Build an inventory for one case and return the environment for ansible-playbook.

    The plugins only serve the inventories directory next to them, so the case gets a copy of
    the plugin under test beside an inventory of its own, with Saltbox's group_vars.

    config "test" loads every role's defaults through the plugin, so roles outside the play
    resolve as they would inside it. config "saltbox" uses the plugin settings of Saltbox's
    ansible.cfg (load_defaults = false, with saltbox_config), as a Saltbox run does.
    """
    inventories = work / "inventories"
    (inventories / "host_vars").mkdir(parents=True)
    (inventories / "local").write_text("[local]\nlocalhost ansible_connection=local\n")
    (inventories / "group_vars").symlink_to(saltbox / "inventories" / "group_vars")
    with (inventories / "host_vars" / "localhost.yml").open(
        "w", encoding="utf-8"
    ) as handle:
        yaml.safe_dump(localhost or {}, handle, default_flow_style=False)
    (work / "vars_plugins").mkdir()
    shutil.copy(saltbox / PLUGIN, work / PLUGIN)

    roles_paths = [*extra_roles, saltbox / "roles", saltbox / "resources" / "roles"]
    if config == "saltbox":
        real = saltbox_config(saltbox)
        enabled = real.get("defaults", "vars_plugins_enabled")
        # saltbox_config reads the config files, or their shipped defaults, from beside its
        # vars_plugins directory, and installs the core patches from there.
        shutil.copy(saltbox / CONFIG_PLUGIN, work / CONFIG_PLUGIN)
        for name in ("defaults", "saltbox_core_patches"):
            (work / name).symlink_to(saltbox / name)
        sections = {
            section: dict(real.items(section))
            for section in real.sections()
            if section != "defaults"
        }
    else:
        enabled = "saltbox_role_defaults,host_group_vars"
        sections = {
            "saltbox_role_defaults": {
                "load_defaults": "true",
                "roles_paths": ",".join(map(str, [saltbox / "roles", *extra_roles])),
                "metadata_roles_paths": ",".join(map(str, roles_paths)),
            }
        }
    text = (
        "[defaults]\n"
        f"inventory = {inventories / 'local'}\n"
        f"roles_path = {':'.join(map(str, roles_paths))}\n"
        f"lookup_plugins = {saltbox / 'lookup_plugins'}\n"
        f"filter_plugins = {saltbox / 'filter_plugins'}\n"
        f"vars_plugins = {work / 'vars_plugins'}\n"
        f"vars_plugins_enabled = {enabled}\n"
        "display_ok_hosts = false\n"
        "display_skipped_hosts = false\n"
        "retry_files_enabled = false\n"
        f"local_tmp = {work / 'tmp'}\n"
    )
    for section, items in sections.items():
        text += f"\n[{section}]\n"
        text += "".join(f"{key} = {value}\n" for key, value in items.items())
    (work / "ansible.cfg").write_text(text)
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("ANSIBLE_")
    }
    env.update({"ANSIBLE_CONFIG": str(work / "ansible.cfg"), "ANSIBLE_NOCOLOR": "1"})
    return env


def run_ansible(
    ansible_playbook: str, saltbox: Path, extra_roles: list[Path], case: dict[str, Any]
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="role-corpus-") as temp:
        work = Path(temp)
        config = case.get("config", "test")
        if config not in CONFIGS:
            raise RuntimeError(
                f"config must be one of {', '.join(CONFIGS)}, not {config!r}"
            )
        env = prepare(work, saltbox, extra_roles, case.get("localhost"), config)
        output = work / "result.json"
        roles_paths = [*extra_roles, saltbox / "roles"]
        playbook = work / "resolve.yml"
        with playbook.open("w", encoding="utf-8") as handle:
            yaml.safe_dump(build_playbook(case["expect"], roles_paths, output), handle)
        try:
            completed = subprocess.run(  # nosec B603
                [ansible_playbook, str(playbook)],
                env=env,
                cwd=work,
                capture_output=True,
                text=True,
                check=False,
            )
        except OSError as error:
            raise RuntimeError(f"can't run {ansible_playbook}: {error}") from error
        if completed.returncode != 0:
            raise RuntimeError(completed.stdout + completed.stderr)
        result: dict[str, Any] = json.loads(output.read_text(encoding="utf-8"))
        return result


def run_sb(case: dict[str, Any]) -> dict[str, Any]:
    """Resolve a case through sb.

    STUB: sb's half of the corpus needs `sb announcements resolve <role>... --json` (sb spec
    D18), which doesn't exist yet. Once it does, run it with the case's localhost.yml and
    compare its roles' instances and locations with case["expect"] as run_ansible's are.
    Write each of the case's retired: entries to roles_retired/<role>.yml of a scratch copy
    of the first roles directory's repository, never of the tree under test, so that sb
    resolves those roles through its retired fallback.
    Sidecars stay Ansible-only, because sb's role: conditions don't count them.
    """
    raise NotImplementedError("sb announcements resolve --json doesn't exist yet")


def differences(expected: dict[str, Any], actual: dict[str, Any]) -> list[str]:
    problems = []
    for role, wanted in sorted(expected.items()):
        got = actual.get(role, {})
        if wanted["instances"] != got.get("instances"):
            problems.append(
                f"{role}: expected {wanted['instances']}, got {got.get('instances')}"
            )
        for child, sidecar in sorted((wanted.get("sidecars") or {}).items()):
            got_sidecar = (got.get("sidecars") or {}).get(child)
            if sidecar != got_sidecar:
                problems.append(
                    f"{role}'s {child}: expected {sidecar}, got {got_sidecar}"
                )
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("cases", nargs="*", type=Path, help="case files (default: all)")
    parser.add_argument(
        "--saltbox", type=Path, default=DEFAULT_SALTBOX, help="Saltbox tree"
    )
    parser.add_argument(
        "--roles",
        type=Path,
        action="append",
        default=[],
        help="roles directory before Saltbox's",
    )
    parser.add_argument("--ansible-playbook", default="ansible-playbook")
    parser.add_argument(
        "--json", action="store_true", help="print the resolved results"
    )
    parser.add_argument(
        "--sb", action="store_true", help="also resolve through sb (stub)"
    )
    args = parser.parse_args()

    saltbox = args.saltbox.resolve()
    extra = [path.resolve() for path in args.roles]
    # Each case runs in a directory of its own, so a relative path must be resolved here.
    ansible_playbook = args.ansible_playbook
    if os.sep in ansible_playbook:
        ansible_playbook = str(Path(ansible_playbook).resolve())
    cases = args.cases or sorted((HERE / "roles").glob("*.yml"))

    invalid = schema_problems(
        [*extra, saltbox / "roles", saltbox / "resources" / "roles"]
    )
    for problem in invalid:
        print(f"FAIL {problem}")
    failed = 0
    results = {}
    for path in cases:
        case = load_yaml(path)
        # Ansible never reads roles_retired/, so retired roles are sb's half only.
        retired = set(case.get("retired") or {})
        problems = retired_problems(case)
        ansible_case = {
            **case,
            "expect": {r: v for r, v in case["expect"].items() if r not in retired},
        }
        actual: dict[str, Any] = {}
        if ansible_case["expect"]:
            try:
                actual = run_ansible(ansible_playbook, saltbox, extra, ansible_case)
            except RuntimeError as error:
                print(f"FAIL {path.name}: ansible-playbook failed\n{error}")
                failed += 1
                continue
            results[path.stem] = actual
        problems += differences(ansible_case["expect"], actual)
        if args.sb:
            try:
                problems += differences(case["expect"], run_sb(case))
            except NotImplementedError as error:
                print(f"SKIP {path.name} (sb): {error}")
        elif retired:
            print(f"NOTE {path.name}: {', '.join(sorted(retired))} resolve only in sb")
        if problems:
            failed += 1
            print(f"FAIL {path.name}")
            for problem in problems:
                print(f"  {problem}")
        else:
            print(f"ok   {path.name}")
    if args.json:
        print(json.dumps(results, indent=2, sort_keys=True))
    print(f"{len(cases) - failed} of {len(cases)} cases passed")
    if invalid:
        print(f"{len(invalid)} metadata schema problems")
    return 1 if failed or invalid else 0


if __name__ == "__main__":
    sys.exit(main())
