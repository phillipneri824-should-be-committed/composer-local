"""Where composer-local keeps its files, and the settings `midikit-setup` writes.

Nothing here is machine-specific. The data folder ("home") is, in order:
  1. the COMPOSER_LOCAL_HOME environment variable
  2. the per-user data folder for this OS:
     Windows  %LOCALAPPDATA%\\composer-local
     macOS    ~/Library/Application Support/composer-local
     Linux    $XDG_DATA_HOME/composer-local (default ~/.local/share/composer-local)
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

APP = "composer-local"
FALLBACK_MODEL = "gpt-oss:20b"


def default_home() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / APP
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / APP


def home() -> Path:
    env = os.environ.get("COMPOSER_LOCAL_HOME")
    return Path(env).expanduser() if env else default_home()


def config_path() -> Path:
    return home() / "config.json"


def mcp_servers_path() -> Path:
    return home() / "mcp-servers.json"


def load() -> dict:
    p = config_path()
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {}


def output_dir() -> Path:
    env = os.environ.get("MIDIKIT_OUTPUT")
    if env:
        return Path(env).expanduser()
    cfg = load().get("output_dir")
    return Path(cfg) if cfg else home() / "output"


def default_model() -> str:
    return os.environ.get("MIDIKIT_MODEL") or load().get("default_model") or FALLBACK_MODEL


def ollama_url() -> str:
    """Base URL of the Ollama API, honouring OLLAMA_HOST like the ollama CLI does."""
    host = os.environ.get("OLLAMA_HOST", "").strip() or "127.0.0.1:11434"
    if "://" not in host:
        host = "http://" + host
    scheme, rest = host.split("://", 1)
    rest = rest.rstrip("/")
    if rest.startswith("0.0.0.0"):  # a bind address, not somewhere to connect to
        rest = "127.0.0.1" + rest[len("0.0.0.0"):]
    if ":" not in rest.split("]")[-1]:
        rest += ":11434"
    return f"{scheme}://{rest}"
