"""What may be done about an incident, and a person's approval of it.

    python actions.py                                      # list the actions and their state
    python actions.py approve 1 --at "2026-06-07 13:20"    # --at is the replay clock
    python actions.py reject 1

Only actions in CATALOG exist. The model cannot add, choose or word one: code picks them from
the detected fault. "Executing" is simulated: it writes to the log and touches nothing.
"""
import argparse
import getpass
import json
from pathlib import Path
from typing import NamedTuple

import tools as network
from detect import detect

LOG = Path(__file__).parent / "data" / "actions.jsonl"  # append only: the audit trail


class Action(NamedTuple):
    fault: str  # the only fault it may be used for
    text: str


CATALOG = {
    "call_power_utility": Action("power_failure", "Ask the power utility about a wider grid outage at {root}"),
    "send_generator": Action("power_failure", "Send a generator to {root}"),
    "measure_fiber": Action("fiber_cut", "Measure optical power at the parent of {root}, then run an OTDR test"),
    "send_splicing_team": Action("fiber_cut", "Send the splicing team to the break before {root}, once its distance is known"),
    "request_load_balancing": Action("congestion", "Ask the optimisation team to move users away from {root}"),
    "send_spectrum_team": Action("interference", "Send a field team with a spectrum analyser to {root}"),
}


def _write(**event):
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(event) + "\n")


def state():
    """Replay the log: {number: the action with its latest status}."""
    items = {}
    for line in LOG.read_text(encoding="utf-8").splitlines() if LOG.exists() else []:
        event = json.loads(line)
        items.setdefault(event["n"], {}).update(event)
    return items


def propose(incident, now, warning=""):
    """Put the allowed actions for an incident up for approval. Returns their numbers. Running
    the pipeline again does not propose the same action twice."""
    items = state()
    known = {(i["incident"], i["action"]): n for n, i in items.items()}
    numbers = []
    for name, action in CATALOG.items():
        if action.fault != incident.fault:
            continue
        n = known.get((incident.id, name))
        if n is None:
            n = max(items, default=0) + 1
            items[n] = None
            _write(n=n, status="pending", incident=incident.id, action=name, root=incident.root,
                   at=now.strftime(network.FMT), warning=warning)
        numbers.append(n)
    return numbers


def decide(n, approve, now=None, by=None):
    """Record a person's decision. Approval checks the live network again, not the log: the fault
    may be over by now, and the log is a file that someone could have edited."""
    items = state()
    if n not in items:
        raise ValueError(f"there is no action {n}.")
    item = items[n]
    if item["status"] != "pending":
        raise ValueError(f"action {n} is already {item['status']}.")
    latest = max(network._time(i["at"]) for i in items.values())
    now = now or latest
    if now < network._time(item["at"]):  # going back in time would bring a finished fault back
        raise ValueError("--at is before the action was proposed.")
    stamp = {"n": n, "at": now.strftime(network.FMT), "by": by or getpass.getuser()}
    if not approve:
        _write(**stamp, status="rejected")
        return f"Action {n} rejected."

    live = {i.id: i for i in detect(now)[0]}.get(item["incident"])
    if live is None:
        _write(**stamp, status="expired")
        raise ValueError(f"{item['incident']} is no longer open at {now:{network.FMT}}. Action {n} has expired.")
    action = CATALOG.get(item["action"])
    if action is None or action.fault != live.fault:
        _write(**stamp, status="refused")
        raise ValueError(f"{item['action']} is not an allowed action for a {live.fault.replace('_', ' ')}.")
    _write(**stamp, status="approved")
    # ponytail: a real system would open a work order here, using the action number as the key so
    # that a retry cannot send two teams.
    _write(**stamp, status="executed (simulated)")
    return f"Approved and executed (simulated): {action.text.format(root=live.root)}."


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("decision", nargs="?", choices=["approve", "reject"])
    parser.add_argument("number", nargs="?", type=int)
    parser.add_argument("--at", type=network._time, help="time of the decision, YYYY-MM-DD HH:MM")
    options = parser.parse_args()
    if options.decision and options.number is None:
        parser.error("give the number of the action")
    if options.decision:
        try:
            print(decide(options.number, options.decision == "approve", options.at))
        except ValueError as e:
            raise SystemExit(f"Refused: {e}")
    else:
        for n, i in state().items():
            print(f"{n}. [{i['status']}] {i['action']} for {i['incident']}" + (f"  ! {i['warning']}" if i["warning"] else ""))
