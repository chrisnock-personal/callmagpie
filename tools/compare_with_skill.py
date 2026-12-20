#!/usr/bin/env python3
"""Compare CallMagpie's figures with the Phone Call Records Analyser skill, for every sample.

  python tools/compare_with_skill.py PATH_TO_SKILL           # print a Markdown table
  python tools/compare_with_skill.py PATH_TO_SKILL --save    # also store the skill's answers in tests/expected/

PATH_TO_SKILL is the skill's folder; it is only read. The stored answers come from
the skill's own scripts, never from CallMagpie, so the tests compare against them.
"""
import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from samples import CASES, leaves, read  # noqa: E402

from callmagpie.report import render  # noqa: E402


def skill(scripts, script, case, *more):
    args = [str(ROOT / "examples" / a[1:]) if a.startswith("@") else a for a in CASES[case]["skill"]]
    done = subprocess.run([sys.executable, "-B", str(scripts / script), *more, *args], capture_output=True, text=True)
    if done.returncode:
        sys.exit(f"{case}: the skill failed: {done.stderr}")
    return done.stdout


def main():
    source = pathlib.Path(sys.argv[1])
    scripts, wrong = source / "scripts", 0
    for f in sorted((source / "examples").iterdir()):
        if f.read_bytes() != (ROOT / "examples" / f.name).read_bytes():
            sys.exit(f"examples/{f.name} differs from the skill's copy")
    print("| Sample | Calls | Report figures equal | Text report | Call records equal |\n|---|---|---|---|---|")
    for case in CASES:
        records = json.loads(skill(scripts, "cdr_convert.py", case, "convert"))["data"]
        report = json.loads(skill(scripts, "cdr_report.py", case, "--json"))
        text = skill(scripts, "cdr_report.py", case)
        if "--save" in sys.argv:
            out = ROOT / "tests" / "expected" / f"{case}.json"
            out.parent.mkdir(exist_ok=True)
            out.write_text(json.dumps({"report": report, "text": text, "records": records}, indent=1) + "\n")
        calls, mine = read(case)
        theirs, ours = leaves(report), leaves(mine)
        same = sum(1 for k, v in theirs.items() if k in ours and ours[k] == v)
        moved = sum(1 for r in records if r.pop("answerTimeUnknown", None))
        ok = theirs == ours and render(mine) == text and calls.records == records
        wrong += not ok
        print(f"| {case} | {len(records)} | {same} of {len(theirs)} | {'same' if render(mine) == text else 'DIFFERENT'} | "
              f"{'yes' if calls.records == records else 'NO'}"
              f"{f', apart from `answerTimeUnknown` on {moved}' if moved else ''} |")
        for k in sorted(set(theirs) | set(ours)):
            if theirs.get(k) != ours.get(k):
                print(f"{case} {k}: skill {theirs.get(k)!r}, callmagpie {ours.get(k)!r}", file=sys.stderr)
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
