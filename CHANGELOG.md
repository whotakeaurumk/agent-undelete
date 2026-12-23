# Changelog

## Unreleased

Claude Code and Codex plugin with a recovery skill, security policy, one-line start in the README, demo recording.

## 0.2.0

New command `lost`: lists folders whose files are in the logs but no longer on the disk.

Fixed: stored backups were skipped when the session started inside the lost folder and nothing before them named it.

Faster: logs are read once, and only the lines about the target are parsed.

## 0.1.0

First version: Claude Code and Codex logs, file-history backups, pictures, older versions, a status for every file.
