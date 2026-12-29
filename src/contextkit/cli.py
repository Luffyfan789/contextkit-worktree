"""Command-line entry point for ContextKit."""

import argparse
import os
import sys
from pathlib import Path

from . import ContextError, __version__
from .render import render
from .repository import repository
from .safety import ignore_rules
from .selection import select


def positive(value):
    amount = int(value)
    if amount < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return amount


def parser():
    cli = argparse.ArgumentParser(
        prog="contextkit", allow_abbrev=False,
        description="Prepare a local handoff from a worktree. No network or model required.",
        epilog="Try contextkit src/cache.py --task 'Review expiration' --doc docs/cache.md --preview",
    )
    cli.add_argument("paths", metavar="PATH", nargs="*",
                     help="files or directories under --root (defaults to changes, then a source overview)")
    cli.add_argument("--root", type=Path, default=Path("."),
                     help="project root (defaults to the current directory)")
    cli.add_argument("--task", metavar="TEXT", help="one-line goal for the recipient")
    cli.add_argument("--doc", action="append", default=[], metavar="PATH",
                     help="include a document under --root (repeatable)")
    cli.add_argument("--ignore", action="append", default=[], metavar="GLOB",
                     help="exclude a path pattern (repeatable)")
    cli.add_argument("--no-diff", action="store_true", help="omit HEAD patches and deleted content")
    cli.add_argument("--max-tokens", type=positive, metavar="N",
                     help="estimated token cap at 4 bytes/token (defaults to 8192)")
    cli.add_argument("--max-bytes", type=positive, metavar="N",
                     help="exact UTF-8 byte cap, including the manifest")
    cli.add_argument("--format", choices=("markdown", "text"), default="markdown",
                     help="output style (defaults to markdown)")
    cli.add_argument("-o", "--output", type=Path,
                     help="new file relative to invocation directory (defaults to stdout)")
    cli.add_argument("--preview", "--dry-run", action="store_true",
                     help="show the manifest and size without bodies or output file writes")
    cli.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return cli


def write_new(output, data):
    try:
        fd = os.open(output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise ContextError("Output already exists. Choose a new path.") from None
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)


def main(argv=None):
    args = parser().parse_intermixed_args(argv)
    caps = [n for n in (args.max_bytes, args.max_tokens and args.max_tokens * 4) if n]
    limit = min(caps) if caps else 8192 * 4
    try:
        if os.name != "posix":
            raise ContextError("ContextKit requires POSIX no-follow file access. Use macOS or Linux.")
        root = args.root.resolve()
        if not root.is_dir():
            raise ContextError("--root must point to an existing directory.")
        output = args.output
        if output:
            output = output.parent.resolve() / output.name
        rules = ignore_rules(root, args.ignore)
        with repository(root, rules, output) as repo:
            scope, items = select(repo, args.paths, args.doc, not args.no_diff)
            result = render(repo, scope, items, args.task, limit, args.format == "markdown")
        if args.preview:
            print(result.preview + f"\nPlanned  {result.receipt} · limit {limit} bytes")
        elif output:
            write_new(output, result.document)
            print(f"Wrote {result.receipt}", file=sys.stderr)
        else:
            sys.stdout.buffer.write(result.document)
            sys.stdout.buffer.flush()
    except BrokenPipeError:
        with open(os.devnull, "wb") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
    except (ContextError, OSError) as exc:
        message = exc.strerror if isinstance(exc, OSError) else str(exc)
        print(f"contextkit: {message}", file=sys.stderr)
        return 2
    return 0
