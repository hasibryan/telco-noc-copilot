"""Score a fault finder against the answer key.

    python score.py baseline.py            # history half: develop on this
    python score.py baseline.py --eval     # eval half: look once, at the end
    ... --hard                             # on the harder data, from `python generate.py --hard`

The file must define find_incidents(con) -> list of (fault, root_ne, time), with time
as 'YYYY-MM-DD HH:MM'. A finding is a hit when fault and root_ne are right and the
time falls inside the incident.
"""
import json
import runpy
import sqlite3
import sys
from pathlib import Path

DATA = Path(__file__).parent / "data"
EVAL_START = "2026-06-15"  # day 14, see EVAL_FROM_DAY in generate.py


def score(findings, truth):
    def hits(f, inc):
        return f[0] == inc["fault"] and f[1] == inc["root_ne"] and inc["start"] <= f[2] <= inc["end"]

    missed = [i for i in truth if not any(hits(f, i) for f in findings)]
    false = [f for f in findings if not any(hits(f, i) for i in truth)]
    return missed, false


def main(path, split, data=DATA):
    con = sqlite3.connect(f"file:{(data / 'network.db').as_posix()}?mode=ro", uri=True)
    findings = runpy.run_path(path)["find_incidents"](con)
    con.close()
    findings = [f for f in findings if (f[2] >= EVAL_START) == (split == "eval")]
    truth = [i for i in json.loads((data / "ground_truth.json").read_text()) if i["split"] == split]
    missed, false = score(findings, truth)
    print(f"{split}: found {len(truth) - len(missed)}/{len(truth)}, false alarms {len(false)}")
    if split == "history":  # naming eval misses would invite tuning on them
        for i in missed:
            print("  missed:", i["fault"], i["root_ne"], i["start"])
        for f in false[:10]:
            print("  false: ", *f)


if __name__ == "__main__":
    main(sys.argv[1], "eval" if "--eval" in sys.argv else "history",
         DATA / "hard" if "--hard" in sys.argv else DATA)
