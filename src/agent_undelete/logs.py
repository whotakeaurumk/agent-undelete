"""Read session logs and turn them into file events. Nothing found in a log is ever executed."""
import base64
import binascii
import json
import os
import re
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .paths import absolute, norm

NUMBERED = re.compile(r"^ *(\d+)(?:\t|→)(.*)$")
HEREDOC = re.compile(r"""(?:^|[\n;&])[ \t]*cat[ \t]*(>>?)[ \t]*(?P<q>['"]?)(?P<path>[^'"\n;&|<>$`*?]+?)(?P=q)[ \t]*<<[ \t]*(?P<h>['"])(?P<tag>\w+)(?P=h)[ \t]*\n""")
HEREDOC_FIRST = re.compile(r"""(?:^|[\n;&])[ \t]*cat[ \t]*<<[ \t]*(?P<h>['"])(?P<tag>\w+)(?P=h)[ \t]*(>>?)[ \t]*(?P<q>['"]?)(?P<path>[^'"\n;&|<>$`*?]+?)(?P=q)[ \t]*\n""")
CD = re.compile(r"""^[ \t]*cd[ \t]+(?P<q>['"]?)(?P<path>[^'"\n;&|$`*?]+?)(?P=q)[ \t]*(?:&&|;|\n)""")


@dataclass
class Event:
    time: float
    order: int
    path: str
    kind: str                      # write append edit patch read image backup delete
    status: str                    # confirmed pending
    source: str                    # "<log name>:<line>"
    data: dict = field(default_factory=dict)


def seconds(stamp):
    try:
        return datetime.fromisoformat((stamp or "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


class Words:
    """The last part of the target in every way a JSON line can spell it.

    Changing the case of every byte costs more than reading it, so the first pass looks for the usual
    spellings as they are. Only when nothing is found does a second pass ignore case.
    """

    def __init__(self, text, any_case=False):
        forms = {text.lower()} if any_case else {text, text.lower(), text.upper(), text.capitalize()}
        self.any_case = any_case
        self.forms = sorted({json.dumps(f, ensure_ascii=flag)[1:-1].encode() for f in forms for flag in (True, False)})
        if any_case:
            self.forms = sorted({f.lower() for f in self.forms})

    def inside(self, data):
        if self.any_case:
            data = data.lower()
        return any(f in data for f in self.forms)


HEAD = 600
CWD = re.compile(rb'"cwd"\s*:\s*"((?:[^"\\]|\\.)*)"')
TOOL_ID = re.compile(rb'"tool_use_id"\s*:\s*"([^"]+)"')


def idents(line):
    """The tool call ids in a result line. Lines can hold megabytes of picture data, so the regex starts only where the key is."""
    at = line.find(b'"tool_use_id"')
    while at >= 0:
        m = TOOL_ID.match(line, at)
        if m:
            yield m[1].decode("utf-8", "replace")
        at = line.find(b'"tool_use_id"', at + 1)


def rows(path, wanted):
    """(line number, parsed row) of the lines wanted() accepts. One pass, and only those lines are parsed."""
    try:
        with path.open("rb") as handle:
            for number, line in enumerate(handle, 1):
                if wanted(line):
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(row, dict):
                        yield number, row
    except OSError:
        return


def as_dict(value):
    return value if isinstance(value, dict) else {}


def result_text(content):
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text") or "" for b in content or [] if isinstance(b, dict) and b.get("type") == "text")


def read_data(call, content, meta):
    """The lines a Read returned. total is None when the log does not say how long the file was."""
    info = as_dict(as_dict(meta).get("file"))
    if isinstance(info.get("content"), str) and isinstance(info.get("startLine"), int):
        lines = info["content"].replace("\r\n", "\n").split("\n")
        count = info.get("numLines")
        if isinstance(count, int) and len(lines) == count + 1 and lines[-1] == "":
            lines.pop()
        if count == 0:
            lines = []
        return {"start": info["startLine"], "lines": lines, "total": info.get("totalLines"), "asked_all": False}
    found = {}
    for line in result_text(content).replace("\r\n", "\n").split("\n"):
        m = NUMBERED.match(line)
        if m and (not found or int(m[1]) == max(found) + 1):
            found[int(m[1])] = m[2]
        elif found:
            break
    if not found:
        return None
    asked_all = not call.get("offset") and not call.get("limit") and len(found) < 2000
    return {"start": min(found), "lines": [found[n] for n in sorted(found)], "total": None, "asked_all": asked_all}


def heredocs(command, cwd):
    """Literal text written by `cat > file <<'EOF'`. Only quoted tags: nothing in those is expanded by the shell."""
    out, base = [], cwd
    first = CD.match(command)
    if first:
        base = absolute(first["path"].strip(), cwd)
    moved = len(re.findall(r"(?:^|[\n;&(])[ \t]*(?:cd|pushd)\b", command)) > (1 if first else 0)
    for pattern in (HEREDOC, HEREDOC_FIRST):
        for m in pattern.finditer(command):
            end = re.compile(r"(?m)^" + re.escape(m["tag"]) + r"[ \t]*$").search(command, m.end())
            path = m["path"].strip()
            relative = not re.match(r"^(/|[A-Za-z]:[/\\])", path)
            if not end or path.startswith("~") or path.startswith("/dev/") or (relative and (moved or not base)):
                continue
            mode = m[1] if pattern is HEREDOC else m[3]
            out.append((m.start(), "append" if mode == ">>" else "write", absolute(path, base), command[m.end():end.start()]))
    return [x[1:] for x in sorted(out)]


def claude_log(path, words, history):
    """(calls, results, plain events) of one Claude Code log."""
    calls, results, events, cwd, name = {}, {}, [], "", path.name
    seen = set()

    home = []                                         # the first working directory, and whether it names the target

    def wanted(line):
        if not home:
            m = CWD.search(line)
            if m:
                home.extend((json.loads(b'"' + m[1] + b'"'), words.inside(m[1])))
        if b'"file-history-' in line[:200]:
            return bool(home and home[1]) or words.inside(line)
        if b'"tool_result"' in line:
            return bool(calls) and any(i in calls for i in idents(line))
        return b'"tool_use"' in line and words.inside(line)      # the row names its working directory too, so relative paths are found

    for number, row in rows(path, wanted):
        cwd = cwd or (home[0] if home else "")
        kind = row.get("type")
        if kind in ("file-history-snapshot", "file-history-delta"):
            if kind == "file-history-snapshot":
                backups = as_dict(as_dict(row.get("snapshot")).get("trackedFileBackups")).items()
            else:
                backups = [(row.get("trackingPath"), row.get("backup"))]
            for where, item in backups:
                item = as_dict(item)
                stored, stamp = item.get("backupFileName"), item.get("backupTime")
                if not where or (where, stored, stamp) in seen:
                    continue
                seen.add((where, stored, stamp))
                real = item.get("realParentDir")
                full = norm(real + "/" + norm(where).rsplit("/", 1)[-1]) if real else absolute(where, cwd)
                if stored and re.fullmatch(r"[\w@.-]+", stored):
                    events.append(Event(seconds(stamp), number, full, "backup", "confirmed", f"{name}:{number}",
                                        {"file": str(history / path.stem / stored)}))
            continue
        content = as_dict(row.get("message")).get("content")
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use" and block.get("name") in ("Write", "Edit", "MultiEdit", "Read", "Bash"):
                calls.setdefault(block.get("id"), (seconds(row.get("timestamp")), number, name, block["name"],
                                                   as_dict(block.get("input")), row.get("cwd") or cwd))
            elif block.get("type") == "tool_result" and block.get("tool_use_id") in calls:
                results.setdefault(block["tool_use_id"], (seconds(row.get("timestamp")), number, bool(block.get("is_error")),
                                                          block.get("content"), row.get("toolUseResult")))
    return calls, results, events


def claude_events(ident, call, result):
    """File events of one tool call."""
    at, number, name, tool, given, cwd = call
    done = result is not None
    if done and result[2]:
        return
    status, meta, content = ("confirmed", as_dict(result[4]), result[3]) if done else ("pending", {}, None)
    time, order = (result[0] or at, result[1]) if done else (at, number)

    def event(path, kind, **data):
        return Event(time, order, path, kind, status, f"{name}:{number}", data)

    if tool == "Bash":
        if meta.get("interrupted"):
            status = "pending"
        for kind, path, text in heredocs(str(given.get("command") or ""), cwd):
            yield event(path, kind, text=text, shell=True)
        return
    path = absolute(str(given.get("file_path") or ""), cwd)
    if not path:
        return
    if tool == "Write":
        text = meta.get("content") if isinstance(meta.get("content"), str) else given.get("content")
        if isinstance(text, str):
            yield event(path, "write", text=text)
    elif tool in ("Edit", "MultiEdit"):
        edits = given.get("edits") if isinstance(given.get("edits"), list) else [given]
        pairs = [(str(as_dict(e).get("old_string") or ""), str(as_dict(e).get("new_string") or ""), bool(as_dict(e).get("replace_all"))) for e in edits]
        if tool == "Edit" and isinstance(meta.get("oldString"), str) and isinstance(meta.get("newString"), str):
            pairs = [(meta["oldString"], meta["newString"], bool(meta.get("replaceAll")))]
        before = meta.get("originalFile")
        yield event(path, "edit", pairs=pairs, before=before if isinstance(before, str) else None, hunks=claude_hunks(meta.get("structuredPatch")))
    elif tool == "Read" and done:
        for block in content if isinstance(content, list) else []:
            source = as_dict(as_dict(block).get("source"))
            if as_dict(block).get("type") == "image" and source.get("data"):
                try:
                    data = base64.b64decode(source["data"])
                except (binascii.Error, ValueError):
                    continue
                yield event(path, "image", bytes=data, media=source.get("media_type"), size=as_dict(meta.get("file")).get("originalSize"))
                return
        data = read_data(given, content, meta)
        if data:
            yield event(path, "read", **data)


def claude_hunks(patch):
    out = []
    for hunk in patch if isinstance(patch, list) else []:
        hunk = as_dict(hunk)
        if isinstance(hunk.get("oldStart"), int) and isinstance(hunk.get("lines"), list):
            out.append((hunk["oldStart"], [str(x) for x in hunk["lines"]]))
    return out


def diff_hunks(diff):
    """[(first old line, marked lines)] of a unified diff."""
    out = []
    for line in (diff or "").split("\n"):
        m = re.match(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", line)
        if m:
            start = int(m[1]) + (1 if m[2] == "0" else 0)  # "-5,0" means "after line 5"
            out.append((start, []))
        elif out and line[:1] in (" ", "+", "-", "\\"):
            out[-1][1].append(line)
    return out


def codex_log(path, words):
    """File events of one Codex rollout log."""
    cwd, seen, inside = "", set(), False

    def wanted(line):
        head = line[:HEAD]                            # the record type comes first, before any content
        if b'"session_meta"' in head or b'"turn_context"' in head:
            return True
        if b'"FileChange"' not in head and b'"patch_apply_end"' not in head:
            return False
        return inside or words.inside(line)

    for number, row in rows(path, wanted):
        body = as_dict(row.get("payload"))
        if row.get("type") in ("session_meta", "turn_context"):
            cwd = body.get("cwd") or cwd
            inside = any(words.inside(json.dumps(cwd, ensure_ascii=flag).encode()) for flag in (True, False))
            continue
        item = as_dict(body.get("item")) if body.get("type") == "item_completed" else body
        if item.get("type") == "FileChange":
            ident, good = item.get("id"), item.get("status") == "completed"
        elif item.get("type") == "patch_apply_end":
            ident, good = item.get("call_id"), item.get("success") is True
        else:
            continue
        if not good or ident in seen:
            continue
        seen.add(ident)
        for where, change in as_dict(item.get("changes")).items():
            change, full = as_dict(change), absolute(where, cwd)
            base = (seconds(row.get("timestamp")), number, full)
            tail = ("confirmed", f"{path.name}:{number}")
            if change.get("type") == "add":
                yield Event(*base, "write", *tail, {"text": change.get("content") or ""})
            elif change.get("type") == "delete":
                yield Event(*base, "delete", *tail, {"text": change.get("content")})
            elif change.get("type") == "update":
                moved = change.get("move_path")
                yield Event(*base, "patch", *tail, {"hunks": diff_hunks(change.get("unified_diff")), "to": absolute(moved, cwd) if moved else None})


def scan_one(job):
    kind, path, words, history, target = job
    if kind == "codex":
        return {}, {}, [e for e in codex_log(path, words) if target.split(e.path) or (e.data.get("to") and target.split(e.data["to"]))]
    calls, results, events = claude_log(path, words, history)
    kept = {}
    for ident, call in calls.items():
        if call[3] == "Bash":
            if any(target.split(p) for _, p, _ in heredocs(str(call[4].get("command") or ""), call[5])):
                kept[ident] = call
        elif target.split(absolute(str(call[4].get("file_path") or ""), call[5])):
            kept[ident] = call
    return kept, {i: r for i, r in results.items() if i in kept}, [e for e in events if target.split(e.path)]


def find_logs(claude_home, codex_home, session="", since=0.0):
    out = []
    places = [("claude", claude_home / "projects")] if claude_home else []
    places += [("codex", codex_home / name) for name in ("sessions", "archived_sessions")] if codex_home else []
    for kind, folder in places:
        for path in folder.rglob("*.jsonl") if folder.is_dir() else []:
            if session and session not in path.as_posix():
                continue
            try:
                info = path.stat()
            except OSError:
                continue
            if info.st_mtime >= since:
                out.append((info.st_size, kind, path))
    return [(k, p) for _, k, p in sorted(out, key=lambda x: (-x[0], str(x[2])))]


def collect(target, claude_home=None, codex_home=None, session="", since=0.0, workers=0):
    """(events in time order, number of logs looked at)"""
    found = find_logs(claude_home, codex_home, session, since)
    history = (claude_home or Path()) / "file-history"
    events = gather(target, found, Words(target.needle), history, workers)
    if not events:
        events = gather(target, found, Words(target.needle, any_case=True), history, workers)
    return events, len(found)


def gather(target, found, words, history, workers):
    jobs = [(kind, path, words, history, target) for kind, path in found]
    workers = workers or min(4, os.cpu_count() or 1)
    if workers > 1 and len(jobs) > 8:
        with ProcessPoolExecutor(workers) as pool:
            parts = list(pool.map(scan_one, jobs))    # largest logs first, one at a time, so the readers stay busy
    else:
        parts = [scan_one(j) for j in jobs]
    calls, results, events = {}, {}, []
    for part in parts:                                # a resumed session repeats old rows, so ids are merged
        for ident, call in part[0].items():
            calls.setdefault(ident, call)
        for ident, result in part[1].items():
            results.setdefault(ident, result)
        events += part[2]
    for ident, call in calls.items():
        events += [e for e in claude_events(ident, call, results.get(ident)) if target.split(e.path)]
    return sorted(events, key=lambda e: (e.time, e.source.rsplit(":", 1)[0], e.order))
