"""Conservative exclusions shared by worktree files, HEAD blobs and previews."""

import os
import re
import stat
import unicodedata
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath

from . import ContextError

FILE_LIMIT = 256 * 1024
SKIP_DIRS = frozenset("""
.git .svn .hg .bzr .idea .vscode .venv venv .tox .nox __pycache__ .pytest_cache
.mypy_cache .ruff_cache .cache cache caches .gradle node_modules bower_components
vendor third_party build dist target out coverage htmlcov .next .nuxt .parcel-cache
.turbo .yarn .pnpm-store .terraform .serverless .angular .svelte-kit .output
.astro .bundle .dart_tool .build deriveddata .eggs .history .ipynb_checkpoints
.ssh .aws .gnupg .gcloud .kube .docker .azure .config .vault
""".split())
DENY_NAMES = frozenset("""
.envrc .direnv .netrc _netrc .npmrc .yarnrc .yarnrc.yml .pypirc pip.conf
.dockercfg .git-credentials .gitconfig .gitmodules .contextkitignore .ds_store
kubeconfig known_hosts authorized_keys shadow passwd htpasswd .htpasswd auth.json
package-lock.json yarn.lock pnpm-lock.yaml cargo.lock poetry.lock uv.lock
composer.lock gemfile.lock go.sum
""".split())
DENY_SUFFIXES = tuple("""
.pem .key .p12 .pfx .jks .keystore .pkcs12 .der .crt .cer .kdbx .gpg .asc
.ppk .ovpn .p8 .keytab .mobileprovision .tfstate .tfvars .tfstate.backup .tfvars.json
.tfplan .sqlite .sqlite3 .db .bak .log .pyc .pyo .so
.dylib .dll .exe .o .a .class .wasm .min.js .min.css .map .zip .gz .tar .7z
.jar .whl .pdf .png .jpg .jpeg .webp .gif .ico .mp3 .mp4 .woff .woff2 .ttf
""".split())
_PRIVATE_NAME = re.compile(
    r"(?:^|[._-])(?:env|secrets?|credentials?|private[._-]?keys?|"
    r"passwords?|passwd|tokens?|api[._-]?keys?|kube[._-]?config|"
    r"service[._-]?accounts?(?:[._-]?key)?|client[._-]?secrets?|"
    r"id_(?:rsa|dsa|ecdsa|ed25519)|oauth|keychain)(?:$|[._-])"
)
# Require a literal value for assignments. Skip the whole file, including context
# lines and earlier revisions, instead of attempting to edit a secret in place.
_CREDENTIAL = re.compile(
    r"-----BEGIN (?:[A-Z0-9 ]*PRIVATE KEY|PGP PRIVATE KEY BLOCK)-----"
    r"|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"
    r"|\b(?:gh[pousr]_|github_pat_|sk-(?:proj-)?|sk_live_|xox[baprs]-|AIza)[\w-]{12,}"
    r"|\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,}"
    r"|://[^\s/:@]+:[^\s/@]+@"
    r"|(?i:\bbearer[ \t]+[a-z0-9._~+/-]{8,}"
    r"|(?:api[_-]?key|access[_-]?key(?:[_-]?id)?|client[_-]?key[_-]?data|password|passwd|secret|"
    r"(?:access[_-]?|refresh[_-]?|auth[_-]?)?token|private[_-]?key)"
    r"['\"]?\s*[:=]\s*(?:['\"][^'\"\n]{3,}['\"]|[a-z0-9/+_=-]{6,}(?=\s|$|[,;}]))"
    r")"
)


class Excluded(Exception):
    """The reason is safe to aggregate. Never expose a match or filename."""


def sensitive(text: str) -> bool:
    return bool(_CREDENTIAL.search(text))


def safe_name(path: str) -> bool:
    if not path or path.startswith("/") or "\\" in path or sensitive(path):
        return False
    if any(unicodedata.category(c) in ("Cc", "Cf", "Cs") for c in path):
        return False
    parts = path.casefold().split("/")
    return not (
        any(p in ("", ".", "..") or p in SKIP_DIRS or p in DENY_NAMES
            or p.endswith(".egg-info") or _PRIVATE_NAME.search(p) for p in parts)
        or parts[-1].endswith(DENY_SUFFIXES)
    )


def matches(path: str, rules: list) -> bool:
    """Deny-only globs. A slash anchors to root. Check every ancestor too."""
    parts = path.split("/")
    for pattern in rules:
        anchored = "/" in pattern.rstrip("/")
        glob = pattern.strip("/")
        for i in range(1, len(parts) + 1):
            name = "/".join(parts[:i]) if anchored else parts[i - 1]
            if fnmatchcase(name, glob) or (glob.startswith("**/") and fnmatchcase(name, glob[3:])):
                return True
    return False


def read_bytes(root: Path, path: str) -> bytes:
    """Read a bounded regular file without following a symlink in any component."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    parts = PurePosixPath(path).parts
    directory = os.open(root, flags | os.O_DIRECTORY)
    try:
        for part in parts[:-1]:
            parent = os.open(part, flags | os.O_DIRECTORY, dir_fd=directory)
            os.close(directory)
            directory = parent
        info = os.stat(parts[-1], dir_fd=directory, follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode):
            raise Excluded("non-regular")
        if info.st_size > FILE_LIMIT:
            raise Excluded("large")
        with os.fdopen(os.open(parts[-1], flags, dir_fd=directory), "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise Excluded("non-regular")
            data = stream.read(FILE_LIMIT + 1)
    finally:
        os.close(directory)
    if len(data) > FILE_LIMIT:
        raise Excluded("large")
    return data


def decode(data: bytes) -> str:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise Excluded("binary") from None
    if re.search(r"[\x00-\x08\x0b\x0e-\x1f\x7f-\x9f]", text):
        raise Excluded("binary")
    if text.startswith(("# ContextKit handoff\n", "ContextKit handoff\n")):
        raise Excluded("previous report")
    if sensitive(text):
        raise Excluded("sensitive")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def ignore_rules(root: Path, extra: list) -> list:
    try:
        config = read_bytes(root, ".contextkitignore").decode("utf-8-sig")
    except FileNotFoundError:
        config = ""
    except (UnicodeError, OSError, Excluded):
        raise ContextError("Cannot safely read .contextkitignore. Check its type and encoding.") from None
    rules = [p.strip() for p in config.splitlines() if p.strip() and not p.lstrip().startswith("#")]
    rules += extra
    if any(not p.strip("/") or p.startswith("!") or "\x00" in p for p in rules):
        raise ContextError("Ignore rules must be nonempty deny-only globs. Negation is unsupported.")
    return rules
