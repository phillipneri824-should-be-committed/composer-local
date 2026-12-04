"""midikit command-line interface."""
from __future__ import annotations

import argparse
import sys

from . import ops
from .theory import MODES


def _print(result: dict) -> None:
    for k, v in result.items():
        if isinstance(v, list):
            print(f"{k}:")
            for item in v:
                print(f"  {item}")
        else:
            print(f"{k}: {v}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="midikit", description="Theory-aware MIDI helpers.")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("modal-shift", help="re-map notes by scale degree into another mode")
    s.add_argument("input")
    s.add_argument("--to", required=True, help='target, e.g. "A lydian dominant"')
    s.add_argument("--from", dest="src", help='source key/mode (default: detected), e.g. "A minor"')
    s.add_argument("-o", "--output", required=True)

    s = sub.add_parser("harmonize", help="add a diatonic parallel harmony track")
    s.add_argument("input")
    s.add_argument("--mode", help='e.g. "E phrygian" (default: detected key)')
    s.add_argument("--interval", default="third", choices=list(ops.INTERVAL_STEPS))
    g = s.add_mutually_exclusive_group()
    g.add_argument("--below", action="store_true")
    g.add_argument("--above", action="store_true", help="(default)")
    s.add_argument("--track", type=int, help="instrument index of the melody (default: first pitched)")
    s.add_argument("-o", "--output", required=True)

    s = sub.add_parser("chords", help="write a chord track from symbols or roman numerals")
    s.add_argument("progression", help='"Dm7 G7 Cmaj7" or "ii7 V7 Imaj7" (needs --key)')
    s.add_argument("--key")
    s.add_argument("--meter", default="4/4")
    s.add_argument("--bars-per-chord", type=float, default=1.0)
    s.add_argument("--tempo", type=float, default=100.0)
    s.add_argument("--no-bass", action="store_true")
    s.add_argument("-o", "--output", required=True)

    s = sub.add_parser("melody", help="rule-based melody over a progression")
    s.add_argument("--chords", required=True)
    s.add_argument("--key", required=True, help='e.g. "D dorian" or "C"')
    s.add_argument("--meter", default="4/4")
    s.add_argument("--mood", default="calm", choices=list(ops.MOODS))
    s.add_argument("--seed", type=int, default=1)
    s.add_argument("--bars-per-chord", type=float, default=1.0)
    s.add_argument("--tempo", type=float)
    s.add_argument("--no-chords", action="store_true", help="omit the accompanying chord track")
    s.add_argument("-o", "--output", required=True)

    s = sub.add_parser("info", help="key estimate, tempo, meter, tracks, range")
    s.add_argument("input")

    sub.add_parser("modes", help="list supported mode names")
    return p


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    try:
        if a.cmd == "modal-shift":
            r = ops.modal_shift(a.input, a.to, a.output, a.src)
        elif a.cmd == "harmonize":
            r = ops.harmonize(a.input, a.output, a.mode, a.interval, a.below, a.track)
        elif a.cmd == "chords":
            r = ops.chords(a.progression, a.output, a.key, a.meter, a.bars_per_chord, a.tempo, not a.no_bass)
        elif a.cmd == "melody":
            r = ops.melody(a.chords, a.output, a.key, a.meter, a.mood, a.seed, a.bars_per_chord, a.tempo,
                           not a.no_chords)
        elif a.cmd == "info":
            r = ops.info(a.input)
        else:
            r = {"modes": list(MODES)}
    except (ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    _print(r)
    return 0


if __name__ == "__main__":
    sys.exit(main())
