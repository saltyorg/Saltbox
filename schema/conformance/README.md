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
  arcane:
    instances:
      arcane: "/opt/arcane"
    sidecars:           # roles this role includes, by included role name
      postgres:
        arcane-postgres: "/opt/arcane/postgres"
```

An instance's location is what the role's tasks get from
`lookup('role_var', '_paths_location')` for that instance, or `""` when the
role has no appdata folder. A sidecar's is what
the included role gets, with the include's `vars`, for each instance of the
including role. Sidecars are checked on the Ansible side only, because sb's
`role:` conditions don't count them.

## Running it

```sh
schema/conformance/run.py --ansible-playbook /srv/ansible/venv/bin/ansible-playbook
```

The runner builds a throwaway inventory for each case with Saltbox's
`group_vars`, a copy of the plugin under test and the case's `localhost.yml`,
and loads every role's defaults through the plugin, so roles outside the play
resolve as they would inside it. `--roles DIR` puts another roles directory,
such as Sandbox's, before Saltbox's. `--json` prints what Ansible resolved.

sb's half (`--sb`) is a stub until `sb announcements resolve --json` (sb spec
D18) exists; it reports each case as skipped.

## Changing the corpus

A change to role metadata, the plugin, `role_var` or variable precedence must
keep every case passing. A case's expected values change only together with a
deliberate change of behaviour, such as a renamed variable, in the same commit.
