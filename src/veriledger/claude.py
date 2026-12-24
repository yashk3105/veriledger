"""Asks Claude through the claude program and its login. The model may read one folder and nothing else."""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
from pathlib import Path
from typing import Any


class ProviderError(RuntimeError):
    """No usable answer came."""


class LimitReached(ProviderError):
    """The plan's limit is used up: the run stops here and can go on later."""


_SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSW|CREDENTIAL", re.IGNORECASE)
_PRIVATE = [
    (re.compile(r"(?:/Users|/home)/[^/\s:'\"]+|[A-Za-z]:\\Users\\[^\\\s:'\"]+"), "~"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[e-mail]"),
    (re.compile(r"\b(?:sk|pk|key|ghp|gho|xox[a-z])[-_][\w-]{8,}|\bAIza[\w-]{20,}"), "[key]"),
    (re.compile(r"\b(Bearer|Basic)\s+[\w.~+/=-]{8,}", re.IGNORECASE), r"\1 [key]"),
]


def clean(text: str) -> str:
    """An error text without home folders, e-mail addresses and keys. It ends up in memos, traces and
    recordings that others read."""
    for name, value in os.environ.items():
        if len(value) >= 8 and _SECRET_NAME.search(name):
            text = text.replace(value, "[key]")
    home = str(Path.home())
    if len(home) > 1:
        text = text.replace(home, "~")
    for pattern, instead in _PRIVATE:
        text = pattern.sub(instead, text)
    return text


# All that the program gets from the environment: what it needs to find itself, its login and the network.
_KEEP = set(
    "PATH HOME USER LOGNAME SHELL TMPDIR TMP TEMP LANG TERM TZ SYSTEMROOT APPDATA LOCALAPPDATA USERPROFILE "
    "XDG_CONFIG_HOME XDG_DATA_HOME XDG_CACHE_HOME XDG_RUNTIME_DIR HTTP_PROXY HTTPS_PROXY ALL_PROXY NO_PROXY "
    "SSL_CERT_FILE SSL_CERT_DIR NODE_EXTRA_CA_CERTS CLAUDE_CONFIG_DIR CLAUDE_CODE_OAUTH_TOKEN".split()
)
_LIMIT = re.compile(
    r"\b(usage|session|weekly|rate|spending|\d+-hour|opus|sonnet)[ _]limit|hit your .*limit", re.I
)


class Reader:
    """Claude with Read, Grep and Glob in one folder: no settings, no memory, no web, no saved session."""

    def __init__(self, model: str, timeout_s: float = 1200):
        self.model, self.timeout_s = model, timeout_s
        self.program = (
            os.environ.get("VERILEDGER_CLAUDE") or shutil.which("claude") or "/opt/homebrew/bin/claude"
        )
        self.calls, self.tokens = 0, 0

    def ask(self, prompt: str, root: Path) -> list[dict[str, Any]]:
        command = [
            self.program, "-p", "--output-format", "json", "--tools", "Read,Grep,Glob", "--strict-mcp-config",
            "--setting-sources", "", "--no-session-persistence", "--disable-slash-commands", "--model", self.model,
        ]  # fmt: skip
        env = {k: v for k, v in os.environ.items() if k.upper() in _KEEP or k.startswith("LC_")}
        env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
        try:
            process = subprocess.Popen(
                command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                encoding="utf-8", errors="replace", cwd=root, env=env, start_new_session=True,
            )  # fmt: skip
        except OSError as error:
            raise ProviderError(
                f"the claude program can't be started ({error.strerror}); is it installed?"
            ) from None
        self.calls += 1
        try:
            out, err = process.communicate(prompt, timeout=self.timeout_s)
        except subprocess.TimeoutExpired:
            raise ProviderError(f"no answer within {self.timeout_s:.0f} seconds") from None
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            process.wait()
        try:
            reply = json.loads(out)
        except ValueError:
            said = clean((err or out).strip())[-300:] or "nothing was printed"
            raise (LimitReached if _LIMIT.search(said) else ProviderError)(said) from None
        for part in (reply.get("modelUsage") or {}).values():
            self.tokens += sum(
                int(part.get(k) or 0)
                for k in ("inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens")
            )
        text = str(reply.get("result") or "")
        if reply.get("is_error"):
            raise (LimitReached if _LIMIT.search(text) else ProviderError)(clean(text)[:300])
        found = objects(text)
        if not found:
            raise ProviderError("the answer held no list of figures")
        return found


def objects(text: str) -> list[dict[str, Any]]:
    """Every complete object of the answer, whatever stands around the list or if its end is missing."""
    decoder, found, at = json.JSONDecoder(), [], 0
    while (at := text.find("{", at)) >= 0:
        try:
            one, at = decoder.raw_decode(text, at)
        except ValueError:
            at += 1
            continue
        if isinstance(one, dict) and "id" in one:
            found.append(one)
    return found
