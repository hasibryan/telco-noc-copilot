"""The whole pipeline: detect, group, explain, report, propose. A person approves in actions.py.

    python aiops.py "2026-06-07 13:00"            # minutes per incident: the agent investigates
    python aiops.py "2026-06-07 13:00" --no-llm   # rules only, a second

Rules decide that there is a fault and what may be done. The agent investigates on its own, and
the report says whether it agrees.
"""
import argparse
from pathlib import Path

import actions
import agent
import guardrails
import tools as network
from detect import RUNBOOK, detect

REPORTS = Path(__file__).parent / "data" / "reports"


def question(incident, now):
    """States only the symptom. Telling the agent the rules' verdict would make agreement worthless."""
    symptom = (f"Site {incident.root} is silent." if incident.fault in ("power_failure", "fiber_cut")
               else f"Cell {incident.root} performs badly.")
    return f"{symptom} It is {now:{network.FMT}}. Why?"


def disagreement(incident, answer):
    """Why the agent's answer cannot confirm the rules, or an empty string if it does."""
    if answer.startswith("NEEDS HUMAN REVIEW"):
        return "the agent's answer failed its checks"
    fields = guardrails.parse(answer)
    if RUNBOOK[incident.fault] not in fields.get("Runbook", ""):
        return f"rules say {RUNBOOK[incident.fault]}, the agent says {fields.get('Runbook', 'nothing')[:60]}"
    if incident.root not in fields.get("Location", ""):
        return f"rules say {incident.root}, the agent says {fields.get('Location', 'nothing')[:60]}"
    return ""


def report(incident, now, answer, warning, numbers):
    """Facts come from the data. The agent's part is quoted, without its Next step: that line is
    unchecked, so a poisoned runbook could write it."""
    alarms = [f"- {raised} {ne} {alarm} ({severity}) {network._detail(detail)}".rstrip()
              for raised, ne, alarm, severity, detail in incident.alarms]
    if len(alarms) > 12:
        alarms = alarms[:12] + [f"- ... and {len(alarms) - 12} more"]
    fields = guardrails.parse(answer or "")
    analysis = [f"> **{name}:** " + fields[name].replace("\n", "\n> ")
                for name in ("Root cause", "Location", "Evidence", "Runbook") if fields.get(name)]
    status = "not run" if answer is None else f"DISAGREES: {warning}" if warning else "agrees with the rules"
    offered = [f"- [{n}] {actions.CATALOG[item['action']].text.format(root=incident.root)} ({item['status']})"
               for n, item in actions.state().items() if n in numbers]
    return "\n".join([
        f"# {incident.root}: {incident.fault.replace('_', ' ')}", "",
        f"Incident {incident.id}, report time {now:{network.FMT}}", "",
        f"- **Cause (rules):** {incident.fault.replace('_', ' ')} at {incident.root}, runbook {RUNBOOK[incident.fault]}",
        f"- **Open since:** {incident.since}",
        f"- **Affected:** {len(incident.sites)} site(s): {', '.join(incident.sites)}",
        f"- **Agent:** {status}", "",
        f"## Alarms ({len(incident.alarms)})", "", *(alarms or ["None. Found from KPIs."]), "",
        "## Agent's analysis", "", *(analysis or ["None."]), "",
        "## Actions waiting for a person", "", *offered, "",
        "Approve with `python actions.py approve NUMBER`.", ""])


def run(now, ask=agent.run, log=print):
    """Handle every incident open at `now`. ask=None leaves the agent out."""
    incidents, unrelated = detect(now)
    log(f"{now:{network.FMT}}: {len(incidents)} incident(s), {len(unrelated)} unrelated alarm(s)")
    paths = []
    for incident in incidents:
        answer = ask(question(incident, now))[0] if ask else None
        # A disagreement is a warning, not a stop: an outage must not wait for a language model.
        warning = disagreement(incident, answer) if answer is not None else "not checked by the agent"
        numbers = actions.propose(incident, now, warning)
        REPORTS.mkdir(parents=True, exist_ok=True)
        path = REPORTS / (incident.id.replace(":", "") + ".md")
        path.write_text(report(incident, now, answer, warning, numbers), encoding="utf-8")
        log(f"\n{path.read_text(encoding='utf-8')}\nSaved to {path}")
        paths.append(path)
    return paths


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("time", type=network._time, help="the current moment, YYYY-MM-DD HH:MM")
    parser.add_argument("--no-llm", action="store_true")
    options = parser.parse_args()
    run(options.time, ask=None if options.no_llm else agent.run)
