"""midikit as an MCP server (stdio). Run: uv run --directory <repo>/midikit midikit-mcp

Relative file paths are resolved against the output folder: MIDIKIT_OUTPUT if set,
else the output_dir from midikit-setup's config, else <data folder>/output (see config.py).
"""
from __future__ import annotations

import functools
import json
from pathlib import Path

from mcp.server.mcpserver import MCPServer  # mcp 2.x name for FastMCP

from . import config, ops
from .theory import ALIASES, MODES

OUTPUT_DIR = config.output_dir()

mcp = MCPServer(
    "midikit",
    instructions=(
        "Theory-aware MIDI tools. Bare file names are read from and written to "
        f"{OUTPUT_DIR}. Keys/modes are written like 'C ionian', 'A lydian dominant', "
        "'E phrygian', 'F# minor'. Chain tools by passing one tool's output file as the next one's input."
    ),
)


def _path(p: str) -> Path:
    q = Path(p)
    if not q.is_absolute():
        q = OUTPUT_DIR / q
    return q


def _in(p: str) -> Path:
    """Input path; if a bare name isn't found, look for a unique match under the output folder."""
    q = _path(p)
    if not q.exists():
        hits = list(OUTPUT_DIR.rglob(Path(p).name))
        if len(hits) == 1:
            return hits[0]
        known = sorted(str(h.relative_to(OUTPUT_DIR)) for h in OUTPUT_DIR.rglob("*.mid"))[:40]
        raise FileNotFoundError(f"input file not found: {p}. Files under {OUTPUT_DIR}: {known}")
    return q


def _out(r: dict) -> str:
    return json.dumps(r, indent=1)


def _safe(fn):
    """Return errors as text so the model sees what went wrong and can retry."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as e:
            return f"ERROR ({type(e).__name__}): {e}"
    return wrapper


@mcp.tool()
@_safe
def write_chords(progression: str, output_file: str, key: str = "", meter: str = "4/4",
                 bars_per_chord: float = 1.0, tempo: float = 100.0) -> str:
    """Write a MIDI chord track (block chords + bass) from chord symbols like "Dm7 G7 Cmaj7"
    or roman numerals like "ii7 V7 Imaj7" (roman numerals need key, e.g. "C major")."""
    return _out(ops.chords(progression, _path(output_file), key or None, meter, bars_per_chord, tempo))


@mcp.tool()
@_safe
def modal_shift(input_file: str, target_mode: str, output_file: str, source_mode: str = "") -> str:
    """Re-map every note of a MIDI file by scale degree into another mode, keeping rhythm and register.
    target_mode e.g. "C lydian dominant".
    source_mode: the key/mode the input is in, e.g. "E phrygian". If the user states it, ALWAYS pass it;
    leave empty only when unknown (then it is estimated from the notes, which can guess wrong)."""
    return _out(ops.modal_shift(_in(input_file), target_mode, _path(output_file), source_mode or None))


@mcp.tool()
@_safe
def harmonize(input_file: str, output_file: str, mode: str = "", interval: str | int = "third",
              below: bool = False, track: int = -1) -> str:
    """Add a diatonic parallel harmony (third/fourth/fifth/sixth/octave, above or below) in the
    given mode (e.g. "E phrygian") as a new track. track=-1 picks the first pitched track.
    If the user names the mode, ALWAYS pass it; empty means estimate it from the notes."""
    return _out(ops.harmonize(_in(input_file), _path(output_file), mode or None, interval, below,
                              None if track < 0 else track))


@mcp.tool()
@_safe
def generate_melody(chords: str, key: str, output_file: str, meter: str = "4/4", mood: str = "calm",
                    seed: int = 1, bars_per_chord: float = 1.0, include_chords: bool = True) -> str:
    """Rule-based melody over a chord progression (chord tones on strong beats, scale/passing tones
    on weak beats). mood: calm|tense|bright|dark. Same seed -> same melody; change seed for variants."""
    return _out(ops.melody(chords, _path(output_file), key, meter, mood, seed, bars_per_chord, None,
                           include_chords))


@mcp.tool()
@_safe
def midi_info(input_file: str) -> str:
    """Describe a MIDI file: major/minor key estimate, mode estimate (all modes), fitting modes, tempo,
    meter, tracks, note range. Use it to check results before describing them to the user."""
    return _out(ops.info(_in(input_file)))


@mcp.tool()
@_safe
def list_modes() -> str:
    """List supported mode names and accepted aliases."""
    return _out({"modes": list(MODES), "aliases": ALIASES})


@mcp.tool()
@_safe
def list_output_files() -> str:
    """List MIDI files in the output folder."""
    return _out({"folder": str(OUTPUT_DIR), "files": sorted(p.name for p in OUTPUT_DIR.glob("*.mid"))})


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    mcp.run()


if __name__ == "__main__":
    main()
