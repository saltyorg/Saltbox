# Announcements, conditions contract version 1

Saltbox and Sandbox each keep their announcements in `announcements.yml` at the
root of their repository. sb shows a user the entries that are new since their
last update, and an entry's `conditions` decide whether it concerns that user's
server.

`announcements.v1.schema.json` describes the structure. This page gives the
meaning of each field and the rules a JSON Schema cannot state. The
conformance corpus in `conformance/announcements/` is the contract between
`sb announcements check` and other checkers such as saltbox-lint: each must
report each case's expected problems, by code.

## Versions

- A file names the contract version it follows with a top-level `schema:`
  beside `announcements:`. A file without it, or with `schema:` null, follows
  version 1.
- `schema:` is an integer. Write it as the plain `1`. `1.0` is a float, not
  a version (`ANN-F011`), though the JSON Schema can't tell it from `1`. sb
  types `schema:` as yaml.v3 does, which agrees with YAML 1.1 on every form
  but ones a file has no reason to use: `0o1` is an integer to sb and a
  string to YAML 1.1, and `1:00` the other way round. The corpus has no case
  for them.
- `sb announcements check` reports a number it doesn't support as one problem
  for the file (`ANN-F010`), and a value that isn't an integer as another
  (`ANN-F011`), whether or not the file has entries. It then doesn't read the
  entries' `conditions` as version 1; its other rules still apply.
- At run time, sb treats every entry's conditions in a file of a version it
  doesn't support as unknown, so it shows each entry, and records that once
  in its run log.
- sb-go, and sb's 1.0 release candidates, ignore `schema:`.
- Published versions are frozen. A change to the format, including a new kind,
  placeholder or limit, is a new version with its own schema file and
  semantics page.

## Example

```yaml
schema: 1
announcements:
  # A role removed: anyone running either role, any instance name, any appdata
  # path. Both roles' metadata is kept in roles_retired/.
  - date: "2027-01-10"
    title: "Removed roles: binhex torrent clients"
    conditions:
      - any:
          - role: "delugevpn"
          - role: "qbittorrentvpn"
    message: |
      ...

  # Static: a group of folders, no inventory needed.
  - date: "2027-01-11"
    title: "Old layout"
    conditions:
      - folder_match: "{appdata}/(delugevpn|qbittorrentvpn)\\d*"
    message: "..."

  # Not migrated yet: the old folder exists and the new one doesn't.
  - date: "2027-01-12"
    title: "Move your data"
    conditions:
      - folder: "{appdata}/rutorrent"
      - not:
          folder: "{appdata}/rtorrent-rutorrent"
    message: "..."

  # A file inside each instance of a role.
  - date: "2027-01-13"
    title: "Sonarr config change"
    conditions:
      - file: "{role:sonarr}/config.xml"
    message: "..."
```

## Fields

| Field | Meaning | Default |
| --- | --- | --- |
| `schema` | The contract version, the integer `1` | `1` |
| `announcements` | The entries, a list | none |
| `date` | The entry's date, `"YYYY-MM-DD"`, a real calendar date. With `title` it identifies the entry, so no two entries share both | required |
| `title` | The entry's title | required |
| `message` | The entry's text, in Markdown ("Markdown" below) | required |
| `migration.required` | Whether the entry's migration must run | `false` |
| `migration.tag` | The tag the migration runs, bare: without Sandbox's `sandbox-` prefix | none; required when `required` is true |
| `conditions` | Conditions that must all hold for the entry to be shown | none: the entry is shown to everyone |
| `required_folder`, `required_file` | Legacy keys, read only by sb-go. Not allowed with a value | none |

An entry's keys are the fields above. Any other key in an entry is a problem
(`ANN-E004`), such as the typo `condition:` for `conditions:`; sb ignores it
at run time, as sb-go does. Merge keys (`<<`) aren't supported in
announcements files: one in an entry is `ANN-E004` too, and sb doesn't merge
it. A quoted `"<<"` key isn't a merge key, only an unknown one. Other keys at the top level or in `migration` are ignored. A field that is null is treated as absent. `date`, `title` and
`message` that are blank (whitespace only) are missing; a blank `date` is
also not a date (`ANN-E002`).

## Reading the file

- These are sb's rules for reading the file, fixed for version 1. They
  were drawn from what ansible-core 2.22.0's YAML loader accepts, and
  differ from it chiefly in a duplicate key, which it only warns about,
  and in sb's reader limits below. Saltbox's and Sandbox's CI read the
  repository's own file with that loader (ansible-lint); a later
  ansible-core doesn't change these rules.
- The file is one YAML document that libyaml 0.2.5 parses (the parser
  under Ansible's and PyYAML's loaders), with no collection as a mapping
  key, no duplicate keys anywhere, including two of the same kind in one
  condition, and no tags but these: the
  non-specific `!`; `!unsafe`, `!vault` and `!vault-encrypted`; for a
  scalar, `!!binary`, `!!bool`, `!!float`, `!!int`, `!!null`, `!!str`,
  `!!timestamp` and `!!python/unicode`; for a list, `!!omap`, `!!pairs` and
  `!!seq`; for a mapping, `!!map`, `!!python/dict` and `!!set` (a merge
  key's value and an `!!omap` item may carry any: their own tag is never
  constructed). Any other tag, `!!merge`, `!!value` and other
  `!!python/…` tags included, is `ANN-F001`.
  Anchors and aliases are allowed. A plain `<<` or `=` value is YAML 1.1's
  merge or value tag, which has no constructor, and so is one tagged `!`,
  `!unsafe`, `!vault` or `!vault-encrypted` in any style, which resolves
  as if plain (`ANN-F001`; quote it, untagged).
  Every node must be constructible (`ANN-F004`): a tagged value
  must fit its tag (`!!int abc` doesn't), and a tag must be on its kind of
  node (`!!python/dict` on a list isn't); a plain value must fit the type
  YAML 1.1 gives it (`2027-02-30`, an impossible date, and `0b_` don't;
  quote them); `!vault` and `!vault-encrypted` take only a string; a merge
  key's value is a mapping or a list of
  mappings; an `!!omap` or `!!pairs` item is a mapping of one key. Any of
  these problems, a syntax error, or a field of the wrong type fails the
  whole file (`ANN-F001` to `ANN-F004`).
- The file is UTF-8 text, at most 1 MiB (`ANN-F005`).
- The file stays within four limits of sb's YAML reader, each
  `ANN-F001` past it, in keys sb ignores as anywhere else. Ansible's loader
  has none of them but the last, which it has only for a mapping key, and
  a file within them is far beyond any real one:
  - **Aliases** copy at most 100,000 nodes in the whole file. Each alias
    costs the nodes of the value it names: 1 for each scalar, list and
    mapping in it, and 1 for each mapping key. An anchored list of 99
    strings costs 100 an alias, so 1,000 aliases of it are allowed and
    1,001 are not.
  - **Collections** nest at most 23,000 deep, the root included, and an
    alias counts as the collections it copies.
  - **Flow collections** (`[…]`, `{…}`) nest at most 255 deep.
  - **No alias inside its own anchor**: an alias names a collection that
    has ended, never one it is inside, however deep (`loop: &loop
    [*loop]`, `&a [&b [*a]]`). The first such alias is the problem. Ansible's
    loader builds a value that holds itself, and refuses one as a mapping
    key, as it refuses any collection as a key.
- `date`, `title`, `message` and `migration.tag` take the scalar's text as
  written, whatever YAML would type it as, as sb-go reads them. Write them in
  double quotes.
- `migration.required` is `true` or `false`, or one of YAML 1.1's bool words
  `y`, `Y`, `yes`, `Yes`, `YES`, `on`, `On`, `ON` and `n`, `N`, `no`, `No`,
  `NO`, `off`, `Off`, `OFF`. Write `true` or `false`.
- A condition's value is typed as YAML 1.1, as PyYAML's `SafeLoader` and
  Ansible's loader type it. A quoted value is a string. A plain, untagged
  value is a string unless YAML 1.1 reads it as a bool (`yes`, `no`, `on`,
  `off`, `true`, `false` and their capitalised forms), an integer (`0755`,
  `0x1f`, `1_000`, `1:30`), a float (`1.5`, `.inf`) or a timestamp
  (`2027-01-10`); such a value is `ANN-C010`. A null value (empty, `~`,
  `null`) is `ANN-C005`. YAML 1.1's floats need a dot, so `1e3` is a string, as is
  `0o17`, though YAML 1.2 readers read both as numbers. A tagged value is
  what its tag says. Write every condition value in double quotes, so YAML
  1.1 and 1.2 readers read it alike.

## Markdown

`message` is Markdown as sb's announcement viewer reads it: CommonMark as
pulldown-cmark 0.13 parses it, with these extensions on: tables, footnotes,
strikethrough, task lists, definition lists, math (`$…$` and `$$…$$`),
superscript and subscript, heading attributes, YAML-style metadata blocks,
and GitHub's blockquote alerts (`> [!NOTE]`). A bare URL isn't a link. Two
rules read it:

- **HTML (`ANN-E020`):** each HTML block is one problem, and so is each
  inline HTML tag, comment, processing instruction, declaration or CDATA
  section, in a table cell as anywhere else. An autolink (`<https://…>`,
  `<name@example.com>`), an entity or character reference (`&lt;`, `&#60;`),
  and anything inside a code span, code block or math isn't HTML.
- **Undefined references (`ANN-E021`):** each full (`[text][label]`) or
  collapsed (`[label][]`) reference link or image whose label the message
  doesn't define is one problem. A shortcut (`[label]` alone) isn't one: it
  is prose as often as a link. Labels match as CommonMark matches them:
  after Unicode case folding (`[STRASSE]` matches `[straße]`), with each
  run of whitespace collapsed to one space. A footnote reference
  (`[^label]`) isn't a link, defined or not.

## Conditions

`conditions` is a list, and every condition in it must hold. Each item is a
mapping with exactly one of these keys, its kind:

| Kind | Value | Holds when |
| --- | --- | --- |
| `folder` | a path | the path, or any of its expansions, is a directory (links followed) |
| `file` | a path | the path, or any of its expansions, exists and is not a directory |
| `folder_match` | a pattern | some path matching the pattern is a directory |
| `file_match` | a pattern | some path matching the pattern exists and is not a directory |
| `role` | a role name | `{role:<name>}` is a directory for at least one configured instance |
| `variable` | a variable name | `localhost.yml` sets the name as a top-level key, whatever its value |
| `any` | a list of conditions, not empty | at least one holds |
| `all` | a list of conditions, not empty | every one holds |
| `not` | one condition | it fails |

A `variable` condition names a variable a user may have set:

- A variable name is an ASCII letter or `_`, then ASCII letters, digits, `_`
  and `-` (`^[A-Za-z_][A-Za-z0-9_-]*$`), at most 255 bytes; any other value
  is `ANN-C060`. `sonarr-4k_paths_location`, an instance's key, is one.
- sb compares the name with `localhost.yml`'s keys exactly as written: no
  case folding, and `-` is not read as `_`.
- sb reads only `inventories/host_vars/localhost.yml`, once per run. The
  config files, group variables and `-e` don't count.
- A top-level key of that name, with any value (null and empty included):
  holds. No such key, or no file: fails.
- A file sb can't read exactly (YAML Ansible's loader refuses, a duplicate
  key, a root that isn't a mapping, an I/O error), or a top-level merge key
  or a key sb can't read as a string that may set the name: unknown.
- A plain key YAML 1.1 reads as another type (`yes:`) isn't a string key, so
  it sets no variable of that name.
- sb never logs or prints the value.
- A name no role knows isn't a problem: users may set any variable.

A value is a string and not empty. An empty `conditions` list holds; a null
one is the same as none.

Each condition answers holds, fails or unknown, and `any`, `all` and `not`
use three-valued logic. sb shows an entry unless its conditions fail: a path
it can't check, a pattern walk that reaches its limit, or a role it can't
resolve is unknown and doesn't hide the entry. An entry whose `conditions` is
invalid is hidden, and sb's run log names it.

### Paths

A path is absolute, or starts with a placeholder as its whole first
component. It has no empty, `.` or `..` component, so no `//`, no trailing
`/`, and `/` alone is invalid. A placeholder alone (`{appdata}`) is a path.

### Placeholders

| Placeholder | Stands for |
| --- | --- |
| `{appdata}` | `server_appdata_path`, from Saltbox's config files or `localhost.yml`, else `/opt` |
| `{role:<name>}` | the resolved `_paths_location` of each configured instance of role `<name>`: one path per instance, and the condition holds if any of them does |

- A role name is a lower-case ASCII letter, then lower-case ASCII letters,
  digits and `_` (`^[a-z][a-z0-9_]*$`), as role metadata schema 1 names roles.
  `sonarr4k` and `plex_auth` are role names; `Sonarr`, `1sonarr`, `_sonarr`,
  `sonarr-uhd` and the empty name are not (`ANN-C025`).
- Text of a placeholder's shape is `{`, a word of lower-case ASCII letters and
  `_`, optionally `:` and any text without `}`, then `}`: as a regex,
  `\{[a-z_]+(?::[^}]*)?\}`.
- Only the whole first component may be a placeholder. Text of a
  placeholder's shape anywhere else, in a path as in a pattern, is invalid
  (`ANN-C024`): `/srv/{appdata}`, `{appdata}/{role:sonarr}.bak`,
  `/srv/{some_word}`.
- A first component of a placeholder's shape that isn't `{appdata}` or
  `{role:<name>}` is an unknown placeholder (`ANN-C023`): `{home}`,
  `{appdata:x}`. A first component that is neither empty (an absolute path)
  nor exactly of a placeholder's shape is `ANN-C020`: `opt/x`,
  `{appdata}-old/x`, `{Appdata}/x`.
- Other braces are text in a path and regex syntax in a pattern (`{Appdata}`
  and `{}` after the first component, `a{2,3}`), so the two readings never
  collide.

### Patterns

A pattern is written as a path. Each component after the placeholder, if
any, is either plain or a regex:

- **Plain:** a component with none of the metacharacters
  `\ . + * ? ( ) | [ { ^ $` is a name, joined to the path as it is. `-`, `#`,
  `&`, `~`, a space, `]` and `}` on their own, and non-ASCII letters are
  plain. Precisely, a component is plain when regex-syntax parses it, with
  Unicode off, to a literal of its own bytes; the set above gives the same
  answer. An escape is never plain: `a\.b` is a regex matching `a.b`.
- **Regex:** any other component is a regular expression in the syntax of
  Rust's `regex` crate (regex 1, regex-syntax 0.8), with Unicode off, matched
  against a whole directory entry name as if written `^(?:…)$`. Names are
  compared as bytes, case-sensitively; `.` matches any byte but a newline.
  Unicode classes such as `\p{L}` are invalid. `/` separates components and
  can't appear inside one. sb reads the regex component's parent directory to
  find the names that match.

A pattern whose components are all plain says the same as `folder` or `file`,
and `check` asks for that kind instead (`ANN-C040`): `{appdata}/sonarr-uhd`,
`{appdata}` alone, `/srv/café`. A regex component that doesn't compile is
`ANN-C030`.

### Limits

| Limit | Counted as | Code |
| --- | --- | --- |
| Depth 4 | A condition in `conditions` is at depth 1, and each `any`, `all` or `not` puts its members one deeper. A condition at depth 5 is invalid, whatever it is | `ANN-C006` |
| 32 conditions per entry | Every condition in the entry, at any depth, each `any`, `all` and `not` counted as well as its members | `ANN-C007` |
| 4,096 bytes per value | The whole path or pattern as written, in UTF-8 bytes | `ANN-C026` |
| 255 bytes per component | Each component after the first, as written, in UTF-8 bytes | `ANN-C027` |
| 64 KiB per regex | What the regex component compiles to, anchored, with `regex`'s `size_limit` | `ANN-C031` |
| Regex nesting 200 | How deep the component's syntax nests, as regex-syntax 0.8 counts it with `nest_limit(200)`: groups, bracketed classes and repetition operators each add a level, so `a` followed by 200 `*` is at the limit and 201 is past it. Within a 255-byte component, only repetition operators reach it alone | `ANN-C032` |

Depth and count, worked through:

- `- not: {any: [{all: [{folder: "/x"}]}]}` puts the folder at depth 4:
  valid. One more `not` around the folder puts that folder at depth 5.
- 32 leaves in `conditions` count 32. An `any` with 31 members counts 32. 16
  `not`s, each over one leaf, count 32; a 17th makes 34.

The 4,096-byte and 255-byte limits are Linux's `PATH_MAX` and `NAME_MAX`:
nothing longer can exist. The JSON Schema counts these lengths in characters,
which agree with bytes for ASCII text.

### Roles

Each role a `role` condition or a `{role:…}` path names must have role
metadata sb can read (`ANN-C050`): a `roles/<role>/meta/saltbox_role.yml`, or a
`roles_retired/<role>.yml`, that is valid role metadata schema 1
(`saltbox_role.v1.md`). The roles are looked up as the entry's repository
sees them:

- for Saltbox's file, Saltbox's `roles/` and `resources/roles/`, then its
  `roles_retired/`;
- for Sandbox's file, Sandbox's `roles/`, then Saltbox's `roles/` and
  `resources/roles/`, then Sandbox's and Saltbox's `roles_retired/`.

A roles folder for the role without a metadata file is passed over. This rule
runs only for a repository's own `announcements.yml`, never for a file
elsewhere. An entry that names a role without such metadata is shown to
everyone running sb, so it is reported, not hidden.

## Problems

### How `check` reports them

`sb announcements check [file] [--repo saltbox|sandbox]` prints the file's
path, then one line per problem, each ending with its code, and a count:

```text
announcements.yml:
  entry 2 (2027-01-11, "Old layout"): conditions[0].folder_match: `{appdata}/sonarr-uhd` has no metacharacters; use `folder` [ANN-C040]
  1 problem
```

A problem of an entry begins with the entry's number, date and title; a
problem of the file (`ANN-F…`) has no entry. It exits 1 when there is any
problem and 0 when there is none. A line that begins `note:` is not a
problem and has no code; nor does the count.

A condition's place is its path within the entry: `conditions[i]` for an
item, `.any[i]` and `.all[i]` for a member, `.not` for the one condition under
`not`, and `.<kind>` for the value of a kind (`conditions[0].any[1].role`).

- **One `conditions` problem per entry.** sb stops at the first problem in an
  entry's `conditions`, in document order: each item, and each member of an
  `any` or `all`, in turn, depth first. A checker may report more. The corpus
  gives each entry with invalid `conditions` exactly one such problem, so
  either way agrees.
- **Within one value,** the first problem in this order is the one: a
  value that is null or empty (`ANN-C005`) or not a string (`ANN-C010`); the
  4,096-byte limit (`ANN-C026`); the first component (`ANN-C020`, `ANN-C023`,
  `ANN-C025`); then each later component from left to right, each checked for
  `ANN-C021`, `ANN-C022`, `ANN-C027` and `ANN-C024` in that order; then, for a
  pattern, each regex component from left to right (`ANN-C030` to
  `ANN-C032`). A `role` value is checked for `ANN-C005` and `ANN-C010`, then
  `ANN-C025`; a `variable` value for `ANN-C005` and `ANN-C010`, then
  `ANN-C060`.
- **The count** (`ANN-C007`) is checked after the entry's conditions are read
  without a problem.
- `ANN-C040` and `ANN-C050` apply to valid `conditions`, and each condition
  can have both.

### Problem codes

The codes are stable: a code keeps its meaning in every version of this
contract. sb prints each problem's code at the end of its line, after its
own wording, which may change; match problems by code.

| Code | Name | Problem |
| --- | --- | --- |
| `ANN-F001` | yaml-syntax | The file isn't one YAML document libyaml parses, has a collection as a mapping key, uses a tag outside "Reading the file"'s list, a `<<` or `=` value's included, or passes one of sb's reader limits (aliases, nesting, flow nesting, an alias inside its own anchor) |
| `ANN-F002` | duplicate-key | A mapping has the same key twice, anywhere in the file |
| `ANN-F003` | root-not-mapping | The file's root isn't a mapping |
| `ANN-F004` | field-type | `announcements` isn't a list, an entry or `migration` isn't a mapping, a text field is a collection, `migration.required` isn't a bool, or a node that isn't constructible (a value that doesn't fit its tag or its YAML 1.1 type, `!vault` on a non-string, a merge of a non-mapping, a bad `!!omap` item) |
| `ANN-F005` | unreadable | The file isn't UTF-8 text of at most 1 MiB |
| `ANN-F010` | schema-unsupported | `schema:` is a version this contract doesn't define |
| `ANN-F011` | schema-not-a-number | `schema:` isn't an integer |
| `ANN-E001` | field-missing | `date`, `title` or `message` is missing, null or blank |
| `ANN-E002` | date-format | `date` isn't a real date as `YYYY-MM-DD` |
| `ANN-E003` | duplicate-entry | An earlier entry has the same date and title |
| `ANN-E004` | unknown-key | An entry has a key that isn't one of its fields, `required_folder` or `required_file`, a merge key (`<<`) included |
| `ANN-E010` | legacy-key | `required_folder` or `required_file` has a value |
| `ANN-E020` | message-html | `message` has HTML, which sb shows as text |
| `ANN-E021` | message-undefined-link | `message` has a reference link or image (`[text][label]`, `[label][]`) to a label it doesn't define |
| `ANN-E030` | migration-tag-missing | `migration.required` is true and `migration.tag` is missing or blank |
| `ANN-E031` | migration-tag-unknown | `migration.tag` isn't one of the repository's tags |
| `ANN-C001` | not-a-list | `conditions`, or the value of `any` or `all`, isn't a list |
| `ANN-C002` | not-a-mapping | A condition isn't a mapping |
| `ANN-C003` | kind-count | A condition has no key, or more than one |
| `ANN-C004` | unknown-kind | A condition's key isn't a kind |
| `ANN-C005` | empty | An `any` or `all` list is empty or null, `not` is null, or a value is null or the empty string |
| `ANN-C006` | too-deep | A condition is at depth 5 or deeper |
| `ANN-C007` | too-many | The entry has more than 32 conditions |
| `ANN-C010` | not-a-string | A value isn't a string |
| `ANN-C020` | not-absolute | A path neither starts with `/` nor has a placeholder as its whole first component |
| `ANN-C021` | empty-component | A path has an empty component |
| `ANN-C022` | dot-component | A path has a `.` or `..` component |
| `ANN-C023` | unknown-placeholder | The first component is of a placeholder's shape but not a placeholder |
| `ANN-C024` | misplaced-placeholder | Text of a placeholder's shape appears after the first component |
| `ANN-C025` | role-name | A `role` value or a `{role:…}` name isn't a role name |
| `ANN-C026` | value-too-long | A path or pattern is longer than 4,096 bytes |
| `ANN-C027` | component-too-long | A component is longer than 255 bytes |
| `ANN-C030` | regex-invalid | A regex component doesn't compile |
| `ANN-C031` | regex-too-big | A regex component compiles to more than 64 KiB |
| `ANN-C032` | regex-too-deep | A regex component nests deeper than 200 |
| `ANN-C040` | literal-pattern | A pattern has no regex component; use `folder` or `file` |
| `ANN-C050` | role-unknown | A role named has no role metadata sb can read |
| `ANN-C060` | variable-name | A `variable` value isn't a variable name |

A problem's place, which the corpus compares, starts its text after the
entry's label: a condition's place followed by `: ` for `ANN-C…`; the field
or key in backticks for `ANN-E001`, `ANN-E004` and `ANN-E010`; and the YAML
path after sb's `<file>:<line>:<column>: ` for `ANN-F002` and
`ANN-F004`, where sb gives one (a node that isn't constructible has
none).

The JSON Schema states the rules of `ANN-F003`, `ANN-F004`, `ANN-F010`,
`ANN-F011`, `ANN-E001`, `ANN-E002`, `ANN-E004`, `ANN-E010`, `ANN-E030`, `ANN-C001` to
`ANN-C006`, `ANN-C010`, `ANN-C020` to `ANN-C027` and `ANN-C060`. The rest are this page's,
as are a merge key's `ANN-E004`, which a YAML loader merges before a schema
sees the entry, and the `ANN-F004` of a node that isn't constructible,
which no YAML loader loads.

`ANN-E031` depends on the repository's tags at the checkout's commit, which sb
reads from its tags cache and never rebuilds for `check`. Without fresh cached
tags, `check` skips the rule and prints a note. The corpus has no case for it,
nor for `ANN-F005`, which a case's text can't hold.

## The conformance corpus

Each file in `conformance/announcements/` is one case. All values in it are
invented.

```yaml
# What the case covers.
---
repo: saltbox           # optional: saltbox (the default) or sandbox, the file's repository
own: true               # optional: the file is that repository's own announcements.yml
roles:                  # optional: role metadata in the case's tree, each written out in full
  saltbox:              # Saltbox's roles/<role>/meta/saltbox_role.yml; null: the folder only
    sonarr: {schema: 1, instances: {multi: ["sonarr"]}}
  saltbox_resources: {} # Saltbox's resources/roles/
  saltbox_retired: {}   # Saltbox's roles_retired/<role>.yml
  sandbox: {}           # Sandbox's roles/
  sandbox_retired: {}   # Sandbox's roles_retired/<role>.yml
file: |                 # the announcements file, as text
  announcements:
    - date: "2027-01-13"
      title: "Sonarr config change"
      message: "Text."
      conditions:
        - file: "{role:sonarr}/config.xml"
expect:                 # every problem check reports; [] for none
  - {code: ANN-C040, entry: 1, at: "conditions[0].folder_match"}
```

An expected problem gives its `code`, the `entry` it belongs to (counted from
1; none for a problem of the file), and `at`, its place where the code has
one: a condition's place, the field or key for `ANN-E001`, `ANN-E004` and
`ANN-E010`, or the YAML path for `ANN-F002` and `ANN-F004`. Problems are compared as a multiset, in no
order.

`conformance/run_announcements.py` checks each case's file against
`announcements.v1.schema.json`, as PyYAML's `SafeLoader` loads it: the schema
must reject the file exactly when an expected problem is one whose rule the
schema states. With `--sb` (and `--sb-binary <path to sb>`, default `sb` on
`PATH`), it also checks every case through sb. For each, it builds a
throwaway Saltbox tree whose `localhost.yml` puts the Sandbox checkout inside
it, writes the case's roles and file there, and runs
`sb announcements check <file> --repo <repo>` with `SB_SALTBOX_DIR` and
`SB_LOG_DIR` pointing into the tree. It reads the code each problem line ends
with, and its entry and place, and compares them, the count and the exit
status with the case. When sb
isn't found, or is older than the first release after 1.0.0-rc.4 (the one
with the problem codes), the sb half skips every case with one line saying
why, and the run passes or fails on the schema half alone. sb's announcement
commands run as root, so the sb half runs as root: with a capable sb, the
runner stops as another user.

A change to `check`, or to this contract, must keep every case passing. A
case's expected problems change only together with a deliberate change of
behaviour, which for a published version means a new version.
