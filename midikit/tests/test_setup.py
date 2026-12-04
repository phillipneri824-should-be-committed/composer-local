import json
import sys

import pytest

from midikit import config, setup_wizard as sw
from midikit.setup_wizard import GPU, Hardware


def hw(vram=0.0, ram=32.0, vendor="nvidia", unified=False):
    gpus = [GPU("Test GPU", vram, vendor)] if vram else []
    return Hardware("Windows", "AMD64", ram, gpus, unified)


@pytest.mark.parametrize(
    "machine,best",
    [
        (hw(16, 32), "gpt-oss:20b"),                      # 16 GB card
        (hw(24, 64), "gpt-oss:20b"),                      # 23 GB MoE + context doesn't fit 24 GB
        (hw(32, 64), "qwen3.6:35b-a3b-q4_K_M"),
        (hw(96, 128), "gpt-oss:120b"),
        (hw(12, 32), "qwen3.5:9b"),
        (hw(8, 16), "qwen3.5:9b"),
        (hw(6, 16), "qwen3.5:4b"),
        (hw(0, 16), "qwen3.5:4b"),                        # CPU only
        (hw(0, 16, unified=True, vendor="apple"), "qwen3.5:9b"),
        (Hardware("Darwin", "arm64", 36, [GPU("M3 Pro", 36, "apple")], True), "qwen3.6:35b-a3b-q4_K_M"),
        (Hardware("Darwin", "arm64", 24, [GPU("M4", 24, "apple")], True), "gpt-oss:20b"),
        (Hardware("Darwin", "arm64", 128, [GPU("M4 Max", 128, "apple")], True), "gpt-oss:120b"),
    ],
)
def test_recommend_picks_best_fitting_model(machine, best):
    assert sw.recommend(machine)[0][0].tag == best


def test_fit_levels_on_16gb_card():
    fits = {m.tag: f for m, f in sw.recommend(hw(16, 32))}
    assert fits["gpt-oss:20b"] == "gpu"
    assert fits["qwen3.6:35b-a3b-q4_K_M"] == "partial"
    assert fits["gpt-oss:120b"] == "no"


def test_suggest_also_offers_stronger_partial_model():
    recs = sw.recommend(hw(16, 64))
    assert sw.suggest_also(recs, "gpt-oss:20b") == ["qwen3.6:35b-a3b-q4_K_M"]
    assert sw.suggest_also(sw.recommend(hw(96, 128)), "gpt-oss:120b") == []


def test_small_integrated_gpu_is_ignored():
    machine = Hardware("Windows", "AMD64", 64, [GPU("RTX", 16, "nvidia"), GPU("Radeon iGPU", 0.5, "amd")])
    assert machine.vram_gb == 16


def test_intel_gpu_does_not_count_as_vram():
    assert hw(8, 16, vendor="intel").vram_gb == 0


def test_catalog_is_commercially_licensed():
    assert {m.license for m in sw.CATALOG} <= {"Apache-2.0", "MIT"}


def test_parse_nvidia_smi():
    gpus = sw.parse_nvidia_smi("NVIDIA GeForce RTX 4080 SUPER, 16376\nNVIDIA RTX A2000, 6138\nbad line\n")
    assert [(g.name, g.vram_gb) for g in gpus] == [("NVIDIA GeForce RTX 4080 SUPER", 16.0), ("NVIDIA RTX A2000", 6.0)]


@pytest.mark.parametrize(
    "env,url",
    [(None, "http://127.0.0.1:11434"), ("0.0.0.0", "http://127.0.0.1:11434"),
     ("myhost:1234", "http://myhost:1234"), ("https://box.lan", "https://box.lan:11434")],
)
def test_ollama_url(monkeypatch, env, url):
    if env is None:
        monkeypatch.delenv("OLLAMA_HOST", raising=False)
    else:
        monkeypatch.setenv("OLLAMA_HOST", env)
    assert config.ollama_url() == url


def test_output_dir_precedence(monkeypatch, tmp_path):
    monkeypatch.delenv("MIDIKIT_OUTPUT", raising=False)
    monkeypatch.setenv("COMPOSER_LOCAL_HOME", str(tmp_path))
    assert config.output_dir() == tmp_path / "output"
    (tmp_path / "config.json").write_text(json.dumps({"output_dir": str(tmp_path / "mid")}))
    assert config.output_dir() == tmp_path / "mid"
    monkeypatch.setenv("MIDIKIT_OUTPUT", str(tmp_path / "env"))
    assert config.output_dir() == tmp_path / "env"


def test_wizard_writes_config_into_home(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(sw, "detect", lambda: hw(16, 32))
    monkeypatch.delenv("OLLAMA_MODELS", raising=False)
    monkeypatch.delenv("UV_CACHE_DIR", raising=False)
    monkeypatch.delenv("UV_PYTHON_INSTALL_DIR", raising=False)
    home = tmp_path / "data"
    rc = sw.main(["--home", str(home), "--yes", "--no-env", "--no-ollmcp", "--no-pull"])
    assert rc == 0
    cfg = json.loads((home / "config.json").read_text(encoding="utf-8"))
    assert cfg["default_model"] == "gpt-oss:20b"
    assert cfg["output_dir"] == str(home.resolve() / "output")
    servers = json.loads((home / "mcp-servers.json").read_text(encoding="utf-8"))["mcpServers"]["midikit"]
    assert servers["args"][-1] == "midikit-mcp"
    assert servers["env"]["MIDIKIT_OUTPUT"] == cfg["output_dir"]
    assert servers["env"]["COMPOSER_LOCAL_HOME"] == str(home.resolve())
    launcher = "chat.ps1" if sys.platform == "win32" else "chat.sh"
    assert "gpt-oss:20b" in (home / launcher).read_text(encoding="utf-8")
    assert (home / "output").is_dir()


def test_wizard_dry_run_writes_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(sw, "detect", lambda: hw(8, 16))
    home = tmp_path / "data"
    assert sw.main(["--home", str(home), "--yes", "--dry-run", "--no-ollmcp", "--no-pull", "--no-env"]) == 0
    assert not home.exists()


def test_no_personal_paths_in_sources():
    root = sw.repo_root()
    for p in list((root / "midikit" / "src").rglob("*.py")) + [root / "setup.ps1", root / "setup.sh"]:
        text = p.read_text(encoding="utf-8")
        assert "midi-tools" not in text and "G:\\" not in text, p
