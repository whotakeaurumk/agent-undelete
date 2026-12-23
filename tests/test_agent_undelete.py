"""python -m unittest discover -s tests   Every log here is made up. No real session is read."""
import base64
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agent_undelete.cli import main  # noqa: E402
from agent_undelete.logs import heredocs  # noqa: E402
from agent_undelete.lost import claude_paths, group  # noqa: E402
from agent_undelete.paths import Target, absolute, safe  # noqa: E402

ROOT = "C:\\work\\lost\\"
IMAGE = b"\x89PNG not a real picture"


class Log:
    """A small Claude Code home folder built row by row."""

    def __init__(self, base, session="s1"):
        self.home, self.session, self.n, self.files = Path(base) / "home", session, 0, {}

    def row(self, data, log=None):
        self.n += 1
        row = {"timestamp": f"2026-01-01T10:{self.n // 60:02}:{self.n % 60:02}.000Z", "cwd": "C:\\work", **data}
        self.files.setdefault(log or f"projects/p/{self.session}.jsonl", []).append(row)
        return row

    def call(self, name, given, content="ok", meta=None, error=False, answer=True, log=None):
        ident = f"toolu_{self.session}_{self.n}"
        self.row({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": ident, "name": name, "input": given}]}}, log)
        if answer:
            row = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": ident, "content": content, "is_error": error}]}}
            self.row({**row, **({"toolUseResult": meta} if meta else {})}, log)

    def write(self, name, text, **more):
        self.call("Write", {"file_path": ROOT + name, "content": text}, **more)

    def edit(self, name, old, new, before=None, patch=None, **more):
        self.call("Edit", {"file_path": ROOT + name, "old_string": old, "new_string": new},
                  meta={"filePath": ROOT + name, "oldString": old, "newString": new, "originalFile": before, "structuredPatch": patch or []}, **more)

    def read(self, name, lines, start=1, total=None, **more):
        numbered = "\n".join(f"{n}\t{t}" for n, t in enumerate(lines, start))
        meta = {"type": "text", "file": {"filePath": ROOT + name, "content": "\n".join(lines), "startLine": start, "numLines": len(lines), "totalLines": total}}
        self.call("Read", {"file_path": ROOT + name}, numbered, meta if total else None, **more)

    def save(self):
        for name, rows in self.files.items():
            path = self.home / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", "utf-8")


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.log = Log(self.base)

    def recover(self, target="C:/work/lost", *more, code=0):
        self.log.save()
        self.out = self.base / f"out{len(list(self.base.glob('out*')))}"
        with redirect_stdout(io.StringIO()):
            got = main(["recover", target, "--out", str(self.out), "--claude-home", str(self.log.home), "--codex-home", str(self.base / "codex"), "--workers", "1", *more])
        self.assertEqual(got, code)
        if code:
            return {}
        return {r["path"].rsplit("/", 1)[-1]: r for r in json.loads((self.out / "report.json").read_text("utf-8"))["files"]}

    def data(self, name):
        return (self.out / name).read_bytes()


class Text(Case):
    def test_write_and_edit(self):
        self.log.write("a.md", "one\ntwo\n")
        self.log.edit("a.md", "two", "three")
        self.assertEqual(self.recover()["a.md"]["status"], "complete")
        self.assertEqual(self.data("files/a.md"), b"one\nthree\n")

    def test_windows_line_endings_survive_an_edit(self):
        self.log.write("a.ini", "[x]\r\nn=1\r\n")
        self.log.edit("a.ini", "[x]\nn=1", "[x]\nn=2")
        self.recover()
        self.assertEqual(self.data("files/a.ini"), b"[x]\r\nn=2\r\n")

    def test_refused_and_unanswered_writes(self):
        self.log.write("no.txt", "refused", error=True)
        self.log.write("keep.txt", "old")
        self.log.write("keep.txt", "new", error=True)
        self.log.write("maybe.txt", "no result", answer=False)
        rows = self.recover()
        self.assertNotIn("no.txt", rows)
        self.assertEqual(self.data("files/keep.txt"), b"old")
        self.assertEqual(rows["maybe.txt"]["status"], "unconfirmed")
        self.assertEqual(self.data("review/maybe.txt.unconfirmed"), b"no result")
        self.assertFalse((self.out / "files/maybe.txt").exists())

    def test_read_then_edit_then_newer_read(self):
        self.log.read("a.txt", ["red", "blue"], total=2)
        self.log.edit("a.txt", "blue", "green")
        self.assertEqual(self.recover()["a.txt"]["status"], "text")
        self.assertEqual(self.data("files/a.txt"), b"red\ngreen\n")
        self.log.read("a.txt", ["changed", "elsewhere"], total=2)
        self.recover("C:/work/lost", "--older")
        self.assertEqual(self.data("files/a.txt"), b"changed\nelsewhere\n")
        self.assertEqual(self.data("older/a.txt/002.txt"), b"red\ngreen\n")

    def test_partial_reads_name_the_missing_lines(self):
        self.log.read("gap.txt", ["1", "2"], total=5)
        self.log.read("gap.txt", ["5"], start=5, total=5)
        row = self.recover()["gap.txt"]
        self.assertEqual((row["status"], row["missing_lines"], row["total_lines"]), ("partial", [[3, 4]], 5))
        self.log.read("gap.txt", ["3", "4"], start=3, total=5)
        self.assertEqual(self.recover()["gap.txt"]["status"], "text")
        self.assertEqual(self.data("files/gap.txt"), b"1\n2\n3\n4\n5\n")

    def test_edit_that_does_not_fit_is_not_hidden(self):
        self.log.write("a.txt", "one\n")
        self.log.edit("a.txt", "changed by hand", "x")
        self.assertEqual(self.recover()["a.txt"]["status"], "outdated")
        self.assertFalse((self.out / "files").exists())
        self.assertEqual(self.data("review/a.txt.outdated"), b"one\n")

    def test_partial_read_that_disagrees_marks_the_copy_outdated(self):
        self.log.write("a.txt", "1\n2\n3\n")
        self.log.read("a.txt", ["two"], start=2, total=3)
        self.assertEqual(self.recover()["a.txt"]["status"], "outdated")

    def test_original_file_inside_an_edit_result(self):
        self.log.edit("a.txt", "wrong", "fixed", before="a wrong word\n")
        self.recover()
        self.assertEqual(self.data("files/a.txt"), b"a fixed word\n")

    def test_edit_of_an_unseen_file_keeps_the_lines_of_its_diff(self):
        self.log.edit("a.txt", "b", "B", patch=[{"oldStart": 7, "oldLines": 3, "newStart": 7, "newLines": 3, "lines": [" a", "-b", "+B", " c"]}])
        row = self.recover()["a.txt"]
        self.assertEqual((row["status"], row["missing_lines"]), ("partial", [[1, 6], [10, None]]))

    def test_logs_are_ordered_by_time_and_resumed_logs_count_once(self):
        self.log.write("a.txt", "x")
        self.log.edit("a.txt", "x", "xx", log="projects/p/s1/subagents/agent-1.jsonl")
        self.log.edit("a.txt", "xx", "xxx")
        first = self.log.files["projects/p/s1.jsonl"]
        self.log.files["projects/p/a-resumed.jsonl"] = list(first)
        self.recover()
        self.assertEqual(self.data("files/a.txt"), b"xxx")


class Sources(Case):
    def test_stored_backup_gives_exact_bytes(self):
        self.log.read("a.bin.txt", ["one", "two"], total=2)
        self.log.row({"type": "file-history-snapshot", "snapshot": {"trackedFileBackups": {
            "lost\\a.bin.txt": {"backupFileName": "0a@v1", "version": 1, "backupTime": "2026-01-01T11:00:00.000Z", "realParentDir": "C:\\work\\lost"}}}})
        store = self.log.home / "file-history/s1/0a@v1"
        store.parent.mkdir(parents=True)
        store.write_bytes(b"one\r\ntwo")
        self.assertEqual(self.recover()["a.bin.txt"]["status"], "complete")
        self.assertEqual(self.data("files/a.bin.txt"), b"one\r\ntwo")

    def test_backup_name_cannot_point_elsewhere(self):
        (self.base / "secret").write_text("x")
        self.log.write("a.txt", "a")
        self.log.row({"type": "file-history-snapshot", "snapshot": {"trackedFileBackups": {
            ROOT + "b.txt": {"backupFileName": "../../../secret", "backupTime": "2026-01-01T11:00:00Z"}}}})
        self.assertEqual(list(self.recover()), ["a.txt"])

    def test_pictures_keep_folder_name_and_versions(self):
        for name, data in (("i/a.png", IMAGE), ("i/a.png", IMAGE), ("i/a.png", IMAGE + b"2")):
            self.log.call("Read", {"file_path": ROOT + name}, [{"type": "image", "source": {"media_type": "image/png", "data": base64.b64encode(data).decode()}}],
                          {"type": "image", "file": {"originalSize": len(IMAGE)}})
        row = self.recover()["a.png"]
        self.assertEqual((self.data("files/i/a.png"), self.data("files/i/a.2.png")), (IMAGE, IMAGE + b"2"))
        self.assertEqual([p["original_bytes"] for p in row["pictures"]], [True, False])

    def test_codex_add_update_rename_delete(self):
        def item(n, changes, status="completed"):
            return {"timestamp": f"2026-01-01T12:00:0{n}Z", "type": "event_msg", "payload": {"type": "item_completed", "item": {
                "type": "FileChange", "id": f"c{n}", "status": status, "changes": changes}}}
        rows = [{"type": "session_meta", "payload": {"cwd": "C:\\work"}},
                item(1, {ROOT + "a.py": {"type": "add", "content": "x = 1\ny = 2\n"}, ROOT + "d.py": {"type": "add", "content": "bye\n"}}),
                item(2, {ROOT + "a.py": {"type": "update", "unified_diff": "@@ -1,2 +1,3 @@\n x = 1\n-y = 2\n+y = 3\n+z = 4\n", "move_path": ROOT + "b.py"}}),
                item(3, {ROOT + "b.py": {"type": "add", "content": "failed"}}, "failed"),
                item(4, {ROOT + "d.py": {"type": "delete", "content": "bye\n"}})]
        path = self.base / "codex/sessions/2026/r.jsonl"
        path.parent.mkdir(parents=True)
        path.write_text("\n".join(map(json.dumps, rows)), "utf-8")
        got = self.recover()
        self.assertEqual(self.data("files/b.py"), b"x = 1\ny = 3\nz = 4\n")
        self.assertEqual(self.data("files/d.py"), b"bye\n")
        self.assertIn("deleted_at", got["d.py"])

    def test_heredoc_is_read_not_run(self):
        text = "cat > '/c/work/lost/a.sh' <<'EOF'\necho $HOME\nEOF\n"
        self.log.call("Bash", {"command": text}, "")
        self.recover()
        self.assertEqual(self.data("files/a.sh"), b"echo $HOME\n")
        self.assertEqual(heredocs("cat > /w/a <<EOF\n$HOME\nEOF", "/w"), [])                 # expanded by the shell
        self.assertEqual(heredocs("cd x && cd y && cat > a <<'E'\n1\nE", "/w"), [])           # folder not certain
        self.assertEqual(heredocs("cd x && cat >> a <<'E'\n1\nE", "/w"), [("append", "/w/x/a", "1\n")])


class Search(Case):
    def test_target_typed_in_another_case(self):
        self.log.call("Write", {"file_path": "C:\\work\\LoSt\\a.txt", "content": "a"})
        self.assertEqual(self.recover("c:/WORK/lost")["a.txt"]["status"], "complete")

    def test_relative_backup_path_in_a_session_started_inside_the_folder(self):
        self.log.row({"type": "user", "cwd": "C:\\work\\lost", "message": {"content": "hi"}})
        self.log.row({"type": "file-history-delta", "trackingPath": "a.txt", "backup": {"backupFileName": "0b@v1", "backupTime": "2026-01-01T11:00:00Z"}, "cwd": ""})
        store = self.log.home / "file-history/s1/0b@v1"
        store.parent.mkdir(parents=True)
        store.write_bytes(b"kept")
        self.assertEqual(self.recover()["a.txt"]["status"], "complete")
        self.assertEqual(self.data("files/a.txt"), b"kept")

    def test_non_ascii_folder(self):
        self.log.call("Write", {"file_path": "C:\\work\\ışık\\a.txt", "content": "a"})
        self.assertEqual(list(self.recover("ışık")), ["a.txt"])


class Lost(Case):
    def test_missing_files_are_grouped_under_the_highest_missing_folder(self):
        disk = {"/w", "/w/kept", "/w/kept/here.txt"}
        paths = {"/w/gone/a/1.txt": 5.0, "/w/gone/b/2.txt": 9.0, "/w/kept/3.txt": 7.0, "/w/kept/here.txt": 8.0, "Q:/x/4.txt": 1.0}
        folders, skipped = group(paths, disk.__contains__, lambda p: p.startswith("/"))
        self.assertEqual([(f.path, f.whole, f.files, f.last) for f in folders], [("/w/gone", True, 2, 9.0), ("/w/kept", False, 1, 7.0)])
        self.assertEqual(skipped, 1)

    def test_failed_and_unanswered_calls_are_not_lost_files(self):
        self.log.write("a.txt", 'text with "is_error":true inside')
        self.log.read("never-there.txt", ["x"], error=True)
        self.log.write("b.txt", "x", answer=False)
        self.log.save()
        self.assertEqual(list(claude_paths(self.log.home / "projects/p/s1.jsonl")), ["C:/work/lost/a.txt"])

    def test_command(self):
        kept, gone = self.base / "kept.txt", self.base / "old" / "gone.txt"
        kept.write_text("x")
        for path in (kept, gone):
            self.log.call("Write", {"file_path": str(path), "content": "x"})
        self.log.save()
        text = io.StringIO()
        with redirect_stdout(text):
            code = main(["lost", "--claude-home", str(self.log.home), "--codex-home", str(self.base / "none"), "--workers", "1"])
        self.assertEqual(code, 0)
        self.assertIn("1 missing files in 1 places", text.getvalue())
        self.assertIn("/old", text.getvalue())


class Safety(Case):
    def test_output_folder_must_be_empty(self):
        self.log.write("a.txt", "a")
        self.log.save()
        (self.base / "full").mkdir()
        (self.base / "full/mine.txt").write_text("mine")
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = main(["recover", "C:/work/lost", "--out", str(self.base / "full"), "--claude-home", str(self.log.home)])
        self.assertEqual((code, len(list((self.base / "full").iterdir()))), (2, 1))

    def test_names_cannot_leave_the_output(self):
        self.assertEqual(safe("../../a/./b:c?.txt"), "a/b_c_.txt")
        self.assertEqual(safe("con.txt"), "_con.txt")
        self.log.call("Write", {"file_path": ROOT + "..\\..\\out.txt", "content": "x"})
        self.recover(code=1)

    def test_two_lost_folders_with_one_name_stay_apart(self):
        self.log.call("Write", {"file_path": "C:\\one\\lost\\a.txt", "content": "1"})
        self.log.call("Write", {"file_path": "D:\\two\\lost\\a.txt", "content": "2"})
        self.recover("lost")
        self.assertEqual((self.data("files/C_one_lost/a.txt"), self.data("files/D_two_lost/a.txt")), (b"1", b"2"))

    def test_target_matching(self):
        self.assertEqual(Target("lost/").split("C:/work/Lost/x/a"), ("C:/work/Lost", "x/a"))
        self.assertEqual(Target("/w/lost").split("/w/lost/a"), ("/w/lost", "a"))
        self.assertIsNone(Target("/w/lost").split("/w/lost2/a"))
        self.assertIsNone(Target("lost").split("/w/almost/a"))
        self.assertIsNone(Target("/w/lost").split("/w/LOST/a"))
        self.assertEqual(absolute("/d/x/a", "C:\\work"), "D:/x/a")

    def test_scan_writes_nothing(self):
        self.log.write("a.txt", "a")
        self.log.save()
        before = sorted(self.base.rglob("*"))
        text = io.StringIO()
        with redirect_stdout(text):
            code = main(["scan", "lost", "--files", "--claude-home", str(self.log.home), "--codex-home", str(self.base / "none"), "--workers", "1"])
        self.assertEqual((code, sorted(self.base.rglob("*"))), (0, before))
        self.assertIn("a.txt", text.getvalue())


if __name__ == "__main__":
    unittest.main()
