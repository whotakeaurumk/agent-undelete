# agent-undelete

Deleted a folder your coding agent worked on? If Claude Code or Codex wrote, edited or read those files, their content is often still in the session logs on your computer. agent-undelete puts the files back together and tells you which ones you can trust.

* Works offline. No dependencies besides Python 3.9 or newer.
* Never changes a log, never runs a logged command, never writes into a folder that already has files.
* Brings back pictures the agent looked at in Claude Code, with their folders and names.
* Merges main sessions, sub-agents, resumed sessions and Codex sessions by time.
* Marks incomplete files as incomplete and lists the missing lines.

![Finding and recovering a deleted folder with agent-undelete](demo/demo.gif)

## Try it now

With [uv](https://docs.astral.sh/uv/), without installing anything permanently. This only lists what is missing:

```
uvx --from git+https://github.com/whotakeaurumk/agent-undelete agent-undelete lost --days 14
```

## Install

```
pip install git+https://github.com/whotakeaurumk/agent-undelete
```

Or let Claude Code do the recovery. Add the plugin, then tell Claude which files are gone:

```
/plugin marketplace add whotakeaurumk/agent-undelete
/plugin install agent-undelete@agent-undelete
```

In Codex:

```
codex plugin marketplace add whotakeaurumk/agent-undelete
codex plugin add agent-undelete@agent-undelete
```

## Use

Not sure what is gone? List the folders whose files are in the logs but no longer on the disk:

```
agent-undelete lost --days 14
```

See what can be recovered from one of them. This writes nothing:

```
agent-undelete scan "C:\work\my-project\notes" --files
```

Write the files into a new folder:

```
agent-undelete recover "C:\work\my-project\notes" --out recovered
```

The target can be a full path, or only the last part of one, such as `my-project/notes`. It can also be a single file.

| Option | Meaning |
|---|---|
| `--older` | also write the older versions of each file (`recover` only) |
| `--all` | show every place, not only the 30 newest (`lost` only) |
| `--files` | list every file and its missing lines (`scan` only) |
| `--days 7` | read only logs changed in the last 7 days |
| `--session ID` | read only logs whose path contains this text |
| `--only claude` or `--only codex` | read one agent's logs |
| `--claude-home`, `--codex-home` | log folders, if they are not in the usual place |

Large log folders take time. One scan of 15 GB of logs took about a minute on a desktop PC. `--days` helps.

## What the results mean

| Status | Where | Meaning |
|---|---|---|
| `complete` | `files/` | the content comes from confirmed writes, edits or stored backups |
| `text` | `files/` | all lines are there, line endings or the final newline may differ |
| `probable` | `files/` | looks whole, but the log does not prove where the file ended |
| `outdated` | `review/` | a full older copy, a later change could not be applied |
| `partial` | `review/` | only some lines were ever seen, gaps are marked in the file |
| `unconfirmed` | `review/` | a write was requested, but the log holds no result for it |

`report.json` lists the source log and line, the time, the SHA-256 and the missing lines of each file.

A status describes what the logs prove. If something else changed the file afterwards, such as your editor or a script, the logs may not show it.

## Where the content comes from

* Claude Code: results of `Write`, `Edit`, `MultiEdit` and `Read`, the copies in `~/.claude/file-history`, and literal text in `cat > file <<'EOF'` commands. The command text is only read, never run.
* Codex: recorded file changes (`FileChange` and `patch_apply_end`).

## Limits

* A file that only a script wrote and no agent opened is not in the logs.
* Deleted logs cannot be read. Claude Code removes old sessions by itself after a while, so copy `~/.claude` before you try anything else.
* Pictures may be smaller than the original, because the agent may have been shown a resized copy. `original_bytes` in the report is true when the size matches the original file.
* Pictures from Codex sessions and files Codex only read are not supported yet.
* The log formats are not documented and can change. Please open an issue if a new version breaks something.

Logs can hold passwords and private text, and so can the recovered files. Look through them before you share them, and never attach a real log to an issue.

## Related tools

[csift](https://github.com/wdhwg001/csift), [claude-file-recovery](https://github.com/hjtenklooster/claude-file-recovery) and [claude-code-replay](https://github.com/glebmish/claude-code-replay) also work with Claude Code logs. csift is the better choice if you want to search and analyse sessions. No code from these projects is used here.

## Tests

```
python -m unittest discover -s tests
```

All test logs are made up. MIT license.
