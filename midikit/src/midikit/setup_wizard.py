"""midikit-setup: detect this machine, recommend a local model, and write the composer-local config.

Run through the bootstrap scripts at the repo root (setup.ps1 / setup.sh), or directly:

  uv run --directory <repo>/midikit midikit-setup [--home DIR] [--yes] [--dry-run] ...

It writes, into the data folder (see config.py):
  config.json        chosen model(s), output folder, repo location
  mcp-servers.json   MCP config for ollmcp (or any MCP client) pointing at the midikit server
  chat.ps1/.cmd      (Windows) or chat.sh (macOS/Linux): start a chat with the model and the tools
  output/            where generated MIDI goes

Everything else it does (saving environment variables, installing the ollmcp chat client, pulling a
model) is asked first, or skipped with --no-*. Only the standard library is used here.
"""
from __future__ import annotations

import argparse
import ctypes
import functools
import json
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import config

# ----------------------------------------------------------------- model catalog
# Only models whose weights are under a permissive licence that allows commercial use
# (Apache-2.0 here). Sizes are the Ollama download sizes; check https://ollama.com/library.
# "rank" orders by how well the model drives the midikit tools (higher is better).


@dataclass(frozen=True)
class Model:
    tag: str
    size_gb: float
    license: str
    rank: int
    moe: bool
    note: str


CATALOG: list[Model] = [
    Model("gpt-oss:120b", 65, "Apache-2.0", 50, True,
          "Strongest option; needs ~80 GB of GPU or unified memory to run well."),
    Model("qwen3.6:35b-a3b-q4_K_M", 23, "Apache-2.0", 40, True,
          "Mixture-of-experts; fine with part of it in system RAM. Thinks longer before calling tools."),
    Model("gpt-oss:20b", 14, "Apache-2.0", 30, True,
          "Recommended default for 16 GB cards: fast and reliable at calling the midikit tools."),
    Model("qwen3.5:9b", 6.6, "Apache-2.0", 20, False,
          "For 8-12 GB cards. Check results with `midikit info`; small models misreport more."),
    Model("qwen3.5:4b", 3.4, "Apache-2.0", 10, False,
          "For 4-6 GB cards or CPU-only machines. Basic tool use only."),
]

CONTEXT_OVERHEAD_GB = 1.0  # runtime buffers; plus 5% of the model size for the KV cache at num_ctx 8192
RAM_RESERVE_GB = 8  # leave this much system RAM for the OS and your DAW


# ------------------------------------------------------------- hardware detection

@dataclass
class GPU:
    name: str
    vram_gb: float
    vendor: str  # nvidia | amd | intel | apple | other


@dataclass
class Hardware:
    os: str
    arch: str
    ram_gb: float
    gpus: list[GPU] = field(default_factory=list)
    unified: bool = False  # Apple Silicon: GPU shares system RAM

    @property
    def vram_gb(self) -> float:
        """GPU memory Ollama can use: the NVIDIA or AMD cards together (Ollama splits a model across
        cards of one vendor), whichever vendor has more. Integrated GPUs under 2 GB don't count."""
        if self.unified:
            return round(self.ram_gb * 0.75, 1)  # macOS lets the GPU wire about 3/4 of RAM by default
        per_vendor = [sum(g.vram_gb for g in self.gpus if g.vendor == v and g.vram_gb >= 2)
                      for v in ("nvidia", "amd")]
        return round(max(per_vendor), 1)


def _run(cmd: list[str], timeout: int = 15) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.stdout if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _ram_gb() -> float:
    if sys.platform == "win32":
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]
        m = MEMORYSTATUSEX()
        m.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
            return round(m.ullTotalPhys / 2**30, 1)
        return 0.0
    if sys.platform == "darwin":
        out = _run(["sysctl", "-n", "hw.memsize"]).strip()
        return round(int(out) / 2**30, 1) if out.isdigit() else 0.0
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                return round(int(line.split()[1]) / 2**20, 1)
    except OSError:
        pass
    return 0.0


def parse_nvidia_smi(text: str) -> list[GPU]:
    gpus = []
    for line in text.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 2:
            try:
                gpus.append(GPU(parts[0], round(float(parts[1]) / 1024, 1), "nvidia"))
            except ValueError:
                continue
    return gpus


def _vendor(name: str) -> str:
    n = name.lower()
    for key, v in (("nvidia", "nvidia"), ("geforce", "nvidia"), ("quadro", "nvidia"), ("rtx", "nvidia"),
                   ("amd", "amd"), ("radeon", "amd"), ("intel", "intel"), ("arc", "intel")):
        if key in n:
            return v
    return "other"


def _windows_display_adapters() -> list[GPU]:
    """Name and dedicated memory of each display adapter, from the registry (works for any vendor)."""
    import winreg

    gpus = []
    path = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path)
    except OSError:
        return gpus
    i = 0
    while True:
        try:
            sub = winreg.EnumKey(root, i)
        except OSError:
            break
        i += 1
        if not sub.isdigit():
            continue
        try:
            with winreg.OpenKey(root, sub) as k:
                name = winreg.QueryValueEx(k, "DriverDesc")[0]
                try:
                    mem = winreg.QueryValueEx(k, "HardwareInformation.qwMemorySize")[0]
                except OSError:
                    mem = winreg.QueryValueEx(k, "HardwareInformation.MemorySize")[0]
                if isinstance(mem, bytes):
                    mem = int.from_bytes(mem, "little")
                gpus.append(GPU(name, round(int(mem) / 2**30, 1), _vendor(name)))
        except OSError:
            continue
    return gpus


def _linux_amd() -> list[GPU]:
    out = _run(["rocm-smi", "--showproductname", "--showmeminfo", "vram", "--json"])
    if not out:
        return []
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return []
    gpus = []
    for card in data.values():
        if not isinstance(card, dict):
            continue
        total = next((v for k, v in card.items() if "VRAM Total Memory" in k), None)
        name = card.get("Card Series") or card.get("Card series") or "AMD GPU"
        if total and str(total).isdigit():
            gpus.append(GPU(name, round(int(total) / 2**30, 1), "amd"))
    return gpus


def detect() -> Hardware:
    hw = Hardware(os=platform.system(), arch=platform.machine(), ram_gb=_ram_gb())
    if sys.platform == "darwin":
        if hw.arch == "arm64":
            chip = _run(["sysctl", "-n", "machdep.cpu.brand_string"]).strip() or "Apple Silicon"
            hw.unified = True
            hw.gpus = [GPU(chip, hw.ram_gb, "apple")]
        return hw
    nvidia = parse_nvidia_smi(_run(["nvidia-smi", "--query-gpu=name,memory.total",
                                    "--format=csv,noheader,nounits"]))
    if sys.platform == "win32":
        others = [g for g in _windows_display_adapters() if g.vendor != "nvidia"]
    else:
        others = _linux_amd()
    hw.gpus = nvidia + others
    return hw


# --------------------------------------------------------------- recommendation

FIT_ORDER = {"gpu": 0, "partial": 1, "cpu": 2, "no": 3}
FIT_TEXT = {
    "gpu": "fits in GPU memory (fast)",
    "partial": "splits between GPU and system RAM (slower, usable)",
    "cpu": "runs on CPU / system RAM only (slow)",
    "no": "too large for this machine",
}


def fit(m: Model, hw: Hardware) -> str:
    need = m.size_gb * 1.05 + CONTEXT_OVERHEAD_GB
    vram = hw.vram_gb
    spare_ram = max(hw.ram_gb - RAM_RESERVE_GB, 0)
    if vram and need <= vram:
        return "gpu"
    if hw.unified:
        return "no"
    # Partial offload is worthwhile when much of the model sits on the GPU; MoE models cope better
    # because only a few experts run per token.
    if vram and need <= vram + spare_ram and (m.moe or vram >= 0.6 * need):
        return "partial"
    if need <= spare_ram:
        return "cpu"
    return "no"


def recommend(hw: Hardware, catalog: list[Model] = CATALOG) -> list[tuple[Model, str]]:
    """All catalog models with their fit, best choice first.

    The best choice is the highest-ranked model that fits in GPU memory; failing that, the
    highest-ranked one that partly fits; failing that, the smallest model that runs at all.
    """
    rated = [(m, fit(m, hw)) for m in catalog]
    for wanted in ("gpu", "partial"):
        hits = [r for r in rated if r[1] == wanted]
        if hits:
            best = max(hits, key=lambda r: r[0].rank)
            break
    else:
        runnable = [r for r in rated if r[1] != "no"]
        best = min(runnable, key=lambda r: r[0].size_gb) if runnable else min(rated, key=lambda r: r[0].size_gb)
    rest = sorted((r for r in rated if r is not best), key=lambda r: (FIT_ORDER[r[1]], -r[0].rank))
    return [best] + rest


def suggest_also(recs: list[tuple[Model, str]], chosen: str) -> list[str]:
    """A stronger model worth trying when it only partly fits: the smallest such one."""
    rank = next((m.rank for m, _ in recs if m.tag == chosen), 0)
    better = [m for m, f in recs if f == "partial" and m.rank > rank]
    return [min(better, key=lambda m: m.size_gb).tag] if better else []


# ------------------------------------------------------------------ tools on PATH

def find_ollama() -> str | None:
    exe = shutil.which("ollama")
    if exe:
        return exe
    if sys.platform == "win32":
        cand = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
        if cand.exists():
            return str(cand)
    return None


def installed_models(ollama: str) -> set[str]:
    """Tags `ollama list` reports (empty if the server isn't running)."""
    lines = _run([ollama, "list"]).splitlines()[1:]
    tags = {ln.split()[0] for ln in lines if ln.strip()}
    return tags | {t.removesuffix(":latest") for t in tags}


OLLAMA_INSTALL = {
    "win32": "Download and run the installer from https://ollama.com/download/windows "
             "(or: winget install Ollama.Ollama)",
    "darwin": "Download the app from https://ollama.com/download/mac (or: brew install ollama)",
    "linux": "See https://ollama.com/download/linux for the install command for your distribution",
}


# ------------------------------------------------------------------ prompts

class Asker:
    def __init__(self, assume_yes: bool):
        self.assume_yes = assume_yes

    def yes(self, q: str, default: bool) -> bool:
        if self.assume_yes or not sys.stdin.isatty():
            return default
        a = input(f"{q} [{'Y/n' if default else 'y/N'}] ").strip().lower()
        return default if not a else a.startswith("y")

    def text(self, q: str, default: str) -> str:
        if self.assume_yes or not sys.stdin.isatty():
            return default
        a = input(f"{q} [{default}] ").strip().strip('"')
        return a or default


# ------------------------------------------------------------ writing the config

def repo_root() -> Path:
    """The composer-local checkout this package lives in (…/midikit/src/midikit -> repo)."""
    return Path(__file__).resolve().parents[3]


def mcp_servers(uv: str, midikit_dir: Path, env: dict[str, str]) -> dict:
    return {"mcpServers": {"midikit": {
        "command": uv,
        "args": ["run", "--directory", str(midikit_dir), "midikit-mcp"],
        "env": env,
    }}}


def launchers(ollmcp: str, servers: Path, model: str) -> dict[str, str]:
    """Chat launcher scripts. The model can be overridden as the first argument."""
    if sys.platform == "win32":
        return {
            "chat.ps1": (
                "# Start a chat with a local model that can call the midikit tools.\n"
                "# Usage: .\\chat.ps1 [model]\n"
                f"param([string]$Model = '{model}')\n"
                f"& '{ollmcp}' -j '{servers}' -m $Model\n"),
            "chat.cmd": (
                "@echo off\r\n"
                "rem Start a chat with a local model that can call the midikit tools. Usage: chat [model]\r\n"
                f"set MODEL={model}\r\n"
                "if not \"%~1\"==\"\" set MODEL=%~1\r\n"
                f"\"{ollmcp}\" -j \"{servers}\" -m %MODEL%\r\n"),
        }
    return {"chat.sh": (
        "#!/bin/sh\n"
        "# Start a chat with a local model that can call the midikit tools. Usage: ./chat.sh [model]\n"
        f"exec '{ollmcp}' -j '{servers}' -m \"${{1:-{model}}}\"\n")}


def persist_env(values: dict[str, str], home: Path, dry_run: bool) -> str:
    """Save environment variables for future sessions. Returns a note for the user."""
    if not values:
        return ""
    if sys.platform == "win32":
        if dry_run:
            return "would set user environment variables: " + ", ".join(f"{k}={v}" for k, v in values.items())
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as k:
            for name, val in values.items():
                winreg.SetValueEx(k, name, 0, winreg.REG_EXPAND_SZ, val)
        # Tell running programs (Explorer, new terminals) that the environment changed.
        HWND_BROADCAST, WM_SETTINGCHANGE, SMTO_ABORTIFHUNG = 0xFFFF, 0x1A, 0x2
        ctypes.windll.user32.SendMessageTimeoutW(HWND_BROADCAST, WM_SETTINGCHANGE, 0, "Environment",
                                                 SMTO_ABORTIFHUNG, 5000, ctypes.byref(ctypes.c_ulong()))
        return ("saved user environment variables: " + ", ".join(values) +
                ". Open a new terminal, and quit and restart Ollama, for them to take effect.")
    env_sh = home / "env.sh"
    body = "".join(f"export {k}='{v}'\n" for k, v in values.items())
    if not dry_run:
        env_sh.write_text(body, encoding="utf-8")
    return (f"wrote {env_sh}. Add this line to your shell profile (~/.zshrc or ~/.bashrc):\n"
            f"    . '{env_sh}'\n"
            "  and make sure the Ollama server sees OLLAMA_MODELS too (for the systemd service: "
            "`sudo systemctl edit ollama`; for the macOS app: `launchctl setenv OLLAMA_MODELS ...`).")


# ------------------------------------------------------------------ main

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="midikit-setup", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--home", help="data folder for config, output, and (optionally) models and caches")
    p.add_argument("--models-dir", help="folder for Ollama's model store (sets OLLAMA_MODELS)")
    p.add_argument("--model", help="Ollama model tag to use instead of the recommendation")
    p.add_argument("--yes", "-y", action="store_true", help="accept every default without asking")
    p.add_argument("--dry-run", action="store_true", help="show what would happen; write and install nothing")
    p.add_argument("--detect", action="store_true", help="print hardware and model fit as JSON and exit")
    p.add_argument("--no-env", action="store_true", help="don't save environment variables")
    p.add_argument("--no-ollmcp", action="store_true", help="don't install the ollmcp chat client")
    p.add_argument("--no-pull", action="store_true", help="don't download the model")
    return p


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    hw = detect()
    recs = recommend(hw)

    if a.detect:
        print(json.dumps({"hardware": asdict(hw) | {"usable_gpu_memory_gb": hw.vram_gb},
                          "models": [asdict(m) | {"fit": f} for m, f in recs]}, indent=1))
        return 0

    ask = Asker(a.yes)
    dry = a.dry_run
    say = functools.partial(print, flush=True)  # keep order with subprocess output
    say("composer-local setup" + ("  (dry run: nothing is written or installed)" if dry else ""))

    # 1. hardware and model choice
    say(f"\nThis machine: {hw.os} {hw.arch}, {hw.ram_gb:g} GB RAM")
    for g in hw.gpus:
        usable = hw.unified or (g.vendor in ("nvidia", "amd") and g.vram_gb >= 2)
        say(f"  GPU: {g.name}, {g.vram_gb:g} GB" + (" (shared with system RAM)" if hw.unified else "")
            + ("" if usable else " (not used for models)"))
    if not hw.vram_gb:
        say("  No GPU that Ollama can use was found: models will run on the CPU.")
    if any(g.vendor == "amd" and g.vram_gb >= 2 for g in hw.gpus):
        say("  AMD GPUs work with Ollama only on supported cards: https://docs.ollama.com/gpu")

    say("\nModels (all Apache-2.0, commercial use allowed):")
    for i, (m, f) in enumerate(recs):
        star = "*" if i == 0 else " "
        say(f" {star} {m.tag:26} {m.size_gb:>5g} GB  {FIT_TEXT[f]}")
        say(f"     {m.note}")
    model = a.model or recs[0][0].tag
    if not a.model:
        model = ask.text("\nModel to use", model)
    extra = suggest_also(recs, model)
    if extra:
        say(f"Also worth trying when you want more depth and can wait longer: {extra[0]}")

    # 2. folders
    home = Path(a.home).expanduser() if a.home else Path(ask.text("\nData folder", str(config.home())))
    home = home.resolve()
    output = home / "output"
    env_values: dict[str, str] = {}
    if home != config.default_home().resolve():
        env_values["COMPOSER_LOCAL_HOME"] = str(home)
    for var, sub in (("UV_CACHE_DIR", "uv-cache"), ("UV_PYTHON_INSTALL_DIR", "uv-python")):
        # The bootstrap scripts point uv's cache and Python into the data folder; keep that.
        if os.environ.get(var, "").startswith(str(home)):
            env_values[var] = os.environ[var]
    models_dir = a.models_dir or os.environ.get("OLLAMA_MODELS")
    if not models_dir and ask.yes(f"Keep Ollama's models in {home / 'ollama-models'} "
                                  "(instead of Ollama's default folder)?", False):
        models_dir = str(home / "ollama-models")
    models_moved = bool(models_dir) and models_dir != os.environ.get("OLLAMA_MODELS")
    if models_dir:
        env_values["OLLAMA_MODELS"] = str(Path(models_dir).expanduser().resolve())

    # 3. tools
    uv = shutil.which("uv")
    if not uv:
        say("\nuv is not on PATH. Install it from https://docs.astral.sh/uv/ and run setup again.")
        return 1
    ollama = find_ollama()
    tool_dir, tool_bin = home / "uv-tools", home / "uv-tools-bin"
    ollmcp = tool_bin / ("ollmcp.exe" if sys.platform == "win32" else "ollmcp")
    midikit_dir = repo_root() / "midikit"

    servers_env = {"MIDIKIT_OUTPUT": str(output)}
    servers_env.update({k: v for k, v in env_values.items() if k != "OLLAMA_MODELS"})
    cfg = {
        "default_model": model,
        "other_models": extra,
        "output_dir": str(output),
        "repo": str(repo_root()),
        "ollmcp": str(ollmcp),
        "hardware": asdict(hw),
    }
    files = {
        "config.json": json.dumps(cfg, indent=1) + "\n",
        "mcp-servers.json": json.dumps(mcp_servers(uv, midikit_dir, servers_env), indent=2) + "\n",
        **launchers(str(ollmcp), home / "mcp-servers.json", model),
    }

    say(f"\nWriting to {home}:")
    for name in files:
        say(f"  {name}")
    say("  output/")
    if not dry:
        output.mkdir(parents=True, exist_ok=True)
        for name, body in files.items():
            (home / name).write_text(body, encoding="utf-8", newline="")
            if name.endswith(".sh"):
                (home / name).chmod(0o755)

    if env_values and not a.no_env:
        say("\nEnvironment variables for future sessions:")
        for k, v in env_values.items():
            say(f"  {k}={v}")
        if ask.yes("Save them?", True):
            say("  " + persist_env(env_values, home, dry))

    if not a.no_ollmcp:
        if ollmcp.exists():
            say(f"\nollmcp already installed: {ollmcp}")
        elif ask.yes("\nInstall the ollmcp chat client (MIT licence) into the data folder?", True):
            cmd = [uv, "tool", "install", "ollmcp"]
            say("  " + " ".join(cmd))
            if not dry:
                env = dict(os.environ, UV_TOOL_DIR=str(tool_dir), UV_TOOL_BIN_DIR=str(tool_bin))
                if subprocess.run(cmd, env=env).returncode != 0:
                    say("  ollmcp install failed; you can still use the midikit CLI and midikit-ask.")

    if not ollama:
        say("\nOllama is not installed. " + OLLAMA_INSTALL.get(sys.platform, OLLAMA_INSTALL["linux"]))
        say(f"Then run:  ollama pull {model}")
    elif models_moved:
        say(f"\nRestart Ollama so it uses the new model folder, then run:  ollama pull {model}")
    elif model in installed_models(ollama):
        say(f"\n{model} is already downloaded.")
    elif not a.no_pull and ask.yes(f"\nDownload {model} now (about {_size(model)})?", True):
        say(f"  ollama pull {model}")
        if not dry and subprocess.run([ollama, "pull", model]).returncode != 0:
            say("  pull failed; is the Ollama app or `ollama serve` running?")

    launcher = home / ("chat.ps1" if sys.platform == "win32" else "chat.sh")
    say("\nDone. Next:")
    say(f"  chat with tools:  {'& ' if sys.platform == 'win32' else ''}'{launcher}'")
    if extra:
        say(f"  other model:      ollama pull {extra[0]}, then pass it to the chat launcher")
    say(f"  quick check:      uv run --directory '{midikit_dir}' midikit-ask")
    say(f"  CLI:              uv run --directory '{midikit_dir}' midikit --help")
    return 0


def _size(tag: str) -> str:
    m = next((m for m in CATALOG if m.tag == tag), None)
    return f"{m.size_gb:g} GB" if m else "unknown size"


if __name__ == "__main__":
    sys.exit(main())
