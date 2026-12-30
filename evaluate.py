"""Ask the agent and the rules the same questions about the hard data, and grade both.

    python evaluate.py                # rules only, seconds
    python evaluate.py --agent        # the agent too: about an hour. Continues where it stopped
    python evaluate.py --report       # grade the saved answers again, no model needed
    python evaluate.py --agent --seed 7    # the same on another generated network

One question for each incident of the evaluation half, halfway through it, plus six about healthy
cells. The question names a symptom and a site. For an outage that is any silent site, so the
root has to be found.
"""
import json
import math
import random
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import agent
import guardrails
import tools as network
from baseline import cell_fault
from detect import RUNBOOK, detect
from generate import generate

HARD = Path(__file__).parent / "data" / "hard"
ANSWERS = Path(__file__).parent / "evidence" / "agent_answers.jsonl"
HEALTHY = 6


def questions():
    """A fixed list of {"text", "at", "asked", "fault", "root"}. The last two are the answer key."""
    rng = random.Random(0)
    truth = json.loads((HARD / "ground_truth.json").read_text())
    found = []

    def add(asked, at, fault, root):
        symptom = "is silent" if fault in ("power_failure", "fiber_cut") else "performs badly"
        kind = "Cell" if len(asked) > 7 else "Site"
        found.append({"text": f"{kind} {asked} {symptom}. It is {at:{network.FMT}}. Why?",
                      "at": f"{at:{network.FMT}}", "asked": asked, "fault": fault, "root": root})

    for i in (i for i in truth if i["split"] == "eval"):
        begin, end = (datetime.strptime(t, network.FMT) for t in (i["down_from"] or i["start"], i["end"]))
        middle = (begin + (end - begin) / 2).replace(second=0)
        add(rng.choice(i["affected_sites"]) if i["down_from"] else i["root_ne"], middle, i["fault"], i["root_ne"])
    cells = [cell for cell, in network.query("SELECT cell FROM cells ORDER BY cell")]
    while len(found) < sum(i["split"] == "eval" for i in truth) + HEALTHY:
        cell, at = rng.choice(cells), datetime(2026, 6, 16) + timedelta(minutes=15 * rng.randrange(96 * 10))
        rows = network.query("SELECT prb_util_dl, ul_intf_dbm FROM kpis WHERE cell = ? AND ts BETWEEN ? AND ?", cell,
                             *(f"{t:{network.FMT}}" for t in (at - timedelta(days=1), at + timedelta(hours=1))))
        # Healthy means a full day without a gap, a spike or a fault.
        if len(rows) == 101 and not any(cell_fault(*row) for row in rows):
            add(cell, at, None, None)
    return found


def ask_rules(q):
    """The rules' answer to the same question: (fault, root), or (None, None)."""
    for i in detect(datetime.strptime(q["at"], network.FMT))[0]:
        if q["asked"] == i.root or q["asked"] in i.sites:
            return i.fault, i.root
    return None, None


def grade(q, answer):
    """correct, flagged (marked for a human, so nobody is misled) or wrong."""
    if answer.startswith("NEEDS HUMAN REVIEW"):
        return "flagged"
    fields = guardrails.parse(answer)
    cited = guardrails.Case(fields, "", "").cited
    if q["fault"] is None:
        return "wrong" if cited else "correct"
    return "correct" if cited == [RUNBOOK[q["fault"]]] and q["root"] in fields.get("Location", "") else "wrong"


def interval(hits, n):
    """95% Wilson interval: what so few questions can and cannot tell."""
    z, p = 1.96, hits / n
    middle, half = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return "{:.0%} to {:.0%}".format((middle - half) / (1 + z * z / n), (middle + half) / (1 + z * z / n))


def saved():
    lines = ANSWERS.read_text(encoding="utf-8").splitlines() if ANSWERS.exists() else []
    return {a["question"]: a for a in map(json.loads, lines)}


def report(qs, answers):
    done = [q for q in qs if q["text"] in answers]
    rules = {q["text"]: "correct" if ask_rules(q) == (q["fault"], q["root"]) else "wrong" for q in qs}
    grades = {q["text"]: grade(q, answers[q["text"]]["answer"]) for q in done}
    print("| Asked about | Rules correct | Agent correct | Agent flagged | Agent wrong |\n|---|---|---|---|---|")
    for fault in (*RUNBOOK, None, "all"):
        some = [q for q in (done or qs) if fault in ("all", q["fault"])]
        count = [sum(grades.get(q["text"]) == g for q in some) for g in ("correct", "flagged", "wrong")]
        name = "healthy cell" if fault is None else fault.replace("_", " ")
        print(f"| {name} | {sum(rules[q['text']] == 'correct' for q in some)}/{len(some)} | "
              + (f"{count[0]}/{len(some)} | {count[1]} | {count[2]} |" if done else "- | - | - |"))
    for name, result in (("Rules", rules), ("Agent", grades)):
        some = [result[q["text"]] for q in done or qs if q["text"] in result]
        if some:
            print(f"{name}: {some.count('correct')}/{len(some)} correct, 95% interval "
                  + interval(some.count("correct"), len(some)))
    if done:
        times = sorted(answers[q["text"]]["seconds"] for q in done)
        print(f"Agent: median {times[len(times) // 2]:.0f} s per question, "
              f"{sum(answers[q['text']]['corrected'] for q in done)} answers sent back once by the guardrails")
        for q in done:
            if grades[q["text"]] != "correct":
                fields = guardrails.parse(answers[q["text"]]["answer"])
                print(f"- {grades[q['text']]}: {q['text']} Key: {q['fault']} at {q['root']}. Agent: "
                      f"{fields.get('Runbook', '?')[:40]} at {fields.get('Location', '?')[:60]}")


def main(use_agent):
    network.DB = HARD / "network.db"
    qs, answers = questions(), saved()
    for n, q in enumerate(qs if use_agent else [], 1):
        if q["text"] in answers:
            continue
        began = time.time()
        answer, messages = agent.run(q["text"], log=lambda text: None)
        if "the model call failed" in answer:  # says nothing about the agent, so do not grade it
            sys.exit(f"{answer}\nStopped. Run the same command again to continue.")
        network.NOW = None
        answers[q["text"]] = {"question": q["text"], "model": agent.MODEL, "seconds": round(time.time() - began),
                              "corrected": any(str(m["content"]).startswith("Your answer failed") for m in messages),
                              "tools": [m["tool_name"] for m in messages if m["role"] == "tool"],
                              "errors": [m["content"] for m in messages
                                         if m["role"] == "tool" and m["content"].startswith("Error")],
                              "answer": answer}
        ANSWERS.parent.mkdir(exist_ok=True)
        with ANSWERS.open("a", encoding="utf-8") as f:
            f.write(json.dumps(answers[q["text"]], ensure_ascii=False) + "\n")
        print(f"{n}/{len(qs)} {answers[q['text']]['seconds']} s", flush=True)
    report(qs, answers if use_agent or "--report" in sys.argv else {})


if __name__ == "__main__":
    if "--seed" in sys.argv:
        seed = int(sys.argv[sys.argv.index("--seed") + 1])
        HARD = HARD.with_name(f"hard-{seed}")
        ANSWERS = ANSWERS.with_name(f"agent_answers_seed{seed}.jsonl")
        if not (HARD / "ground_truth.json").exists():
            generate(HARD, seed, hard=True)
    main("--agent" in sys.argv)
