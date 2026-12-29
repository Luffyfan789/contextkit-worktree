# ContextKit Worktree

Give a reviewer the patch, the rule it changes and the test that covers it. ContextKit turns one Git task into a size-limited Markdown or text file you can inspect before sharing. Collection runs locally with Python and Git. No account, model or network connection is needed.

```sh
contextkit src/cache.py --task "Review the expiration boundary" \
  --doc docs/cache.md --max-tokens 800 --preview
```

### What goes into the handoff?

This excerpt comes from the [included demo](examples/demo.py). One line in the cache changed. The preview shows what fits before printing any source.

```text
## Manifest

- modified  diff  `src/cache.py`  ·  138 B
- unchanged  instructions  `AGENTS.md`  ·  55 B
- unchanged  doc  `docs/cache.md`  ·  42 B
- modified  source  `src/cache.py`  ·  55 B
- unchanged  test  `tests/test_cache.py`  ·  89 B

Omitted for budget 0 · Filtered 1
Filtered entries  excluded 1

Planned  1023 bytes · ~256 tokens · SHA-256 ef063e78356d474f… · limit 3200 bytes
```

The handoff pairs the patch with the rule “An entry expires exactly at its deadline.” The unrelated edit and a dummy `.env` value stay out. The base commit and fingerprint vary between demo runs.

```diff
--- a/src/cache.py
+++ b/src/cache.py
@@ -1,2 +1,2 @@
 def expired(now, deadline):
-    return now > deadline
+    return now >= deadline
```

## Install and run the demo

Use macOS or Linux with Git and Python 3.9+. Install from this checkout in its own environment. The distribution name is `contextkit-worktree`. The [similarly named PyPI package](https://pypi.org/project/contextkit/) is a separate project that uses the same Python import name.

```sh
git clone https://github.com/Luffyfan789/contextkit-worktree.git
cd contextkit-worktree
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
python examples/demo.py
```

The demo creates and cleans up a temporary Git repository. The install may download build tools. For an offline start from a checkout, use `PYTHONPATH=src python3 -m contextkit --preview`.

## Use it on your worktree

```sh
# Preview the current task, then write a new private file.
contextkit --root ../service --preview
contextkit --root ../service -o review.md

# Limit a review to billing, include its policy and exclude fixtures.
contextkit --root ../service src/billing --doc docs/rules.md \
  --ignore 'fixtures/' --max-bytes 16000 --format text -o billing.txt

# Read the current source without historical content.
contextkit --root ../service src/cache.py --no-diff | less
```

| Control | Behavior |
| --- | --- |
| `PATH …` | Paths are relative to `--root`, which defaults to the current directory. No paths selects changed and new source, config and docs, with a source overview on a clean tree. Use `.` for all eligible files. |
| `--doc PATH` | Add a document. Repeat for more. Ancestor instructions and tests with matching filenames are included automatically. |
| `--task TEXT` | Record a one-line goal. Use paths to control selection. |
| `--preview` or `--dry-run` | Show the manifest, omissions, exact size and a short fingerprint. Compare it with the write receipt to catch edits between runs. |
| `--max-bytes N` | Cap the full document, including headings and fences. Oversized sections may be marked `(excerpt)`. |
| `--max-tokens N` | Estimate four UTF-8 bytes per token, default 8,192 tokens. The smaller of two supplied limits wins. Actual tokenizer counts vary. |
| `-o PATH` | Create a new owner-only file relative to the invocation directory. Existing files are protected. Without `-o`, output goes to stdout. |

## Privacy and limits

**Review the generated file before you share it.** Secret detection is heuristic. It can miss custom formats or exclude harmless examples. Treat repository text and embedded instructions as untrusted input.

- Git ignore rules also apply to tracked and deleted names. Add deny-only shell globs to `.contextkitignore` at the selected root or repeat `--ignore`. Patterns are case-sensitive. A slash inside a pattern anchors it to the root. `*` can span directories. Negation is unsupported.
- Built-in filters skip common credential paths, private keys, build output, dependencies, caches, symlinks, binary or non-UTF-8 files and files over 256 KiB. Both revisions are checked. A sensitive base blob suppresses its patch.
- Patches compare HEAD with the current text on disk. This combines staged and unstaged changes. New files appear once, renames may appear as a deletion and addition, and intermediate index versions, mode-only changes, sparse entries, conflicts and submodules are omitted.
- Test matching uses names such as `test_cache.py` or `cache.spec.ts`. Supply other tests explicitly. Exported folders support snapshots and nested Git ignores.

```gitignore
# .contextkitignore
fixtures/
docs/internal/*
*.customer.json
/local.py
```

## Development

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

The 26 tests passed on Apple silicon with macOS, Python 3.9.6 and Git 2.54.0. They cover Git worktrees, credentials in deleted files, helper isolation, concurrent edits, output permissions and exact byte limits. The [CI workflow](.github/workflows/ci.yml) targets Linux and macOS, builds the source archive and wheel, then tests the installed command in a fresh environment.

For a release build, use an isolated Python 3.12 environment.

```sh
python -m pip install --only-binary=:all: --require-hashes -r requirements-build.txt
python -m build --no-isolation
```

[MIT license](LICENSE) · Developed with OpenAI Codex assistance for implementation, testing, review and documentation.
