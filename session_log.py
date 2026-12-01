"""JSON session log, written next to the readable .txt log, plus secret redaction."""
import copy
import hashlib
import json
import logging
import os
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Optional
from urllib.parse import urlsplit, urlunsplit

import requests

from chatbot import ollama_url

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 2
PROJECT_DIR = Path(__file__).resolve().parent
REDACTED = "[REDACTED]"
_SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSWORD", re.IGNORECASE)
_URL = re.compile(r"https?://[^\s'\"<>]+")


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="milliseconds")


def sanitize_url(url: str) -> str:
    """Drop user name, password, query string and fragment: they may carry keys."""
    if not url:
        return url
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if ":" in host:
            host = f"[{host}]"
        if parts.port:
            host = f"{host}:{parts.port}"
        return urlunsplit((parts.scheme, host, parts.path, "", ""))
    except ValueError:
        return REDACTED


class Redactor:
    """Removes API keys (from the UI, arguments or the environment) from anything logged."""

    def __init__(self, extra: Iterable[str] = ()):
        self.secrets = set()
        self.add(*[v for k, v in os.environ.items()
                   if _SECRET_NAME.search(k) and len(v) >= 8])
        self.add(*extra)

    def add(self, *values: Optional[str]) -> None:
        for value in values:
            value = (value or "").strip()
            if len(value) >= 4:
                self.secrets.add(value)

    def text(self, value: str) -> str:
        for secret in sorted(self.secrets, key=len, reverse=True):
            value = value.replace(secret, REDACTED)
        return value

    def error(self, value: str) -> str:
        """For error messages, which may quote a request URL."""
        return self.text(_URL.sub(lambda m: sanitize_url(m.group(0)), value or ""))

    def deep(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {k: self.deep(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.deep(v) for v in value]
        return value


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def file_info(path: str, used_text: str) -> Dict[str, Any]:
    """Hash of a prompt file, or of the built-in text when there is no file."""
    p = Path(path)
    if p.is_file() and p.read_text(encoding="utf-8").strip():
        return {"file": p.name, "source": "file",
                "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
    return {"file": p.name, "source": "built-in default", "sha256": sha256_text(used_text)}


def git_info() -> Dict[str, Any]:
    def run(*args):
        return subprocess.run(["git", *args], cwd=PROJECT_DIR, capture_output=True,
                              text=True, timeout=10, check=True).stdout.strip()
    try:
        return {"commit": run("rev-parse", "HEAD"),
                "uncommitted_changes": bool(run("status", "--porcelain", "--untracked-files=no"))}
    except Exception:
        return {"commit": None, "uncommitted_changes": None}


def ollama_model_digest(api_url: str, model: str) -> Optional[str]:
    """Exact version of a local model, from /api/tags."""
    try:
        response = requests.get(ollama_url(api_url, "/api/tags"), timeout=5)
        wanted = model if ":" in model else f"{model}:latest"
        for entry in response.json().get("models", []):
            if entry.get("name") in (model, wanted):
                return entry.get("digest")
    except Exception as e:
        logger.info(f"Could not read Ollama model digest: {e}")
    return None


def close_unfinished(folder) -> int:
    """Mark logs left "running" by an earlier server as abandoned. Games live in the
    server's memory, so when it starts none of them can still be running."""
    closed = 0
    for path in Path(folder).glob("chat_session_*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("status") != "running":
                continue
            data.update(status="abandoned", end_time=now_iso())
            path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            text = path.with_suffix(".txt")
            if text.is_file():
                with open(text, "a", encoding="utf-8") as f:
                    f.write("[SYSTEM] Session abandoned: the server stopped before it was finished\n")
            closed += 1
        except (OSError, ValueError) as e:
            logger.warning(f"Could not close the log {path.name}: {e}")
    return closed


class SessionLog:
    """One JSON document per session, rewritten after every change so that
    an interrupted session still leaves a readable log."""

    def __init__(self, path: Path, data: Dict[str, Any], redactor: Redactor):
        self.path = Path(path)
        self.redactor = redactor
        self.data = {"schema_version": SCHEMA_VERSION, **data, "turns": []}
        self.save()

    def add_turn(self, role: str, text: str, step: int, **fields) -> Dict[str, Any]:
        turn = {
            "index": len(self.data["turns"]),
            "step": step,
            "role": role,
            "text": text,
            "timestamp": now_iso(),
            "response_time_s": None,
            "finish_reason": None,
            "prompt_tokens": None,
            "completion_tokens": None,
            "is_app_fallback": False,
            **fields,
        }
        self.data["turns"].append(turn)
        self.save()
        return turn

    def update(self, **fields) -> None:
        self.data.update(fields)
        self.save()

    def warn(self, text: str) -> None:
        if text not in self.data["warnings"]:
            self.data["warnings"].append(text)
            self.save()

    def save(self) -> None:
        try:
            clean = self.redactor.deep(copy.deepcopy(self.data))
            temp = self.path.with_suffix(".json.tmp")
            temp.write_text(json.dumps(clean, indent=2, ensure_ascii=False), encoding="utf-8")
            for attempt in range(5):
                try:
                    os.replace(temp, self.path)
                    return
                except PermissionError:  # Windows: a scanner or editor has the file open
                    time.sleep(0.1 * (attempt + 1))
            os.replace(temp, self.path)
        except Exception as e:
            logger.error(f"Error writing JSON log: {e}")
