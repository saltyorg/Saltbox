# Role metadata conformance corpus

The corpus is the contract between the two readers of role metadata: Ansible,
through the `saltbox_role_defaults` vars plugin and the `role_var` lookup, and
sb, which resolves announcement `role:` conditions without running Ansible.
Both must give each case's expected instances and appdata locations.

## Cases

Each file in `roles/` is one case. All values in it are invented.

```yaml
# What the case covers.
---
config: test            # optional: test (the default) or saltbox, see below
localhost:              # the case's inventories/host_vars/localhost.yml
  sonarr_instances:
    - "sonarr"
    - "sonarr-4k"
  sonarr_4k_paths_location: "/data/s4k"
expect:
  sonarr:               # a role
    instances:          # each instance and its appdata location
      sonarr: "/opt/sonarr"
      sonarr-4k: "/data/s4k"
```

An instance's location is what the role's tasks get from
`lookup('role_var', '_paths_location')` for that instance, or `""` when the
role has no appdata folder.

A case's optional `retired:` maps a role to the content of its
`roles_retired/<role>.yml`, written out in full. Ansible never reads
`roles_retired/`, so its roles in `expect` are checked by sb's half only; the
runner checks each entry against the schema and requires its `retired:` date.
Never add a placeholder to a real `roles_retired/`: sb and saltbox-lint would
treat it as a removed role. A role in both `roles/` and `roles_retired/` is
invalid, so no case covers that; the schema check reports it.

A case's optional `roles:` maps an invented role to the content of its
`meta/saltbox_role.yml`, written out in full, for behaviour no real role
shows, such as `paths.shared_with` with a moved location. The runner checks
each entry against the schema and writes it into a throwaway roles directory:
first in the case's `roles_path` for Ansible, and in the first roles directory's
throwaway checkout for sb, beside links to the tree's own roles. A case's role
must not share a name with a role in the trees under test or in its own
`retired:`; the runner fails a case that does, and doesn't write its role. Never
add an invented role to a real `roles/`.

A role's optional `sb_unknown:` names a variable whose effect sb doesn't
resolve, such as a `server_root_path` the user sets (sb spec, "unsupported").
Ansible's half checks the role's `instances` as usual; sb's half requires the
same instance names, each with an unknown location whose reason names that
variable:

```yaml
expect:
  petio:
    instances:
      petio: "/mnt/local/opt/petio"
    sb_unknown: "server_root_path"
```

A role's optional `derived:` maps an instance to the values of keys the role
derives from its location, such as its config file, each named by the suffix
`role_var` takes. The runner reads them as the role's tasks do inside the
instance loop: `lookup('role_var', '<suffix>', role='<role>')` with
`<role>_name` set to the instance. sb doesn't resolve these keys, so only
Ansible's half checks them:

```yaml
expect:
  sonarr:
    instances:
      sonarr: "/opt/sonarr"
      sonarr4k: "/data/sonarr4k"
    derived:
      sonarr4k:
        _paths_config_location: "/data/sonarr4k/config.xml"
```

## Running it

```sh
schema/conformance/run.py --ansible-playbook /srv/ansible/venv/bin/ansible-playbook
```

The runner first checks every `meta/saltbox_role.yml` in the roles
directories, and every `roles_retired/<role>.yml` beside them, against
`saltbox_role.v1.schema.json`. Then it builds a throwaway
inventory for each case with Saltbox's `group_vars`, a copy of the plugin under
test and the case's `localhost.yml`. `--roles DIR` puts another roles
directory, such as Sandbox's, before Saltbox's, as a Sandbox run does.
`--json` prints what Ansible resolved. A relative `--ansible-playbook` or
`--sb-binary` path is taken from the current directory.

With `config: test`, the plugin also loads every role's defaults, so roles
outside the play resolve as they would inside it, as for Sandbox and
saltbox_mod. With `config: saltbox`, the case uses the plugin settings of
Saltbox's `ansible.cfg`: metadata only (`load_defaults = false`), with
`saltbox_config` loading the shipped config defaults, as a Saltbox run does.

`--sb` also resolves each case through sb, with one
`sb announcements resolve <role>... --json` (sb spec D18), and compares sb's
results with the same expected values; `--sb-binary` names sb (default: `sb`
on `PATH`). It needs the first sb release after 1.0.0-rc.4.
When sb isn't found, or has no `announcements resolve --json`, sb's half skips
every case with one line saying why, and the run passes or fails on Ansible's
half alone.

sb's half runs as root, so CI runs the runner under `sudo` or as root: as
another user, sb relaunches itself through sudo, which keeps none of the `SB_`
variables, so it would read the host's checkouts.

```sh
sudo .venv/bin/python schema/conformance/run.py --sb --sb-binary "$(command -v sb)" \
  --ansible-playbook .venv/bin/ansible-playbook
```

Each case gets a throwaway Saltbox root, linked to the tree under test, with the
case's `localhost.yml` and a `roles_retired/` of its own that holds the tree's
retired files. `SB_SALTBOX_DIR` and `SB_CONFIG` point sb there, and
`SB_LOG_DIR`, unless it is set, too. With `config: saltbox`, sb reads the
shipped config defaults, as the Ansible half does; with `config: test`, none.
A Sandbox run asks as a Sandbox entry would (`--repo sandbox`), and
`SB_SANDBOX_DIR` points sb at a throwaway Sandbox checkout of the same kind,
linked to the `--roles` directory. The case's `retired:` files go in the
`roles_retired/` of the first roles directory's checkout. An instance whose
role has no appdata folder counts as `""`; any other answer sb can't give fails
the case with sb's reason, unless `sb_unknown:` expects it. `--json` then prints
Ansible's and sb's results under `ansible` and `sb`.

## Changing the corpus

A change to role metadata, the plugin, `role_var` or variable precedence must
keep every case passing. A case's expected values change only together with a
deliberate change of behaviour, such as a renamed variable, in the same commit.
