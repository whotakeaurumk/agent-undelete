"""Find files that the logs know and the disk no longer has. Only names are collected here, no content."""
import json
import os
import re
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass

from .logs import TOOL_ID, as_dict, find_logs, seconds
from .paths import DRIVE, absolute, key

FAILED = re.compile(rb'"is_error"\s*:\s*true')
TOOLS = ("Write", "Edit", "MultiEdit", "Read")


@dataclass
class Folder:
    path: str
    whole: bool                    # the folder itself is gone, not only files in it
    files: int = 0
    last: float = 0.0


def idents(line):
    """The tool call ids in a result line. Lines can hold megabytes of picture data, so the regex starts only where the key is."""
    at = line.find(b'"tool_use_id"')
    while at >= 0:
        m = TOOL_ID.match(line, at)
        if m:
            yield m[1].decode("utf-8", "replace")
        at = line.find(b'"tool_use_id"', at + 1)


def claude_paths(path):
    """{path: last time} of the files a successful call wrote, edited or read."""
    asked, out = {}, {}
    with path.open("rb") as handle:
        for line in handle:
            if b'"tool_result"' in line:
                if not asked:
                    continue
                for ident in idents(line):
                    name, at = asked.pop(ident, ("", 0.0))
                    if name and not (b'"is_error"' in line and FAILED.search(line)):
                        out[name] = max(at, out.get(name, 0.0))
            elif b'"tool_use"' in line and b'"file_path"' in line:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                content = as_dict(as_dict(row).get("message")).get("content")
                for block in content if isinstance(content, list) else []:
                    block = as_dict(block)
                    where = as_dict(block.get("input")).get("file_path")
                    if block.get("type") == "tool_use" and block.get("name") in TOOLS and isinstance(where, str) and where:
                        asked[block.get("id")] = (absolute(where, row.get("cwd") or ""), seconds(row.get("timestamp")))
    return out


def codex_paths(path):
    cwd, out = "", {}
    with path.open("rb") as handle:
        for line in handle:
            head = line[:600]                          # the record type comes first, before any content
            if not any(m in head for m in (b'"session_meta"', b'"turn_context"', b'"FileChange"', b'"patch_apply_end"')):
                continue
            try:
                row = as_dict(json.loads(line))
            except ValueError:
                continue
            body = as_dict(row.get("payload"))
            if row.get("type") in ("session_meta", "turn_context"):
                cwd = body.get("cwd") or cwd
                continue
            item = as_dict(body.get("item")) if body.get("type") == "item_completed" else body
            if (item.get("type") == "FileChange" and item.get("status") == "completed") or (item.get("type") == "patch_apply_end" and item.get("success") is True):
                for where, change in as_dict(item.get("changes")).items():
                    name = absolute(as_dict(change).get("move_path") or where, cwd)
                    out[name] = max(seconds(row.get("timestamp")), out.get(name, 0.0))
    return out


def read_one(job):
    kind, path = job
    try:
        return codex_paths(path) if kind == "codex" else claude_paths(path)
    except OSError:
        return {}


def checkable(path):
    """Whether this computer can say if the file exists. A path from another system or an unplugged drive proves nothing."""
    if path.startswith("//"):
        return False
    if os.name == "nt":
        return bool(DRIVE.match(path)) and os.path.isdir(path[:3])
    return path.startswith("/")


def group(paths, exists=os.path.lexists, can_check=checkable):
    """([Folder], paths that could not be checked). Files are grouped under the highest folder that is gone."""
    known, folders, skipped = {}, {}, 0

    def there(path):
        if path not in known:
            known[path] = exists(path)
        return known[path]

    for path, last in paths.items():
        if not can_check(path):
            skipped += 1
            continue
        if there(path):
            continue
        parts = path.split("/")
        parents = ["/".join(parts[:n]) for n in range(2, len(parts))]
        gone = next((p for p in parents if p and not there(p)), None)
        where = gone or (parents[-1] if parents else "/")
        folder = folders.setdefault((key(where), gone is not None), Folder(where, gone is not None))
        folder.files += 1
        folder.last = max(folder.last, last)
    return sorted(folders.values(), key=lambda f: -f.last), skipped


def find_lost(claude_home, codex_home, session="", since=0.0, workers=0):
    """([Folder], paths that could not be checked, number of logs)"""
    jobs = find_logs(claude_home, codex_home, session, since)
    workers = workers or min(4, os.cpu_count() or 1)
    if workers > 1 and len(jobs) > 8:
        with ProcessPoolExecutor(workers) as pool:
            parts = list(pool.map(read_one, jobs))
    else:
        parts = [read_one(j) for j in jobs]
    paths, names = {}, {}
    for part in parts:
        for path, last in part.items():
            name = names.setdefault(key(path), path)
            paths[name] = max(last, paths.get(name, 0.0))
    return (*group(paths), len(jobs))
