"""Read Git metadata and raw blobs. Never run a checkout, diff driver or filter."""

import hashlib
import io
import os
import subprocess
import tempfile
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from . import ContextError
from .safety import FILE_LIMIT, SKIP_DIRS, Excluded, decode, matches, read_bytes, safe_name


@dataclass
class Entry:
    oid: Optional[str] = None
    tracked: bool = False
    observed: Optional[str] = None

    def observe(self, fingerprint: str):
        # A single file can contribute both a patch and a current source block.
        # Keep a small digest instead of pinning the whole worktree in memory.
        if self.observed is not None and self.observed != fingerprint:
            raise ContextError("A selected file changed during the scan. Run ContextKit again.")
        self.observed = fingerprint


def blob_id(data: bytes, oid: str) -> str:
    algorithm = "sha256" if len(oid) == 64 else "sha1"
    return hashlib.new(algorithm, b"blob %d\0" % len(data) + data).hexdigest()


class Repository:
    def __init__(self, root: Path):
        self.root = root
        self.files = {}
        self.skipped = Counter()
        self.base = None
        self.plain = False
        self._batches = {}
        self._blobs = {}
        # Don't inherit another worktree's index or tracing, transport or config
        # overrides. Keep normal ignore files, including user-level excludes.
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")
                    or k in ("GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_GLOBAL")}
        self.env.update(GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", GIT_OPTIONAL_LOCKS="0",
                        GIT_NO_REPLACE_OBJECTS="1", GIT_TERMINAL_PROMPT="0",
                        LC_ALL="C")

    def git(self, *args, data=b"", ok=(0,)) -> bytes:
        command = ["git", "--no-pager", "-c", "core.fsmonitor=false", "-c",
                   "core.untrackedCache=false", *args]
        try:
            result = subprocess.run(command, cwd=self.root, env=self.env, input=data,
                                    capture_output=True, timeout=60)
        except FileNotFoundError:
            raise ContextError("Git is required. Install Git and check the working directory.") from None
        except subprocess.TimeoutExpired:
            raise ContextError("Git timed out. Try a narrower working directory.") from None
        if result.returncode not in ok:
            raise ContextError(f"Git {args[0]} failed. Check the worktree and its permissions.")
        return result.stdout

    def inventory(self, rules: list, output: Optional[Path]):
        # Include HEAD-only names for deletions. Never follow Git links, sparse
        # checkout entries or unmerged index stages.
        skip = set()
        if self.base:
            tree = self.git("ls-tree", "-rz", self.base, "--", ".")
            for item in tree.split(b"\0")[:-1]:
                metadata, raw = item.split(b"\t", 1)
                mode, _, oid = metadata.split()
                name = os.fsdecode(raw)
                if mode in (b"100644", b"100755"):
                    self.files[name] = Entry(oid.decode())
                else:
                    skip.add(name)
        excludes = [f"--exclude={directory}/" for directory in sorted(SKIP_DIRS)]
        index = self.git("ls-files", "-tz", "--stage", "--cached", "--others",
                         "--exclude-standard", *excludes)
        for item in index.split(b"\0")[:-1]:
            if item.startswith(b"? "):
                self.files.setdefault(os.fsdecode(item[2:]), Entry())
                continue
            metadata, raw = item.split(b"\t", 1)
            tag, mode, _, stage = metadata.split()
            name = os.fsdecode(raw)
            if tag != b"H" or stage != b"0" or mode not in (b"100644", b"100755"):
                skip.add(name)
            else:
                self.files.setdefault(name, Entry()).tracked = True

        # A path from HEAD may now be behind a symlink. Git check-ignore rejects
        # such paths. Remove them before the batch, then open files no-follow.
        links = {}
        for name in list(self.files):
            if (name in skip or not safe_name(name) or matches(name, rules)
                    or self.root / name == output):
                del self.files[name]
                self.skipped["excluded"] += 1
                continue
            for parent in Path(name).parents:
                if parent not in links:
                    links[parent] = (self.root / parent).is_symlink()
                if links[parent]:
                    del self.files[name]
                    self.skipped["non-regular"] += 1
                    break

        # --exclude-standard alone never drops a tracked, newly ignored file.
        if self.files:
            # Prefix './' so a filename starting with ':' stays literal.
            names = b"".join(os.fsencode("./" + p) + b"\0" for p in self.files)
            ignored = self.git("check-ignore", "--no-index", "--stdin", "-z",
                               data=names, ok=(0, 1))
            for raw in ignored.split(b"\0")[:-1]:
                del self.files[os.fsdecode(raw).removeprefix("./")]
                self.skipped["ignored"] += 1

    def current(self, name: str):
        entry = self.files[name]
        try:
            raw = read_bytes(self.root, name)
        except FileNotFoundError:
            if entry.oid:
                entry.observe("deleted")
                return "deleted", None
            raise Excluded("unavailable") from None
        except OSError:
            raise Excluded("unavailable") from None
        fingerprint = blob_id(raw, entry.oid or "")
        entry.observe(fingerprint)
        text = decode(raw)
        if self.plain:
            return "snapshot", text
        if entry.oid is None:
            return ("added" if entry.tracked else "untracked"), text
        clean = fingerprint == entry.oid
        if not clean and b"\r\n" in raw:
            clean = blob_id(raw.replace(b"\r\n", b"\n"), entry.oid) == entry.oid
        return ("unchanged" if clean else "modified"), text

    def group_diffs(self, names):
        """Read at most 16 bounded base blobs at once, in presentation order."""
        oids = list(dict.fromkeys(self.files[name].oid.encode() for name in names))
        for start in range(0, len(oids), 16):
            group = oids[start:start + 16]
            self._batches.update(dict.fromkeys(group, group))

    def _read_group(self, group):
        # Check object sizes before requesting data, including deleted files.
        request = b"".join(oid + b"\n" for oid in group)
        info = self.git("cat-file", "--batch-check", data=request)
        blobs = dict.fromkeys(group, "unavailable base")
        eligible = []
        for line in info.splitlines():
            fields = line.split()
            if len(fields) == 3 and fields[1] == b"blob":
                if int(fields[2]) > FILE_LIMIT:
                    blobs[fields[0]] = "large base"
                else:
                    eligible.append(fields[0])
        if eligible:
            request = b"".join(oid + b"\n" for oid in eligible)
            stream = io.BytesIO(self.git("cat-file", "--batch", data=request))
            for oid in eligible:
                header = stream.readline().split()
                if len(header) == 3 and header[:2] == [oid, b"blob"]:
                    blobs[oid] = stream.read(int(header[2]))
                    stream.read(1)  # Git terminates each raw blob with a newline.
        return blobs

    def previous(self, name: str) -> str:
        oid = self.files[name].oid.encode()
        if oid not in self._blobs:
            try:
                self._blobs = self._read_group(self._batches[oid])
            except ContextError:
                self._blobs = dict.fromkeys(self._batches[oid], "unavailable base")
        raw = self._blobs[oid]
        if isinstance(raw, str):
            raise Excluded(raw)
        return decode(raw)


@contextmanager
def repository(root: Path, rules: list, output: Optional[Path]):
    repo = Repository(root)
    if any(p.casefold() == ".git" for p in root.parts) or not root.is_dir():
        raise ContextError("Choose an existing project directory outside Git metadata.")
    if any(os.path.lexists(p / ".git") for p in (root, *root.parents)):
        if repo.git("rev-parse", "--is-inside-work-tree").strip() != b"true":
            raise ContextError("Choose a working tree, outside Git metadata.")
        repo.base = repo.git("rev-parse", "--verify", "-q", "HEAD", ok=(0, 1)).decode().strip() or None
        repo.inventory(rules, output)
        yield repo
    else:
        # An exported folder still gets Git's real nested .gitignore semantics.
        # The disposable metadata lives outside the project.
        if (root / "HEAD").is_file() and (root / "objects").is_dir():
            raise ContextError("Use a worktree or exported source directory, not a bare repository.")
        with tempfile.TemporaryDirectory(prefix="contextkit-") as temp:
            repo.plain = True
            repo.git("init", "--bare", "--quiet", "--template=", temp)
            repo.env.update(GIT_DIR=temp, GIT_WORK_TREE=str(root))
            repo.inventory(rules, output)
            yield repo
