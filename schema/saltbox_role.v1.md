# Role metadata, schema 1

A role's instance model and appdata paths are declared in
`roles/<role>/meta/saltbox_role.yml`. Ansible reads the file through the
`saltbox_role_defaults` vars plugin, and sb reads it to resolve announcement
conditions without running Ansible. Both read the same file, so the two always
agree on where a role keeps its data.

`saltbox_role.v1.schema.json` describes the structure. This page gives the
meaning of each field and the rules a JSON Schema cannot state. The conformance
corpus in `conformance/` is the contract between the two readers: both must
produce its expected results.

## Versions

- `schema:` is the first field read. A reader that doesn't support the number
  treats the role as unknown and doesn't guess.
- Published versions are frozen. A change to the format, including a new
  placeholder, is a new version with its own schema file and semantics page.
- The `saltbox_role_defaults` plugin publishes the versions it reads as
  `saltbox_role_metadata_schemas` (a list of integers), so a playbook outside
  this repository can check that this Saltbox checkout understands its files.

## Example

```yaml
---
schema: 1
instances:
  multi: ["immich"]
paths:
  folder: "{name}"
  location: "{appdata}/{folder}"
sidecars:
  postgres:
    name: "{parent.name}-postgres"
    folder: "{parent.name}"
    location: "{appdata}/{folder}/postgres"
```

A role that renamed a variable lists the old names:

```yaml
renamed_from:
  whisparr_role_paths_folder:
    - {name: "whisparr_paths_folder"}
  whisparr_role_paths_location:
    - {name: "whisparr_paths_location", instance: "whisparr"}
```

## Fields

| Field | Meaning | Default |
| --- | --- | --- |
| `schema` | Format version, the integer `1` | required |
| `instances.single` | Default of `<role>_name`; the role has no instance loop | one of the two is required |
| `instances.multi` | Default of `<role>_instances`; the role loops over them and sets `<role>_name`. An empty list means users must list their own | one of the two is required |
| `paths.folder` | Default of `<role>_role_paths_folder` | required with `paths`, unless `shared_with` |
| `paths.location` | Default of `<role>_role_paths_location` | required with `paths`, unless `shared_with` |
| `paths.shared_with` | The role uses another role's folder and location as its own; instead of `folder` and `location` | none |
| `sidecars.<id>` | A role included as part of this one; `<id>` is this role's name for it | none |
| `sidecars.<id>.role` | The role included | `<id>` |
| `sidecars.<id>.name` | Default of `<role>_role_<id>_name` | `"{parent.name}-<id>"` |
| `sidecars.<id>.folder` | Default of `<role>_role_<id>_paths_folder` | none: no such key |
| `sidecars.<id>.location` | Default of `<role>_role_<id>_paths_location` | none: no such key |
| `sidecars.<id>.data` | `false`: the sidecar has no appdata folder and no paths keys | has data |
| `renamed_from.<key>` | Exact old names of this role's variable `<key>`, each `{name: "<old>"}` or `{name: "<old>", instance: "<instance>"}` | none |
| `retired` | Date the role was removed, `"YYYY-MM-DD"` | only in `roles_retired/` |

A role without `paths` has no appdata folder. A sidecar gets a paths key for
each of `folder` and `location` it declares, and none for one it leaves out.
`data: false` states that it has neither.

## Rules the JSON Schema doesn't state

- Every string value is written in double quotes, so YAML 1.1 and 1.2 readers
  read it alike. `schema:` is a plain integer.
- A file holds one YAML document, without duplicate keys, anchors or tags.
- Placeholders are the only braces allowed. `{{`, `{%` and `{#` never appear.
- After each placeholder is taken as one path component, a template has no
  empty, `.` or `..` component.
- A `folder` is relative: it doesn't start with `/`. A role's uses only
  `{name}`, and a sidecar's only `{parent.name}` and `{parent.folder}`, plus
  literal text.
- A `location` is absolute: it starts with `{appdata}` or `{parent.location}`,
  followed by `/` and more components or by nothing (`{parent.location}`
  only). It may use `{folder}` when the same `paths` or sidecar declares a
  folder.
- A sidecar `name` uses only `{parent.name}` and literal text, without `/`.
- `{name}` appears only in a role's `paths`, and `{parent.*}` placeholders
  only in sidecars.
- `paths.shared_with` names a role whose metadata has `instances.single` and
  its own `folder` and `location`, not another `shared_with`.
- A sidecar's `role` names a role with metadata. Its `instances` decide which
  key the include passes: `<role>_instances` for `multi`, `<role>_name` for
  `single`.
- A `renamed_from` key starts with `<role>_` and is either a variable the
  metadata owns or a variable defined in the role's `defaults/main.yml`. Old
  names are exact names, never patterns, and no file may define or reference
  them. An old name with `instance:` is also that instance's per-instance key:
  it still works, but only for the instance of that name. Any other old name
  has no effect, so the plugin publishes them in
  `saltbox_role_metadata_renamed_from` (old name to new name), and Saltbox's
  and Sandbox's sanity checks fail while a user still sets one.
- `retired:` appears only in `roles_retired/<role>.yml`, and is then required.
  A role can't be both in `roles/<role>/` and in `roles_retired/<role>.yml`.

## Placeholders

Each placeholder has one fixed translation. In Ansible the plugin writes the
template as Jinja; sb substitutes the same values itself.

| Placeholder | In a role's `paths` | In sidecar `<id>` of role `R` |
| --- | --- | --- |
| `{appdata}` | `{{ server_appdata_path }}` | `{{ server_appdata_path }}` |
| `{name}` | `{{ R_name }}`, the instance | not allowed |
| `{folder}` | `{{ R_role_paths_folder }}` | `{{ lookup('role_var', '_<id>_paths_folder', role='R') }}` |
| `{parent.name}` | not allowed | `{{ R_name }}` |
| `{parent.folder}` | not allowed | `{{ lookup('role_var', '_paths_folder', role='R') }}` |
| `{parent.location}` | not allowed | `{{ lookup('role_var', '_paths_location', role='R') }}` |

`shared_with: O` gives `R_role_paths_folder` the value
`{{ lookup('role_var', '_paths_folder', role='O') }}` and `R_role_paths_location`
the value `{{ lookup('role_var', '_paths_location', role='O') }}`, so both follow
`O`'s per-instance keys.

## Variables the metadata owns

The plugin sets these as variables of the `all` group of Saltbox's inventory.
No role defaults, `vars/`, `group_vars` or config defaults file defines them,
and no task sets them, apart from the instance loop and sidecar includes below.

| Owner | Variables |
| --- | --- |
| Role `R`, `multi` | `R_instances`. `R_name` is set only by the instance loop |
| Role `R`, `single` | `R_name` |
| Role `R` with `paths` | `R_role_paths_folder`, `R_role_paths_location` |
| Sidecar `<id>` of `R` | `R_role_<id>_name`, and `R_role_<id>_paths_folder` and `R_role_<id>_paths_location` where it has them |
| `renamed_from` | every old name, which nothing may define or reference |

Derived keys, such as `R_role_paths_folders_list` and
`R_role_paths_config_location`, stay in the role's defaults and are built from
the owned keys. Users override any of these in `localhost.yml`, which takes
precedence over the plugin. Per-instance keys such as
`<instance>_paths_location` are users' settings and keep working.

A multi-instance role must leave `R_name` undefined outside its loop, because
its tasks use `R_name | default(R_instances[0])`.

## Resolution

Roles read these variables through the `role_var` lookup, and sb resolves them
the same way. `lookup('role_var', '<suffix>', role='R')` works out an instance
`I` and checks variables in this order:

1. `I<suffix>`, the per-instance key.
2. If `I` contains `-`, the same name with every `-` replaced by `_`.
3. `R_role<suffix>`, the role-level key. For the suffix `_name` itself it is
   `R_name` instead.

The first of these that is defined and not null wins, and its value is
templated; a value that templates to null is skipped too. If none is left, the
lookup's `default` is used, and without one the lookup fails.

`I` is the lookup's `instance` argument when given. Otherwise it is the value
of `R_name` when that is defined, as it is inside the instance loop and for a
`single` role, and otherwise `R` itself. A role's instances are
`R_instances` when it is defined, and otherwise the one instance `R_name`.

The suffixes the metadata owns resolve like this, for instance `I` of role `R`:

| Key | Checked in order |
| --- | --- |
| Location | `I_paths_location`, its `_` form, `R_role_paths_location` |
| Folder | `I_paths_folder`, its `_` form, `R_role_paths_folder` |
| Sidecar `<id>` name | `I_<id>_name`, its `_` form, `R_role_<id>_name` |
| Sidecar `<id>` folder | `I_<id>_paths_folder`, its `_` form, `R_role_<id>_paths_folder` |
| Sidecar `<id>` location | `I_<id>_paths_location`, its `_` form, `R_role_<id>_paths_location` |

A location never consults `I_paths_folder`: the default location's `{folder}`
is `R_role_paths_folder`, templated with `R_name` set to `I`. So a
per-instance folder alone doesn't move an instance's location, and a
per-instance location wins over any folder.

Each variable takes its value from the highest-precedence source that defines
it: `localhost.yml` (host variables), then `inventories/group_vars/all.yml`,
then the plugin's metadata variables, then the role's defaults.

## The instance loop and sidecar includes

A multi-instance role loops over its instances with `with_items` or `loop:`,
with any `loop_var`, and sets only `R_name` to the loop variable.

A sidecar include passes the parent's keys through `role_var`, exactly:

```yaml
- name: Import Postgres Role
  ansible.builtin.include_role:
    name: postgres
  vars:
    postgres_instances: ["{{ lookup('role_var', '_postgres_name', role='immich') }}"]
    postgres_role_paths_folder: "{{ lookup('role_var', '_postgres_paths_folder', role='immich') }}"
    postgres_role_paths_location: "{{ lookup('role_var', '_postgres_paths_location', role='immich') }}"
```

A `single` sidecar role takes `<role>_name` instead of `<role>_instances`. A
sidecar without a folder or location passes no key for it. Other variables in
the same `vars`, such as image tags, are unaffected.

## Lookup order and retired roles

A role's metadata is read from the first roles directory that has the role:
for a Sandbox run, Sandbox's `roles/`, then Saltbox's `roles/` and
`resources/roles/`. sb then falls back to `roles_retired/<role>.yml` in the
same order, so conditions on a removed role still resolve. Ansible never reads
`roles_retired/`.

When a repository removes a role, its metadata moves unchanged to
`roles_retired/<role>.yml` with a `retired: "YYYY-MM-DD"` line added. The pull
request that deletes `roles/<role>/` adds the retired file, so the role never
exists in both places or in neither. For an invented role `lumen`, removed on
1 March 2027:

```yaml
# Before: roles/lumen/meta/saltbox_role.yml
---
schema: 1
instances:
  multi:
    - "lumen"
paths:
  folder: "{name}"
  location: "{appdata}/{folder}"
```

```yaml
# After: roles_retired/lumen.yml, and roles/lumen/ is deleted
---
schema: 1
retired: "2027-03-01"
instances:
  multi:
    - "lumen"
paths:
  folder: "{name}"
  location: "{appdata}/{folder}"
```
