#!/usr/bin/env python3
"""Run the role metadata conformance corpus.

Each case in roles/ is an invented localhost.yml and the instances and appdata
locations it must give. This runner resolves every case through Ansible, with
the saltbox_role_defaults plugin and the role_var lookup of the Saltbox tree
under test, and compares the results with the expected values. It first checks
every role metadata file, retired ones included, against the JSON Schema.

With --sb, it also resolves every case through sb (sb announcements resolve
--json, spec D18) and compares sb's results with the same expected values.
"""

from __future__ import annotations

import argparse
import configparser
import json
import os
import re
import shutil

# Runs ansible-playbook and sb with fixed argument lists and no shell.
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
# The sb the sb half needs: the first with `sb announcements resolve --json` and
# SB_SANDBOX_DIR.
SB_NEEDED = "the first sb release after 1.0.0-rc.4"
# sb's reason for a location that is unknown because the role has no appdata folder: what
# role_var gives as "" (sb's JSON has no other mark for it).
NO_FOLDER = re.compile(r"role \S+ has no appdata folder")


class Skip(Exception):
    """A case sb's half can't resolve as the case needs, and why."""


class MetadataDumper(yaml.SafeDumper):
    """Writes role metadata as saltbox_role.v1.md has it: every string value in double
    quotes, keys plain."""

    def represent_mapping(self, tag: str, mapping: Any, flow_style: Any = None) -> Any:
        node = super().represent_mapping(tag, mapping, flow_style)
        for key, _ in node.value:
            key.style = None
        return node


MetadataDumper.add_representer(
    str,
    lambda dumper, data: dumper.represent_scalar(
        "tag:yaml.org,2002:str", data, style='"'
    ),
)


def load_yaml(path: Path) -> Any:
    with path.open(encoding="utf-8") as handle:
        return yaml.safe_load(handle)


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


def derived(role: str, instance: str, suffixes: list[str]) -> dict[str, Any]:
    """A task adding the instance's derived keys to the results, read as the role's tasks
    read them inside the instance loop: role_var with role=, and <role>_name set to the
    instance."""
    keys = ", ".join(
        f"{json.dumps(suffix)}: lookup('role_var', {json.dumps(suffix)}, role='{role}')"
        for suffix in suffixes
    )
    return {
        "name": f"Resolve {role}'s derived keys for {instance}",
        "vars": {f"{role}_name": instance},
        "ansible.builtin.set_fact": {
            "corpus": jinja(
                f"corpus | combine({{'{role}': {{'derived': "
                f"{{{json.dumps(instance)}: {{{keys}}}}}}}}}, recursive=True)"
            )
        },
    }


def build_playbook(expect: dict[str, Any], output: Path) -> list[dict[str, Any]]:
    """Return a play that resolves every role in expect into output, with each instance's
    derived keys for a role with derived:."""
    tasks: list[dict[str, Any]] = [
        {"name": "Start the results", "ansible.builtin.set_fact": {"corpus": {}}}
    ]
    for role in sorted(expect):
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
        for instance, keys in sorted((expect[role].get("derived") or {}).items()):
            tasks.append(derived(role, instance, sorted(keys)))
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


def case_problems(case: dict[str, Any], roles_paths: list[Path]) -> list[str]:
    """Check a case's roles: and retired: files against the JSON Schema: each roles: entry
    the content of roles/<role>/meta/saltbox_role.yml, each retired: entry that of
    roles_retired/<role>.yml. A roles: entry must not share its name with a role in
    roles_paths."""
    check = validator()
    problems = []
    roles = case.get("roles") or {}
    retired = case.get("retired") or {}
    for role, data in sorted(roles.items()):
        problems += metadata_problems(check, f"roles {role}", data, False)
        for roles_path in roles_paths:
            if (roles_path / role).exists():
                problems.append(f"roles {role}: {role} is also in {roles_path}")
    for role, data in sorted(retired.items()):
        problems += metadata_problems(check, f"retired {role}", data, True)
        if role in roles:
            problems.append(f"retired {role}: {role} is also in the case's roles:")
    return problems


def dump_metadata(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        yaml.dump(
            data,
            handle,
            Dumper=MetadataDumper,
            default_flow_style=False,
            sort_keys=False,
        )


def write_roles(directory: Path, roles: dict[str, Any]) -> None:
    """Write each of roles as directory/<role>/meta/saltbox_role.yml."""
    for role, data in sorted(roles.items()):
        dump_metadata(directory / role / "meta" / "saltbox_role.yml", data)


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
                "roles_paths": ",".join(map(str, [*extra_roles, saltbox / "roles"])),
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


def case_config(case: dict[str, Any]) -> str:
    config: str = case.get("config", "test")
    if config not in CONFIGS:
        raise RuntimeError(
            f"config must be one of {', '.join(CONFIGS)}, not {config!r}"
        )
    return config


def run_ansible(
    ansible_playbook: str, saltbox: Path, extra_roles: list[Path], case: dict[str, Any]
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="role-corpus-") as temp:
        work = Path(temp)
        config = case_config(case)
        case_roles = case.get("roles") or {}
        if case_roles:
            write_roles(work / "case-roles", case_roles)
            extra_roles = [work / "case-roles", *extra_roles]
        env = prepare(work, saltbox, extra_roles, case.get("localhost"), config)
        output = work / "result.json"
        playbook = work / "resolve.yml"
        with playbook.open("w", encoding="utf-8") as handle:
            yaml.safe_dump(build_playbook(case["expect"], output), handle)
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


def sb_env(work: Path) -> dict[str, str]:
    """The environment for sb: sb's settings only from here. SB_SALTBOX_DIR names a root
    under work, SB_CONFIG a theme file that doesn't exist (so not the one under the appdata
    folder), and SB_LOG_DIR, unless the caller sets it, a log folder under work."""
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
    """Why sb can't run the sb half, or None. Its help for `announcements resolve` must
    name the command and --json: an sb from before it refuses the subcommand (exit 2),
    and sb-go prints the help of `announcements`, which has neither."""
    with tempfile.TemporaryDirectory(prefix="role-corpus-sb-") as temp:
        try:
            completed = subprocess.run(  # nosec B603
                [sb, "announcements", "resolve", "--help"],
                env=sb_env(Path(temp)),
                cwd=temp,
                capture_output=True,
                text=True,
                check=False,
            )
        except OSError as error:
            return f"can't run {sb}: {error}; the sb half needs {SB_NEEDED}"
    text = completed.stdout
    if (
        completed.returncode != 0
        or "announcements resolve" not in text
        or "--json" not in text
    ):
        return (
            f"{sb} has no `announcements resolve --json`; the sb half needs {SB_NEEDED}"
        )
    return None


def checkout(
    root: Path,
    tree: Path,
    links: dict[str, Path],
    roles: dict[str, Any],
    retired: dict[str, Any],
) -> None:
    """Build a throwaway checkout at root for the tree under test: each of links a symlink
    to its target, and a roles_retired/ of its own holding the tree's retired files and
    retired's, so the tree is never written. With roles, roles/ is a directory of its own
    instead: a symlink to each of the tree's roles, and roles' metadata."""
    for name, target in links.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        if name == "roles" and roles:
            (root / name).mkdir()
            for entry in sorted(target.iterdir()):
                (root / name / entry.name).symlink_to(entry)
            shared = sorted(role for role in roles if (root / name / role).exists())
            if shared:
                raise RuntimeError(
                    f"case roles {', '.join(shared)} are also in {target}, so writing "
                    "them would change that tree"
                )
            write_roles(root / name, roles)
        else:
            (root / name).symlink_to(target)
    directory = root / "roles_retired"
    directory.mkdir(parents=True)
    for path in sorted((tree / "roles_retired").glob("*.yml")):
        shutil.copy(path, directory / path.name)
    for role, data in sorted(retired.items()):
        dump_metadata(directory / f"{role}.yml", data)


def prepare_sb(
    work: Path, saltbox: Path, sandbox: Path | None, case: dict[str, Any], config: str
) -> dict[str, str]:
    """Build the checkouts sb reads for one case and return the environment for sb.

    The Saltbox root holds the case's localhost.yml. sb reads Saltbox's config files, or
    their shipped defaults, from it: config "saltbox" links the shipped defaults, as the
    Ansible half's saltbox_config reads them; config "test", where Ansible loads no config
    files, links none. For a Sandbox run, SB_SANDBOX_DIR names a Sandbox checkout of its
    own. The case's roles: and retired: files go in the first roles directory's checkout.
    """
    env = sb_env(work)
    root = Path(env["SB_SALTBOX_DIR"])
    links = {
        "inventories/group_vars": saltbox / "inventories" / "group_vars",
        "roles": saltbox / "roles",
        "resources": saltbox / "resources",
    }
    if config == "saltbox":
        links["defaults"] = saltbox / "defaults"
    roles = case.get("roles") or {}
    retired = case.get("retired") or {}
    checkout(root, saltbox, links, {} if sandbox else roles, {} if sandbox else retired)
    (root / "inventories" / "host_vars").mkdir(parents=True)
    with (root / "inventories" / "host_vars" / "localhost.yml").open(
        "w", encoding="utf-8"
    ) as handle:
        yaml.safe_dump(case.get("localhost") or {}, handle, default_flow_style=False)
    if sandbox:
        env["SB_SANDBOX_DIR"] = str(work / "sandbox")
        checkout(work / "sandbox", sandbox.parent, {"roles": sandbox}, roles, retired)
    return env


def sb_location(instance: dict[str, Any]) -> str:
    """An instance's location as role_var gives it: "" for a role with no appdata
    folder; an unknown location as "unknown: <sb's reason>", which no case expects."""
    if instance["location"] is not None:
        location: str = instance["location"]
        return location
    reason = instance.get("reason", "")
    return "" if NO_FOLDER.fullmatch(reason) else f"unknown: {reason}"


def sb_results(answers: dict[str, Any]) -> dict[str, Any]:
    """sb's answers in the Ansible half's form: {role: {"instances": {name: location}}},
    a role whose instances are unknown as "unknown: <sb's reason>"."""
    results: dict[str, Any] = {}
    for answer in answers["roles"]:
        if "instances" in answer:
            instances: Any = {i["name"]: sb_location(i) for i in answer["instances"]}
        else:
            instances = f"unknown: {answer['unknown']}"
        results[answer["role"]] = {"instances": instances}
    return results


def run_sb(
    sb: str, saltbox: Path, extra_roles: list[Path], case: dict[str, Any]
) -> dict[str, Any]:
    """Resolve a case through sb: one `sb announcements resolve <role>... --json` for every
    role in case["expect"], with the case's localhost.yml and retired: files.

    A Sandbox run (one --roles directory) asks as a Sandbox entry would (--repo sandbox),
    with the --roles directory as the Sandbox checkout's roles.
    """
    config = case_config(case)
    if len(extra_roles) > 1:
        raise Skip("sb reads one Sandbox checkout, not several --roles directories")
    sandbox = extra_roles[0] if extra_roles else None
    repo = "sandbox" if sandbox else "saltbox"
    with tempfile.TemporaryDirectory(prefix="role-corpus-sb-") as temp:
        work = Path(temp)
        env = prepare_sb(work, saltbox, sandbox, case, config)
        roles = sorted(case["expect"])
        try:
            completed = subprocess.run(  # nosec B603
                [
                    sb,
                    "announcements",
                    "resolve",
                    "--repo",
                    repo,
                    "--json",
                    "--",
                    *roles,
                ],
                env=env,
                cwd=work,
                capture_output=True,
                text=True,
                check=False,
            )
        except OSError as error:
            raise RuntimeError(f"can't run {sb}: {error}") from error
        if completed.returncode != 0:
            raise RuntimeError(completed.stdout + completed.stderr)
        try:
            answers = json.loads(completed.stdout)
        except json.JSONDecodeError as error:
            raise RuntimeError(f"sb's output isn't JSON: {error}") from error
        return sb_results(answers)


def sb_differences(expected: dict[str, Any], actual: dict[str, Any]) -> list[str]:
    """differences() for sb's half. A role whose sb_unknown: names a variable must have the
    case's instances, each unknown with sb's reason naming that variable (as sb quotes it),
    since sb doesn't resolve what that variable does."""
    unknown = {r: v["sb_unknown"] for r, v in expected.items() if "sb_unknown" in v}
    problems = differences(
        {r: v for r, v in expected.items() if r not in unknown}, actual, derived=False
    )
    for role, variable in sorted(unknown.items()):
        wanted = expected[role]["instances"]
        got = actual.get(role, {}).get("instances")
        marker = f"`{variable}`"
        if not (
            isinstance(got, dict)
            and set(got) == set(wanted)
            and all(v.startswith("unknown: ") and marker in v for v in got.values())
        ):
            problems.append(
                f"{role}: expected {sorted(wanted)} unknown for {marker}, got {got}"
            )
    return problems


def differences(
    expected: dict[str, Any], actual: dict[str, Any], derived: bool = True
) -> list[str]:
    """Each way actual differs from expected; with derived, the roles' derived: keys too,
    which only Ansible resolves."""
    problems = []
    for role, wanted in sorted(expected.items()):
        got = actual.get(role, {})
        if wanted["instances"] != got.get("instances"):
            problems.append(
                f"{role}: expected {wanted['instances']}, got {got.get('instances')}"
            )
        if not derived:
            continue
        for instance, keys in sorted((wanted.get("derived") or {}).items()):
            resolved = got.get("derived", {}).get(instance, {})
            for suffix, value in sorted(keys.items()):
                if resolved.get(suffix) != value:
                    problems.append(
                        f"{role}: {instance}'s {suffix}: expected {value!r}, "
                        f"got {resolved.get(suffix)!r}"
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
    parser.add_argument("--sb-binary", default="sb", help="sb, for --sb")
    parser.add_argument(
        "--json", action="store_true", help="print the resolved results"
    )
    parser.add_argument(
        "--sb", action="store_true", help="also resolve through sb, as root"
    )
    args = parser.parse_args()

    saltbox = args.saltbox.resolve()
    extra = [path.resolve() for path in args.roles]
    # Each case runs in a directory of its own, so a relative path must be resolved here.
    ansible_playbook = args.ansible_playbook
    if os.sep in ansible_playbook:
        ansible_playbook = str(Path(ansible_playbook).resolve())
    sb = args.sb_binary
    if os.sep in sb:
        sb = str(Path(sb).resolve())
    # Without an sb that has the command, sb's half skips every case, so CI stays green
    # until it is released. With one, it runs as root: as another user, sb relaunches
    # itself through sudo, which keeps none of the SB_ variables, so it would read the
    # host's checkouts.
    sb_skip = sb_missing(sb) if args.sb else None
    if args.sb and not sb_skip and os.geteuid() != 0:
        parser.error("--sb runs sb, which must run as root here")
    cases = args.cases or sorted((HERE / "roles").glob("*.yml"))

    roles_paths = [*extra, saltbox / "roles", saltbox / "resources" / "roles"]
    invalid = schema_problems(roles_paths)
    for problem in invalid:
        print(f"FAIL {problem}")
    if sb_skip:
        print(f"SKIP every case (sb): {sb_skip}")
    failed = 0
    skipped = len(cases) if sb_skip else 0
    results = {}
    sb_resolved = {}
    for path in cases:
        case = load_yaml(path)
        # Ansible never reads roles_retired/, so retired roles are sb's half only.
        retired = set(case.get("retired") or {})
        problems = case_problems(case, roles_paths)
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
        if args.sb and not sb_skip:
            try:
                resolved = run_sb(sb, saltbox, extra, case)
                sb_resolved[path.stem] = resolved
                problems += [
                    f"sb: {p}" for p in sb_differences(case["expect"], resolved)
                ]
            except Skip as reason:
                skipped += 1
                print(f"SKIP {path.name} (sb): {reason}")
            except RuntimeError as error:
                problems.append(f"sb: sb failed\n{error}")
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
        shown = {"ansible": results, "sb": sb_resolved} if args.sb else results
        print(json.dumps(shown, indent=2, sort_keys=True))
    print(f"{len(cases) - failed} of {len(cases)} cases passed")
    if skipped:
        print(f"sb's half skipped {skipped} of {len(cases)} cases")
    if invalid:
        print(f"{len(invalid)} metadata schema problems")
    return 1 if failed or invalid else 0


if __name__ == "__main__":
    sys.exit(main())
