"""Isolated CLI fixtures."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class RepoCase(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name) / "demo repo"
        self.root.mkdir()
        # Do not use a developer's index, signing keys, templates, or Git hooks.
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                        PYTHONDONTWRITEBYTECODE="1")
        if self.env.get("PYTHONPATH"):
            self.env["PYTHONPATH"] = os.pathsep.join(
                str(Path(p).resolve()) for p in self.env["PYTHONPATH"].split(os.pathsep)
            )
        self.git("init", "-q")

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-c", "user.name=Example", "-c", "user.email=dev@example.invalid", *args],
            cwd=self.root, env=self.env, text=True,
        ).strip()

    def write(self, path, content):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content + "\n", encoding="utf-8")

    def commit(self):
        self.git("add", ".")
        self.git("commit", "-qm", "Fixture")

    def cli(self, *args, code=0, root=None):
        result = subprocess.run(
            [sys.executable, "-m", "contextkit", "--root", str(root or self.root), *args],
            cwd=self.root, env=self.env, capture_output=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(result.returncode, code, result.stderr)
        return result
