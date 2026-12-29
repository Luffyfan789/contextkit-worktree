"""Behavior across repository shapes and user-visible command options."""

import hashlib

from tests.support import RepoCase


class CliTests(RepoCase):
    def test_unborn_head_with_staged_and_untracked_files(self):
        self.assertIn("unborn HEAD", self.cli().stdout)
        self.write("demo.py", "FRESH_CODE = True")
        self.git("add", "demo.py")
        self.write("extra.py", "UNTRACKED_CODE = True")
        result = self.cli().stdout
        for text in ("added", "untracked", "FRESH_CODE", "UNTRACKED_CODE"):
            self.assertIn(text, result)

    def test_source_export_uses_nested_gitignore_without_touching_project(self):
        folder = self.root.parent / "source export"
        nested = folder / "src"
        nested.mkdir(parents=True)
        (folder / ".gitignore").write_text("*.generated.py\n")
        (nested / ".gitignore").write_text("private.py\n")
        for name in ("schema.generated.py", "private.py", "model.py"):
            (nested / name).write_text("SHARED" if name == "model.py" else "EXCLUDED")
        before = list(folder.rglob("*"))
        result = self.cli(root=folder)
        self.assertIn("SHARED", result.stdout)
        self.assertNotIn("EXCLUDED", result.stdout)
        self.assertIn("exported directory", result.stdout)
        self.assertCountEqual(before, folder.rglob("*"))

    def test_linked_worktree_and_nested_project_scope(self):
        self.write("outside.py", "OUTSIDE_ROOT = True")
        self.write("pkg/feature.py", "IMPLEMENTATION = 1")
        self.commit()
        linked = self.root.parent / "work tree"
        self.git("worktree", "add", "-q", "--detach", str(linked), "HEAD")
        (linked / "pkg/feature.py").write_text("IMPLEMENTATION = 2\n")
        (linked / "outside.py").write_text("OUTSIDE_ROOT = False\n")
        self.env["GIT_DIR"] = str(self.root / ".git")
        self.env["GIT_WORK_TREE"] = str(self.root)
        result = self.cli(root=linked / "pkg")
        self.assertNotIn("OUTSIDE_ROOT", result.stdout)
        self.assertIn("-IMPLEMENTATION = 1", result.stdout)
        self.assertIn("+IMPLEMENTATION = 2", result.stdout)
        self.assertIn("feature.py", result.stdout)

    def test_preview_receipt_and_exclusive_private_output(self):
        self.write("demo.py", "MESSAGE = 'Café'")
        self.commit()
        output = self.root / "handoff.md"
        preview = self.cli("-o", "handoff.md", "--preview").stdout
        result = self.cli("-o", "handoff.md")
        self.assertEqual(result.stdout, "")
        data = output.read_bytes()
        self.assertEqual(output.stat().st_mode & 0o077, 0)
        signature = hashlib.sha256(data).hexdigest()[:16]
        for message in (preview, result.stderr):
            self.assertIn(signature, message)
            self.assertIn(f"{len(data)} bytes", message)
        self.cli("-o", str(output), code=2)
        self.assertEqual(data, output.read_bytes())
        again = self.cli(".").stdout
        self.assertNotIn("handoff.md", again)
        self.assertEqual(again.count("MESSAGE ="), 1)
        link = self.root / "unused.md"
        link.symlink_to(self.root / "missing-target")
        self.cli("-o", str(link), code=2)
        self.assertFalse((self.root / "missing-target").exists())

    def test_markdown_fences_and_plain_text(self):
        self.write("src/quote`name.py", 'NOTE = "````"')
        self.write("doc.md", "```python\nprint('hello')\n```")
        markdown = self.cli("src", "--doc", "doc.md").stdout
        self.assertIn("`````python", markdown)
        self.assertIn("````markdown", markdown)
        self.assertIn("`` src/quote`name.py ``", markdown)
        plain = self.cli("src", "--format", "text").stdout
        self.assertIn("NOTE =", plain)
        self.assertNotIn("`````python", plain)
        self.assertNotIn("## Manifest", plain)

    def test_budget_is_deterministic_and_both_caps_apply(self):
        self.write("src/main.py", "value = '" + "😀" * 1600 + "'")
        self.write("tests/test_main.py", "SMALL_TEST = True")
        args = ("src/main.py", "--max-tokens", "320", "--max-bytes", "1500")
        text = self.cli(*args).stdout
        self.assertLessEqual(len(text.encode()), 1280)
        self.assertIn("(excerpt)", text)
        self.assertIn("SMALL_TEST", text)
        self.assertNotIn("\ufffd", text)
        self.assertTrue(text.endswith("```\n"))
        self.assertEqual(text, self.cli(*args).stdout)
        self.cli("--max-bytes", "20", "-o", "tiny.md", code=2)
        self.cli("--max-tokens", "0", code=2)
        self.assertFalse((self.root / "tiny.md").exists())

    def test_batched_diffs_keep_paths_and_bound_large_deletions(self):
        self.write("bulky.py", "TOO_LARGE = 1" + " " * (257 * 1024))
        for number in range(20):
            self.write(f"item {number:02}.py", f"BEFORE = {number % 19}")
        self.commit()
        (self.root / "bulky.py").unlink()
        for number in range(20):
            self.write(f"item {number:02}.py", f"AFTER = {number}")
        result = self.cli().stdout
        self.assertNotIn("TOO_LARGE", result)
        self.assertEqual(result.count("@@ -1 +1 @@"), 20)
        for number in range(20):
            self.assertIn(f"-BEFORE = {number % 19}\n+AFTER = {number}\n", result)

    def test_default_focus_skips_unrelated_sources_and_dot_expands_it(self):
        self.write("service.py", "return_old = True")
        self.write("tests/test_service.py", "def test_clean(): pass")
        self.write("notes/AGENTS.md", "UNRELATED_INSTRUCTIONS")
        self.write("unrelated.py", "UNRELATED_SOURCE")
        self.write("AGENTS.md", "ROOT_INSTRUCTIONS")
        self.commit()
        self.write("service.py", "return_new = True")
        focused = self.cli().stdout
        self.assertIn("ROOT_INSTRUCTIONS", focused)
        self.assertIn("def test_clean", focused)
        self.assertNotIn("UNRELATED", focused)
        self.assertIn("UNRELATED_SOURCE", self.cli(".").stdout)
        mixed = self.cli("service.py", "--no-diff", "unrelated.py").stdout
        self.assertIn("UNRELATED_SOURCE", mixed)
        self.assertNotIn("return_old", mixed)
