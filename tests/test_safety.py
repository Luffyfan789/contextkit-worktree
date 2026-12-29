"""Regression tests for content crossing the handoff boundary."""

import os
import shlex
import unittest

from contextkit.safety import FILE_LIMIT, safe_name, sensitive
from tests.support import RepoCase


class PolicyTests(unittest.TestCase):
    def test_hard_exclusions_at_any_depth(self):
        for name in (".ENV", "dev/.env.production", "keys/id_ed25519", "api-key.txt", "aws/credentials",
                     ".aws/config", "src/service-account.json", "keys/identity.PEM", "bundle.p12",
                     "app/__pycache__/a.py", "web/node_modules/demo/src.js", "out/main.js",
                     "dev.kubeconfig.yaml", "prod.tfvars.json", "terraform.tfstate.backup",
                     "ServiceAccountKey.json", "kubeconfig.yml", "clientSecret.json",
                     "secrets.yml", "settings/.netrc", "cache/file.py", "repo/.git/config",
                     "foo\nbar.py", "/etc/config", "../outside.py"):
            with self.subTest(name=name):
                self.assertFalse(safe_name(name))
        for name in ("src/auth.py", "test/test_feature.py", "docs/Usage guide.md"):
            self.assertTrue(safe_name(name))

    def test_content_heuristics(self):
        for sample in ("-----BEGIN " + "OPENSSH PRIVATE KEY-----", "ghp_" + "a" * 36,
                       "client-key-data" + ": Y2xpZW50LWNyZWRlbnRpYWw=",
                       "AKIA" + "Z" * 16, "sk-proj-" + "a" * 30, "Bearer " + "X" * 24,
                       "API_KEY" + " = 'not-for-sharing'", '{"password"' + ': "not-for-sharing"}',
                       "postgres://demo:" + "fixture@localhost/database"):
            with self.subTest(prefix=sample[:4]):
                self.assertTrue(sensitive(sample))
        self.assertFalse(sensitive('token = os.environ.get("TOKEN")'))


class BoundaryTests(RepoCase):
    def test_removed_credentials_never_return_in_patch_or_preview(self):
        self.write("config.py", "API_KEY" + " = 'CANARY_REMOVED'")
        self.write("old.md", "-----BEGIN " + "PRIVATE KEY-----\nCANARY_PEM")
        self.write("safe.py", "OLD_FLAG = True")
        self.commit()
        self.write("config.py", "USE_KEYCHAIN = True")
        (self.root / "old.md").unlink()
        self.write("safe.py", "NEW_FLAG = True")
        self.write("added.py", "password" + " = 'CANARY_NEW'")
        self.write("settings.json", '{"access_token"' + ': "CANARY_TOKEN"}')
        result = self.cli()
        preview = self.cli("--preview")
        self.assertIn("USE_KEYCHAIN", result.stdout)
        self.assertIn("-OLD_FLAG", result.stdout)
        self.assertNotIn("CANARY_", result.stdout + result.stderr + preview.stdout + preview.stderr)
        self.assertNotIn("added.py", preview.stdout)
        self.assertIn("sensitive", preview.stdout)

    def test_cloud_configuration_is_hidden_in_worktree_and_history(self):
        paths = ("prod.tfvars.json", "terraform.tfstate.backup", "kubeconfig.yaml",
                 "dev.kubeconfig.yml", "serviceAccountKey.json")
        self.write("app.py", "PUBLIC_CODE = 1")
        for name in paths:
            self.write("removed/" + name, '{"arbitrary": "HIDDEN_OLD"}')
        self.commit()
        for name in paths:
            (self.root / "removed" / name).unlink()
            self.write("new/" + name, '{"arbitrary": "HIDDEN_NEW"}')
        self.write("settings.yaml", "client-key-data" + ": HIDDEN_INLINE_VALUE")
        output = self.cli(".").stdout
        self.assertIn("PUBLIC_CODE", output)
        self.assertNotIn("HIDDEN_", output)
        for name in paths:
            self.assertNotIn(name, output)

    def test_no_follow_including_replaced_parent_and_fifo(self):
        self.write("gone/module.py", "BASE_PRIVATE = 1")
        self.write("app.py", "PUBLIC = 1")
        self.commit()
        (self.root / "gone").rename(self.root.parent / "outside")
        outside = self.root.parent / "outside"
        (outside / "module.py").write_text("OUTSIDE_PRIVATE = 2")
        (self.root / "gone").symlink_to(outside, target_is_directory=True)
        (self.root / "link.py").symlink_to(outside / "module.py")
        os.mkfifo(self.root / "pipe.py")
        self.write("app.py", "PUBLIC = 2")
        result = self.cli(".")
        self.assertIn("PUBLIC = 2", result.stdout)
        self.assertNotIn("PRIVATE", result.stdout)
        self.assertNotIn("link.py", result.stdout)

    def test_symlinked_ignore_configuration_fails_closed(self):
        self.write("app.py", "NO_READ = 1")
        (self.root / ".contextkitignore").symlink_to(self.root / "app.py")
        result = self.cli(code=2)
        self.assertIn(".contextkitignore", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_never_runs_repository_filters_or_diff_helpers(self):
        self.write("feature.py", "VALUE = 1")
        self.write(".gitattributes", "feature.py filter=fixture diff=fixture")
        self.commit()
        marker = self.root.parent / "unexpected-command"
        helper = "touch " + shlex.quote(str(marker)) + " && cat"
        self.git("config", "filter.fixture.clean", helper)
        self.git("config", "diff.fixture.textconv", helper)
        self.git("config", "diff.fixture.command", helper)
        self.git("config", "core.fsmonitor", helper)
        self.write("feature.py", "VALUE = 2")
        result = self.cli("feature.py")
        self.assertIn("-VALUE = 1", result.stdout)
        self.assertIn("+VALUE = 2", result.stdout)
        self.assertFalse(marker.exists())

    def test_ignore_precedence_and_raw_binary_content(self):
        self.write(".gitignore", "private/*\n!private/keep.py")
        self.write(".contextkitignore", "# private modules\ninternal/\n*.generated.py\n/dev.py")
        for path in ("internal/module.py", "private/memo.py", "other.generated.py", "dev.py",
                     "manual.txt", "src/manual.tmp"):
            self.write(path, "CANARY_EXCLUDE")
        self.write("private/keep.py", "OK_PUBLIC")
        self.write("src/dev.py", "OK_NESTED")
        self.write(":(literal)feature.py", "OK_LITERAL")
        (self.root / "not_code.py").write_bytes(b"\xffCANARY_EXCLUDE")
        self.write("oversize.py", "CANARY_EXCLUDE" + "x" * FILE_LIMIT)
        result = self.cli(".", "--ignore", "manual.*")
        self.assertIn("OK_PUBLIC", result.stdout)
        self.assertIn("OK_NESTED", result.stdout)
        self.assertIn("OK_LITERAL", result.stdout)
        self.assertNotIn("CANARY_EXCLUDE", result.stdout)

    def test_ignore_negation_and_bad_selectors_are_errors(self):
        self.write(".contextkitignore", "!secrets.txt")
        self.cli(code=2)
        self.write(".contextkitignore", "internal/")
        self.write("internal/private.py", "CANARY_EXCLUDE")
        for args in (("../outside.py",), (str(self.root / "app.py"),), ("missing.py",),
                     ("--doc", "internal/private.py"), ("--task", "password" + "=CANARY_EXCLUDE")):
            with self.subTest(args=args):
                result = self.cli(*args, code=2)
                self.assertEqual(result.stdout, "")
                self.assertNotIn("CANARY_EXCLUDE", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
