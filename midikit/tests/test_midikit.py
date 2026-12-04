import mido
import pretty_midi
import pytest

from midikit import ops
from midikit.theory import Scale, map_pitch, parse_scale, pc_name

C_MAJOR = [60, 62, 64, 65, 67, 69, 71, 72]


def _write_line(path, pitches, dur=0.5):
    pm = pretty_midi.PrettyMIDI(initial_tempo=120)
    ins = pretty_midi.Instrument(0, name="Line")
    for i, p in enumerate(pitches):
        ins.notes.append(pretty_midi.Note(90, p, i * dur, (i + 1) * dur))
    pm.instruments.append(ins)
    pm.write(str(path))
    return path


def _pitches(path, track=0):
    return [n.pitch for n in pretty_midi.PrettyMIDI(str(path)).instruments[track].notes]


@pytest.mark.parametrize(
    "text,tonic,mode",
    [("A lydian dominant", 9, "lydian dominant"), ("E phrygian", 4, "phrygian"), ("F#m", 6, "aeolian"),
     ("Bb", 10, "ionian"), ("D super-locrian", 2, "altered"), ("G locrian natural 2", 7, "locrian #2"),
     ("E Phrygian Dominant", 4, "phrygian dominant"), ("C harmonic minor", 0, "harmonic minor")],
)
def test_parse_scale(text, tonic, mode):
    sc = parse_scale(text)
    assert (sc.tonic, sc.mode) == (tonic, mode)


def test_c_major_to_c_lydian_dominant_scale_mapping():
    src, dst = Scale(0, "ionian"), Scale(0, "lydian dominant")
    out = [map_pitch(p, src, dst) for p in C_MAJOR]
    assert [pc_name(p) for p in out] == ["C", "D", "E", "F#", "G", "A", "Bb", "C"]
    assert out[0] == 60 and out[-1] == 72  # register kept


def test_modal_shift_file_preserves_rhythm(tmp_path):
    src = _write_line(tmp_path / "in.mid", C_MAJOR)
    out = tmp_path / "out.mid"
    r = ops.modal_shift(src, "C lydian dominant", out, src="C major")
    assert _pitches(out) == [60, 62, 64, 66, 67, 69, 70, 72]
    a = pretty_midi.PrettyMIDI(str(src)).instruments[0].notes
    b = pretty_midi.PrettyMIDI(str(out)).instruments[0].notes
    assert [(n.start, n.end) for n in a] == [(n.start, n.end) for n in b]
    assert "F->F#" in r["changed"] and "B->Bb" in r["changed"]


def test_modal_shift_detects_key_and_moves_tonic(tmp_path):
    src = _write_line(tmp_path / "in.mid", C_MAJOR + [67, 64, 60])
    out = tmp_path / "out.mid"
    ops.modal_shift(src, "A lydian dominant", out)
    # C->A is the nearest move (down a minor third), so tonic 60 becomes 57
    assert _pitches(out)[:8] == [57, 59, 61, 63, 64, 66, 67, 69]


def test_chromatic_passing_tone_kept_between_degrees():
    # C# between C and D in C major -> C# in C phrygian has no room (C, Db), snaps to C
    assert map_pitch(61, Scale(0, "ionian"), Scale(0, "phrygian")) in (60, 61)
    # F# between F and G in C major -> into C dorian keeps F#
    assert map_pitch(66, Scale(0, "ionian"), Scale(0, "dorian")) == 66


def test_harmonize_third_below_in_e_phrygian(tmp_path):
    mel = [64, 65, 67, 69]  # E F G A
    src = _write_line(tmp_path / "in.mid", mel)
    out = tmp_path / "h.mid"
    ops.harmonize(src, out, mode="E phrygian", interval="third", below=True)
    assert _pitches(out, 1) == [60, 62, 64, 65]  # C D E F


def test_harmonize_sixth_above(tmp_path):
    src = _write_line(tmp_path / "in.mid", [60, 62])
    out = tmp_path / "h.mid"
    ops.harmonize(src, out, mode="C major", interval="sixth")
    assert _pitches(out, 1) == [69, 71]


def test_chords_symbols_and_roman_agree(tmp_path):
    a, b = tmp_path / "a.mid", tmp_path / "b.mid"
    ops.chords("Dm7 G7 Cmaj7", a, meter="4/4")
    ops.chords("ii7 V7 Imaj7", b, key="C major")
    assert _pitches(a) == _pitches(b)
    pcs = {p % 12 for p in _pitches(a)}
    assert pcs == {2, 5, 9, 0, 7, 11, 4}


def test_roman_flat_seven_in_minor(tmp_path):
    r = ops.chords("i bVII7 iv V7", tmp_path / "r.mid", key="A minor")
    assert "bVII7: G B D F" in r["chords"] and "V7: E Ab B D" in r["chords"]


def test_chords_meter_and_bars(tmp_path):
    out = tmp_path / "c.mid"
    ops.chords("C F", out, meter="6/8", bars_per_chord=2, tempo=60)
    notes = pretty_midi.PrettyMIDI(str(out)).instruments[0].notes
    assert max(n.end for n in notes) == pytest.approx(12.0, abs=0.05)  # 2 chords * 2 bars * 3 q * 1 s
    assert any(m.type == "time_signature" and m.numerator == 6 for m in mido.MidiFile(str(out)).tracks[0])


@pytest.mark.parametrize("mood", list(ops.MOODS))
def test_melody_deterministic_and_chord_tones_on_downbeats(tmp_path, mood):
    a, b = tmp_path / "a.mid", tmp_path / "b.mid"
    prog = "Dm7 G7 Cmaj7 Am7"
    ops.melody(prog, a, key="C major", mood=mood, seed=7)
    ops.melody(prog, b, key="C major", mood=mood, seed=7)
    assert _pitches(a) == _pitches(b)
    pm = pretty_midi.PrettyMIDI(str(a))
    spq = 60.0 / pm.get_tempo_changes()[1][0]
    chord_pcs = [{2, 5, 9, 0}, {7, 11, 2, 5}, {0, 4, 7, 11}, {9, 0, 4, 7}]
    for n in pm.instruments[0].notes:
        q = n.start / spq
        if abs(q - round(q / 4) * 4) < 1e-3:  # downbeat
            assert n.pitch % 12 in chord_pcs[min(int(round(q)) // 4, 3)]


def test_melody_seed_changes_output(tmp_path):
    a, b = tmp_path / "a.mid", tmp_path / "b.mid"
    ops.melody("C Am F G", a, key="C", mood="bright", seed=1)
    ops.melody("C Am F G", b, key="C", mood="bright", seed=2)
    assert _pitches(a) != _pitches(b)


@pytest.mark.parametrize(
    "pitches,expected",
    [
        ([64, 65, 67, 65, 64, 62, 64, 60, 59, 64], "E phrygian"),   # E-centred, F natural
        ([62, 64, 65, 67, 71, 69, 67, 65, 64, 62], "D dorian"),     # D-centred, B natural
        ([67, 69, 71, 72, 74, 72, 71, 69, 65, 67], "G mixolydian"),  # G-centred, F natural
        ([64, 65, 68, 69, 71, 69, 68, 65, 64], "E phrygian dominant"),
        (C_MAJOR + [67, 64, 60], "C ionian"),
    ],
)
def test_detect_mode(tmp_path, pitches, expected):
    sc, _, _ = ops.detect_mode(_write_line(tmp_path / "m.mid", pitches))
    assert str(sc) == expected


def test_modal_shift_detects_phrygian_source(tmp_path):
    # Phrygian line with no source given: F must stay F (b2), G -> G#
    src = _write_line(tmp_path / "in.mid", [64, 65, 67, 65, 64, 62, 64, 60, 59, 64])
    out = tmp_path / "out.mid"
    r = ops.modal_shift(src, "E phrygian dominant", out)
    assert "E phrygian" in r["source"]
    assert _pitches(out) == [64, 65, 68, 65, 64, 62, 64, 60, 59, 64]


def test_info(tmp_path):
    src = _write_line(tmp_path / "in.mid", C_MAJOR + [67, 64, 60])
    r = ops.info(src)
    assert "C major" in r["key_estimate_all_tracks"]
    assert "C ionian" in r["mode_estimate_all_tracks"]
    assert "C ionian" in r["modes_on_that_tonic_containing_all_used_notes"]
    assert r["note_range_all_tracks"].startswith("C4")


def test_info_per_track_notes(tmp_path):
    src = _write_line(tmp_path / "in.mid", [64, 65, 67, 69])
    out = tmp_path / "h.mid"
    h = ops.harmonize(src, out, mode="E phrygian", interval="third", below=True)
    assert h["harmony_notes"] == "C4 D4 E4 F4"
    tracks = ops.info(out)["per_track_notes"]
    assert len(tracks) == 2
    assert tracks[0].startswith("track 0 'Line'") and tracks[0].endswith("notes: E4 F4 G4 A4")
    assert "range C4-F4" in tracks[1] and tracks[1].endswith("notes: C4 D4 E4 F4")


def test_info_groups_chords(tmp_path):
    out = tmp_path / "c.mid"
    ops.chords("C G", out, bass=False)
    line = ops.info(out)["per_track_notes"][0]
    assert line.count("[") == 2 and "[C4 E4 G4]" in line
