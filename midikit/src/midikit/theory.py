"""Scales, modes and pitch helpers used by every midikit command."""
from __future__ import annotations

import re
from dataclasses import dataclass

NOTE_PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
PC_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]

# Seven-note modes as semitone offsets from the tonic.
MODES: dict[str, list[int]] = {
    # Church modes (major-scale family)
    "ionian": [0, 2, 4, 5, 7, 9, 11],
    "dorian": [0, 2, 3, 5, 7, 9, 10],
    "phrygian": [0, 1, 3, 5, 7, 8, 10],
    "lydian": [0, 2, 4, 6, 7, 9, 11],
    "mixolydian": [0, 2, 4, 5, 7, 9, 10],
    "aeolian": [0, 2, 3, 5, 7, 8, 10],
    "locrian": [0, 1, 3, 5, 6, 8, 10],
    # Melodic minor family
    "melodic minor": [0, 2, 3, 5, 7, 9, 11],
    "dorian b2": [0, 1, 3, 5, 7, 9, 10],
    "lydian augmented": [0, 2, 4, 6, 8, 9, 11],
    "lydian dominant": [0, 2, 4, 6, 7, 9, 10],
    "mixolydian b6": [0, 2, 4, 5, 7, 8, 10],
    "locrian #2": [0, 2, 3, 5, 6, 8, 10],
    "altered": [0, 1, 3, 4, 6, 8, 10],
    # Harmonic minor family
    "harmonic minor": [0, 2, 3, 5, 7, 8, 11],
    "locrian #6": [0, 1, 3, 5, 6, 9, 10],
    "ionian #5": [0, 2, 4, 5, 8, 9, 11],
    "dorian #4": [0, 2, 3, 6, 7, 9, 10],
    "phrygian dominant": [0, 1, 4, 5, 7, 8, 10],
    "lydian #2": [0, 3, 4, 6, 7, 9, 11],
    "ultralocrian": [0, 1, 3, 4, 6, 8, 9],
}

ALIASES = {
    "major": "ionian",
    "minor": "aeolian",
    "natural minor": "aeolian",
    "jazz minor": "melodic minor",
    "ascending melodic minor": "melodic minor",
    "phrygian #6": "dorian b2",
    "javanese": "dorian b2",
    "lydian #5": "lydian augmented",
    "acoustic": "lydian dominant",
    "overtone": "lydian dominant",
    "lydian b7": "lydian dominant",
    "mixolydian #4": "lydian dominant",
    "mixolydian #11": "lydian dominant",
    "aeolian dominant": "mixolydian b6",
    "mixolydian b13": "mixolydian b6",
    "hindu": "mixolydian b6",
    "melodic major": "mixolydian b6",
    "half diminished": "locrian #2",
    "aeolian b5": "locrian #2",
    "super locrian": "altered",
    "superlocrian": "altered",
    "altered dominant": "altered",
    "diminished whole tone": "altered",
    "augmented major": "ionian #5",
    "ionian augmented": "ionian #5",
    "ukrainian dorian": "dorian #4",
    "romanian minor": "dorian #4",
    "lydian #9": "lydian #2",
    "spanish phrygian": "phrygian dominant",
    "phrygian major": "phrygian dominant",
    "freygish": "phrygian dominant",
    "mixolydian b9 b13": "phrygian dominant",
    "super locrian bb7": "ultralocrian",
    "altered bb7": "ultralocrian",
}


def pc_name(pc: int) -> str:
    return PC_NAMES[pc % 12]


def note_name(midi: int) -> str:
    return f"{pc_name(midi)}{midi // 12 - 1}"


def parse_note(s: str) -> int:
    s = s.strip().replace("♯", "#").replace("♭", "b")
    if not s or s[0].upper() not in NOTE_PC:
        raise ValueError(f"not a note name: {s!r}")
    pc = NOTE_PC[s[0].upper()]
    for ch in s[1:]:
        if ch == "#":
            pc += 1
        elif ch == "b":
            pc -= 1
        else:
            raise ValueError(f"not a note name: {s!r}")
    return pc % 12


def normalize_mode(name: str) -> str:
    n = name.lower().replace("♯", "#").replace("♭", "b").replace("♮", "natural ")
    n = re.sub(r"[-_]", " ", n)
    n = re.sub(r"\bnat(ural)?\s*", "#", n)  # locrian natural 2 -> locrian #2
    n = re.sub(r"([#b])\s+(\d)", r"\1\2", n)
    n = re.sub(r"\s+", " ", n).strip()
    if n.endswith(" scale"):
        n = n[:-6]
    n = n.replace(" mode", "")
    n = ALIASES.get(n, n)
    if n not in MODES:
        raise ValueError(f"unknown mode {name!r}. Known: {', '.join(sorted(MODES))}")
    return n


@dataclass(frozen=True)
class Scale:
    tonic: int  # pitch class 0-11
    mode: str

    @property
    def intervals(self) -> list[int]:
        return MODES[self.mode]

    @property
    def pcs(self) -> list[int]:
        return [(self.tonic + i) % 12 for i in self.intervals]

    @property
    def is_minorish(self) -> bool:
        return 3 in self.intervals and 4 not in self.intervals

    def __str__(self) -> str:
        return f"{pc_name(self.tonic)} {self.mode}"

    # --- diatonic step arithmetic -------------------------------------
    def degree_of(self, midi: int) -> tuple[int, int]:
        """Return (diatonic index, chromatic offset) for a MIDI note.

        Index counts scale steps from the tonic of MIDI octave -1; the offset
        is 0 for a scale tone, otherwise semitones above the nearest scale
        tone below.
        """
        octv, rel = divmod(midi - self.tonic, 12)
        ints = self.intervals
        d = max(i for i, v in enumerate(ints) if v <= rel)
        return octv * 7 + d, rel - ints[d]

    def midi_of(self, index: int, offset: int = 0) -> int:
        octv, d = divmod(index, 7)
        return self.tonic + octv * 12 + self.intervals[d] + offset


def parse_scale(text: str) -> Scale:
    """Parse things like 'A lydian dominant', 'E phrygian', 'Bb', 'F#m', 'C minor'."""
    t = text.strip()
    if not t:
        raise ValueError("empty key/mode")
    first, _, rest = t.partition(" ")
    mode = rest.strip() or "ionian"
    if not rest and len(first) > 1 and first.endswith("m") and first[:-1].lower() != "":
        try:
            return Scale(parse_note(first[:-1]), "aeolian")
        except ValueError:
            pass
    return Scale(parse_note(first), normalize_mode(mode))


def signed_shift(src_pc: int, dst_pc: int) -> int:
    """Smallest signed semitone move from one pitch class to another (-5..+6)."""
    d = (dst_pc - src_pc) % 12
    return d - 12 if d > 6 else d


def map_pitch(midi: int, src: Scale, dst: Scale) -> int:
    """Map a note by scale degree from src mode to dst mode, keeping its octave."""
    octv, rel = divmod(midi - src.tonic, 12)
    base = midi - rel + signed_shift(src.tonic, dst.tonic)
    si, ti = src.intervals, dst.intervals
    if rel in si:
        return base + ti[si.index(rel)]
    # Chromatic tone: keep its offset from the scale degree below, if it fits.
    d = max(i for i, v in enumerate(si) if v < rel)
    off = rel - si[d]
    s_upper = si[d + 1] if d < 6 else 12
    t_upper = ti[d + 1] if d < 6 else 12
    new = ti[d] + off
    if new >= t_upper:  # no chromatic room in the target: snap to the nearer degree
        new = ti[d] if off * 2 <= (s_upper - si[d]) else t_upper
    return base + new


def mode_names() -> list[str]:
    return list(MODES)
