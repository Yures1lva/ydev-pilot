"""API keys in the keychain of macOS, through its own `security` program.

A key never appears in the arguments of a process, in a file or in a log. What `security` stores it
can read back without a question, and so can other programs of the same user that call it.
"""

from __future__ import annotations

import re
import subprocess
import sys

ACCOUNT = "ydev-pilot"
_SECURITY = "/usr/bin/security"
KEY_PATTERN = r"[A-Za-z0-9._\-]{8,512}"
_KEY = re.compile(KEY_PATTERN)
_SERVICE = re.compile(r"[A-Za-z0-9 ._\-]+")
_known: dict[str, str] = {}


def available() -> bool:
    return sys.platform == "darwin"


def read(service: str) -> str:
    """The stored key, or an empty text. A key that was found is kept until the program ends."""
    if service in _known:
        return _known[service]
    if not available():
        return ""
    command = [_SECURITY, "find-generic-password", "-a", ACCOUNT, "-s", service, "-w"]
    try:
        # The keychain can ask for its password, so a person needs time to answer.
        found = subprocess.run(command, capture_output=True, text=True, timeout=120, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    key = found.stdout.strip() if found.returncode == 0 else ""
    if key:
        _known[service] = key
    return key


def known(service: str) -> str:
    """The key if this program has read it already. It never opens the keychain."""
    return _known.get(service, "")


def has(service: str) -> bool:
    """Whether a key is there. It does not read the key, so macOS has nothing to ask about."""
    if service in _known:
        return True
    if not available():
        return False
    command = [_SECURITY, "find-generic-password", "-a", ACCOUNT, "-s", service]
    try:
        return subprocess.run(command, capture_output=True, timeout=10, check=False).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def save(service: str, key: str) -> None:
    """Store the key, or replace the one that is there."""
    if not _KEY.fullmatch(key) or not _SERVICE.fullmatch(service):
        raise ValueError("This does not look like an API key.")
    if not available():
        raise OSError("The keychain is only there on macOS.")
    # Over stdin: the arguments of a process are visible to every program.
    line = f'add-generic-password -U -a "{ACCOUNT}" -s "{service}" -w "{key}"\n'
    subprocess.run(
        [_SECURITY, "-i"], input=line, capture_output=True, text=True, timeout=120, check=False
    )
    # `security -i` ends with 0 even when a line failed, so only reading it back proves it.
    _known.pop(service, None)
    if read(service) != key:
        _known.pop(service, None)
        raise OSError("The keychain did not store the key.")
