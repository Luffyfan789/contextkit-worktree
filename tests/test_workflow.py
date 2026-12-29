"""Exercise the public CLI against disposable Git worktrees."""

from tests.support import RepoCase


class WorkflowTests(RepoCase):
    def test_clean_checkout_has_source_and_revision(self):
        self.write("src/clock.py", "SECONDS_PER_DAY = 86400")
        self.commit()
        text = self.cli().stdout
        self.assertIn(self.git("rev-parse", "HEAD")[:7], text)
        self.assertIn("src/clock.py", text)
        self.assertIn("SECONDS_PER_DAY = 86400", text)

    def test_task_scope_adds_instructions_docs_and_tests_without_unrelated_diff(self):
        self.write("src/AGENTS.md", "Always use decimals here.")
        self.write("src/quote.py", "PRECISION = 1")
        self.write("tests/test_quote.py", "def test_rounding(): pass")
        self.write("docs/pricing rules.md", "Round after applying discounts.")
        self.write("other.py", "UNRELATED_BEFORE = 10")
        self.commit()
        self.write("src/quote.py", "PRECISION = 2")
        self.write("other.py", "UNRELATED_AFTER = 20")
        text = self.cli("src/quote.py", "--task", "Review quote rounding",
                        "--doc", "docs/pricing rules.md").stdout
        for marker in ("Review quote rounding", "Always use decimals here.", "PRECISION = 2",
                       "test_rounding", "Round after applying discounts."):
            self.assertIn(marker, text)
        self.assertNotIn("UNRELATED_", text)

    def test_net_changes_include_staged_unstaged_and_deleted_content(self):
        self.write("rate.py", "RATE = 11")
        self.write("unit.py", "UNIT = 'hour'")
        self.write("old.py", "REMOVED_RULE = True")
        self.commit()
        self.write("rate.py", "RATE = 22")
        self.write("unit.py", "UNIT = 'day'")
        self.git("add", "rate.py", "unit.py")
        self.write("rate.py", "RATE = 33")
        (self.root / "old.py").unlink()
        text = self.cli().stdout
        for marker in ("RATE = 11", "RATE = 33", "UNIT = 'hour'", "UNIT = 'day'", "REMOVED_RULE"):
            self.assertIn(marker, text)
        self.assertNotIn("RATE = 22", text)  # Only ever in the index.
        current = self.cli("--no-diff").stdout
        self.assertIn("RATE = 33", current)
        for marker in ("RATE = 11", "UNIT = 'hour'", "REMOVED_RULE"):
            self.assertNotIn(marker, current)

    def test_exclusions_cover_history_and_worktree(self):
        self.write("app.py", "RELEASE = 1")
        for name in (".env", "credentials.json", "internal.py", "local.py"):
            self.write(name, "HIDDEN_BASE = 1")
        self.commit()
        self.write(".gitignore", "internal.py")
        self.write(".contextkitignore", "local.py")
        (self.root / ".env").unlink()
        (self.root / "local.py").unlink()
        for name in ("credentials.json", "internal.py", "build/tmp.py", "__pycache__/cache.py"):
            self.write(name, "HIDDEN_CURRENT = 2")
        (self.root / "picture.py").write_bytes(b"HIDDEN_BINARY\x00data")
        self.write("app.py", "RELEASE = 2")
        result = self.cli()
        self.assertIn("RELEASE = 2", result.stdout)
        self.assertNotIn("HIDDEN_", result.stdout + result.stderr)

    def test_preview_never_prints_bodies_or_creates_output(self):
        self.write("app.py", "PINNED_VERSION = 17")
        self.commit()
        self.write("app.py", "PINNED_VERSION = 18")
        output = self.root.parent / "handoff.md"
        for flag in ("--preview", "--dry-run"):
            with self.subTest(flag=flag):
                preview = self.cli(flag, "-o", str(output))
                self.assertIn("app.py", preview.stdout + preview.stderr)
                self.assertNotIn("PINNED_VERSION", preview.stdout + preview.stderr)
                self.assertFalse(output.exists())
        self.cli("-o", str(output))
        self.assertIn("PINNED_VERSION = 18", output.read_text(encoding="utf-8"))

    def test_budgets_include_utf8_text_and_manifest(self):
        self.write("a.py", "GREETING = 'こんにちは'")
        self.write("z.py", "# " + "🌍" * 1700)
        self.commit()
        for flag, amount in (("--max-bytes", "2400"), ("--max-tokens", "600")):
            with self.subTest(flag=flag):
                text = self.cli("--format", "text", flag, amount).stdout
                self.assertIn("こんにちは", text)
                self.assertLessEqual(len(text.encode("utf-8")), 2400)
