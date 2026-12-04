# Personalize: Usage, Config Format, Errors, and Safety

How to fill a generalized skill's placeholders with your own values, what the config file must look like, what each error means, and what personalization guarantees. The design is in [design.md](design.md), section 4. Code lives in `metaskill/personalize/`.

## 1. Current state

`personalize` is implemented. Its input is the output directory of `generalize` (see [generalize-report.md](generalize-report.md)), the test fixture `tests/fixtures/personalize/deploy-helper/generalized/`, or a template written by hand in the same layout (section 3).

## 2. How to run it

**In Hermes**, ask the agent to personalize a skill, or use the command:

```text
/metaskill personalize <skill> --config <file>
```

Without `--config`, the command writes a config to fill in: `<skill>-config.json` in the session's
folder (the skill's name without `-template` or `-reviewed`), with every field the template's
`config.example.json` lists set to `""`. It prints each field with its description from
`config.schema.json`, marks the secret ones, and ends with the `--config` command to run. The
file is readable only by you (mode `0600` where the system has modes), since it will hold your
values, and this repository's `.gitignore` leaves out `/*-config.json`. It never overwrites a
file of that name: if one exists, it says to fill that one in, and names any field the
template needs that it lacks (after more items were approved, for example). Only the command
does this; the tool still requires `config_path`.

The agent calls `metaskill(operation="personalize", skill_path="<dir>", config_path="<file>")`. `output_path` is optional and defaults to `./metaskill-output/<skill>-personalized`. Relative paths are resolved from the session's working directory.

**From Python:**

```python
from metaskill.personalize import personalize_skill

result = personalize_skill("tests/fixtures/personalize/deploy-helper/generalized",
                           "examples/personalize/bob-config.json",
                           "/tmp/deploy-helper-bob")
```

It returns the summary in section 5 and never raises for a refused run: it returns `status: "error"` instead.

**Demo.** `python examples/personalize_demo.py [config.json]` (Python 3.11+) personalizes the fixture with Bob's sample config, then shows a bad config being rejected, an existing result being protected, and the original owner's config restoring the original skill byte for byte. It writes only to a temporary folder. Unlike the tool, it prints file contents, so you can see the substitutions.

## 3. Input layout

`skill_path` is the output directory of `generalize`, or the `generalized-skill/` folder inside it:

```text
deploy-helper-template/
  generalized-skill/       # files with {{config.<key>}} placeholders
    SKILL.md
    scripts/deploy.sh
  config.schema.json       # the fields the placeholders need
  config.example.json      # blank values; copy it and fill it in
```

A placeholder is the literal text `{{config.<key>}}`, where `<key>` starts with a lowercase letter and is followed by lowercase letters, digits, or underscores, up to 64 characters.

## 4. Config format

### 4.1 The schema, `config.schema.json`

Written by `generalize`. A JSON object with a `properties` object, one entry per field:

```json
{
  "type": "object",
  "properties": {
    "contact_email": {"type": "string", "required": true, "format": "email",
                      "description": "Email address used by the generalized skill.",
                      "sensitive": false},
    "workdir":       {"type": "string", "required": true}
  },
  "required": ["contact_email", "workdir"],
  "additionalProperties": false
}
```

| Key | Supported values | Meaning |
|---|---|---|
| field name | `[a-z][a-z0-9_]{0,63}` | Must match the placeholder key |
| `type` | `"string"` (the default) | Only strings are supported |
| `required` | top-level list of names, or `true` on the field | A required field must have a non-blank value |
| `format`, or `validation.format` | `"email"`, `"uri"` | Checked against the value. The two must not conflict |
| `validation` | an object holding only `format` | Other constraints are refused rather than ignored |
| `sensitive`, or `writeOnly` | `true` or `false` | On Linux and macOS, a file a sensitive value is written into keeps only its owner's permission bits (section 7) |
| `additionalProperties` | `true` (the default) or `false` | Whether config keys not in the schema are a warning or an error |

`uri` accepts URLs with a scheme and host (`https://github.com/org/repo`) and the repository forms `generalize` detects: `git@github.com:org/repo` and `github.com/org/repo`. `email` needs one `@` and a dot in the domain.

### 4.2 Your config

A JSON object mapping field names to string values. Start from `config.example.json`:

```json
{
  "workdir": "/Users/bob/projects/payments",
  "build_host": "build.bobcorp.internal",
  "contact_email": "bob@bobcorp.dev",
  "repository_url": "https://github.com/bobcorp/payments-service"
}
```

- A blank string counts as missing, since the example config is all blanks.
- An optional field left out or blank leaves its placeholders unchanged (listed as unresolved).
- Values are inserted exactly as written. For a credential, you can write an environment-variable reference such as `${GITHUB_TOKEN}`, which the skill resolves when it runs; personalization never reads the environment.
- The file is read as UTF-8 (a byte-order mark is allowed), at most 1 MiB, and duplicate keys are refused.
- No value may hold a line break or a control character. The C1 controls and the Unicode line and paragraph separators (U+2028, U+2029) count too: YAML parsers read them as line breaks in `SKILL.md`'s frontmatter.

### 4.3 Values used in shell scripts

Substitution is literal, so a value becomes part of any shell script it lands in. A value that would run as code or break the script there is refused, naming the field, the script and the rule. Shell scripts are files ending `.sh`, `.bash`, `.zsh`, `.ksh`, `.dash` or `.ash`; `.env`, `.env.*`, `*.env` (such as `settings.env`) and `.envrc` (often sourced with `. ./.env`); shell startup files such as `.bashrc` and `.profile`; and files whose `#!` line runs a shell (`sh`, `bash`, `zsh`, `ksh`, `mksh`, `dash`, `ash`, directly or through `env` or `busybox`). Other languages' files are not checked.

What a value may hold depends on the quoting around its placeholder in the script:

| Placeholder stands | Refused in the value |
|---|---|
| Unquoted, e.g. `REGION={{config.region}}` | Anything but letters, digits, `. _ - / : @ % + , =` and `$NAME` or `${NAME}` references. A space would split the word and run the rest as a command, and `* ? ~ ( ) # ; & \| < >` and quotes are shell syntax |
| In double quotes, `"{{config.x}}"` | `"`, `\`, a backtick, and any `$` other than `$NAME` or `${NAME}`, so `${A:-x}`, `$(...)`, `$1` and an unclosed `${A` are refused |
| In single quotes, `'{{config.x}}'` | Only `'`. Everything else is literal, so `pa$$w0rd&1` is accepted |
| In `$'...'` | `'` and `\` |
| In a here-document (`<<EOF`, `<<'EOF'`, `<<-EOF`) | The unquoted (strictest) rule — because a here-document may be fed to a shell (`bash <<'EOF'`) — plus any value that would complete the terminator line early (e.g. `EOF`) |
| In a comment | Nothing beyond the line-break rule |

To allow a value with spaces, quotes or `&`, quote its placeholder in the template. The quoting is found by a small fail-closed lexer (quotes, `$'...'`, simple `${NAME}`, escapes, comments, `$( )` and clean here-documents). If a script uses syntax the lexer does not fully model (such as `case`, complex `${...}`, arithmetic `$(( ))` / `(( ))`, `[[ ]]`, backticks, unclosed quotes or an unterminated here-document) or evaluates strings as shell code (`eval`, `sh -c`, `bash -c`, piping into a shell), every placeholder in that script falls back to the unquoted (strictest) rule. Strings handed to another program or remote shell that evaluates them (such as `ssh host "..."`, `su -c "..."`, `python -c "..."` or `awk`) are only checked against the outer shell's quoting.

## 5. Output and response

```text
deploy-helper-bob/
  personalized-skill/        # same files and folders as the template, placeholders filled
  personalize-report.json
```

The response and the report contain counts and field names only, never values:

```json
{
  "status": "ok",
  "artifacts": [".../personalized-skill", ".../personalize-report.json"],
  "counts": {"files": 2, "substitutions": 8, "placeholders_resolved": 4},
  "unresolved": [],
  "unused_config": [],
  "warnings": []
}
```

`personalize-report.json` also lists how many times each field was substituted (`"contact_email": 3`), and gives each unresolved placeholder as `{"file", "line", "placeholder"}`. In the response, an unresolved placeholder reads `SKILL.md:12 {{config.region}}`.

### Warnings (the run still succeeds)

| Warning | Meaning |
|---|---|
| `placeholders not declared in the schema were left unchanged: ...` | The template has `{{config.x}}` text with no schema field. It may be part of the original skill, so it is kept |
| `config entries not used by any placeholder: ...` | A config value was valid but nothing in the template uses it |
| `config: 'x' is not declared in the schema` | Only when the schema allows extra keys; otherwise it is an error |
| `<file>: copied unchanged, binary or too large to substitute` / `not UTF-8` | The file has a placeholder but could not be substituted safely |
| `<path>: symlink skipped, not followed` / `skipped, not a regular file` | Not copied into the output |
| `files holding a sensitive value were made readable by you only: ...` | On Linux and macOS, group and other permission bits were removed from files that received a `sensitive` value |

## 6. Errors

A refused run writes nothing and lists every problem at once, so you can fix the config in one pass:

```json
{"status": "error",
 "error": "config: 'build_host' is required but missing; config: 'contact_email' is not a valid email; ...",
 "errors": ["config: 'build_host' is required but missing", "..."]}
```

`examples/personalize/bad-config.json` triggers the four most common config errors.

| Error | Cause | Fix |
|---|---|---|
| `config: 'x' is required but missing` | A required field is absent | Add it with a value |
| `config: 'x' is empty: put your value between its quotes` | A required field is `""`, as in the config `/metaskill personalize <template>` writes | Fill in its value |
| `config: 'x' must be a string, not a number` | Also `a boolean`, `an array`, `an object` | Quote the value |
| `config: 'x' contains a line break or control character` | A value with `\n`, a C1 control or U+2028/U+2029 could break the file it lands in | Put it on one line; tabs are allowed |
| `config: 'x' contains characters a shell would run as code in <script>: <rule>` | The value would run as code or break the script where its placeholder stands (section 4.3) | Change the value, or quote the placeholder in the template |
| `config: 'x' is not a valid email` / `uri` | The value does not match the field's format | Correct the value |
| `config: 'x' is not declared in the schema` | An extra key, and the schema has `additionalProperties: false` | Remove it, or check its spelling |
| `config: expected a JSON object mapping field names to values` | The file is a list, string, or number | Wrap the values in `{...}` |
| `config: not valid JSON (line L, column C)` / `not UTF-8` / `cannot be read` / `over the limit of 1048576 bytes` | The file itself | Fix or re-save the file |
| `config: duplicate key 'x'` | The same key appears twice | Keep one |
| `config: refusing to read a symlink` | The config path is a symlink | Pass the real file |
| `skill path: expected the output of generalize, ...` | `skill_path` has no `generalized-skill/` and `config.schema.json` | Point it at the generalize output |
| `skill path: config.schema.json is missing` / `refusing to read generalized-skill through a symlink` | An incomplete or linked template | Re-run generalize |
| `config.schema.json: ...` | The schema uses something unsupported (section 4.1) | Edit the schema or re-run generalize |
| `output path: already exists and is not an empty directory` | A previous result is at the `--output` path; `/metaskill` says which folder (`... already exists and is not empty: name another folder with --output, or delete that one`). Without `--output`, the command writes the next free folder (`<skill>-personalized-2`) instead | Choose a new path, or delete the old result yourself |
| `output path: must be outside the generalized skill` | The output is inside the template, or contains it | Choose a separate folder |
| `output path: refusing to write through a symlink` | The output path is a symlink | Use a real directory |
| `generalized-skill: over the limit of 500 files or 26214400 bytes` | The template is too large | Remove unneeded files |

An error that names a key prints it only if it is a valid field name, so a value pasted where a key belongs is never echoed. The tool itself can also answer `config_path is required for personalize` or `config_path does not exist` before personalization starts.

## 7. Safety rules

- **No values in output the agent sees.** The response, the report, and every error name fields, never values. The agent's context and the report can be shared without exposing your config.
- **Nothing is executed.** The template, schema, and config are only read as data.
- **Literal substitution.** A value is inserted exactly as written, never read as a template, regular expression, or shell fragment. The scan is one pass, so a value that itself contains `{{config.other}}` is not expanded.
- **No code through a value.** A value that would run as code in a shell script, or break it, is refused (section 4.3).
- **Only declared placeholders are filled.** Placeholder-like text the schema does not declare is left unchanged and listed.
- **Inputs are never changed,** and the output must be outside the generalized skill, checked on resolved paths so a symlinked parent cannot point it back inside.
- **An earlier result is never overwritten.** The output must be new or an empty directory.
- **All or nothing.** The result is built in a temporary folder beside the output and renamed into place, so a refused or failed run leaves nothing behind.
- **No escape from the output.** Every file is written inside `personalized-skill/`. Symlinks and Windows junctions in the template are skipped and never followed, so nothing outside the template is copied.
- **Files are preserved.** Line endings, a UTF-8 byte-order mark, folder structure, and file permissions are kept, except that on Linux and macOS a file holding a `sensitive` value keeps only its owner's bits (a warning names it). Windows permissions are ACLs, which this does not change.
- **A secret is never readable by others, even briefly.** The result stays in a folder only you can open until every file has its final permissions, and each file is created with its final permissions, never a wider mode first.

## 8. Limitations

- Only string fields and the `email` and `uri` formats are supported; no enums, patterns, or numbers.
- The shell check uses a small fail-closed lexer rather than a full shell parser: scripts using unmodeled shell syntax fall back to the unquoted (strictest) rule. Strings passed to another program or remote shell that evaluates them (such as `ssh`, `su`, `python -c` or `awk`) are only checked against the outer shell's quoting, and scripts in other languages (Python, JavaScript, ...) are not checked at all.
- The personalized skill contains your values in clear, as it must to work. Treat it like the config file: do not share it.
- Personalization does not check that the skill still works with your values. Round-trip tests (`tests/test_round_trip.py`) cover two fixtures only, which is evidence for those cases, not for every skill.
