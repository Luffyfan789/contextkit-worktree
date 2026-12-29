"""Run the installed CLI against a throwaway checkout. No network needed."""

import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path


def main():
    executable = Path(sys.executable).with_name("contextkit")
    if not executable.is_file():
        raise SystemExit("Run this demo with the Python environment where you installed ContextKit.")

    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    with tempfile.TemporaryDirectory(prefix="contextkit-demo-") as scratch:
        root = Path(scratch)

        def git(*args):
            subprocess.run(["git", "-c", "user.name=Demo", "-c", "user.email=demo@example.invalid",
                            *args], cwd=root, env=env, check=True)

        git("init", "-q", "--template=")
        for name, body in {
            "AGENTS.md": "Use UTC seconds. Keep expiration checks deterministic.",
            "src/cache.py": "def expired(now, deadline):\n    return now > deadline",
            "tests/test_cache.py": "from src.cache import expired\n\n\ndef test_before_deadline():\n    assert not expired(1, 2)",
            "docs/cache.md": "An entry expires exactly at its deadline.",
            "other.py": "UNRELATED = 1",
        }.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body + "\n", encoding="utf-8")
        git("add", ".")
        git("commit", "-qm", "Demo baseline")
        (root / "src/cache.py").write_text("def expired(now, deadline):\n    return now >= deadline\n")
        (root / "other.py").write_text("UNRELATED = 2\n")
        (root / ".env").write_text("DEMO_VALUE=PLACEHOLDER_ONLY\n")

        args = [str(executable), "src/cache.py", "--task", "Review the expiration boundary",
                "--doc", "docs/cache.md", "--max-tokens", "800"]
        print("$ contextkit", shlex.join(args[1:]), "--preview\n", flush=True)
        subprocess.run(args + ["--preview"], cwd=root, env=env, check=True)
        print("\n--- Generated handoff ---\n", flush=True)
        data = subprocess.check_output(args, cwd=root, env=env)
        if b"UNRELATED" in data or b"PLACEHOLDER_ONLY" in data or len(data) > 3200:
            raise SystemExit("Unexpected content or budget overrun.")
        sys.stdout.buffer.write(data)


if __name__ == "__main__":
    main()
