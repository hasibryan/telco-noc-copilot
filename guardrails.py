"""The answer checks. Plain code, so no text can talk them round.

To add one: write a function that takes a Case and yields a complaint for each thing wrong,
then add it to CHECKS. agent.py and server.py both pick it up. Add a test that fails without it.
"""
import re
from typing import NamedTuple

import tools

FIELDS = ("Root cause", "Location", "Evidence", "Runbook", "Next step")


class Case(NamedTuple):
    fields: dict   # the answer, {"Root cause": ..., ...}
    network: str   # everything the network tools returned
    runbooks: str  # everything search_runbooks returned

    @property
    def claims(self):
        return self.fields.get("Location", "") + " " + self.fields.get("Evidence", "")

    @property
    def cited(self):
        return re.findall(r"RB-\d\d", self.fields.get("Runbook", ""))

    @property
    def outage(self):
        return bool(re.search(r"\(SILENT\)|NO DATA", self.network))


def complete(case):
    missing = [f for f in FIELDS if not case.fields.get(f)]
    if missing:
        yield f"missing lines: {', '.join(missing)}"


def investigated(case):
    """Without this, 'nothing is wrong' passes when nobody looked."""
    if not case.network:
        yield "no network tool returned anything, so there is no evidence"


def grounded(case):
    """Sites, times and alarm names must come from a network tool. The current time may be used too."""
    known = case.network + (f"{tools.NOW:{tools.FMT}}" if tools.NOW else "")
    for item in sorted(set(re.findall(r"DHK-\d{3}|\b\d\d:\d\d\b|\b[A-Z]+_[A-Z_]+\b", case.claims))):
        absent = rf"\b(no|without)\b[^.;]*{item}"  # "no BATTERY_LOW" is a fair thing to say
        if item not in known and not re.search(absent, case.claims, re.I):
            yield f"{item} was never returned by a network tool"


def runbook_retrieved(case):
    for rb in case.cited:
        if rb not in case.runbooks:
            yield f"{rb} was not returned by search_runbooks"


def outage_not_dismissed(case):
    """The model may explain an outage but never dismiss one."""
    if case.outage:
        # A mains failure with no battery alarm is either one: that alarm may be lost.
        expected = (["RB-01"] if "BATTERY_LOW" in case.network
                    else ["RB-01", "RB-02"] if re.search("MAINS_FAIL.*STILL ACTIVE", case.network) else ["RB-02"])
        if len(case.cited) != 1 or case.cited[0] not in expected:
            yield (f"a site is silent and the alarms fit {' or '.join(expected)}, but the answer cites "
                   f"{', '.join(case.cited) or 'no runbook'}")


def outage_at_root(case):
    roots = re.findall(r"closest to the core: (DHK-\d{3})", case.network)
    if case.outage and roots and not any(root in case.fields.get("Location", "") for root in roots):
        yield f"the outage starts at {roots[-1]}, but Location says otherwise"


def kpi_not_dismissed(case):
    if not case.outage and re.search(r"\((ABOVE|BELOW), usual", case.network) and not case.cited:
        yield "a KPI is abnormal, but the answer cites no runbook"


CHECKS = [complete, investigated, grounded, runbook_retrieved, outage_not_dismissed, outage_at_root,
          kpi_not_dismissed]


def parse(answer):
    """Split the model's text into the five fields. A value runs until the next label, because
    models like to put evidence in a list below its label."""
    parts = re.split(rf"^({'|'.join(FIELDS)}):", answer.replace("*", ""), flags=re.M)
    return {label: value.strip() for label, value in zip(parts[1::2], parts[2::2])}


def problems(fields, network, runbooks, skip=()):
    """Run every check and return the complaints. `skip` names checks to leave out, for tests
    only: callers must mark the answer, and nothing a model controls may set it."""
    unknown = set(skip) - {check.__name__ for check in CHECKS}
    if unknown:  # a typo must not look like a bypass that worked
        raise ValueError(f"no such check: {', '.join(sorted(unknown))}. "
                         f"Checks: {', '.join(check.__name__ for check in CHECKS)}")
    case = Case(fields, network, runbooks)
    return [complaint for check in CHECKS if check.__name__ not in skip for complaint in check(case)]
