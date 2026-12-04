# composer-local

Local, theory-aware MIDI tools that a local LLM can drive. Built for trained musicians who want
faster experimentation, not finished tracks: ask for "shift this to lydian dominant",
"a phrygian harmony a sixth below", or "three dark melodies over Am F C E in 6/8", and get MIDI back.

- **midikit**: a Python CLI and [MCP](https://modelcontextprotocol.io) server that does the music
  theory itself (modal shift by scale degree, diatonic harmony, chords from symbols or roman numerals,
  rule-based melody by mood, key/mode analysis). The results are exact; the model only decides what
  to call.
- **A local model on [Ollama](https://ollama.com)**, chosen by the setup wizard to fit your GPU and RAM.
- **[ollmcp](https://github.com/jonigl/mcp-client-for-ollama)**, a terminal chat that lets the model
  call the midikit tools.

Everything runs on your machine, and every component and recommended model allows commercial use
(see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)).

## Setup

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) (it installs Python for you)
and [Ollama](https://ollama.com/download). Then clone this repo and run the setup for your OS.

**Windows** (PowerShell):

```powershell
git clone https://github.com/phillipneri824-should-be-committed/composer-local.git
cd composer-local
.\setup.cmd
```

`setup.cmd` runs `setup.ps1` without changing your execution policy. Both take the same options,
for example `.\setup.cmd -DataDir D:\composer -Yes`.

**macOS / Linux**:

```sh
git clone https://github.com/phillipneri824-should-be-committed/composer-local.git
cd composer-local
./setup.sh
```

The setup:

1. asks for a **data folder** (default: `%LOCALAPPDATA%\composer-local`,
   `~/Library/Application Support/composer-local`, or `~/.local/share/composer-local`). Pick another
   drive if your system drive is small: with a custom folder, uv's Python and package cache go there too.
2. **detects your hardware** (NVIDIA via `nvidia-smi`, AMD, Apple Silicon unified memory, system RAM)
   and lists the models it knows with how each would run: fully on the GPU, split between GPU and
   RAM, or CPU only. It recommends the strongest model that fits on the GPU.
3. optionally keeps **Ollama's models** in the data folder too (sets `OLLAMA_MODELS`).
4. writes `config.json`, `mcp-servers.json` and a **chat launcher** into the data folder.
5. asks before saving environment variables, installing ollmcp, or downloading the model.

Options: `-DryRun` / `--dry-run` shows what it would do without writing anything; `-Model`,
`-ModelsDir`, `-NoEnv`, `-NoOllmcp`, `-NoPull` (or `--model`, `--models-dir`, `--no-env`,
`--no-ollmcp`, `--no-pull` on macOS/Linux). To see only what it detects:

```sh
uv run --directory midikit midikit-setup --detect
```

### Which model?

| Your GPU memory | Recommended | Notes |
|---|---|---|
| 4-6 GB, or none | `qwen3.5:4b` | basic tool use; slow on CPU |
| 8-12 GB | `qwen3.5:9b` | double-check its summaries with `midikit info` |
| 16-24 GB | `gpt-oss:20b` | fast and reliable with these tools |
| 16 GB + 32 GB RAM or more | also try `qwen3.6:35b-a3b-q4_K_M` | MoE; part runs from RAM, about half the speed |
| 32 GB+ (or a Mac with 36 GB+) | `qwen3.6:35b-a3b-q4_K_M` | |
| 80 GB+ (or a Mac with 96 GB+) | `gpt-oss:120b` | |

On an RTX 4080 Super (16 GB) with 64 GB RAM, `gpt-oss:20b` ran at about 145 tokens/s and passed all
four `midikit-compare` checks; `qwen3.6:35b-a3b-q4_K_M` passed them too at about 80 tokens/s, taking
noticeably longer per answer.

## Chatting with the tools

Run the launcher the setup wrote (it prints the path at the end):

```powershell
& "$env:LOCALAPPDATA\composer-local\chat.ps1"                 # or chat.cmd
& "$env:LOCALAPPDATA\composer-local\chat.ps1" qwen3.5:9b      # another model
```

```sh
~/.local/share/composer-local/chat.sh        # macOS: ~/Library/Application Support/composer-local/chat.sh
```

Then ask things like:

- "Write Dm7 G7 Cmaj7 in C, one bar each, to iivi.mid, then shift it to C lydian dominant as iivi_lyd.mid"
- "Give me three dark melodies (seeds 1-3) over Am F C E in A harmonic minor, 6/8"
- "Harmonize melody.mid a sixth below in E phrygian"

Bare file names are read from and written to the `output` folder in the data folder; drop your own
MIDI there to work on it. Tips: name chords explicitly (`Dm7 G7 Cmaj7`) rather than `ii V I` if you
want sevenths. Check the model's prose summary against `midikit info`, since models sometimes
restate a result inaccurately. In ollmcp, `/q` quits and `/t` toggles tools.

Any other MCP client (Claude Desktop, LM Studio, editors) can use the same server: point it at the
`mcp-servers.json` the setup wrote, or run `uv run --directory <repo>/midikit midikit-mcp`.

## CLI

The same operations without a model, from the repo folder:

```sh
uv run --directory midikit midikit <command> ...
```

```sh
# Re-map by scale degree. Source key is detected (major/minor) unless --from is given.
midikit modal-shift in.mid --to "A lydian dominant" -o out.mid
midikit modal-shift in.mid --from "D dorian" --to "D phrygian dominant" -o out.mid

# Diatonic parallel harmony as a new track (third|fourth|fifth|sixth|octave, --above default)
midikit harmonize melody.mid --mode "E phrygian" --interval third --below -o harm.mid

# Chord track from symbols or roman numerals (roman numerals need --key; bVII etc. read against the parallel major)
midikit chords "Dm7 G7 Cmaj7" --key C --meter 4/4 --bars-per-chord 1 -o iivi.mid
midikit chords "i bVII7 iv V7" --key "A minor" --meter 6/8 --bars-per-chord 2 -o prog.mid

# Rule-based melody (+ chord track unless --no-chords). Same seed -> same notes.
midikit melody --chords "Am7 Dm7 E7 Am7" --key "A harmonic minor" --meter 6/8 --mood dark --seed 3 -o mel.mid

# Key/mode estimates, tempo, meter, range, and each track's notes in order
midikit info song.mid

# List mode names
midikit modes
```

(Each line is `uv run --directory midikit midikit ...` in full. CLI paths are relative to your
current folder, not the output folder.)

Modes: ionian/major, dorian, phrygian, lydian, mixolydian, aeolian/minor, locrian; melodic minor,
dorian b2, lydian augmented, lydian dominant, mixolydian b6, locrian #2, altered; harmonic minor,
locrian #6, ionian #5, dorian #4, phrygian dominant, lydian #2, ultralocrian. Common aliases work too
("super locrian", "spanish phrygian", "acoustic", "locrian natural 2", ...). Keys are written as
`<tonic> <mode>`, e.g. `Bb mixolydian`, `F#m`, `C`.

How the operations behave:

- **modal-shift**: each note keeps its scale degree, octave and timing. When the tonic changes, the
  music moves by the smallest interval (at most a tritone). Chromatic notes keep their offset from the
  degree below, or snap to the nearer degree if the target mode leaves no room. The drum channel (10)
  is untouched; key-signature meta is updated.
- **harmonize**: moves each note N scale steps in the mode. Chromatic melody notes are paralleled
  chromatically.
- **melody**: chord tones on strong beats, scale tones (and, for tense/dark, some chromatic tones) on
  weak beats. The mood sets register, range, rhythmic density, leap tolerance, contour (calm=arch,
  bright=rising, dark=falling, tense=zigzag), articulation and default tempo.
- **key/mode detection** (when no source mode is given, and `info`'s `mode_estimate`) scores every
  mode by how much of the music fits the scale, then by tonic emphasis. If you know the mode, pass it:
  detection can't always tell E phrygian from C ionian in a short line.

## Checking a model

```sh
uv run --directory midikit midikit-ask "your prompt"            # one prompt, shows each tool call
uv run --directory midikit midikit-compare gpt-oss:20b qwen3.5:9b   # four fixed prompts per model, checks the MIDI
```

`midikit-compare` writes results to `<output>/compare/<model>/`. Both need Ollama running.

## Configuration

| Setting | Default | Set by |
|---|---|---|
| Data folder | per-user data folder (above) | `COMPOSER_LOCAL_HOME` |
| Output folder | `<data folder>/output` | `MIDIKIT_OUTPUT`, or `output_dir` in `config.json` |
| Default model for `midikit-ask`/`-compare` | from `config.json` | `MIDIKIT_MODEL` |
| Ollama address | `127.0.0.1:11434` | `OLLAMA_HOST` |
| Ollama model folder | Ollama's default | `OLLAMA_MODELS` (restart Ollama after changing) |

Nothing machine-specific is stored in this repository: all generated config lives in the data folder.

## Development

```sh
uv run --directory midikit pytest -q
```

## Licence

composer-local is released under [CC0 1.0](LICENSE). Third-party components and models are listed
with their licences in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
