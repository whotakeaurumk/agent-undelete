"""Path handling that does not depend on the machine the log came from."""
import re

DRIVE = re.compile(r"^[A-Za-z]:/")


def norm(path):
    """Forward slashes, no duplicate or dot segments, upper-case drive letter."""
    path = (path or "").replace("\\", "/")
    if path.startswith("//?/"):
        path = path[4:]
    lead = "//" if path.startswith("//") else "/" if path.startswith("/") else ""
    parts = []
    for part in path.split("/"):
        if part in ("", "."):
            continue
        if part == ".." and parts and not parts[-1].endswith(":"):
            parts.pop()
        elif part != "..":
            parts.append(part)
    path = lead + "/".join(parts)
    return path[0].upper() + path[1:] if DRIVE.match(path) else path


def absolute(path, cwd=""):
    """Resolve a logged path against the working directory that was logged with it."""
    path, cwd = (path or "").replace("\\", "/"), norm(cwd)
    if DRIVE.match(cwd) and re.match(r"^/[A-Za-z]/", path):  # Git Bash: /d/work -> D:/work
        path = path[1] + ":" + path[2:]
    if path.startswith("/") or DRIVE.match(path) or not cwd:
        return norm(path)
    return norm(cwd + "/" + path)


def key(path):
    """Identity of a file. Windows paths ignore case, POSIX paths do not."""
    return path.casefold() if DRIVE.match(path) or path.startswith("//") else path


class Target:
    """The folder or file the user lost: an absolute path or the end part of one."""

    def __init__(self, text):
        self.text = norm(text)
        self.is_absolute = bool(DRIVE.match(self.text) or self.text.startswith("/"))
        if not self.text.strip("/"):
            raise ValueError("the target path is empty")
        self.needle = self.text.rstrip("/").rsplit("/", 1)[-1]

    def split(self, path):
        """(root, path below it) when path is the target or lies inside it, else None."""
        windows = key(path) != path or DRIVE.match(path)
        hay, want = (path.casefold(), self.text.casefold()) if windows else (path, self.text)
        want = want.rstrip("/")
        if self.is_absolute:
            if hay == want:
                return path.rsplit("/", 1)[0], path.rsplit("/", 1)[-1]
            return (path[:len(want)], path[len(want) + 1:]) if hay.startswith(want + "/") else None
        hay, want = "/" + hay.lstrip("/"), "/" + want
        shift = len(hay) - len(path)
        at = hay.find(want + "/")
        if at >= 0:
            end = at + len(want)
            return path[:end - shift], path[end + 1 - shift:]
        if hay.endswith(want):
            return path.rsplit("/", 1)[0], path.rsplit("/", 1)[-1]
        return None


RESERVED = re.compile(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\.|$)", re.I)


def safe(rel):
    """A relative output path that cannot leave the output folder on any system."""
    out = []
    for part in rel.replace("\\", "/").split("/"):
        part = re.sub(r'[:*?"<>|\x00-\x1f]', "_", part).rstrip(". ")
        if part in ("", ".", ".."):
            continue
        out.append("_" + part if RESERVED.match(part) else part)
    return "/".join(out) or "unnamed"
