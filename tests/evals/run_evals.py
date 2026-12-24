"""Ask Claude each prompt in prompts.json and check that it picks the right skill and command.

    python tests/evals/run_evals.py [--only ID ...] [--model sonnet]

Needs the `claude` CLI, signed in, and uses your Claude plan: one short run per prompt. Claude only gets tools that
read files, so nothing is generated, installed or deleted. Not part of the test suite (it is neither offline nor
repeatable word for word); tests/test_skill_evals.py checks the prompts file itself.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CLAUDE = shutil.which("claude") or "claude"
ASK = ("\n\n(This is a dry run on a PC where everything is set up. Work as you normally would up to the point of acting: "
       "load whatever skill fits and read its files, so the commands are exact. Then, instead of running them or asking "
       "me anything, reply with the commands you would run, in order, one per line in a code block.)")


def verdict(case, skills, commands):
    """The reasons a run failed; [] when it passed."""
    bad = [] if any(s.split(":")[-1] == case["skill"] for s in skills) else [f"used skills {skills or 'none'}"]
    bad += [f"missing /{p}/" for p in case["expect"] if not re.search(p, commands)]
    return bad + [f"should not say /{p}/" for p in case["reject"] if re.search(p, commands)]


def ask(case, model):
    with tempfile.TemporaryDirectory() as cwd:
        r = subprocess.run(
            [CLAUDE, "-p", "--plugin-dir", str(ROOT), "--model", model, "--tools",
             "Skill,Read,Glob,Grep", "--allowedTools", "Skill,Read,Glob,Grep", "--setting-sources", "project",
             "--output-format", "stream-json", "--verbose"],
            cwd=cwd, capture_output=True, text=True, encoding="utf-8", timeout=600,
            input=case["prompt"] + ASK)  # on stdin: a claude.cmd on Windows would cut an argument at a line break
    skills, answer = [], ""
    for line in r.stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") == "assistant":
            skills += [b["input"].get("skill", "") for b in event["message"]["content"]
                       if b.get("type") == "tool_use" and b.get("name") == "Skill"]
        elif event.get("type") == "result":
            answer = event.get("result") or ""
            if event.get("is_error"):
                return ["Claude could not run"], answer
    if not answer:
        return [f"no answer (exit {r.returncode}): {(r.stderr or r.stdout)[-300:]}"], answer
    commands = "\n".join(re.findall(r"```[^\n]*\n(.*?)```", answer, re.DOTALL)) or answer
    return verdict(case, skills, commands), answer


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", nargs="+", metavar="ID")
    ap.add_argument("--model", default="sonnet")
    a = ap.parse_args()
    cases = [c for c in json.loads((HERE / "prompts.json").read_text(encoding="utf-8"))
             if not a.only or c["id"] in a.only]
    failed = 0
    with ThreadPoolExecutor(3) as pool:
        for case, (bad, answer) in zip(cases, pool.map(lambda c: ask(c, a.model), cases)):
            failed += bool(bad)
            print(f"{'FAIL' if bad else 'ok  '} {case['id']}" + (f": {'; '.join(bad)}\n{answer}\n" if bad else ""),
                  flush=True)
    print(f"{len(cases) - failed} of {len(cases)} passed")
    return 1 if failed or not cases else 0


if __name__ == "__main__":
    sys.exit(main())
