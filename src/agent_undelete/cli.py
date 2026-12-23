"""agent-undelete: bring deleted files back from local Claude Code and Codex session logs."""
import argparse
import hashlib
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

from . import __version__
from .logs import collect
from .lost import find_lost
from .paths import Target, key, safe
from .replay import GOOD, ORDER, replay

SUFFIX = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}
MEANING = {
    "complete": "every byte is proven by the log",
    "text": "all lines are there, line endings or the final newline may differ",
    "probable": "looks whole, but the log does not prove where the file ended",
    "outdated": "full copy of an older state, a later change could not be applied",
    "partial": "only some lines were ever seen",
    "unconfirmed": "a write was requested, the log holds no result for it",
}


def when(stamp):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stamp)) if stamp else "unknown time"


def names(files, target):
    """{path key: relative output path}. Files of different lost folders with the same name stay apart."""
    split = {k: target.split(f.path) for k, f in files.items()}
    split = {k: s for k, s in split.items() if s}
    roots = sorted({key(s[0]): s[0] for s in split.values()}.items())
    label = {k: "" if len(roots) == 1 else safe(root.replace(":", "")).replace("/", "_") + "/" for k, root in roots}
    return {k: label[key(root)] + safe(rel) for k, (root, rel) in split.items()}


class Output:
    """Writes into a new folder only, and never writes the same name twice."""

    def __init__(self, folder):
        self.folder, self.used = Path(folder), set()

    def write(self, rel, data):
        path, n = Path(rel), 1
        while path.as_posix().casefold() in self.used:
            n += 1
            path = Path(rel).with_name(f"{Path(rel).stem}.{n}{Path(rel).suffix}")
        self.used.add(path.as_posix().casefold())
        full = self.folder / path
        full.parent.mkdir(parents=True, exist_ok=True)
        with full.open("xb") as handle:
            handle.write(data)
        return path.as_posix()


def summary(files, named):
    count = Counter(f.status for k, f in files.items() if k in named and f.status)
    pictures = sum(len(files[k].pictures) for k in named)
    lines = [f"  {count[s]:6}  {s:12} {MEANING[s]}" for s in ORDER if count[s]]
    if pictures:
        lines.append(f"  {pictures:6}  {'pictures':12} as they were shown to the agent")
    return lines


def write_all(files, named, folder, older):
    out, report = Output(folder), []
    for k, rel in sorted(named.items(), key=lambda x: x[1]):
        f = files[k]
        row = {"path": f.path, "status": f.status or "pictures only", "written": []}
        if f.latest:
            v = f.latest
            place = f"files/{rel}" if v.status in GOOD else f"review/{rel}.{v.status}"
            row["written"].append(out.write(place, v.data))
            row.update(sha256=hashlib.sha256(v.data).hexdigest(), bytes=len(v.data), time=when(v.time), source=v.source, how=v.how)
            if v.note:
                row["why"] = v.note
        if f.missing:
            row.update(missing_lines=f.missing, total_lines=f.total)
        if f.deleted_at:
            row["deleted_at"] = when(f.deleted_at)
        for v in f.unconfirmed:
            row["written"].append(out.write(f"review/{rel}.unconfirmed", v.data))
        if older:
            row["older"] = [{"file": out.write(f"older/{rel}/{n:03}{Path(rel).suffix}", v.data), "time": when(v.time), "status": v.status, "source": v.source}
                            for n, v in enumerate(f.older, 1)]
        elif f.older:
            row["older_versions"] = len(f.older)
        for n, p in enumerate(f.pictures, 1):
            stem = Path(rel)
            name = stem.with_name(stem.stem + ("" if n == 1 else f".{n}") + SUFFIX.get(p.media, stem.suffix or ".img"))
            row.setdefault("pictures", []).append({"file": out.write(f"files/{name.as_posix()}", p.data), "time": when(p.time), "source": p.source,
                                                   "original_bytes": p.original})
        if f.notes:
            row["notes"] = f.notes
        report.append(row)
    text = json.dumps({"tool": f"agent-undelete {__version__}", "files": report}, ensure_ascii=False, indent=1)
    out.write("report.json", text.encode("utf-8", "surrogatepass"))
    return report


def parser():
    p = argparse.ArgumentParser(prog="agent-undelete", description="Recover deleted files from local Claude Code and Codex session logs. "
                                "Works offline, never changes a log, never runs a logged command.")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True)
    for name, text in (("lost", "list folders with files that are in the logs but no longer on the disk, write nothing"),
                       ("scan", "show what can be recovered, write nothing"), ("recover", "write the recovered files into a new folder")):
        c = sub.add_parser(name, help=text, description=text)
        if name != "lost":
            c.add_argument("target", help="the lost folder or file: a full path, or the last part of one such as notes/drafts")
        if name == "lost":
            c.add_argument("--all", action="store_true", help="show every folder, not only the 30 newest")
        elif name == "recover":
            c.add_argument("--out", required=True, help="output folder, must be new or empty")
            c.add_argument("--older", action="store_true", help="also write the older versions of each file")
        else:
            c.add_argument("--files", action="store_true", help="list every file, not only the totals")
        c.add_argument("--session", default="", help="only logs whose path contains this text, such as a session id")
        c.add_argument("--days", type=float, default=0, help="only logs changed in the last N days")
        c.add_argument("--only", choices=("claude", "codex"), help="read only one agent's logs")
        c.add_argument("--claude-home", default=os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude"))
        c.add_argument("--codex-home", default=os.environ.get("CODEX_HOME") or str(Path.home() / ".codex"))
        c.add_argument("--workers", type=int, default=0, help="parallel readers (default: up to 4)")
    return p


def show_lost(a, homes, since):
    print("Reading the logs. This can take a minute for each 15 GB.", file=sys.stderr, flush=True)
    folders, skipped, looked = find_lost(*homes, a.session, since, a.workers)
    print(f"{looked} logs read, {sum(f.files for f in folders)} missing files in {len(folders)} places")
    shown = folders if a.all else folders[:30]
    for f in shown:
        print(f"  {when(f.last)[:16]}  {f.files:5}  {f.path}" + ("" if f.whole else "   (folder exists, files missing)"))
    if len(shown) < len(folders):
        print(f"  ... {len(folders) - len(shown)} older places, use --all")
    if skipped:
        print(f"{skipped} files are on a drive or system this computer cannot check.")
    if not folders:
        return 1
    print("Missing can also mean moved or renamed. Next: agent-undelete scan FOLDER --files")
    return 0


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    a = parser().parse_args(argv)
    homes = (None if a.only == "codex" else Path(a.claude_home), None if a.only == "claude" else Path(a.codex_home))
    since = time.time() - a.days * 86400 if a.days else 0.0
    if a.command == "lost":
        return show_lost(a, homes, since)
    if a.command == "recover" and Path(a.out).exists() and (not Path(a.out).is_dir() or any(Path(a.out).iterdir())):
        print(f"error: {a.out} already has content. Choose a new or empty folder.", file=sys.stderr)
        return 2
    try:
        target = Target(a.target)
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    events, looked = collect(target, *homes, a.session, since, a.workers)
    files = replay(events, key)
    named = names({k: f for k, f in files.items() if f.status or f.pictures}, target)
    print(f"{looked} logs read, {len(named)} files found for {a.target}")
    if not named:
        return 1
    print("\n".join(summary(files, named)))
    if a.command == "scan":
        for k, rel in sorted(named.items(), key=lambda x: x[1]) if a.files else []:
            f = files[k]
            lines = "".join(f" {x}-{y or '?'}" for x, y in f.missing)
            print(f"  {f.status or 'picture':12} {rel}" + (f"   missing lines{lines}" if lines else ""))
        print("Nothing was written. Use `agent-undelete recover TARGET --out NEW_FOLDER` to write the files.")
        return 0
    write_all(files, named, a.out, a.older)
    print(f"Written to {a.out}. Files that need a look are in review/, details are in report.json.")
    return 0
