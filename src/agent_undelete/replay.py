"""Rebuild each file from its events, in time order, and say how much of the result is proven.

complete      every byte came from a confirmed write, edit or stored backup
text          every line was seen, but the log does not hold the line endings or the final newline
probable      the lines look whole, but the log does not prove where the file ended
outdated      a full copy exists, but a later change is known that could not be applied to it
partial       only some lines were ever seen
unconfirmed   a write was requested and the log holds no result for it
"""
import re
from dataclasses import dataclass, field
from pathlib import Path

GOOD = ("complete", "text", "probable")
ORDER = GOOD + ("outdated", "partial", "unconfirmed")


@dataclass
class Version:
    status: str
    data: bytes
    time: float
    source: str
    how: str
    note: str = ""


@dataclass
class Picture:
    data: bytes
    media: str
    time: float
    source: str
    original: bool                 # the stored bytes have the size of the file on disk


@dataclass
class Recovered:
    path: str
    status: str = ""
    latest: Version = None
    older: list = field(default_factory=list)
    unconfirmed: list = field(default_factory=list)
    pictures: list = field(default_factory=list)
    missing: list = field(default_factory=list)       # [(first, last)], last None = up to an unknown end
    total: int = None
    deleted_at: float = None
    notes: list = field(default_factory=list)


def lf(text):
    return text.replace("\r\n", "\n")


def same(a, b):
    """Equal apart from line endings and one final newline."""
    a, b = lf(a), lf(b)
    return (a[:-1] if a.endswith("\n") else a) == (b[:-1] if b.endswith("\n") else b)


def split_lines(text):
    lines = lf(text).split("\n")
    return lines[:-1] if lines[-1] == "" else lines


def replace_pairs(text, pairs):
    """The text after the edits, or None when one of them has no unambiguous place in it."""
    crlf = "\r\n" in text
    if crlf and re.search(r"(?<!\r)\n", text):       # mixed endings: only an exact match is safe
        crlf = False
    else:
        text = lf(text)
        pairs = [(lf(old), lf(new), every) for old, new, every in pairs]
    for old, new, every in pairs:
        if old == "":
            if text:
                return None
            text = new
            continue
        count = text.count(old)
        if count == 0 or (count > 1 and not every):
            return None
        if new == "" and not old.endswith("\n") and old + "\n" in text and text.count(old + "\n") == count:
            old += "\n"                              # Claude Code removes the emptied line as well
        text = text.replace(old, new)
    return text.replace("\n", "\r\n") if crlf else text


def apply_hunks(text, hunks):
    """The text after a diff, or None when its old lines are not where the diff says."""
    crlf = "\r\n" in text and not re.search(r"(?<!\r)\n", text)
    lines = (lf(text) if crlf else text).split("\n")
    shift = 0
    for start, marked in hunks:
        old, new, end_old, end_new, last = [], [], True, True, ""
        for line in marked:
            sign, body = line[:1], line[1:]
            if sign == "\\":
                end_old, end_new = end_old and last == "+", end_new and last == "-"
                continue
            last = sign
            if sign in (" ", "-"):
                old.append(body)
            if sign in (" ", "+"):
                new.append(body)
        at = start - 1 + shift
        if crlf:
            old, new = [x.rstrip("\r") for x in old], [x.rstrip("\r") for x in new]
        if at < 0 or lines[at:at + len(old)] != old:
            return None
        rest = lines[at + len(old):]
        if end_new and not end_old:
            rest = [""]
        elif end_old and not end_new and rest == [""]:
            rest = []
        lines = lines[:at] + new + rest
        shift += len(new) - len(old)
    text = "\n".join(lines)
    return text.replace("\n", "\r\n") if crlf else text


class File:
    """The state of one path while its events are replayed."""

    def __init__(self, path):
        self.out = Recovered(path)
        self.text, self.raw = None, None              # raw: bytes that are not UTF-8 text
        self.status, self.how, self.at, self.source = "", "", 0.0, ""
        self.problem = ""
        self.seen, self.total = {}, None              # line number -> text, when no full copy is known
        self.asked_all = False

    def has(self):
        return self.text is not None or self.raw is not None

    def bytes(self):
        return self.raw if self.raw is not None else self.text.encode("utf-8", "surrogatepass")

    def keep_old(self):
        if self.has():
            version = Version("outdated" if self.problem else self.status, self.bytes(), self.at, self.source, self.how)
            if not self.out.older or self.out.older[-1].data != version.data:
                self.out.older.append(version)

    def put(self, event, text, status, how, raw=None):
        if self.has() and self.bytes() != (raw if raw is not None else text.encode("utf-8", "surrogatepass")):
            self.keep_old()
        self.text, self.raw, self.status, self.how = text, raw, status, how
        self.at, self.source, self.problem = event.time, event.source, ""
        self.seen, self.total, self.asked_all = {}, None, False
        self.out.deleted_at = None

    def lose(self, event, why):
        """A change is known that the full copy cannot follow."""
        if self.has():
            self.problem = why
        self.out.notes.append(f"{event.source}: {why}")

    def apply(self, e):
        if e.status == "pending":
            if e.kind in ("write", "append") and e.data["text"] is not None:
                self.out.unconfirmed.append(Version("unconfirmed", e.data["text"].encode("utf-8", "surrogatepass"), e.time, e.source, e.kind))
            else:
                self.out.notes.append(f"{e.source}: a requested {e.kind} has no result in the log and was not applied")
            return
        getattr(self, "on_" + e.kind)(e)

    def on_write(self, e):
        self.put(e, e.data["text"], "complete", "shell command" if e.data.get("shell") else "write")

    def on_append(self, e):
        if self.text is None or self.problem:
            self.lose(e, "text was appended to a file whose earlier content is unknown")
        else:
            self.put(e, self.text + e.data["text"], self.status, "append")

    def on_backup(self, e):
        try:
            raw = Path(e.data["file"]).read_bytes()
        except OSError:
            return
        if self.has() and self.bytes() == raw and not self.problem:
            self.status = "complete"
            return
        try:
            self.put(e, raw.decode("utf-8"), "complete", "stored backup")
        except UnicodeDecodeError:
            self.put(e, None, "complete", "stored backup", raw)

    def on_delete(self, e):
        text = e.data.get("text")
        if isinstance(text, str) and not (self.text is not None and self.text == text):
            self.put(e, text, "complete", "content stored with the deletion")
        self.out.deleted_at = e.time

    def on_edit(self, e):
        before = e.data["before"]
        base, status = (self.text, self.status) if self.text is not None and not self.problem else (None, "")
        if before is not None and (base is None or not same(before, base)):
            base, status = before, "complete" if "\r\n" in before else "text"
        after = replace_pairs(base, e.data["pairs"]) if base is not None else None
        if after is None and base is not None and e.data["hunks"]:
            after = apply_hunks(base, e.data["hunks"])
        if after is not None:
            if before is not None and base is before and self.text is not None:
                self.keep_old()
            self.put(e, after, status, "edit")
            return
        self.lose(e, "an edit could not be applied to the known content" if self.has() else "an edit was made to a file whose full content was not seen before it")
        self.shift(e.data["hunks"])

    def on_patch(self, e):
        after = apply_hunks(self.text, e.data["hunks"]) if self.text is not None and not self.problem else None
        if after is not None:
            self.put(e, after, self.status, "patch")
            return
        self.lose(e, "a patch could not be applied to the known content" if self.has() else "a patch was made to a file whose full content was not seen before it")
        self.shift(e.data["hunks"])

    def shift(self, hunks):
        """Move the known lines the way the diff moved them and add the lines the diff shows."""
        if not hunks:
            self.seen, self.total, self.asked_all = {}, None, False
            return
        moved = 0
        for start, marked in hunks:
            old = sum(x[:1] in (" ", "-") for x in marked)
            new = [x[1:].rstrip("\r") for x in marked if x[:1] in (" ", "+")]
            start += moved
            grow = len(new) - old
            self.seen = {(n if n < start else n + grow): t for n, t in self.seen.items() if n < start or n >= start + old}
            self.seen.update({start + i: t for i, t in enumerate(new)})
            self.total = self.total + grow if self.total is not None else None
            moved += grow

    def on_read(self, e):
        start, lines, total = e.data["start"], e.data["lines"], e.data["total"]
        if self.text is not None and not self.problem:
            known = split_lines(self.text)
            if known[start - 1:start - 1 + len(lines)] == lines or (start == 1 and same("\n".join(lines), self.text)):
                if total is None or total in (len(known), len(known) + 1):
                    return                            # the read agrees with what is known
        if self.raw is not None and not self.problem:
            return
        fresh = {start + i: t for i, t in enumerate(lines)}
        clash = any(self.seen.get(n, t) != t for n, t in fresh.items()) or (total is not None and self.total is not None and total != self.total)
        if clash:
            self.seen, self.total, self.asked_all = {}, None, False
        self.seen.update(fresh)
        self.total = total if total is not None else self.total
        self.asked_all = self.asked_all or e.data["asked_all"]
        last = max(self.seen, default=0)
        whole = len(self.seen) == last and (self.total is not None and last >= self.total or self.total is None and self.asked_all)
        if whole:
            crlf = self.text is not None and "\r\n" in self.text
            cut = any(len(t) >= 2000 and t.endswith("[truncated]") for t in self.seen.values())
            text = "\n".join(self.seen[n] for n in range(1, last + 1))
            text += "\n" if text and not text.endswith("\n") else ""
            self.put(e, text.replace("\n", "\r\n") if crlf else text, "text" if self.total is not None and not cut else "probable", "read")
        elif self.has() and not self.problem:
            self.lose(e, "a later partial read shows different content")
        else:
            self.at, self.source = (self.at or e.time), (self.source or e.source)

    def on_image(self, e):
        if all(p.data != e.data["bytes"] for p in self.out.pictures):
            self.out.pictures.append(Picture(e.data["bytes"], e.data["media"] or "", e.time, e.source, e.data["size"] == len(e.data["bytes"])))

    def gaps(self):
        out, last = [], max(self.seen, default=0)
        end = max(last, self.total or 0)
        n = 1
        while n <= end:
            if n in self.seen:
                n += 1
                continue
            first = n
            while n <= end and n not in self.seen:
                n += 1
            out.append((first, n - 1))
        if self.total is None:
            out.append((end + 1, None))
        return out

    def finish(self):
        out = self.out
        if self.has():
            out.status = "outdated" if self.problem else self.status
            out.latest = Version(out.status, self.bytes(), self.at, self.source, self.how, self.problem)
        elif self.seen:
            out.status, out.missing, out.total = "partial", self.gaps(), self.total
            out.latest = Version("partial", self.partial_text().encode("utf-8", "surrogatepass"), self.at, self.source, "read")
        elif out.unconfirmed:
            out.status = "unconfirmed"
        latest = out.latest.data if out.latest else None
        out.older = [v for v in out.older if v.data != latest]
        return out

    def partial_text(self):
        holes, rows, n = {a: b for a, b in self.gaps()}, [], 1
        end = max(max(self.seen, default=0), self.total or 0)
        while n <= end:
            if n in holes:
                rows.append(f"[[ agent-undelete: lines {n} to {holes[n]} were never seen ]]")
                n = holes[n] + 1
            else:
                rows.append(self.seen[n])
                n += 1
        if self.total is None:
            rows.append(f"[[ agent-undelete: the log does not show what follows line {end} ]]")
        return "\n".join(rows) + "\n"


def replay(events, key):
    """{path key: Recovered} from events that are already in time order."""
    files = {}

    def at(path):
        return files.setdefault(key(path), File(path))

    for e in events:
        file = at(e.path)
        file.apply(e)
        if e.kind == "patch" and e.status == "confirmed" and e.data.get("to") and key(e.data["to"]) != key(e.path):
            if file.has() and not file.problem:
                at(e.data["to"]).put(e, file.text, file.status, "renamed by a patch", file.raw)
            else:
                at(e.data["to"]).lose(e, "the file was renamed from " + e.path)
            file.out.deleted_at = e.time
    return {k: f.finish() for k, f in files.items()}
