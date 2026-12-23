"""Build a made-up home folder with session logs for the demo recording: python demo/make_demo.py FOLDER"""
import json
import sys
from pathlib import Path


def main(folder):
    base = Path(folder).resolve()
    work, rows, n = (base / "blog").as_posix(), [], 0
    (base / "blog").mkdir(parents=True)

    def call(name, given, meta=None, content="ok"):
        nonlocal n
        n += 1
        stamp = f"2026-12-20T10:{n:02}:00.000Z"
        rows.append({"type": "assistant", "timestamp": stamp, "cwd": work, "message": {"content": [
            {"type": "tool_use", "id": f"toolu_{n}", "name": name, "input": given}]}})
        rows.append({"type": "user", "timestamp": stamp, "cwd": work, "toolUseResult": meta or {}, "message": {"content": [
            {"type": "tool_result", "tool_use_id": f"toolu_{n}", "content": content}]}})

    drafts = work + "/drafts/"
    call("Write", {"file_path": drafts + "ideas.md", "content": "# Ideas\n\n1. Bread\n2. Bikes\n"})
    call("Edit", {"file_path": drafts + "ideas.md", "old_string": "2. Bikes", "new_string": "2. Bikes\n3. Birds"})
    call("Write", {"file_path": drafts + "bread.md", "content": "# How I bake bread\n\nFlour, water, salt and time.\n"})
    call("Write", {"file_path": drafts + "img/captions.json", "content": "{\"oven.png\": \"My oven\"}\n"})
    call("Read", {"file_path": drafts + "birds.md", "limit": 2}, {"type": "text", "file": {
        "filePath": drafts + "birds.md", "content": "# Birds\n", "startLine": 1, "numLines": 2, "totalLines": 40}}, "1\t# Birds\n2\t")
    log = base / "home/projects/blog/session.jsonl"
    log.parent.mkdir(parents=True)
    log.write_text("\n".join(map(json.dumps, rows)) + "\n", "utf-8")


if __name__ == "__main__":
    main(sys.argv[1])
