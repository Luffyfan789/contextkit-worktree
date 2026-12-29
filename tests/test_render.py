"""Deterministic budget and consistency checks without subprocess timing."""

import hashlib
import unittest
from pathlib import Path
from unittest.mock import patch

from contextkit import ContextError
from contextkit.render import render
from contextkit.repository import Entry, Repository
from contextkit.selection import select


class RenderTests(unittest.TestCase):
    def test_two_different_modified_versions_cannot_share_a_handoff(self):
        repo = Repository(Path("."))
        repo.base = "a" * 40
        repo.files["module.py"] = Entry("b" * 40, True)
        reads = [b"VERSION = 2\n", b"VERSION = 2\n", b"VERSION = 3\n"]
        with patch("contextkit.repository.read_bytes", side_effect=reads), \
                patch.object(repo, "previous", return_value="VERSION = 1\n"):
            scope, items = select(repo, ["module.py"], [], True)
            self.assertEqual([item.kind for item in items], ["diff", "source"])
            with self.assertRaisesRegex(ContextError, "changed during the scan"):
                render(repo, scope, items, "", 8192, True)

    def test_exported_snapshot_detects_an_edit_before_render(self):
        repo = Repository(Path("."))
        repo.plain = True
        repo.files["demo.py"] = Entry()
        with patch("contextkit.repository.read_bytes", side_effect=[b"A", b"B"]):
            scope, items = select(repo, [], [], True)
            with self.assertRaisesRegex(ContextError, "changed during the scan"):
                render(repo, scope, items, "", 8192, False)

    def test_budget_includes_all_fences_and_multibyte_text(self):
        repo = Repository(Path("."))
        repo.files["src/é.py"] = Entry()
        content = ("print('🌍')\n" * 16 + "```\n" + "🪐" * 500).encode()
        with patch("contextkit.repository.read_bytes", return_value=content):
            scope, items = select(repo, ["src"], [], False)
            for markdown in (False, True):
                for limit in range(480, 2700, 13):
                    with self.subTest(markdown=markdown, limit=limit):
                        result = render(repo, scope, items, "Review 🌎", limit, markdown)
                        self.assertLessEqual(len(result.document), limit)
                        text = result.document.decode("utf-8")
                        self.assertIn("print('🌍')", text)
                        self.assertNotIn("print(", result.preview)
                        self.assertIn(hashlib.sha256(result.document).hexdigest()[:16], result.receipt)
                        if markdown:
                            self.assertTrue(text.endswith("```\n"))
