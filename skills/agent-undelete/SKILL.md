---
name: agent-undelete
description: Recover deleted or lost files from local Claude Code and Codex session logs. Use when files or a folder were deleted (rm -rf, git clean, a bad cleanup, a failed move), when the user says work is gone, or asks for an older version of a file that an agent wrote, edited or read.
---

# Recover lost files with agent-undelete

The logs on this computer often still hold the content of files an agent wrote, edited or read. The `agent-undelete` command rebuilds them. It works offline, never changes a log and never runs a logged command.

## First

1. Stop anything that is still deleting or cleaning up.
2. Check the easy sources: git, the trash, backups. If one has the files, use it.
3. Claude Code removes old logs by itself. If the lost work is old, ask the user to copy `~/.claude` before anything else.

## Run it

If `agent-undelete` is not installed, put `uvx --from git+https://github.com/whotakeaurumk/agent-undelete` in front of each command. This downloads the tool, so ask the user first.

1. Find what is gone, if the user does not know the path: `agent-undelete lost --days 14`
2. Look before writing: `agent-undelete scan "<folder>" --files`
3. Write into a new folder, never over the project: `agent-undelete recover "<folder>" --out "<new empty folder>"`

Large log folders can take a minute or more. `--days` and `--session` make it faster.

## Report honestly

Read `report.json` in the output folder and tell the user the count of each status.

- `complete`: the content comes from confirmed writes, edits or backups.
- `text`: all lines are there, line endings or the final newline may differ.
- `probable`: looks whole, the log does not prove the end of the file.
- `outdated`, `partial`, `unconfirmed`: in `review/`. Never present these as fully recovered. Name the missing lines.

Do not fill gaps with invented content. Do not copy files back over existing ones without asking. The logs and the recovered files can hold secrets, so do not upload or paste them anywhere.
