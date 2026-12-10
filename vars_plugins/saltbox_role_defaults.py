from __future__ import annotations

DOCUMENTATION = """
    name: saltbox_role_defaults
    short_description: Loads role metadata and role defaults as variables of the all group
    description:
      - Loads C(meta/saltbox_role.yml) of every role in O(metadata_roles_paths) and turns it into
        the variables the metadata owns, such as C(<role>_instances), C(<role>_name),
        C(<role>_role_paths_folder) and C(<role>_role_paths_location). The format is described in
        C(schema/saltbox_role.v1.md) of the Saltbox repository.
      - With O(load_defaults), also loads C(defaults/main.yml) of every role in O(roles_paths), so
        playbooks outside the Saltbox repository, such as Sandbox and saltbox_mod, can use the role
        defaults of roles that are not part of their play.
      - Adds both to the variables of the C(all) group in the C(inventories) directory of the
        Saltbox repository that contains this plugin, with the metadata taking precedence over the
        role defaults.
      - Metadata is read from the first directory in O(metadata_roles_paths) that has the role,
        and role defaults from the first directory in O(roles_paths) that has the role, as
        Ansible's C(roles_path) picks a role.
      - Also sets C(saltbox_role_metadata_schemas), the list of metadata schema versions this
        plugin reads, and C(saltbox_role_metadata_renamed_from), which maps each old name in a
        C(renamed_from) entry without C(instance) to the variable that replaced it. Saltbox's
        and Sandbox's sanity checks fail when one of those old names is still set.
      - Each file is parsed once per run. Changes made to a file during a run are not seen until
        the next run.
      - Enable it before C(host_group_vars) in C(vars_plugins_enabled), so
        C(inventories/group_vars/all.yml) takes precedence over it. Host variables such as
        C(inventories/host_vars/localhost.yml), play variables, role variables, block and task
        variables, C(include_vars), C(set_fact) and extra variables also take precedence over it.
        As group variables, the metadata also takes precedence over the defaults of the role
        that runs.
    options:
      roles_paths:
        description:
          - Role directories whose role defaults are loaded when O(load_defaults) is on.
          - Defaults to the C(roles) directory of the Saltbox repository that contains this
            plugin.
        type: list
        elements: path
        ini:
          - section: saltbox_role_defaults
            key: roles_paths
        env:
          - name: SALTBOX_ROLE_DEFAULTS_ROLES_PATHS
      load_defaults:
        description:
          - Whether to load the role defaults of O(roles_paths) as well as the metadata.
          - Saltbox turns it off, because its playbooks load each role's defaults when the role
            runs.
        type: bool
        default: true
        ini:
          - section: saltbox_role_defaults
            key: load_defaults
        env:
          - name: SALTBOX_ROLE_DEFAULTS_LOAD_DEFAULTS
      metadata_roles_paths:
        description:
          - Role directories whose role metadata is loaded, in lookup order.
          - Defaults to Ansible's C(roles_path), so a Sandbox run reads Sandbox's roles first and
            then Saltbox's.
        type: list
        elements: path
        ini:
          - section: saltbox_role_defaults
            key: metadata_roles_paths
        env:
          - name: SALTBOX_ROLE_DEFAULTS_METADATA_ROLES_PATHS
    notes:
      - The variables are group variables, so they also appear in C(hostvars) and in
        C(ansible-inventory) output.
      - Inventories outside the Saltbox repository's C(inventories) directory receive none of
        them.
      - A metadata file with a schema version this plugin doesn't read fails the run, naming the
        file. So does a file that breaks the format, including the rules of
        C(schema/saltbox_role.v1.md) that span files, such as a sidecar role without metadata.
    author: salty
    requirements:
      - Enabled in configuration
"""

import os
import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

# ansible-core ships no py.typed marker, so these imports are untyped.
from ansible import constants as C  # type: ignore[import-untyped]
from ansible.errors import AnsibleParserError  # type: ignore[import-untyped]
from ansible.inventory.group import InventoryObjectType  # type: ignore[import-untyped]
from ansible.plugins.vars import BaseVarsPlugin  # type: ignore[import-untyped]
from ansible.template import trust_as_template  # type: ignore[import-untyped]
from ansible.utils.vars import combine_vars  # type: ignore[import-untyped]

if TYPE_CHECKING:
    from ansible.inventory.group import Group  # type: ignore[import-untyped]
    from ansible.inventory.host import Host  # type: ignore[import-untyped]
    from ansible.parsing.dataloader import DataLoader  # type: ignore[import-untyped]

SALTBOX_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
INVENTORY_DIR = os.path.join(SALTBOX_ROOT, "inventories")
DEFAULT_ROLES_PATHS = (os.path.join(SALTBOX_ROOT, "roles"),)
METADATA_FILE = os.path.join("meta", "saltbox_role.yml")
SUPPORTED_SCHEMAS = (1,)

_ROLE_NAME = re.compile(r"^[a-z][a-z0-9_]*$")
_INSTANCE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_TEMPLATE = re.compile(
    r"^(?:[A-Za-z0-9_./-]"
    r"|\{(?:appdata|name|folder|parent\.name|parent\.folder|parent\.location)\})+$"
)
_PLACEHOLDER = re.compile(r"\{([a-z.]+)\}")
_ROOTS = ("{appdata}", "{parent.location}")

# The placeholders each kind of template may use.
_ROLE_FOLDER = frozenset({"name"})
_ROLE_LOCATION = frozenset({"appdata", "name", "folder"})
_SIDECAR_NAME = frozenset({"parent.name"})
_SIDECAR_FOLDER = frozenset({"parent.name", "parent.folder"})
_SIDECAR_LOCATION = frozenset(
    {"appdata", "parent.name", "parent.folder", "parent.location"}
)

_IS_INVENTORY_DIR: dict[str, bool] = {}
_LOADED: dict[tuple[bool, tuple[str, ...], tuple[str, ...]], dict[str, Any]] = {}


def _is_inventory_dir(path: str) -> bool:
    try:
        return _IS_INVENTORY_DIR[path]
    except KeyError:
        result = _IS_INVENTORY_DIR[path] = os.path.realpath(path) == INVENTORY_DIR
        return result


def _defaults_files(roles_paths: tuple[str, ...]) -> list[str]:
    """Return each role's defaults file, the first directory that has the role winning."""
    found: dict[str, str] = {}
    for roles_path in roles_paths:
        try:
            names = sorted(os.listdir(roles_path))
        except (FileNotFoundError, NotADirectoryError):
            continue
        for name in names:
            if name in found or not os.path.isdir(os.path.join(roles_path, name)):
                continue
            # A role without defaults still hides a later directory's role of that name.
            found[name] = os.path.join(roles_path, name, "defaults", "main.yml")
    return [path for _, path in sorted(found.items()) if os.path.isfile(path)]


def _load_defaults(loader: DataLoader, roles_paths: tuple[str, ...]) -> dict[str, Any]:
    data: dict[str, Any] = {}
    for found in _defaults_files(roles_paths):
        new_data = loader.load_from_file(
            found, cache="all", unsafe=True, trusted_as_template=True
        )
        if new_data is None:
            continue
        if not isinstance(new_data, Mapping):
            raise AnsibleParserError(
                message=f"Invalid role defaults file {found!r}.",
                obj=new_data,
                help_text="Role defaults files must contain a dictionary of variables.",
            )
        data = combine_vars(data, new_data)
    return data


def _metadata_files(roles_paths: tuple[str, ...]) -> list[tuple[str, str]]:
    """Return (role, file) for each role's metadata, the first directory winning."""
    found: dict[str, str] = {}
    for roles_path in roles_paths:
        try:
            names = sorted(os.listdir(roles_path))
        except (FileNotFoundError, NotADirectoryError):
            continue
        for name in names:
            if name in found or not _ROLE_NAME.match(name):
                continue
            candidate = os.path.join(roles_path, name, METADATA_FILE)
            if os.path.isfile(candidate):
                found[name] = candidate
    return sorted(found.items())


class _Metadata:
    """Turns one role's metadata file into the variables it owns."""

    def __init__(self, role: str, path: str, data: Any) -> None:
        self.role = role
        self.path = path
        self.data = data
        self.single = False
        self.own_paths = False
        self.shared_with: str | None = None
        self.sidecar_roles: dict[str, str] = {}
        self.renamed: dict[str, str] = {}

    def fail(self, problem: str) -> AnsibleParserError:
        return AnsibleParserError(
            message=f"Invalid role metadata file {self.path!r}: {problem}",
            help_text="The format is described in schema/saltbox_role.v1.md of Saltbox.",
        )

    def mapping(self, value: Any, where: str) -> Mapping[str, Any]:
        if not isinstance(value, Mapping):
            raise self.fail(f"{where} must be a mapping.")
        return value

    def keys(self, value: Mapping[str, Any], where: str, allowed: set[str]) -> None:
        unknown = sorted(str(key) for key in value if key not in allowed)
        if unknown:
            raise self.fail(f"{where} has unknown keys: {', '.join(unknown)}.")

    def instance_name(self, value: Any, where: str) -> str:
        if not isinstance(value, str) or not _INSTANCE_NAME.match(value):
            raise self.fail(f"{where} must be an instance name.")
        return str(value)

    def non_empty_mapping(self, data: Mapping[str, Any], key: str) -> Mapping[str, Any]:
        value = self.mapping(data[key], key)
        if not value:
            raise self.fail(f"{key} must not be empty; leave it out instead.")
        return value

    def render(
        self,
        template: Any,
        where: str,
        translations: Mapping[str, str],
        allowed: frozenset[str],
        kind: str,
    ) -> str:
        """Check a template and write it as Jinja, with each placeholder's fixed translation.

        kind is name (one component), folder (relative) or location (absolute: it starts with
        {appdata} or {parent.location}).
        """
        if not isinstance(template, str) or not _TEMPLATE.match(template):
            raise self.fail(f"{where} must be a path template.")
        for placeholder in _PLACEHOLDER.findall(template):
            if placeholder not in allowed:
                raise self.fail(f"{where} can't use {{{placeholder}}}.")
        parts = template.split("/")
        if kind == "name":
            if len(parts) != 1:
                raise self.fail(f"{where} must not contain /.")
        elif kind == "location":
            if parts[0] not in _ROOTS:
                raise self.fail(
                    f"{where} must start with {{appdata}} or {{parent.location}}."
                )
            if parts[0] == "{appdata}" and len(parts) == 1:
                raise self.fail(f"{where} must name a folder under {{appdata}}.")
            parts = parts[1:]
            if any(root in part for root in _ROOTS for part in parts):
                raise self.fail(
                    f"{where} can use {{appdata}} and {{parent.location}} only at its start."
                )
        elif template.startswith("/"):
            raise self.fail(f"{where} must be relative.")
        if any(part in ("", ".", "..") for part in parts):
            raise self.fail(f"{where} must not have an empty, . or .. component.")

        def substitute(match: re.Match[str]) -> str:
            return translations[match.group(1)]

        rendered: str = trust_as_template(_PLACEHOLDER.sub(substitute, template))
        return rendered

    def variables(self) -> dict[str, Any]:
        role = self.role
        data = self.mapping(self.data, "The file")
        version = data.get("schema")
        # Ansible's loader returns int subclasses; bool is one too, and float isn't.
        if not isinstance(version, int) or isinstance(version, bool):
            raise self.fail("schema must be an integer, such as 1.")
        if version not in SUPPORTED_SCHEMAS:
            supported = ", ".join(str(number) for number in SUPPORTED_SCHEMAS)
            raise AnsibleParserError(
                message=f"Role metadata file {self.path!r} has schema {version!r}, which this "
                "Saltbox checkout doesn't read.",
                help_text=f"Update Saltbox. This plugin reads schema versions {supported}.",
            )
        self.keys(
            data,
            "The file",
            {"schema", "instances", "paths", "sidecars", "renamed_from"},
        )
        result: dict[str, Any] = {}

        instances = self.mapping(data.get("instances"), "instances")
        self.keys(instances, "instances", {"single", "multi"})
        if len(instances) != 1:
            raise self.fail("instances must have exactly one of single and multi.")
        if "single" in instances:
            self.single = True
            result[f"{role}_name"] = self.instance_name(
                instances["single"], "instances.single"
            )
        else:
            names = instances["multi"]
            if not isinstance(names, list):
                raise self.fail("instances.multi must be a list.")
            if len(set(map(str, names))) != len(names):
                raise self.fail("instances.multi must not repeat a name.")
            result[f"{role}_instances"] = [
                self.instance_name(name, "instances.multi") for name in names
            ]

        name = f"{{{{ {role}_name }}}}"
        if "paths" in data:
            result.update(self.paths(data["paths"], name))

        if "sidecars" in data:
            sidecars = self.non_empty_mapping(data, "sidecars")
            for sidecar_id, sidecar in sidecars.items():
                if not isinstance(sidecar_id, str) or not _ROLE_NAME.match(sidecar_id):
                    raise self.fail(f"sidecar id {sidecar_id!r} must be a role name.")
                result.update(self.sidecar(str(sidecar_id), sidecar or {}, name))

        if "renamed_from" in data:
            self.renamed_from(self.non_empty_mapping(data, "renamed_from"))
        return result

    def renamed_from(self, renamed: Mapping[str, Any]) -> None:
        role = self.role
        for new_name, old_names in renamed.items():
            if (
                not isinstance(new_name, str)
                or not _ROLE_NAME.match(new_name)
                or not new_name.startswith(f"{role}_")
            ):
                raise self.fail(
                    f"renamed_from key {new_name!r} must be a variable of {role}."
                )
            where = f"renamed_from.{new_name}"
            if not isinstance(old_names, list) or not old_names:
                raise self.fail(f"{where} must be a non-empty list.")
            seen = set()
            for old in old_names:
                old = self.mapping(old, f"Each entry of {where}")
                self.keys(old, f"An entry of {where}", {"name", "instance"})
                old_name = old.get("name")
                if not isinstance(old_name, str) or not _ROLE_NAME.match(old_name):
                    raise self.fail(
                        f"Each entry of {where} needs a variable name in name."
                    )
                if "instance" in old:
                    self.instance_name(old["instance"], f"{where} instance")
                entry = (old_name, old.get("instance"))
                if entry in seen:
                    raise self.fail(f"{where} lists {old_name} twice.")
                seen.add(entry)
                # An old name with an instance is still that instance's own key.
                if "instance" not in old:
                    self.renamed[old_name] = new_name

    def paths(self, paths: Any, name: str) -> dict[str, Any]:
        role = self.role
        paths = self.mapping(paths, "paths")
        if "shared_with" in paths:
            self.keys(paths, "paths", {"shared_with"})
            owner = paths["shared_with"]
            if not isinstance(owner, str) or not _ROLE_NAME.match(owner):
                raise self.fail("paths.shared_with must be a role name.")
            self.shared_with = owner
            folder = f"{{{{ lookup('role_var', '_paths_folder', role='{owner}') }}}}"
            location = (
                f"{{{{ lookup('role_var', '_paths_location', role='{owner}') }}}}"
            )
            return {
                f"{role}_role_paths_folder": trust_as_template(folder),
                f"{role}_role_paths_location": trust_as_template(location),
            }
        self.keys(paths, "paths", {"folder", "location"})
        for key in ("folder", "location"):
            if key not in paths:
                raise self.fail(f"paths needs {key}, or shared_with instead.")
        self.own_paths = True
        translations = {
            "appdata": "{{ server_appdata_path }}",
            "name": name,
            "folder": f"{{{{ {role}_role_paths_folder }}}}",
        }
        folder = self.render(
            paths["folder"],
            "paths.folder",
            translations,
            _ROLE_FOLDER,
            "folder",
        )
        location = self.render(
            paths["location"],
            "paths.location",
            translations,
            _ROLE_LOCATION,
            "location",
        )
        return {
            f"{role}_role_paths_folder": folder,
            f"{role}_role_paths_location": location,
        }

    def sidecar(
        self, sidecar_id: str, sidecar: Any, parent_name: str
    ) -> dict[str, Any]:
        role = self.role
        where = f"sidecars.{sidecar_id}"
        sidecar = self.mapping(sidecar, where)
        self.keys(sidecar, where, {"role", "name", "folder", "location", "data"})
        child = sidecar.get("role", sidecar_id)
        if not isinstance(child, str) or not _ROLE_NAME.match(child):
            raise self.fail(f"{where}.role must be a role name.")
        self.sidecar_roles[sidecar_id] = child
        if "data" in sidecar and sidecar["data"] is not False:
            raise self.fail(f"{where}.data can only be false; leave it out otherwise.")
        has_data = "data" not in sidecar
        prefix = f"{role}_role_{sidecar_id}"
        own = f"lookup('role_var', '_{sidecar_id}"
        result: dict[str, Any] = {
            f"{prefix}_name": self.render(
                sidecar.get("name", f"{{parent.name}}-{sidecar_id}"),
                f"{where}.name",
                {"parent.name": parent_name},
                _SIDECAR_NAME,
                "name",
            )
        }
        if not has_data:
            if "folder" in sidecar or "location" in sidecar:
                raise self.fail(
                    f"{where} has data: false, so it has no folder or location."
                )
            return result
        translations = {
            "appdata": "{{ server_appdata_path }}",
            "parent.name": parent_name,
            "parent.folder": f"{{{{ lookup('role_var', '_paths_folder', role='{role}') }}}}",
            "parent.location": f"{{{{ lookup('role_var', '_paths_location', role='{role}') }}}}",
        }
        folder = sidecar.get("folder")
        location = sidecar.get("location")
        allowed = _SIDECAR_LOCATION
        if folder is not None:
            result[f"{prefix}_paths_folder"] = self.render(
                folder, f"{where}.folder", translations, _SIDECAR_FOLDER, "folder"
            )
            translations["folder"] = f"{{{{ {own}_paths_folder', role='{role}') }}}}"
            allowed = allowed | {"folder"}
        if location is not None:
            result[f"{prefix}_paths_location"] = self.render(
                location, f"{where}.location", translations, allowed, "location"
            )
        return result


def _check_references(files: Mapping[str, _Metadata]) -> None:
    """Check the rules that span files: sidecar roles and shared_with targets."""
    for metadata in files.values():
        for sidecar_id, child in metadata.sidecar_roles.items():
            if child not in files:
                raise metadata.fail(
                    f"sidecars.{sidecar_id} includes role {child}, which has no metadata."
                )
        owner = metadata.shared_with
        if owner is not None:
            target = files.get(owner)
            if target is None or not target.single or not target.own_paths:
                raise metadata.fail(
                    f"paths.shared_with names {owner}, which must be a single-instance "
                    "role with its own folder and location."
                )


def _load_metadata(loader: DataLoader, roles_paths: tuple[str, ...]) -> dict[str, Any]:
    data: dict[str, Any] = {"saltbox_role_metadata_schemas": list(SUPPORTED_SCHEMAS)}
    files: dict[str, _Metadata] = {}
    renamed: dict[str, str] = {}
    for role, found in _metadata_files(roles_paths):
        content = loader.load_from_file(found, cache="all", unsafe=True)
        metadata = files[role] = _Metadata(role, found, content)
        data.update(metadata.variables())
        renamed.update(metadata.renamed)
    _check_references(files)
    data["saltbox_role_metadata_renamed_from"] = dict(sorted(renamed.items()))
    return data


class VarsModule(BaseVarsPlugin):
    """Return the role metadata, and optionally the role defaults, for the all group."""

    REQUIRES_ENABLED = True
    is_stateless = True

    def get_vars(
        self,
        loader: DataLoader,
        path: str,
        entities: list[Host | Group] | Host | Group,
        cache: bool = True,
    ) -> dict[str, Any]:
        """Return the variables for the all group of the Saltbox inventory."""
        if not isinstance(entities, list):
            entities = [entities]
        if not any(
            getattr(entity, "base_type", None) is InventoryObjectType.GROUP
            and entity.name == "all"
            for entity in entities
        ):
            return {}
        if not _is_inventory_dir(path):
            return {}

        load_defaults = bool(self.get_option("load_defaults"))
        configured = self.get_option("roles_paths") or DEFAULT_ROLES_PATHS
        roles_paths = tuple(os.path.realpath(roles_path) for roles_path in configured)
        metadata_configured = (
            self.get_option("metadata_roles_paths") or C.DEFAULT_ROLES_PATH
        )
        metadata_paths = tuple(
            os.path.realpath(roles_path) for roles_path in metadata_configured
        )
        key = (load_defaults, roles_paths, metadata_paths)
        try:
            return _LOADED[key]
        except KeyError:
            pass
        defaults = _load_defaults(loader, roles_paths) if load_defaults else {}
        result = _LOADED[key] = combine_vars(
            defaults, _load_metadata(loader, metadata_paths)
        )
        return result
