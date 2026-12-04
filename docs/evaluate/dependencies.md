# `dependencies.py`: What evaluate needs installed

Code: [`metaskill/evaluate/dependencies.py`](../../metaskill/evaluate/dependencies.py). Tests: [`tests/test_dependencies.py`](../../tests/test_dependencies.py).

`evaluate` needs software that the plugin does not install itself: Docker for the sandbox ([runner.md](runner.md) 2.6), and, optionally, Cisco's scanner for safety ([safety/score.md](../safety/score.md)), which Hermes installs with the `metaskill-cisco` add-on. This module lists what is missing so the agent can tell the user. It never installs or prompts.

Only `evaluate` needs these. `generalize` rewrites skill files and runs no code from them, so it needs no Docker and never calls this.

## Interface

```python
def missing_dependencies(sandbox: DockerSandbox | None = None) -> list[Dependency]: ...
def require_dependencies(sandbox: DockerSandbox | None = None) -> None: ...  # raises MissingDependencyError
```

- **`missing_dependencies`**: everything missing, required ones first. The tool calls it once before evaluating, and the agent shows each entry to the user.
- **`require_dependencies`**: raises `MissingDependencyError` (with `.missing`) if a required one is still missing. Evaluate calls it after the user has had the chance to install, and does not start if it raises.

`sandbox` defaults to a `DockerSandbox()`; tests pass one whose `check()` is faked.

## What is listed

`Dependency` is the one from `safety` ([safety/score.md](../safety/score.md)):

| Field | Meaning |
|---|---|
| `backend` | `sandbox` for Python, Docker and its image, `cisco` for the scanner |
| `package` | What is missing: `Python`, `Docker`, the image name, or the pip package |
| `install_command` | A command the agent can run with the user's OK; `""` if the user installs it by hand |
| `required` | `True`: evaluate does not run without it. `False`: it runs with less |
| `install_url` | Where to get it, when no command installs it |
| `reason` | What is wrong, from the check |
| `installed` | `True` when it is installed but cannot be used now (Docker not started, or on Linux no access to its socket), so the user starts it rather than installing it. The tool then shows it as "Not running or not reachable", not "Not installed" |

| Situation (`DockerSandbox.check()`) | Listed | Required |
|---|---|---|
| Docker not installed (`not-installed`) | `Docker` (by hand, `install_url`), then the image (`docker pull python:3.12-slim@sha256:...`, pinned in `sandbox.DEFAULT_IMAGE`) | Yes |
| Docker installed but not answering or refusing access (`not-running`) | `Docker`, with Docker's own message as `reason`. The user starts Docker, or on Linux gets access to its socket | Yes |
| Image not pulled (`no-image`) | The image, with its `docker pull` command | Yes |
| Python too old for tarfile's fixes (`old-python`) | `Python`, by hand (`install_url`). Needs 3.12.11, 3.13.4 or later ([runner.md](runner.md) 2.6). Checked first, so Docker is listed only once this is solved | Yes |
| Cisco's scanner not installed | `cisco-ai-skill-scanner`, with the command that installs the optional `metaskill-cisco` add-on in `reason`, for the user to run. `install_command` is empty: Hermes asks the user to consent to the install, which needs their terminal | No: safety is scored by our own checks only, as `partial` |

When Docker is not installed, the image is listed too, so the user sees both steps at once instead of one per attempt.

The runner still checks the sandbox itself once before running anything (runner.md 2.6). That is a second line of defence if Docker stops between this check and the run: no run starts, and nothing runs on the host.

## Hermes' `ctx.ask_choice` (the settings menu)

`/metaskill evaluate settings` asks with `ctx.ask_choice` ([settings.md](settings.md) 2), which Hermes added in **v0.22.5** (commit `49520132f4`, "plugin slash commands can ask the user to pick an option"). It is not listed by `missing_dependencies()`: on an older Hermes the command prints the settings and the one-line commands instead of the menu, and nothing else needs it.

## In the tool

Without a task file (`tasks_path`), no task runs, so `evaluate` and `rank` need no sandbox and do not call this module: Docker would be asked for with nothing to run in it. They call `safety.missing_dependencies()` and return the list as `dependencies` in the tool's response, for the agent to show the user. Nothing there is required, so the evaluation goes ahead.

With a task file, `metaskill/evaluate/__init__.py` calls `missing_dependencies()` with the sandbox the runs will use. If anything required is missing, it returns an error with the whole list as `dependencies` and runs nothing (the check `require_dependencies()` makes); the user installs or starts what is listed and calls again.
