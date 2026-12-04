"""Drive a local Ollama model against the midikit MCP server without a chat UI.

  midikit-ask "prompt" [--model TAG]      one prompt, prints tool calls and the answer
  midikit-compare [MODEL ...]             four fixed prompts per model, checks the MIDI files it wrote

The MCP server is started from this same Python environment, so no config file is needed.
Results of midikit-compare go to <output folder>/compare/<model>/.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
import urllib.request
from contextlib import asynccontextmanager
from pathlib import Path

from . import config

MAX_ROUNDS = 8


def _console_safe() -> None:
    """Models often answer with typographic Unicode; don't crash on a legacy console code page."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")


def chat(model: str, messages: list, tools: list, num_ctx: int = 8192, timeout: int = 900) -> dict:
    body = json.dumps({"model": model, "messages": messages, "tools": tools, "stream": False,
                       "options": {"num_ctx": num_ctx}}).encode()
    req = urllib.request.Request(config.ollama_url() + "/api/chat", body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


@asynccontextmanager
async def midikit_session(output_dir: Path | None = None):
    """Start `python -m midikit.server` over stdio and yield (session, ollama-style tool list)."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    env = dict(os.environ)
    if output_dir:
        env["MIDIKIT_OUTPUT"] = str(output_dir)
    params = StdioServerParameters(command=sys.executable, args=["-m", "midikit.server"], env=env)
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        tools = [{"type": "function", "function": {"name": t.name, "description": t.description,
                                                   "parameters": t.input_schema}}
                 for t in (await s.list_tools()).tools]
        yield s, tools


async def run_prompt(session, tools, model: str, prompt: str, log=print) -> dict:
    """Let the model call tools until it answers. Returns counts, answer and token stats."""
    messages = [{"role": "user", "content": prompt}]
    stats = {"calls_ok": 0, "calls_failed": 0, "eval_tokens": 0, "eval_ns": 0, "answer": ""}
    for _ in range(MAX_ROUNDS):
        resp = chat(model, messages, tools)
        stats["eval_tokens"] += resp.get("eval_count", 0)
        stats["eval_ns"] += resp.get("eval_duration", 0)
        msg = resp["message"]
        messages.append(msg)
        calls = msg.get("tool_calls") or []
        if not calls:
            stats["answer"] = msg.get("content", "")
            break
        for c in calls:
            fn = c["function"]
            log(f"TOOL CALL {fn['name']}({json.dumps(fn['arguments'])})")
            try:
                res = await session.call_tool(fn["name"], fn["arguments"])
                text = res.content[0].text if res.content else ""
                bad = getattr(res, "is_error", False) or getattr(res, "isError", False) or text.startswith("ERROR")
            except Exception as e:  # noqa: BLE001 - report any tool failure back to the model
                text, bad = f"error: {e}", True
            stats["calls_failed" if bad else "calls_ok"] += 1
            log("  -> " + text.replace("\n", " ")[:500])
            messages.append({"role": "tool", "tool_name": fn["name"], "content": text})
    return stats


# ------------------------------------------------------------------ midikit-ask

def ask_main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="midikit-ask", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("prompt", nargs="?", default=(
        "Using the midikit tools: write Dm7 G7 Cmaj7 in C major (one bar each, 4/4) to e2e_ii_V_I.mid, "
        "then modal-shift that file to C lydian dominant as e2e_ii_V_I_lyddom.mid. "
        "Report the chord tones before and after."))
    p.add_argument("--model", default=config.default_model())
    a = p.parse_args(argv)
    _console_safe()

    async def go():
        async with midikit_session() as (s, tools):
            st = await run_prompt(s, tools, a.model, a.prompt)
            print("\nMODEL:", st["answer"])
    asyncio.run(go())
    return 0


# -------------------------------------------------------------- midikit-compare

def _prompts(sub: str) -> list[tuple[str, str]]:
    return [
        ("ii_V_I_lyddom",
         f"Using the midikit tools: write a ii-V-I in C major (one bar per chord, 4/4) to {sub}/iivi.mid, "
         f"then modal-shift that file to C lydian dominant as {sub}/iivi_lyddom.mid. "
         "Report the chord tones before and after."),
        ("harmonize_phrygian",
         f"Harmonize compare/input_e_phrygian.mid a third below in E phrygian and save it as {sub}/harm.mid. "
         "Then tell me which notes the harmony line uses."),
        ("melody_calm",
         f"Generate a calm melody over Dm7 G7 Cmaj7 in C major, 4/4, one bar per chord, seed 4, "
         f"saved as {sub}/melody.mid. Then describe its range and how many notes it has."),
        ("modal_shift_phrdom",
         f"Shift compare/input_e_phrygian.mid (it is in E phrygian) to E phrygian dominant, saved as "
         f"{sub}/phrdom.mid. Which pitch classes changed?"),
    ]


class _Checker:
    def __init__(self, output: Path, root: Path, out: Path, tag: str):
        self.output, self.root, self.out, self.tag = output, root, out, tag
        self.wrong_path: set[str] = set()

    def find(self, path: Path) -> Path:
        """The file where the prompt asked, else a same-named file the model saved elsewhere."""
        if path.exists():
            return path
        for h in self.output.rglob(path.name):
            if self.tag in str(h):
                self.wrong_path.add(str(h))
                return h
        return path

    def check(self, name: str) -> tuple[bool, str]:
        import pretty_midi

        from . import ops
        from .theory import parse_scale

        def pcs_of(path, track=0):
            pm = pretty_midi.PrettyMIDI(str(self.find(path)))
            return {n.pitch % 12 for n in pm.instruments[track].notes}

        inp, out = self.root / "input_e_phrygian.mid", self.out
        try:
            if name == "ii_V_I_lyddom":
                src, dst = pcs_of(out / "iivi.mid"), pcs_of(out / "iivi_lyddom.mid")
                ok = {2, 7, 0} <= src and src <= set(parse_scale("C major").pcs) and 6 in dst and 10 in dst \
                    and dst <= set(parse_scale("C lydian dominant").pcs)
                return ok, f"before={sorted(src)} after={sorted(dst)}"
            if name == "harmonize_phrygian":
                ref = self.root / "_ref_harm.mid"
                ops.harmonize(inp, ref, "E phrygian", "third", below=True)
                got = [n.pitch for n in pretty_midi.PrettyMIDI(str(self.find(out / "harm.mid"))).instruments[-1].notes]
                exp = [n.pitch for n in pretty_midi.PrettyMIDI(str(ref)).instruments[-1].notes]
                return got == exp, f"harmony={got} expected={exp}"
            if name == "melody_calm":
                p = self.find(out / "melody.mid")
                mel = pretty_midi.PrettyMIDI(str(p)).instruments[0]
                info = ops.info(p)
                ok = "calm" in mel.name and "seed 4" in mel.name and pcs_of(p) <= set(parse_scale("C").pcs) \
                    and info["meter"] == ["4/4"]
                pitches = [n.pitch for n in mel.notes]
                return ok, (f"track='{mel.name}' notes={len(pitches)} range={min(pitches)}-{max(pitches)} "
                            f"meter={info['meter']}")
            if name == "modal_shift_phrdom":
                ref = self.root / "_ref_phrdom.mid"
                ops.modal_shift(inp, "E phrygian dominant", ref, src="E phrygian")
                got = [n.pitch for n in pretty_midi.PrettyMIDI(str(self.find(out / "phrdom.mid"))).instruments[0].notes]
                exp = [n.pitch for n in pretty_midi.PrettyMIDI(str(ref)).instruments[0].notes]
                return got == exp, f"got={got} expected={exp}"
        except Exception as e:  # noqa: BLE001 - missing file etc. counts as a failure
            return False, f"{type(e).__name__}: {e}"
        return False, "?"


async def _compare_one(model: str) -> None:
    from . import ops

    output = config.output_dir()
    tag = model.replace(":", "_").replace("/", "_")
    root = output / "compare"
    out = root / tag
    out.mkdir(parents=True, exist_ok=True)
    inp = root / "input_e_phrygian.mid"
    if not inp.exists():  # fixed test melody: E phrygian line, 8 notes
        ops.melody("Em F G Em", inp, key="E phrygian", mood="calm", seed=11, include_chords=False)
    checker = _Checker(output, root, out, tag)
    results, log = [], []
    async with midikit_session(output) as (s, tools):
        for name, prompt in _prompts(f"compare/{tag}"):
            log.append(f"\n===== {name}\nUSER: {prompt}")
            t0 = time.time()
            st = await run_prompt(s, tools, model, prompt, log=log.append)
            checker.wrong_path.clear()
            ok, detail = checker.check(name)
            if checker.wrong_path:
                detail += f" [saved to wrong path: {sorted(checker.wrong_path)}]"
            tps = st["eval_tokens"] / (st["eval_ns"] / 1e9) if st["eval_ns"] else 0
            wall = time.time() - t0
            log.append(f"MODEL: {st['answer']}\nCHECK: {'PASS' if ok else 'FAIL'} {detail}\n"
                       f"tokens={st['eval_tokens']} tok/s={tps:.1f} wall={wall:.1f}s")
            results.append({"prompt": name, "tool_calls_ok": st["calls_ok"], "tool_calls_failed": st["calls_failed"],
                            "files_correct": ok, "wrong_path": bool(checker.wrong_path), "check": detail,
                            "answer": st["answer"], "gen_tokens": st["eval_tokens"], "tok_per_s": round(tps, 1),
                            "wall_s": round(wall, 1)})
            print(f"{model} {name}: calls ok={st['calls_ok']} err={st['calls_failed']} "
                  f"files={'PASS' if ok else 'FAIL'} tok/s={tps:.1f} wall={wall:.0f}s", flush=True)
    (out / "results.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    (out / "transcript.txt").write_text("\n".join(log), encoding="utf-8")
    print(f"results: {out}")


def compare_main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="midikit-compare",
                                description="Run four fixed tool-use prompts per model and check the MIDI output.")
    p.add_argument("models", nargs="*", help="Ollama model tags (default: the configured model)")
    a = p.parse_args(argv)
    _console_safe()
    for m in a.models or [config.default_model()]:
        asyncio.run(_compare_one(m))
    return 0
