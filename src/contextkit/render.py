"""Pack the manifest and bodies into one exact UTF-8 byte budget."""

import hashlib
import re
from dataclasses import dataclass
from pathlib import PurePosixPath

from . import ContextError
from .safety import Excluded, sensitive

LANGUAGES = {"py": "python", "js": "javascript", "ts": "typescript", "rs": "rust",
             "md": "markdown", "sh": "bash", "rb": "ruby", "yml": "yaml"}


def size(value):
    return len(value.encode("utf-8"))


def ticks(value, minimum):
    return "`" * max(minimum, 1 + max(map(len, re.findall(r"`+", value)), default=0))


def inline(value, markdown):
    if not markdown:
        return value
    mark = ticks(value, 1)
    return f"{mark} {value} {mark}" if "`" in value else f"{mark}{value}{mark}"


def block(item, content, markdown, short=False):
    label = f"{item.kind}  {inline(item.name, markdown)}"
    note = " (excerpt)" if short else ""
    row = f"- {item.state}  {label}  ·  {size(content)} B{note}\n"
    body = content if content.endswith("\n") else content + "\n"
    if markdown:
        ext = PurePosixPath(item.name).suffix.lower()[1:]
        lang = "diff" if item.kind == "diff" else LANGUAGES.get(ext, ext if ext.isalnum() else "")
        fence = ticks(content, 3)
        body = f"\n## {label}{note}\n\n{fence}{lang}\n{body}{fence}\n"
    else:
        body = f"\n--- {label}{note} ---\n{body}"
    return row, body


@dataclass
class Handoff:
    document: bytes
    preview: str
    omitted: int

    @property
    def receipt(self):
        count = len(self.document)
        fingerprint = hashlib.sha256(self.document).hexdigest()[:16]
        return f"{count} bytes · ~{(count + 3) // 4} tokens · SHA-256 {fingerprint}…"


def render(repo, scope, items, task, limit, markdown):
    base = repo.base or ("exported directory" if repo.plain else "unborn HEAD")
    title = "# ContextKit handoff" if markdown else "ContextKit handoff"
    header = f"{title}\n\n- Base commit  {inline(base, markdown)}\n- Scope  {scope}\n"
    if task:
        if sensitive(task) or any(ord(c) < 32 for c in task):
            raise ContextError("Use a single-line task without credentials or control characters.")
        header += f"- Task  {inline(task, markdown)}\n"
    header += "\n## Manifest\n\n" if markdown else "\nManifest\n\n"

    def counts(omitted, skipped):
        return f"\nOmitted for budget {omitted} · Filtered {skipped}\n"

    # Reserve the widest possible summary first. No clipping after rendering,
    # so Markdown fences and multi-byte characters are always complete.
    n = len(items)
    remaining = limit - size(header + counts(n, sum(repo.skipped.values()) + n))
    if remaining < 0:
        raise ContextError("Budget too small for the manifest. Increase it or shorten --task.")
    rows, bodies = [], []
    omitted = 0
    for index, item in enumerate(items):
        if remaining < 48:
            omitted += n - index
            break
        try:
            content = item.load(repo)
        except Excluded as exc:
            repo.skipped[str(exc)] += 1
            continue
        row, body = block(item, content, markdown)
        cost = size(row + body)
        if cost > remaining:
            # Leave room for smaller companions when a single large section
            # overflows. Prefer a complete line, falling back to a UTF-8 prefix.
            room = remaining if index == n - 1 else remaining * 2 // 3
            allowance = room - (cost - size(content)) - 24
            if allowance < 96:
                omitted += 1
                continue
            part = content.encode("utf-8")[:allowance].decode("utf-8", "ignore")
            end = part.rfind("\n")
            if end > len(part) * 0.65:
                part = part[:end + 1]
            row, body = block(item, part, markdown, short=True)
            cost = size(row + body)
        if cost > remaining:
            omitted += 1
            continue
        rows.append(row)
        bodies.append(body)
        remaining -= cost

    if not rows and omitted:
        raise ContextError("Budget too small to include a section. Increase --max-bytes or --max-tokens.")
    manifest = header + "".join(rows) + counts(omitted, sum(repo.skipped.values()))
    document = (manifest + "".join(bodies)).encode("utf-8")
    details = ", ".join(f"{key} {value}" for key, value in sorted(repo.skipped.items()))
    preview = manifest + (f"Filtered entries  {details}\n" if details else "")
    return Handoff(document, preview, omitted)
