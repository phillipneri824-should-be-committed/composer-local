"""The five midikit operations. CLI and MCP server both call these."""
from __future__ import annotations

import math
import random
import re
from collections import Counter
from pathlib import Path

import mido
import pretty_midi

from .theory import (
    MODES,
    Scale,
    map_pitch,
    note_name,
    parse_scale,
    pc_name,
)

DRUM_CHANNEL = 9

# ---------------------------------------------------------------- helpers


def parse_meter(meter: str) -> tuple[int, int]:
    m = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*", meter)
    if not m:
        raise ValueError(f"meter must look like 4/4 or 6/8, got {meter!r}")
    num, den = int(m.group(1)), int(m.group(2))
    if den not in (1, 2, 4, 8, 16, 32):
        raise ValueError(f"bad meter denominator {den}")
    return num, den


def bar_quarters(num: int, den: int) -> float:
    return num * 4.0 / den


def strong_positions(num: int, den: int) -> list[float]:
    """Metrically strong onsets within a bar, in quarter notes."""
    beat = 4.0 / den
    if den >= 8 and num % 3 == 0 and num > 3:  # compound: 6/8, 9/8, 12/8
        return [i * 3 * beat for i in range(num // 3)]
    groups = {4: [0, 2], 5: [0, 3], 6: [0, 3], 7: [0, 2, 4]}.get(num, [0])
    return [g * beat for g in groups]


_MODE_PREF = ["ionian", "aeolian", "dorian", "mixolydian", "phrygian", "lydian", "locrian",
              "harmonic minor", "melodic minor", "phrygian dominant", "lydian dominant"]


def detect_mode(path: str | Path) -> tuple[Scale, str, list[str]]:
    """Mode-aware estimate over every supported mode.

    Scores each (tonic, mode) by how much of the duration-weighted pitch content
    lies inside the scale, then by tonic salience: weight of the tonic and its
    fifth, and whether the piece ends (lowest note of the last onset) or starts on it.
    Ties go to the more common mode.
    """
    pm = pretty_midi.PrettyMIDI(str(path))
    notes = [n for ins in pm.instruments if not ins.is_drum for n in ins.notes]
    if not notes:
        raise ValueError("no pitched notes to analyse")
    w = Counter()
    for n in notes:
        w[n.pitch % 12] += n.end - n.start
    tot = sum(w.values()) or 1.0
    frac = {pc: w[pc] / tot for pc in range(12)}
    last_on = max(n.start for n in notes)
    final_pc = min((n for n in notes if n.start >= last_on - 1e-3), key=lambda n: n.pitch).pitch % 12
    first_on = min(n.start for n in notes)
    first_pc = min((n for n in notes if n.start <= first_on + 1e-3), key=lambda n: n.pitch).pitch % 12
    scored = []
    for tonic in range(12):
        sal = frac[tonic] + 0.3 * frac[(tonic + 7) % 12] + 0.2 * (final_pc == tonic) + 0.05 * (first_pc == tonic)
        for mode, ints in MODES.items():
            fit = sum(frac[(tonic + i) % 12] for i in ints)
            pref = _MODE_PREF.index(mode) if mode in _MODE_PREF else len(_MODE_PREF)
            scored.append((2 * fit + sal - 0.004 * pref, fit, Scale(tonic, mode)))
    scored.sort(key=lambda t: -t[0])
    best = scored[0]
    alts = [f"{s} ({sc:.2f})" for sc, _, s in scored[1:4]]
    return best[2], f"{best[2]} (fit {best[1]:.0%})", alts


def detect_scale(path: str | Path) -> tuple[Scale, str]:
    """Best mode estimate (see detect_mode)."""
    sc, desc, _ = detect_mode(path)
    return sc, desc


def detect_major_minor(path: str | Path) -> tuple[Scale, str]:
    """Major/minor key estimate via music21 (Krumhansl-style)."""
    from music21 import converter

    score = converter.parse(str(path))
    k = score.analyze("key")
    sc = Scale(k.tonic.pitchClass, "ionian" if k.mode == "major" else "aeolian")
    return sc, f"{k.tonic.name} {k.mode} (r={k.correlationCoefficient:.2f})"


def _ensure_out(out: str | Path) -> Path:
    p = Path(out)
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


_MAJ_KEYS = {0: "C", 7: "G", 2: "D", 9: "A", 4: "E", 11: "B", 6: "F#", 1: "Db", 8: "Ab", 3: "Eb", 10: "Bb", 5: "F"}
_MIN_KEYS = {9: "Am", 4: "Em", 11: "Bm", 6: "F#m", 1: "C#m", 8: "G#m", 3: "Ebm", 10: "Bbm", 5: "Fm", 0: "Cm", 7: "Gm", 2: "Dm"}


# ---------------------------------------------------------------- modal-shift


def modal_shift(inp: str | Path, to: str, out: str | Path, src: str | None = None) -> dict:
    """Re-map every note by scale degree from the source mode to the target mode."""
    dst = parse_scale(to)
    if src:
        source = parse_scale(src)
        how = "given"
    else:
        source, how = detect_scale(inp)
        how = f"detected {how}"
    mid = mido.MidiFile(str(inp))
    changes: Counter = Counter()
    count = 0
    for track in mid.tracks:
        for i, msg in enumerate(track):
            if msg.type in ("note_on", "note_off") and msg.channel != DRUM_CHANNEL:
                new = max(0, min(127, map_pitch(msg.note, source, dst)))
                if msg.type == "note_on" and msg.velocity > 0:
                    count += 1
                    if new != msg.note:
                        changes[(pc_name(msg.note), pc_name(new))] += 1
                track[i] = msg.copy(note=new)
            elif msg.is_meta and msg.type == "key_signature":
                key = (_MIN_KEYS if dst.is_minorish else _MAJ_KEYS)[dst.tonic]
                track[i] = msg.copy(key=key)
    outp = _ensure_out(out)
    mid.save(str(outp))
    mapping = ", ".join(f"{a}->{b} (x{n})" for (a, b), n in sorted(changes.items()))
    return {
        "output": str(outp),
        "source": f"{source} [{how}]",
        "target": str(dst),
        "notes": count,
        "changed": mapping or "none",
    }


# ---------------------------------------------------------------- harmonize

INTERVAL_STEPS = {"third": 2, "fourth": 3, "fifth": 4, "sixth": 5, "octave": 7}
_INTERVAL_ALIASES = {
    "3": "third", "3rd": "third", "thirds": "third", "4": "fourth", "4th": "fourth", "5": "fifth",
    "5th": "fifth", "6": "sixth", "6th": "sixth", "sixths": "sixth", "8": "octave", "8ve": "octave",
    "m3": "third", "maj3": "third", "min3": "third", "p4": "fourth", "p5": "fifth", "m6": "sixth",
    "maj6": "sixth", "min6": "sixth", "p8": "octave",
}


def _pick_instrument(pm: pretty_midi.PrettyMIDI, track: int | None) -> int:
    cands = [i for i, ins in enumerate(pm.instruments) if ins.notes and not ins.is_drum]
    if not cands:
        raise ValueError("no pitched notes found in input")
    if track is None:
        return cands[0]
    if track not in cands:
        raise ValueError(f"track {track} has no pitched notes; candidates: {cands}")
    return track


def harmonize(
    inp: str | Path,
    out: str | Path,
    mode: str | None = None,
    interval: str = "third",
    below: bool = False,
    track: int | None = None,
) -> dict:
    """Add a diatonic parallel harmony line in the given mode as a new track."""
    interval = _INTERVAL_ALIASES.get(str(interval).strip().lower(), str(interval).strip().lower())
    if interval not in INTERVAL_STEPS:
        raise ValueError(f"interval must be one of {list(INTERVAL_STEPS)}")
    if mode:
        sc, how = parse_scale(mode), "given"
    else:
        sc, how = detect_scale(inp)
        how = f"detected {how}"
    pm = pretty_midi.PrettyMIDI(str(inp))
    idx = _pick_instrument(pm, track)
    src = pm.instruments[idx]
    steps = INTERVAL_STEPS[interval] * (-1 if below else 1)
    harm = pretty_midi.Instrument(
        program=src.program, name=f"Harmony {interval} {'below' if below else 'above'} ({sc})"
    )
    chromatic = 0
    for n in src.notes:
        di, off = sc.degree_of(n.pitch)
        chromatic += off != 0
        p = sc.midi_of(di + steps, off)
        harm.notes.append(pretty_midi.Note(int(n.velocity * 0.85), max(0, min(127, p)), n.start, n.end))
    pm.instruments.append(harm)
    outp = _ensure_out(out)
    pm.write(str(outp))
    return {
        "output": str(outp),
        "mode": f"{sc} [{how}]",
        "melody_track": idx,
        "harmony_track": len(pm.instruments) - 1,
        "notes": len(harm.notes),
        "chromatic_notes_paralleled": chromatic,
        "melody_notes": note_sequence(src.notes),
        "harmony_notes": note_sequence(harm.notes),
    }


# ---------------------------------------------------------------- chords

_ROMAN = re.compile(r"^[b#♭♯]?(?:VII|VI|IV|V|III|II|I|vii|vi|iv|v|iii|ii|i)(?:$|[^a-z]|maj|dim|aug|add|sus|o)")


def parse_chord(token: str, key: Scale | None) -> tuple[list[int], int, str]:
    """Return (pitch classes, bass pc, display name) for a chord symbol or roman numeral."""
    from music21 import harmony, key as m21key, roman

    tok = token.strip()
    if _ROMAN.match(tok):
        if key is None:
            raise ValueError(f"roman numeral {tok!r} needs --key")
        fig = tok.replace("maj7", "M7").replace("maj9", "M9").replace("♭", "b").replace("♯", "#")
        altered = fig[0] in "b#"
        fig = re.sub(r"^b", "-", fig)
        # bVII, #iv etc. are read against the parallel major, as in jazz/pop usage
        k = m21key.Key(pc_name(key.tonic).replace("b", "-"),
                       "minor" if key.is_minorish and not altered else "major")
        rn = roman.RomanNumeral(fig, k)
        pcs = [p.pitchClass for p in rn.pitches]
        return pcs, rn.bass().pitchClass, tok
    sym = re.sub(r"^([A-G])b", r"\1-", tok)
    sym = sym.replace("ø7", "m7b5").replace("ø", "m7b5").replace("°7", "dim7").replace("°", "dim")
    sym = re.sub(r"/([A-G])b", r"/\1-", sym)
    try:
        cs = harmony.ChordSymbol(sym)
    except Exception as e:  # music21 raises assorted errors
        raise ValueError(f"can't parse chord {tok!r}: {e}") from e
    pcs = [p.pitchClass for p in cs.pitches]
    if not pcs:
        raise ValueError(f"can't parse chord {tok!r}")
    return pcs, cs.bass().pitchClass, tok


def _voice(pcs: list[int], prev: list[int] | None) -> list[int]:
    """Close-position voicing (G3..A4 area) with minimal motion from the previous chord."""
    uniq = sorted(set(pcs))
    best, best_cost = None, math.inf
    for rot in range(len(uniq)):
        order = uniq[rot:] + uniq[:rot]
        for start in range(52, 66):
            if start % 12 != order[0]:
                continue
            v = [start]
            for pc in order[1:]:
                n = v[-1] + ((pc - v[-1]) % 12 or 12)
                v.append(n)
            if prev:
                cost = sum(min(abs(a - b) for b in prev) for a in v) + abs(sum(v) / len(v) - sum(prev) / len(prev))
            else:
                cost = abs(sum(v) / len(v) - 62)
            if v[-1] > 79:
                cost += 20
            if cost < best_cost:
                best, best_cost = v, cost
    return best  # type: ignore[return-value]


def _chord_plan(chords: str, key: Scale | None, num: int, den: int, bars_per_chord: float):
    tokens = [t for t in re.split(r"[\s|,]+", chords.strip()) if t]
    if not tokens:
        raise ValueError("no chords given")
    span = bar_quarters(num, den) * bars_per_chord
    plan, t = [], 0.0
    for tok in tokens:
        pcs, bass, name = parse_chord(tok, key)
        plan.append({"name": tok, "pcs": pcs, "bass": bass, "start": t, "end": t + span})
        t += span
    return plan, t


def _new_pm(tempo: float, num: int, den: int) -> pretty_midi.PrettyMIDI:
    pm = pretty_midi.PrettyMIDI(initial_tempo=tempo)
    pm.time_signature_changes.append(pretty_midi.TimeSignature(num, den, 0.0))
    return pm


def _chord_instrument(plan, spq: float, with_bass: bool = True) -> pretty_midi.Instrument:
    ins = pretty_midi.Instrument(program=0, name="Chords")
    prev = None
    for c in plan:
        v = _voice(c["pcs"], prev)
        prev = v
        s, e = c["start"] * spq, c["end"] * spq - 0.02
        for p in v:
            ins.notes.append(pretty_midi.Note(68, p, s, e))
        if with_bass:
            b = 36 + c["bass"]
            if b < 40:
                b += 12
            ins.notes.append(pretty_midi.Note(78, b, s, e))
    return ins


def chords(
    progression: str,
    out: str | Path,
    key: str | None = None,
    meter: str = "4/4",
    bars_per_chord: float = 1.0,
    tempo: float = 100.0,
    bass: bool = True,
) -> dict:
    """Write a block-chord track (with a bass note) from chord symbols or roman numerals."""
    num, den = parse_meter(meter)
    ksc = parse_scale(key) if key else None
    plan, total = _chord_plan(progression, ksc, num, den, bars_per_chord)
    pm = _new_pm(tempo, num, den)
    pm.instruments.append(_chord_instrument(plan, 60.0 / tempo, bass))
    outp = _ensure_out(out)
    pm.write(str(outp))
    return {
        "output": str(outp),
        "chords": " | ".join(f"{c['name']}: {' '.join(pc_name(p) for p in c['pcs'])}" for c in plan),
        "bars": total / bar_quarters(num, den),
        "meter": meter,
        "tempo": tempo,
    }


# ---------------------------------------------------------------- melody

MOODS = {
    #        center span grid  density leap  chroma rest  articulation velocity contour
    "calm": dict(center=64, span=8, grid=0.5, density=0.30, leap=0.10, chroma=0.00, rest=0.12, art=0.98, vel=64, contour="arch"),
    "bright": dict(center=70, span=10, grid=0.5, density=0.60, leap=0.35, chroma=0.04, rest=0.05, art=0.85, vel=88, contour="rise"),
    "tense": dict(center=66, span=12, grid=0.25, density=0.50, leap=0.50, chroma=0.25, rest=0.10, art=0.75, vel=96, contour="zigzag"),
    "dark": dict(center=57, span=8, grid=0.5, density=0.35, leap=0.15, chroma=0.10, rest=0.10, art=0.95, vel=70, contour="fall"),
}


def _contour(kind: str, x: float, phrase_x: float) -> float:
    arch = math.sin(math.pi * phrase_x)
    if kind == "arch":
        return -0.6 + 1.2 * arch
    if kind == "rise":
        return -0.6 + 1.2 * x + 0.3 * arch
    if kind == "fall":
        return 0.6 - 1.2 * x + 0.3 * arch
    return 0.5 * math.sin(5 * math.pi * x) + 0.4 * x  # zigzag, drifting upward


def _rhythm(rng: random.Random, m: dict, num: int, den: int, final: bool, bar_idx: int):
    """Return [(onset, is_rest, strength)] for one bar; strength 2=strong, 1=beat, 0=off."""
    bq = bar_quarters(num, den)
    strong = strong_positions(num, den)
    beat = 4.0 / den if not (den >= 8 and num % 3 == 0 and num > 3) else 4.0 / den * 3
    grid = min(m["grid"], 4.0 / den) if den >= 8 else m["grid"]
    if final:
        return [(0.0, False, 2)]
    onsets = []
    steps = int(round(bq / grid))
    for k in range(steps):
        t = k * grid
        if any(abs(t - s) < 1e-6 for s in strong):
            strength = 2
        elif abs(t / beat - round(t / beat)) < 1e-6:
            strength = 1
        else:
            strength = 0
        if strength == 2:
            keep = not (t > 0 and m is MOODS["tense"] and rng.random() < 0.3)  # syncopate
        else:
            p = m["density"] + (0.2 if strength == 1 else 0.0)
            keep = rng.random() < p
        if keep:
            rest = t > 0 and rng.random() < m["rest"]
            onsets.append((t, rest, strength))
    if not onsets or onsets[0][0] != 0.0:
        onsets.insert(0, (0.0, False, 2))
    return onsets


def melody(
    progression: str,
    out: str | Path,
    key: str,
    meter: str = "4/4",
    mood: str = "calm",
    seed: int = 1,
    bars_per_chord: float = 1.0,
    tempo: float | None = None,
    include_chords: bool = True,
) -> dict:
    """Rule-based melody over a chord progression. Same inputs + seed -> same notes."""
    if mood not in MOODS:
        raise ValueError(f"mood must be one of {list(MOODS)}")
    m = MOODS[mood]
    rng = random.Random(seed)
    num, den = parse_meter(meter)
    sc = parse_scale(key)
    plan, total = _chord_plan(progression, sc, num, den, bars_per_chord)
    tempo = tempo or {"calm": 72, "bright": 120, "tense": 132, "dark": 66}[mood]
    bq = bar_quarters(num, den)
    nbars = int(math.ceil(total / bq - 1e-9))
    lo, hi = m["center"] - m["span"], m["center"] + m["span"]

    def chord_at(t: float):
        for c in plan:
            if c["start"] <= t < c["end"]:
                return c
        return plan[-1]

    events = []  # (onset_q, pitch or None, strength)
    for b in range(nbars):
        for t, rest, strength in _rhythm(rng, m, num, den, b == nbars - 1, b):
            q = b * bq + t
            if q < total:
                events.append((q, rest, strength))

    notes = []
    prev, prev_int = None, 0
    scale_pcs = set(sc.pcs)
    for i, (q, rest, strength) in enumerate(events):
        if rest:
            notes.append((q, None, strength))
            continue
        c = chord_at(q)
        chord_pcs = set(c["pcs"])
        last = i == len(events) - 1
        if last:
            allowed = {sc.tonic} if sc.tonic in chord_pcs else chord_pcs
        elif strength == 2:
            allowed = chord_pcs
        else:
            allowed = scale_pcs | chord_pcs
            if rng.random() < m["chroma"]:
                allowed = set(range(12))
        x = q / total
        phrase_len = 4 * bq
        px = (q % phrase_len) / phrase_len
        target = m["center"] + m["span"] * 0.8 * _contour(m["contour"], x, px)
        best, best_cost = None, math.inf
        for cand in range(lo, hi + 1):
            pc = cand % 12
            if pc not in allowed:
                continue
            cost = abs(cand - target) / 3.0
            if pc not in scale_pcs and pc not in chord_pcs:
                cost += 1.0
            if prev is not None:
                iv = cand - prev
                a = abs(iv)
                if a == 0:
                    cost += 1.2 if mood != "calm" else 0.6
                elif a <= 2:
                    cost += 0
                elif a <= 4:
                    cost += 1.0 * (1 - m["leap"])
                elif a <= 7:
                    cost += 2.5 * (1 - m["leap"])
                elif a <= 12:
                    cost += 4.5 * (1 - m["leap"]) + 1
                else:
                    cost += 10
                if abs(prev_int) > 4 and iv * prev_int > 0:  # recover from leaps by step back
                    cost += 2.0
            cost += rng.random() * 1.6
            if cost < best_cost:
                best, best_cost = cand, cost
        if best is None:  # range too narrow for allowed pcs; fall back to nearest chord tone
            best = min((p for p in range(lo - 12, hi + 13) if p % 12 in chord_pcs), key=lambda p: abs(p - target))
        if prev is not None:
            prev_int = best - prev
        prev = best
        notes.append((q, best, strength))

    spq = 60.0 / tempo
    pm = _new_pm(tempo, num, den)
    mel = pretty_midi.Instrument(program=0, name=f"Melody ({mood}, seed {seed})")
    for i, (q, p, strength) in enumerate(notes):
        if p is None:
            continue
        nxt = notes[i + 1][0] if i + 1 < len(notes) else total
        dur = (nxt - q) * (m["art"] if i + 1 < len(notes) else 1.0)
        vel = max(1, min(127, m["vel"] + (10 if strength == 2 else 0) + rng.randint(-5, 5)))
        mel.notes.append(pretty_midi.Note(vel, p, q * spq, (q + dur) * spq))
    pm.instruments.append(mel)
    if include_chords:
        pm.instruments.append(_chord_instrument(plan, spq))
    outp = _ensure_out(out)
    pm.write(str(outp))
    pitches = [n.pitch for n in mel.notes]
    return {
        "output": str(outp),
        "key": str(sc),
        "mood": mood,
        "seed": seed,
        "tempo": tempo,
        "bars": nbars,
        "notes": len(pitches),
        "range": f"{note_name(min(pitches))}-{note_name(max(pitches))}" if pitches else "-",
        "tracks": "melody + chords" if include_chords else "melody",
    }


# ---------------------------------------------------------------- info


def note_sequence(notes, limit: int = 64) -> str:
    """Notes in time order; notes starting together are shown as a chord [C4 E4 G4]."""
    groups: list[list] = []
    for n in sorted(notes, key=lambda n: (n.start, n.pitch)):
        if groups and abs(groups[-1][0].start - n.start) < 0.01:
            groups[-1].append(n)
        else:
            groups.append([n])
    parts = [note_name(g[0].pitch) if len(g) == 1 else "[" + " ".join(note_name(n.pitch) for n in g) + "]"
             for g in groups[:limit]]
    if len(groups) > limit:
        parts.append(f"... (+{len(groups) - limit} more)")
    return " ".join(parts)


def _describe_instrument(i: int, ins) -> str:
    """One line per instrument: index (= harmonize's track), name, count, range, pitch classes, notes."""
    if not ins.notes:
        return f"track {i} '{ins.name}': no notes"
    if ins.is_drum:
        return f"track {i} '{ins.name}': {len(ins.notes)} drum hits"
    lo, hi = min(n.pitch for n in ins.notes), max(n.pitch for n in ins.notes)
    w = Counter()
    for n in ins.notes:
        w[n.pitch % 12] += n.end - n.start
    pcs = " ".join(pc_name(pc) for pc in sorted(w, key=lambda p: -w[p]))
    return (f"track {i} '{ins.name}': {len(ins.notes)} notes, range {note_name(lo)}-{note_name(hi)}, "
            f"pitch classes {pcs} | notes: {note_sequence(ins.notes)}")


def info(inp: str | Path) -> dict:
    mid = mido.MidiFile(str(inp))
    tempos, metres, keysigs, tracks = [], [], [], []
    for ti, track in enumerate(mid.tracks):
        n, chans, name = 0, set(), track.name or ""
        for msg in track:
            if msg.type == "set_tempo":
                tempos.append(round(mido.tempo2bpm(msg.tempo), 2))
            elif msg.type == "time_signature":
                metres.append(f"{msg.numerator}/{msg.denominator}")
            elif msg.type == "key_signature":
                keysigs.append(msg.key)
            elif msg.type == "note_on" and msg.velocity > 0:
                n += 1
                chans.add(msg.channel)
        tracks.append(f"#{ti} {name or '(unnamed)'}: {n} notes, channels {sorted(chans) or '-'}")
    pm = pretty_midi.PrettyMIDI(str(inp))
    pitched = [n for ins in pm.instruments if not ins.is_drum for n in ins.notes]
    result = {
        "file": str(inp),
        "length_sec": round(mid.length, 2),
        "ticks_per_beat": mid.ticks_per_beat,
        "tempo_bpm": tempos or [120.0],
        "meter": metres or ["4/4 (default)"],
        "key_signature_meta": keysigs or ["none"],
        "raw_midi_tracks (numbering differs from per_track_notes)": tracks,
    }
    result["per_track_notes"] = [_describe_instrument(i, ins) for i, ins in enumerate(pm.instruments)]
    if pitched:
        lo, hi = min(n.pitch for n in pitched), max(n.pitch for n in pitched)
        result["note_range_all_tracks"] = f"{note_name(lo)} ({lo}) - {note_name(hi)} ({hi})"
        weights = Counter()
        for n in pitched:
            weights[n.pitch % 12] += n.end - n.start
        tot = sum(weights.values()) or 1
        used = {pc for pc, w in weights.items() if w / tot >= 0.02}
        result["pitch_classes_all_tracks"] = " ".join(
            f"{pc_name(pc)}:{weights[pc] / tot:.0%}" for pc in sorted(weights, key=lambda p: -weights[p])
        )
        _, mm = detect_major_minor(inp)
        result["key_estimate_all_tracks"] = mm
        sc, desc, alts = detect_mode(inp)
        result["mode_estimate_all_tracks"] = desc
        result["mode_alternatives"] = alts
        fits = [f"{pc_name(sc.tonic)} {name}" for name, ints in MODES.items()
                if used <= {(sc.tonic + i) % 12 for i in ints}]
        result["modes_on_that_tonic_containing_all_used_notes"] = fits or ["none (chromatic material)"]
    return result
