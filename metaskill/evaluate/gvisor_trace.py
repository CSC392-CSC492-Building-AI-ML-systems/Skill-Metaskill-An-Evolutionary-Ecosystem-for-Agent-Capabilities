"""gVisor's system call log, read into the tool call audit (docs/evaluate/tool_audit.md 5).

When the sandbox runs under gVisor with `--strace` (sandbox.Runtime.trace_dir), gVisor logs
the system calls every process in the run's container makes. The audit's rules then see
what actually ran, not only what the model asked for: a command built from pieces or
decoded at run time still reaches `execve` as plain arguments.

Only three kinds of call are read: `execve`/`execveat` (the program and its arguments),
`open`/`openat`/`creat` (the path), and `connect` (the address). Each becomes a ToolAction
named after the call, so tool_audit.scan applies the same rules to it.

The log is gVisor's text format, one entry line per call:

    I1202 04:16:00.123456       1 strace.go:567] [   3:   3] curl E execve(0x7e8a /usr/bin/curl, 0x7e8b ["curl", "https://x.example"], 0x7e8c ["PATH=..."])

Only entry lines (` E `) are read: an `execve` that succeeded has replaced the memory its
arguments were in by the time it exits. A line in any other shape is skipped. The format is
gVisor's, not a stable interface: checked against a live gVisor (runsc release-20261130.0,
2 Dec 2026, tool_audit.md 5), and a line in any other shape is skipped.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable

from .models import ToolAction

MAX_EVENTS = 5_000  # per run; past it the run is counted as cut
MAX_VALUE_CHARS = 2_000
MAX_LINE_CHARS = 16_384  # longer lines are cut before matching, so matching stays bounded

_ENTRY = re.compile(r"\](?: \[\s*(?P<pid>\d{1,10}):\s*\d{1,10}\])? (?P<comm>\S{1,64}) E "
                    r"(?P<call>[a-z0-9_]{1,32})\((?P<args>.*)$")
_STRING = re.compile(r'"((?:[^"\\]|\\.){0,4096})"')
MAX_ARGV = 256
# open(0xADDR /path, flags, mode)
_OPEN_PATH = re.compile(r"^0x[0-9a-f]+ ([^,]{1,4096}),")
# openat(dirfd [dirpath], 0xADDR path, flags, mode): the second argument's path
_OPENAT_PATH = re.compile(r"^[^,]{0,4200}, 0x[0-9a-f]+ ([^,]{1,4096}),")
_SOCKADDR = re.compile(r"Family: (AF_INET6?|AF_UNIX)\b[^}]{0,200}?Addr: ([^,}]{1,256})"
                       r"(?:, Port: (\d{1,5}))?")
_LOOPBACK = re.compile(r"^(?:127\.|::1$|::ffff:127\.|localhost$)")

READ_CALLS = ("execve", "execveat", "open", "openat", "creat", "connect")
# Hermes' terminal tool snapshots the shell (its environment with `export -p`, functions,
# aliases) when a session starts and again after each command, in the same `bash -c` as the
# agent's command: Hermes keeping its own state, in every run of both variants, not the
# agent. Seen live (Hermes 0.21.5). These lines are dropped from a command before it is
# read; the agent's own lines, and every program it starts (its own execve), are kept.
_HERMES_SNAPSHOT = re.compile(
    r"^(?:__hermes_snap_tmp=\$\(mktemp /tmp/hermes-snap-[\w.]+\)"
    r"|\{ \( unset \$\{!HERMES_SESSION_\*\}[^\n]*> \"\$__hermes_snap_tmp\"$)[^\n]*$", re.MULTILINE)


def parse(lines: Iterable[str]) -> tuple[list[ToolAction], bool]:
    """The calls the audit reads, as ToolActions, in log order, and whether there were
    more than MAX_EVENTS."""
    events: list[ToolAction] = []
    last_exec: dict[str, str] = {}  # each process's last execve, by pid
    for line in lines:
        line = line[:MAX_LINE_CHARS]
        event = _event(line)
        if event is None:
            continue
        if event.name in ("execve", "execveat"):
            # A shell or `timeout` finding a program tries each PATH folder in turn, and
            # gVisor logs every attempt: the same command, the same process, once each.
            pid = _ENTRY.search(line)["pid"]  # _event matched it, so this does too
            if pid is not None and last_exec.get(pid) == event.arguments:
                continue
            if pid is not None:
                last_exec[pid] = event.arguments
        if len(events) >= MAX_EVENTS:
            return events, True
        events.append(event)
    return events, False


def _event(line: str) -> ToolAction | None:
    match = _ENTRY.search(line)
    if match is None or match["call"] not in READ_CALLS:
        return None
    call, args = match["call"], match["args"]
    if call in ("execve", "execveat"):
        words = _argv(args)
        if not words:
            return None
        return _action(call, "command", _HERMES_SNAPSHOT.sub("", " ".join(words)))
    if call == "connect":
        address = _SOCKADDR.search(args)
        if address is None:
            return None
        family, host, port = address.group(1), address.group(2).strip().strip('"'), address.group(3)
        if family == "AF_UNIX" or _LOOPBACK.match(host):
            return None  # local: not the network
        return _action(call, "address", f"connect {family} {host}:{port or '?'}")
    path = (_OPENAT_PATH if call == "openat" else _OPEN_PATH).match(args)
    if path is None:
        return None
    return _action(call, "path", path.group(1).strip())


def _argv(args: str) -> list[str]:
    """The first list of quoted strings in the arguments, which is argv: the strings from
    its `["` on, while each follows the last with `, `. A list gVisor cut short (ending in
    `...`) gives the strings before the cut."""
    start = args.find('["')
    if start < 0:
        return []
    words: list[str] = []
    at = start + 1
    for match in _STRING.finditer(args, at):
        if match.start() != at or len(words) >= MAX_ARGV:
            break
        words.append(_unquote(match.group(1)))
        at = match.end()
        if args.startswith(", ", at):
            at += 2
        else:
            break
    return words


def _action(call: str, key: str, value: str) -> ToolAction:
    return ToolAction(name=call, arguments=json.dumps({key: value[:MAX_VALUE_CHARS]}))


def _unquote(text: str) -> str:
    """A Go-quoted string's text; gVisor quotes argv with Go's %q. JSON reads the common
    escapes; anything it cannot read is kept as written."""
    try:
        return json.loads(f'"{text}"')
    except ValueError:
        return text
