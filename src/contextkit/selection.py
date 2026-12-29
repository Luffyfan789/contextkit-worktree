"""Choose one task's scope and expand it with instructions and companion tests."""

import difflib
import re
from dataclasses import dataclass
from pathlib import PurePosixPath as Path

from . import ContextError
from .repository import Repository
from .safety import Excluded

INSTRUCTIONS = {"agents.md", "claude.md", "gemini.md"}
SOURCES = frozenset("""
.py .pyi .js .jsx .ts .tsx .mjs .cjs .vue .svelte .css .scss .html .rs .go
.c .cc .cpp .h .hpp .cs .java .kt .swift .dart .rb .php .lua .scala .pl .r
.sh .bash .zsh .fish .ps1 .ex .exs .erl .clj .hs .sql .graphql .proto .tf
.yaml .yml .toml .ini .cfg .json .xml .gradle .cmake .zig .jl .m .mm
""".split())
PROJECT_FILES = {"makefile", "dockerfile", "gemfile", "rakefile", "go.mod", "cmakelists.txt",
                 "requirements.txt", "justfile", "procfile", ".gitignore"}
DOCS = {".md", ".mdx", ".rst", ".adoc", ".txt"}
PRIORITY = {"diff": 0, "instructions": 1, "doc": 2, "source": 3, "test": 4, "readme": 5}


def test_target(name: str):
    stem = Path(name).stem.casefold()
    target = re.sub(r"^test_|_test$|[.-](?:test|spec)$", "", stem)
    return target if target != stem else None


def selector(value: str) -> str:
    path = Path(value)
    if not value or path.is_absolute() or ".." in path.parts:
        raise ContextError("Use files or directories relative to --root, without '..'.")
    return str(path)


@dataclass(frozen=True)
class Section:
    name: str
    kind: str
    state: str

    def load(self, repo: Repository) -> str:
        _, text = repo.current(self.name)
        if self.kind != "diff":
            return text
        base = repo.previous(self.name)
        lines = difflib.unified_diff(base.splitlines(True), (text or "").splitlines(True),
                                     "a/" + self.name, "b/" + self.name if text is not None else "/dev/null")
        return "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
                       for line in lines) or "[No normalized text difference]\n"


def select(repo: Repository, paths: list, docs: list, diff: bool):
    states = {}

    def probe(name):
        if name not in states:
            try:
                states[name] = repo.current(name)[0]
            except Excluded as exc:
                repo.skipped[str(exc)] += 1
                states[name] = None
        return states[name]

    primary = set()
    if paths:
        scope = "selected paths"
        for value in paths:
            prefix = selector(value)
            found = {p for p in repo.files if prefix == "." or p == prefix or p.startswith(prefix + "/")}
            if not found:
                raise ContextError("A selected path is missing or excluded. Check --root and ignore rules.")
            primary.update(found)
    else:
        source = set()
        changed = set()
        for name in repo.files:
            path = Path(name)
            if path.suffix.lower() in SOURCES or path.name.lower() in PROJECT_FILES:
                source.add(name)
            elif path.suffix.lower() not in DOCS:
                continue
            if not repo.plain and probe(name) not in (None, "unchanged"):
                changed.add(name)
        if changed:
            primary = changed
            scope = "changed and new files"
        else:
            primary = source | {p for p in repo.files if p.lower() in ("readme.md", "readme.rst", "readme")}
            scope = "source overview"

    roles = {name: "test" if test_target(name) else "source" for name in primary}
    for name in primary:
        if Path(name).suffix.lower() in DOCS:
            roles[name] = "readme" if Path(name).stem.lower() == "readme" else "doc"
    for value in docs:
        name = selector(value)
        if name not in repo.files or probe(name) in (None, "deleted"):
            raise ContextError("A requested document is unavailable or excluded. Check --doc and --root.")
        roles[name] = "doc"

    stems = {Path(p).stem.casefold() for p in primary if roles[p] == "source"}
    for name in repo.files:
        if name not in roles and test_target(name) in stems:
            roles[name] = "test"
    parents = {str(parent) for path in roles for parent in Path(path).parents} | {"."}
    for name in repo.files:
        path = Path(name)
        if (path.name.lower() in INSTRUCTIONS and str(path.parent) in parents
                or name.lower() == ".github/copilot-instructions.md"):
            roles[name] = "instructions"

    sections = []
    for name, kind in roles.items():
        state = probe(name)
        if state is None:
            continue
        if diff and state in ("modified", "deleted"):
            sections.append(Section(name, "diff", state))
        if state != "deleted":
            sections.append(Section(name, kind, state))

    sections.sort(key=lambda s: (PRIORITY[s.kind], s.state == "unchanged", s.name))
    repo.group_diffs(item.name for item in sections if item.kind == "diff")
    return scope, sections
