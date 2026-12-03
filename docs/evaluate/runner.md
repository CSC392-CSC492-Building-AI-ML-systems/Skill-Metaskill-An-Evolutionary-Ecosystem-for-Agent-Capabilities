# `runner.py` and `tasks.py` — Running test tasks

Code: [`metaskill/evaluate/runner.py`](../../metaskill/evaluate/runner.py), [`metaskill/evaluate/tasks.py`](../../metaskill/evaluate/tasks.py). Design: [evaluate.md](../evaluate.md), sections 2.1, 4 and 6.

`runner.py` is the only module that runs the agent. For each task it runs the agent `n` times with the skill and `n` times without it, judges every run with [`judge.py`](judge.md), and returns one `TestResult` per run. `quality.py`, `robustness.py` and `efficiency.py` compute their scores from those results, so all three share one set of runs.

## 1. Task files (`tasks.py`)

`load_tasks(path)` reads a JSON or YAML file (YAML needs Hermes' loader, `load_yaml` in [models.md](models.md)). The file holds either a list of tasks or an object with a `tasks` list. Each task has the shape of `Task.to_dict()` ([models.md](models.md)):

```json
{
  "tasks": [{
    "task_id": "upload-single-file",
    "description": "Upload ./a.txt to bucket X",
    "prompt": "Upload a.txt to the bucket",
    "checks": [
      {"judge": "deterministic", "kind": "file_exists", "target": "uploaded.txt"},
      {"judge": "llm", "checklist": ["names the bucket it uploaded to"]}
    ],
    "fixtures": ["files/a.txt"]
  }]
}
```

- `fixtures` are relative to the task file's folder and are returned as absolute paths. They must stay inside that folder: fixtures are copied into the agent's folder, so one outside it could hand the agent any of the user's files (e.g. `~/.hermes/.env`).
- A file that cannot be used raises `TaskError` (a `ValueError`), naming the file and task. Causes: it can't be read or parsed, it has no tasks, a task is not an object or is missing a field, a check is invalid, a `task_id` is duplicated, a `task_id` contains characters other than letters, digits, `_`, `.` and `-` (it becomes part of a log file name), a fixture does not exist, a fixture is outside the task file's folder, a fixture is or contains a link leading out of it or a hard link, a link in a fixture folder would be broken in the sandbox (2.6), or two fixtures of a task have the same name (they are copied by name).

## 2. Running (`runner.py`)

```python
from metaskill.evaluate.runner import report_dir, run_skill

run_dir = report_dir(config)        # evaluation-reports/2026-10-14-T15-30-02
result = run_skill(skill, "tasks.json", agent, config=config, run_dir=run_dir, ctx=ctx)
result.tests                        # list[TestResult], the report's `tests`
```

| Function | Description |
|---|---|
| `run_skill(skill, tasks_file, agent, *, config, run_dir, ctx=None, sandbox=None)` | Loads the tasks with `load_tasks`, then calls `run_tasks` |
| `run_tasks(skill, tasks, agent, *, config, run_dir, ctx=None, judges=None, sandbox=None, log_folder=None)` | Runs already-loaded tasks. `sandbox` runs the commands of `exit_code` checks (2.6); `None` means a `DockerSandbox`. `judges` maps a `JudgeType` to a judge and replaces the ones built from `ctx` and `sandbox`, for tests. `log_folder` is the folder under `run_dir` for the logs; by default the first `skill-NN` that `run_dir` does not hold, never the skill's name (2.4). Raises `ValueError` before running anything if `log_folder` is not a plain folder name (2.4) |
| `report_dir(config, now=None)` | `config.output_dir / timestamp(now)`, the folder one evaluate or rank call writes to. Create it once per call and pass it to every skill |
| `timestamp(now=None)` | `YYYY-MM-DD-THH-MM-SS`, used for the folder name and `ReportMeta.timestamp` |

### 2.1 Order and isolation

For each task, then each variant (`with_skill`, then `baseline`), then run `1..config.runs_per_task`:

1. A new sandboxed workspace is opened (2.6) and the task's fixtures are copied into its folder, `/work` (files and folders, by name). For `with_skill`, the skill is copied into `/tmp/skill` (2.2).
2. The agent runs the task's `prompt` in that workspace, with the skill for `with_skill` and `skill=None` for `baseline`. The time is measured around this call only, not the copying.
3. The folder is copied out to a temporary folder on this machine, and every check of the task is judged (2.3). `exit_code` commands run in the workspace itself. For `with_skill`, the files the run added, changed or deleted against the fixtures are read from that copy first, for Robustness (`RunnerResult.produced`).
4. The workspace and the copy are removed, and the full log is written (2.4).

No run sees another run's files, and nothing a run does touches this machine. Up to `max_parallel_runs` of these runs happen at once (2.7); the results come back in the order above whatever order they finish in.

### 2.2 The agent

The runner does not start Hermes sessions itself. It calls an `Agent`:

```python
class Agent(Protocol):
    def run(self, prompt: str, skill: Skill | None, workspace: Workspace) -> AgentRun: ...

@dataclass
class AgentRun:
    output: str                    # the agent's final reply
    input_tokens: int = 0          # also output_tokens, reasoning_tokens, cache_read_tokens,
    llm_calls: int = 0             # cache_write_tokens: see the class docstring
    tool_calls: int | None = 0     # None: the agent could not measure them
    transcript: str = ""           # the full session, for the log and robustness (with_skill)
    seconds: float | None = None   # the session's own time; None: the runner's clock
```

`seconds` lets an agent report its session without its own start-up (Hermes takes a second or two to start); the runner records it in the run's metrics when it is a non-negative number, and uses its own clock otherwise.

The session itself, its model calls, runs on this machine: it needs the user's provider and credentials, which never enter the sandbox. Everything it does runs in `workspace`: every command goes through `workspace.run_command`, every file it reads or writes is in `workspace.root`, and for a `with_skill` run the skill is already in `workspace.skill_dir` (`/tmp/skill`).

**The runner copies the skill, not the agent**, so every `with_skill` run starts from the same files instead of whatever the agent chose to copy. `SKILL.md` and every bundled file in `skill.files` go into `/tmp/skill`, laid out as in the skill's folder and copied as bytes. Links, hard links and paths that resolve outside the skill are left out, as for the judge ([judge.md](judge.md)): any could be a file outside the skill, e.g. `~/.hermes/.env`. `runner.copied(skill, rel)` is that one rule, used both for the copy and for any list of files shown to the agent, so the agent is never pointed at a file that is not there. The run's log lists them (`skill files left out (links): ...`), so a run that needed one does not fail without a hint. The skill has to fit in `/tmp` (64 MB), which is far above a normal skill. If `SKILL.md` itself is one, the run is an error (2.3), not a run without the skill. `baseline` runs get no skill files. `/tmp/skill` is outside `/work`, so the skill does not use up the run's space and the judges do not read it as the run's work.

The Hermes implementation is `HermesAgent` ([hermes_agent.md](hermes_agent.md)). Each session runs in a process of its own on Hermes' interpreter; Hermes' terminal and file tools reach the run's container through a backend of ours that `docker exec`s into it, not through Hermes' own Docker backend, so every isolation flag stays in `sandbox.py`. The skill is given as Hermes preloads one, pointing at `/tmp/skill`; tokens come from the session's usage and tool calls are counted from its messages.

If `agent.run` raises, the run is recorded as failed (`passed: false`, `score: 0`, reason `agent failed: ...`). The agent failing is an outcome of the task, not a runner error. The exception's text can be shaped by the skill, so this reason and the lines in `RunnerResult.errors` go through `judge.clean` ([judge.md](judge.md) 2.3), capped at `MAX_REASON_CHARS` (500).

### 2.3 Judging

- Each check is judged by the judge for its `judge` type ([judge.md](judge.md) 1.1). `DeterministicJudge` is built when first needed, with a `run_command` that runs `exit_code` commands in the workspace of the run being judged (2.6). `file_exists` and LLM checks read the copy of the folder made before any check ran, so an `exit_code` command that changes files does not change what they see. The LLM judge is built once per call from `ctx` and `config`, and only if a task has an LLM check.
- A run's checks are combined into one result: `passed` only if every check passed, `score` the mean of the check scores, `reason` the check reasons joined by `; `, and `evidence` the LLM quotes, one per line (`null` if there are none).
- `TestResult.judge` is `llm` if any of the task's checks is an LLM check, otherwise `deterministic`.

A run that cannot be judged is left out of `tests` and listed in `RunnerResult.errors` instead, so a missing judge does not count as a failed task:

- **The LLM judge is unavailable** (`JudgeUnavailable`, e.g. no `ctx`): the task's runs are not started at all, since they could not be judged.
- **The sandbox cannot run** (e.g. Docker is not installed): no run is started, since every run happens in it. The error says why, e.g. `SandboxUnavailable: agent runs and exit_code checks run in a sandbox, which cannot run: Docker is not installed (...)`.
- **The judge failed** (`JudgeError`, except the two cases below), or a check is broken (e.g. an invalid regex): the run is listed with the error. So is a workspace that could not be opened or could not take the fixtures (e.g. they are over `config.sandbox_disk`) or a hard-linked `SKILL.md`, and Docker failing during the run, whether the agent or a check met it.
- **A file operation failed** (`OSError`, e.g. a fixture removed after the task file was loaded, or the log could not be written): the same. The runs before and after it still count.
- **Anything else unexpected** escaping a run (most likely a bug of ours): the same, with only the exception's type in the error and the traceback in the host's log. It never escapes `run_tasks`, which would cost the skill's other runs and, in `evaluate`, every other dimension of the skill, its safety findings included.

A run that broke its own workspace is different: it stopped the container, left a folder that cannot be copied out, or came with a skill that cannot be copied in (`RunFailed`, 2.6): too large, a file this machine cannot read or encode the name of, or a file or folder the container refuses to write (e.g. a name over 255 bytes). That is the run's doing, so it counts as a failed run with score 0, or a skill could leave itself unscored. A skill that cannot be copied is not given to an agent at all. For the same reason, a check that raises anything but a `JudgeError` while judging what the run left behind (for example a link loop at a `file_exists` target, `ln -s report.txt report.txt`) fails the run (`the run's result could not be judged (...)`); `file_exists` itself counts such a target as missing.

The LLM judge reads what the run wrote, so a run must not be able to leave itself unscored through it either. Lone surrogates, which cannot be sent or saved as UTF-8, are removed with the other hidden characters. Two cases remain:

- **No usable reply** (`JudgeNoVerdict`: no JSON object after every retry): the run fails with score 0 (`the run could not be judged (...)`), with_skill and baseline alike.
- **The provider refused the request** (`JudgeRefused`: HTTP 400, 413 or 422, or content filter wording where there is no status): a with_skill run fails only if the judge gave a verdict on at least one baseline run of the same task, which shows the check itself gets through. This is decided once all the task's runs are made. Otherwise, and for a baseline run, it is a runner error. A run that is turned into an error still has its log.

A provider that did not answer (`JudgeCallFailed`: rate limit, outage, timeout, authentication) and an unavailable judge are errors as before. The judge first makes a rate-limited or transient call again itself ([judge.md](judge.md) 2.4), so the session is not made again for it (2.8).

### 2.4 Logs and output

Each run writes its full log to `run_dir/[folder]/logs/[task_id]-[variant]-r[run].txt` (evaluate.md section 2). `evaluate` numbers the folders in the order the skills are given, `skill-01`, `skill-02`, and so on (`log_folder`). A caller that gives none gets the first of those that `run_dir` does not hold yet, so runs never overwrite another call's logs. The skill's name is never a folder: it comes from the skill's own frontmatter, so it could be a report file (`ranked-evaluation.json`), a Windows device (`NUL`), a path (`../x`), or, with another's, one folder on Windows (`foo` and `foo.`). The report records each skill's folder next to its name, and when two skills share a name the response's `warnings` say so. If a folder cannot be made, the skill's runs are an error and it keeps its row. The log holds the metrics, any skill files left out of the sandbox (2.2), the verdict, the prompt, the full output and the agent's transcript if it gave one. Text UTF-8 cannot encode, such as a lone surrogate, is written as an escape (`\ud83d`), so it cannot stop the runs left to make.

`TestResult.output` is the output cut to `config.output_max_chars`, followed by the path to the full log, relative to the run folder: `... (full log: skill-01/logs/write-report-with_skill-r1.txt)`.

### 2.5 What it returns

`RunnerResult`:

| Field | Description |
|---|---|
| `tests` | One `TestResult` per task, variant and run that could be judged, in run order. This is the per-skill `tests` list of the report (evaluate.md 2.1) |
| `task_ids` | The planned tasks' `task_id`s, in order, whether or not any of their runs is in `tests`. A scorer needs them to count a task that never ran (Quality's `assess` does), rather than infer the plan from the runs that happened; Robustness uses them the same way ([evaluate-robustness.md](../evaluate-robustness.md) 3) |
| `errors` | `"[task_id] [variant] r[run]: [error]"` for every run left out of `tests` |
| `judge_model` | `"provider/model"` of every LLM judge reply, for `ReportMeta.judge_model`; empty if no LLM check ran |
| `judge_usage` | Tokens the LLM judge used (`TokenUsage`) |
| `produced` | `(task_id, run)` to the files that `with_skill` run in `tests` produced: added, changed or deleted against the fixtures, normalised (`trace.produced_files`); Robustness's output term ([evaluate-robustness.md](../evaluate-robustness.md) 1). Absent for a run whose folder was not read (the agent failed first, or the copy could not be read, which is logged and leaves the verdict alone). In memory only: never written to the report or the logs |
| `tool_sequences` | `(task_id, run)` to the tool calls that `with_skill` run made, in order, each as its tool's name and the programs and files its arguments name, relative to the workspace's `root`; not what it wrote, nor results (`trace.tool_sequence`, from `AgentRun.tool_sequence`); Robustness's method term. Absent when the agent recorded none. In memory only |
| `retries` | A `RetriedAttempt` for every try Docker, Hermes or the provider failed (2.8), in plan order: those made again (`retried`), and a run's last try. The report's per-skill `retries` |

The runner writes only the logs. Writing `ranked-evaluation.json` and `.md` and computing scores belong to the scoring modules, `rank.py` and `__init__.py`.

### 2.6 Sandbox for agent runs and `exit_code` checks (`sandbox.py`)

The skill under test steers the agent, so everything the agent runs is untrusted code. So is an `exit_code` check's command (`python test.py`), which runs files the agent could have replaced ([judge.md](judge.md) 1.3). Both run in one `Workspace` per run, and never on this machine:

```python
class Sandbox(Protocol):
    def unavailable(self) -> str: ...                     # why runs cannot start, or ""
    def open(self, fixtures: list[Path]) -> Workspace: ...  # raises JudgeError

class Workspace(Protocol):
    root: str                                             # "/work"
    skill_dir: str                                        # "/tmp/skill"
    def run_command(self, command: str, timeout: float, input: bytes | None = None) -> CommandResult: ...
    def put(self, paths: list[Path], folder: str) -> None: ...  # copy files in
    def export(self, dest: Path) -> None: ...             # copy root out, for the judges
    def close(self) -> None: ...                          # remove it, with every process in it

@dataclass
class CommandResult:
    exit_code: int | None  # None if it timed out
    stdout: str            # last 2,000 characters
    stderr: str            # last 2,000 characters
```

The sandbox is asked `unavailable()` once per runner call, before the first run. `exit_code` commands run after the agent, in the same workspace, before it is closed.

`DockerSandbox(image=DEFAULT_IMAGE, disk=config.sandbox_disk)` is the default. The image is `python:3.12-slim`, pinned by digest so the tag moving cannot change what runs; updating it means bumping the digest in `sandbox.py`. Each run gets a new container (`sleep infinity`), and every command is a `docker exec` into it:

| Requirement (judge.md 1.3) | How |
|---|---|
| Nothing of the user's is readable or writable | Nothing of this machine is mounted. `--read-only` system; the only writable places are `/work` and a small `/tmp` |
| The run cannot fill the disk | `/work` is a size-limited tmpfs volume: 16 MB by default (`config.sandbox_disk`, `disk`) and 4,096 files and folders (`files`), in memory, counted against the container's memory limit (512 MB). A `sandbox_disk` at or over that limit is refused, as it could never be filled, and one near it leaves the run little memory. Writes past it fail with `No space left on device` |
| No network | `--network none`, with no allowlist or proxy: a task that needs a package or data ships it as a fixture |
| Clean environment | Docker passes none of the host's variables; only `PATH` and `HOME=/tmp` are set |
| Programs found on the sandbox's `PATH`, never in `/work` | `PATH` is the image's system folders; `/work` is not on it |
| Output cannot fill memory or disk | Only the last 2,000 characters of stdout and stderr are kept, read in memory as they come |
| On timeout, the command is killed | `timeout --verbose -s KILL` in the container; returns `None`. The timeout is counted there, so the time `docker exec` takes to start and end is not part of it. A deadline here (timeout + 30 s) covers Docker not answering |
| Everything left behind is killed | closing removes the container, with every process still in it |

Also `--cap-drop ALL`, `no-new-privileges`, limits on memory (512 MB, with no swap on top), CPUs (1) and processes (256), and every command runs as `nobody` (65534). `/work` and `/tmp` allow running files (`exec`), since the agent may run scripts it wrote or the skill's scripts in `/tmp/skill`. `/tmp` is 64 MB, separate from `/work`.

- **Fixtures and skill files** go in as a tar archive, built in a temporary file on this machine and extracted in the container (`put`). Their size is checked first, so nothing too large is read: fixtures must fit in `config.sandbox_disk`, or the run is an error, as that is the task's fault. The skill's files must fit in `/tmp`'s 64 MB, or the with_skill run fails, as that is the skill's. The same goes for a skill file that cannot be read (permissions, a name too long or not encodable), and for one `tar` or `mkdir` in the container refuses to write. A full disk on this machine, a timeout and Docker failing stay errors. Each of a skill's folders is checked before it is read, and what does not fit together is found when `tar` runs out of room. Links in a fixture folder are copied as links, never followed, so nothing outside the fixture goes in; that is why `tasks.py` refuses a link that would not work in the container: one that is absolute, has a `\`, is broken, or leads out of its fixture, even to a file elsewhere in the task file's folder. A fixture that is itself a link is copied as the file it leads to, under that file's name.
- **Telling a timeout from an exit.** `timeout -s KILL` exits 137, as does a command that was killed by itself, so a run that timed out is one that exits 137 with `timeout`'s notice on stderr. A clock on this machine cannot say: it also counts `docker exec` starting and ending, which the run can lengthen, and it need not agree with the container's. A command can print the notice itself, but that only makes it fail.
- **Background processes.** A command that leaves a process holding its output open (`server &`) makes `docker exec` wait about 2 s more after it ends. This does not change its exit code, and the process is killed with the container.
- **The judges read a copy.** `export` has `tar` archive `/work` in the container into a temporary file on this machine, at most 64 MB, or twice `sandbox_disk` if that is more, and extracts it with tarfile's `data` filter. What the filter refuses (absolute paths, links leading out of the folder, devices), links that go up a folder, and names this system cannot create are skipped, not errors, so a run cannot leave itself unjudged by making them. Links that go up are skipped even if they stay in the folder, which makes the copy safe whatever the filter's next bug is: the run writes the links, and links that only go down cannot leave it. `exit_code` commands still see them, as they run in the workspace.
- **Python 3.12.11, 3.13.4 or later is required.** On older versions a chain of links could lead tarfile's filter out of the folder (CVE-2025-4517), and the run writes those links. `check()` refuses them (`old-python`) before it asks Docker anything, so no run starts.
- **Containers left behind.** Every container has a `metaskill.started` label, with the time it started. `unavailable()`, asked once per runner call, removes those over 24 hours old, which is what a crash or a failing `docker rm` leaves. Younger ones are left alone: they may be another evaluation's, still running. A sweep that fails stops nothing.
- **A run can break its own workspace.** It runs as the same user as everything else in the container, so it can stop the container (`kill -TERM 1`) or `tar`, and a sparse file can be far over the limit as an archive while using no disk. These raise `RunFailed`, and the run fails (2.3). `docker exec` on a stopped container exits with a code of its own, so any command that exits non-zero is followed by asking Docker whether the container is up. If Docker does not answer, that is `JudgeError` instead: Docker failed, not the run.
- **Exit codes are the command's own.** While the container is up, a code Docker itself might use (125, 126, 127) only fails the check; it is never taken as a Docker failure, so a command cannot imitate one to leave itself unjudged.
- **Docker is required for `evaluate`**, and the image must be pulled first (`docker pull python:3.12-slim@sha256:...`, the digest in `sandbox.DEFAULT_IMAGE`). Evaluate lists both before it starts if they are missing ([dependencies.md](dependencies.md)). The image is never pulled during a run (`--pull never`). `check()` says what is wrong (`not-installed`, `not-running` or `no-image`); `unavailable()` gives the same as a message.

Only the agent's actions are in the sandbox: its model calls stay on this machine (2.2).

#### gVisor (optional)

With [gVisor](https://gvisor.dev) registered as a Docker runtime and asked for, every run's container runs on gVisor's kernel in user space (`--runtime runsc`), so code the run starts never talks to this machine's kernel directly. Every flag in the table above stays as it is. `DockerSandbox.runtime()` asks `docker info` once which runtimes Docker has (`sandbox.choose_runtime`).

**Opt-in.** gVisor is used only when `METASKILL_SANDBOX_RUNTIME` asks for it: its overhead, and `--strace`'s on top of it, change run times and so Efficiency, and a run on gVisor does not compare with one on `runc`. It has been run live once (2 Dec 2026, runsc release-20261130.0, Docker Engine in WSL2): every flag above works under `runsc`, including `--tmpfs ...,nr_inodes=`, the read-only root and `--network none` ([tool_audit.md](tool_audit.md) 5 has what the audit saw).

| `METASKILL_SANDBOX_RUNTIME` | Uses |
|---|---|
| `runc` (default) | Docker's default, even when gVisor is there |
| `gvisor` | gVisor, preferring a runtime that logs system calls; with none, `unavailable()` says so and no run starts |
| `auto` | gVisor when Docker has a runtime whose program is `runsc`, preferring one that logs system calls; otherwise `runc` |

The report header records which ran (`sandbox_runtime`: `runc`, `gvisor` or `gvisor (traced)`): a run under gVisor can behave and time differently, so compare runs only on the same runtime. It is an environment variable, not a setting, so it is not in the config hash. gVisor is Linux only. On Windows it runs in a WSL2 distro that runs Docker Engine itself, not under Docker Desktop.

**Traced**: a gVisor runtime registered with `--strace` and a log folder per sandbox (`--debug-log=<folder>/%ID%/`, the folder named by the container's ID and nothing else) lets the tool call audit read each run's system calls ([tool_audit.md](tool_audit.md) 5). The workspace notes how far the log has got just before the agent starts (`trace_start`) and when it finishes (`trace_mark`), and only what is between is read: copying the skill in (a skill that ships `.npmrc` would otherwise look like the agent reading credentials) and the checks' own commands are not the run's, and reads it after the container is removed (`trace_events`), at most 32 MB per run. A log that cannot be read leaves the run unchecked; it never fails it.

Set up, once (needs root):

```bash
# gVisor from its apt repository: https://gvisor.dev/docs/user_guide/install
sudo runsc install                    # the plain runtime, `runsc`
sudo runsc install --runtime runsc-trace -- --strace --strace-syscalls=execve,execveat,open,openat,creat,connect --debug-log=/var/log/runsc/%ID%/
sudo systemctl restart docker
docker info --format '{{json .Runtimes}}'    # both should be listed
export METASKILL_SANDBOX_RUNTIME=gvisor      # opt in, for the evaluations that should use it
```

The logs stay in `/var/log/runsc/` (gVisor writes them as root, so metaskill cannot remove them) and hold the commands runs made; clear the folder now and then.

### 2.7 Parallel runs

A run takes about 21 s (measured on Windows with Docker Desktop: ~12 s agent session, ~5 s LLM judge, ~3.5 s Hermes start-up, under 1 s of Docker), and each already has its own container and Hermes process, so a skill's runs are independent: `run_tasks` runs up to `config.max_parallel_runs` (default 16, the most allowed) of them at once, on threads. Skills of one `rank` call still run one after another.

- **Same results as one at a time.** The runs are planned in the order of 2.1, and the sandbox and the LLM judge are asked whether they can run once, in that order, before any session starts. Each run's result or error is kept at its place in the plan, and `tests`, `errors`, `produced` and `tool_sequences` are put together from the plan. Only timing differs: `Metrics.seconds`, and what the agent and the judge model do differently from one call to the next, as they would sequentially. Each run writes its own log file (2.4). With `max_parallel_runs: 1` the runs happen in the calling thread, as before.
- **The sandbox's limits.** No more runs at once than Docker has room for: `DockerSandbox.capacity()` is the machine's CPUs over each run's `--cpus` (1), and its memory over each run's `--memory` (512 MB), whichever is fewer. Above that the runs would starve each other, and their timings, which Efficiency scores, would measure the machine rather than the skill. A capped run says so in the log.
- **The host's memory.** Each session's Hermes process runs on the host, outside its container, so Docker's capacity does not count it. `host.capacity()` is the host's available memory over `host.HERMES_MEMORY`, 300 MB per worker, and the runner runs no more sessions at once than that. 300 MB is measured: about 4800 MB for 16 workers on ab-test-readout (Windows 11, Hermes 0.23), each a running session and, with `prewarm_agents`, the warm child for its next one. Without warm children a worker costs less, so the cap is then on the safe side. 16 workers at once therefore need about 5 GB available: 4.8 GB measured on Windows, 5.2 GB on WSL2 with Docker Engine (below), so 8 GB of RAM at least. The memory is read without an extra dependency, from Windows' `GlobalMemoryStatusEx` and Linux's `/proc/meminfo` (`MemAvailable`), held to the cgroup v2 limit (`memory.max` minus `memory.current`, with the inactive file cache from `memory.stat` added back, since the kernel reclaims it) when there is one, since in a container `/proc/meminfo` shows the host's memory; on macOS nothing is read, and only Docker caps. `evaluate` reads it once, before its warm children start, since they would count as used, and gives that reading to its prewarm and to every runner call (`run_tasks(host_room=)`); called without one, `run_tasks` reads it itself. The cap is applied when the worker count is decided, so a `max_parallel_runs` changed during a call is held to it too. A capped run says so in the log.
- **A container's memory is not added to Hermes's.** `DockerSandbox.capacity()` counts each container at its 512 MB limit against Docker's memory, and `host.capacity()` counts each Hermes process at 300 MB against the host's. The two are not summed, although where containers and Hermes share one pool of RAM (native Linux, or Docker Engine inside WSL2) 16 workers could ask for 16 × (512 + 300) MB by the limits. Measured on one real evaluation of ab-test-readout with 16 sessions at once (2 Dec 2026, WSL2 with Docker Engine 29.1.3 inside it, standing in for native Linux; 16 CPUs, 9.9 GB of RAM, Hermes 0.21.5, `prewarm_agents` on, 5 tasks, 3 runs each, with and without the skill), with memory sampled every 2 s: the 16 containers together used at most 34 MB in any sample, 10 MB for the largest (a script's short spike between samples would not show), while the host's available memory fell by 5.2 GB, 323 MB per worker, and 1.6 GB of 6.8 GB was still available at the lowest point. That 323 MB per worker is Hermes (the session and its warm child), plus Docker's per-container processes (containerd shims, dockerd) and the evaluator, all on the same RAM. The evaluator and its Hermes processes reached 5.7 GB resident, more than the 5.2 GB fall, because warm children forked from one process share pages and resident memory counts them in each; the fall is the cost. So the memory is the host side's, which the cap counts, and a container's 512 MB is a ceiling these runs do not come near: adding it to each worker would cap this machine at 8 workers (6.8 GB over 812 MB) and save nothing. The 300 MB figure comes from Windows with Hermes 0.23. This run measured 323 MB, but it differs in the OS, the Hermes version and what the fall includes, so the two do not compare one to one; this machine's margin absorbs the difference, and a host with about 5 GB available runs 16 workers close to the edge. A skill whose tasks fill their container (large data, a heavy script) would change this, bounded at 512 MB a run; measuring one, and whether to raise `HERMES_MEMORY` to about 330 MB, is #107.
- **Rate limits.** When the agent's provider throttles a session (`HermesAgentUnavailable.rate_limited`, from Hermes' `rate_limit` or `overloaded`), every worker pauses before its next session, for 5 s, doubling while limits keep coming, at most 60 s, and the session is run again in a fresh workspace, up to 6 tries in all (`backoff.py`): the pauses, 135 s in all, outlast a minute-long provider window with room to spare, where 4 tries gave up after 35 s, inside it. Limits that come while a pause is in force are the same burst (16 sessions limited by one provider window) and leave it as it is; only a limit after the pause ended doubles it. When a pause ends, each worker waits up to 1 s more at random, so they do not all call the provider in the same instant. The LLM judge of task checks shares the same pause and retries a rate-limited call the same way, without running the session again. Still limited after the last try, the run is an error, as any provider failure is (2.3); `infra_retries` does not add more tries to it. A transient provider failure is tried again after a wait of its own (2.8); a lasting one is not tried again. The pause is one for the whole `evaluate` call (`run_tasks(backoff=)`): the dimensions scored beside the runs (below) wait it out too, and their rate-limited model calls are made again the same way. Each runner call waits on it through a view of its own (`Backoff.linked()`), so a runner that stops cancels its own workers' waits, not the scoring of later skills.
- **Thread safety.** The LLM judge is built before the workers start, and its record of models and tokens is kept under a lock. The workspace an `exit_code` check runs in is the one of the run its thread is judging. The agent keeps its own state under a lock (`HermesAgent`; the quality pilot's agent).
- **Stopping an evaluation** (`cancel.py`). Ctrl-C does not reach one: Hermes runs `/metaskill` in its gateway, on an RPC thread, gives a plugin command no interrupt signal, and runs it to its end after the CLI lets go (checked on Hermes 0.23: the gateway logged the CLI's `WebSocketDisconnect`, then finished the `slash.exec` a minute later). So an evaluation registers itself while it runs, and stops on `/metaskill stop`, which reaches every evaluation of the same Hermes profile (not another profile's, on a gateway serving several), or when Hermes flags the thread that started it as interrupted (`tools.interrupt`, set when the user interrupts an agent turn whose `metaskill` tool call started it; a flag already set at the start is an earlier turn's and is ignored). A watcher thread polls every 0.5 s and stops the runs as below, from its own thread, since every runner thread may be blocked in a session; the call then ends with `EvaluationStopped`, `evaluate` returns `status: error` with `stopped: true`, and no report is written. Logs already written stay. A stop that comes after the runs, while a skill is scored, is seen before each dimension is scored (on the background static thread too) and before the report is written. `evaluate` has a watcher of its own for the whole call, so a stop while only scoring runs (no tasks, or the background thread still on its last skill) ends a judge call's rate-limit pause at once: the call is not made, rather than waited out. A stop that ends the call also removes the run folder when no run wrote a log into it. When the watcher and the runner both stop the runs, the second waits for the first to finish, so the call does not return while containers are still being removed. A view of the pause that was cancelled while its call was in flight does not lengthen the shared pause when that call comes back rate-limited.
- **Failure and interrupt.** A run that fails costs that run only, as before (2.3). Anything that ends the whole call early, a stop or Ctrl-C (where it reaches the process) included, first stops it: no new session starts, a rate-limit pause ends at once (`Backoff.cancel()`, and no judge call waiting on it is made), every container still open is removed (with everything running in it), and the agent's `cancel()` stops the Hermes processes still running. The agent is stopped before the containers are removed, which takes up to a second each: its sessions would otherwise go on calling the model meanwhile. Runs the stop ended write no log, as they did not fail. Then the call waits for its threads and re-raises. `HermesAgent` also stops (and reaps) its Hermes process whenever waiting for it is interrupted, in a sequential run too, so no session goes on calling the model after its container is gone. Each runner call starts by calling the agent's `resume()`, so a stop in one skill's call that its caller recovered from does not refuse every later skill's sessions. A stop during `evaluate`'s pre-flight agent check, before any run, calls the agent's `cancel()` too, which kills the check's Hermes process and the warm children, so the call does not wait up to `agent_timeout` for a check that hangs; it returns as stopped, not as an agent that could not be set up. Containers a crash leaves anyway are swept after 24 hours (2.6).
- **A run's LLM checks at once.** A task with two or more LLM checks asks them all at once, each a model round-trip of its own; the deterministic checks run meanwhile on the run's thread, where its workspace is (for `exit_code`). Verdicts are combined in the task's order, and an error is the first check's in that order, as in turn.
- **Agents that must run in order.** An agent with an int `max_parallel_runs` attribute caps the workers at it. The Quality pilot's agent sets 1: its route check is decided by the first run in plan order, as before parallel runs.
- **Warm agents.** Before the runs start, the runner calls the agent's `prewarm(workers)` if it has one: `HermesAgent` then keeps one Hermes process per worker started ahead of its session, which saves each session Hermes' import ([hermes_agent.md](hermes_agent.md), warm start; `prewarm_agents`).
- **Outside the runner.** With tasks, `evaluate` scores the dimensions that do not read the runs (Clarity, Safety, Config Cleanliness) on one background thread while the sessions run, each skill in turn, so they add nothing to the call's time ([evaluate.md](../evaluate.md)). One thread, so they add few model calls at a time next to the sessions. Their calls (Clarity's judge, and Safety's Cisco analyzer and review, through a `ctx.llm` wrapped in `BackedOffLlm`) share the call's rate-limit pause and are retried on a rate limit (above); when the call ends, a call still waiting is not made. A skill whose result fails still has its background scoring's judge use counted in the report header. At the deep safety tier the backends scan at once, and the review's re-checks are asked alongside the review (they do not read its answer).

### 2.8 Infrastructure retries

A run that a transient infrastructure failure ended is made again, up to `config.infra_retries` more times (default 2, so 3 tries in all; 0 to 5), as evaluate.md 4.4 and the scoring draft ask ([evaluation/scoring.md](../evaluation/scoring.md), runtime infrastructure retries). The limit is fixed before the runs and part of the config hash, and applies to `with_skill` and `baseline` runs alike.

- **Tried again** (`runner._infrastructure`): only a failure that can pass on the next try. That is Docker failing (`SandboxError`: it could not be started, stopped answering, or the container did not start) and the agent's provider failing the session in a way that passes (`HermesAgentUnavailable.transient`, from Hermes' `failure_reason` `server_error`, `timeout` or `empty_response`: `hermes_agent.TRANSIENT_REASONS`).
- **Logged and recorded, but not tried again:** a Docker, Hermes or provider failure that would fail every try. That covers billing, authentication, a model the provider does not have, any other or unknown `failure_reason`, Hermes not set up, and a session process that died without a result (its error output usually names a missing module or a broken install).
- **The judge's provider** (`JudgeCallFailed`) is not a reason to make the session again. The judge makes a transient failure of its call again itself, in place, after a growing wait ([judge.md](judge.md) 2.4): a 5xx or 408, a timeout, or a dropped connection. A lasting one, such as a 401, 403 or 404 (a wrong judge model), would fail every session's judging the same way. Either way, once the judge gives up, the run is an error as before (2.3).
- **Never retried or recorded this way:**
  - what the task's own outcome is: a failed check, the agent raising or giving up mid-session, a task timeout, or a run that broke its workspace (`RunFailed`)
  - a judge with no usable reply (`JudgeNoVerdict`) or that refused (`JudgeRefused`, 2.3)
  - errors that would happen again: a broken check, fixtures that cannot be copied in, a `SKILL.md` that is a link, an unavailable judge, this machine failing (`OSError`, or a full disk while keeping Docker's output, a plain `JudgeError`)
  - an unexpected exception, which is not presumed to be infrastructure
  - a rate limit, which has its own tries (2.7) and none from `infra_retries`
- **A growing wait comes first.** Each retry waits `INFRA_RETRY_DELAY` (10 s) first, doubled for each further retry of the same run, at most `INFRA_RETRY_MAX` (60 s), so a Docker restart or a short provider outage does not use up every try at once. A stop ends the wait at once (`Backoff.pause`), and a stopped evaluation is not tried again.
- **Each try starts over** in a fresh workspace with the task's fixtures.
- **Every such try is kept, the last one too.** Each try that Docker, Hermes or the provider failed writes its own log beside the run's, `[task_id]-[variant]-r[run]-attempt[k].txt`, where `k` counts the run's tries from 1, rate-limited ones included. The log has:
  - the whole error message, uncut (the report's line in `errors` is cut to 500 characters)
  - for a Hermes process that died, its error output (`HermesAgentUnavailable.stderr`, up to 64 KB)
  - why it was or was not tried again
  - when the session had finished and what came after failed (Docker copying its folder out, or writing its log), the session's tokens and calls

  Each such try is also a `RetriedAttempt` in `RunnerResult.retries` and the report's per-skill `retries`:
  - its kind only (e.g. `SandboxError`), since the message can hold this machine's paths
  - `retried`: false for a run's last try
  - `metrics`: the finished session's usage, or `null`
- **Failed tries are never scored.** The first try that gives a result fills the run's `TestResult`; a failed try never becomes one, so its cost stays out of efficiency.
- **When tries run out**, or the failure is a lasting one, the run is an error in `errors`, as before.

## 3. Testing

[`tests/test_runner.py`](../../tests/test_runner.py) uses `FakeAgent`, which writes files and returns canned `AgentRun`s, a fake `ctx.llm` for LLM checks and a `FakeSandbox`, whose workspaces are plain folders, for every run. No real agent, model or container is used. [`tests/test_sandbox.py`](../../tests/test_sandbox.py) checks `DockerSandbox`'s arguments and results with Docker faked, how output is kept with a real process of its own, plus tests against real Docker, skipped where Docker is not installed or the image is not pulled. Those cover telling timeouts apart under real `docker exec` latency, runs that stop their container, and sparse files. [`tests/test_tasks.py`](../../tests/test_tasks.py) covers loading and every `TaskError`. [`tests/test_runner_parallel.py`](../../tests/test_runner_parallel.py) covers parallel runs (2.7) with the same fakes: results equal to a sequential run in content and order, the limit and the sandbox's cap, `exit_code` checks in their own run's workspace, a failure in one run, cleanup on an interrupt, rate-limit backoff, and the judge's records across threads. [`tests/test_host.py`](../../tests/test_host.py) covers the host-memory cap: 300 MB a worker, reading `/proc/meminfo` and this machine's memory, an unknown reading leaving the runs uncapped, the runner and its prewarm held to the cap, and `evaluate` reading it once, before its warm children start. Every other test sees no reading (`tests/conftest.py`), so the number of workers does not depend on the machine. [`tests/test_runner_retries.py`](../../tests/test_runner_retries.py) covers infrastructure retries (2.8): each kind of transient failure tried again and accepted once, the growing wait, exhausted retries with every try logged, each kind of lasting provider failure logged but not retried, Hermes' error output reaching the log through the adapter, a full local disk, a finished session's cost on its failed try, the judge trying a transient call again in place and a lasting one not at all, every kind of task outcome and lasting error never retried, rate limits keeping their own tries, the plan order with parallel runs, and the setting, report field and Markdown note.
