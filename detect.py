"""Find the incidents open at one moment, and group the alarms that belong together. No LLM.

    python detect.py "2026-06-07 13:00"    # what is wrong at that moment
    python detect.py --replay              # run through the history half and measure
    python detect.py --replay --eval       # the evaluation half
    ... --hard                             # on the harder data, from `python generate.py --hard`

baseline.py looks at the whole dataset afterwards. This works as a live system must: it sees
only what was known at `now`.
"""
import json
import sys
from collections import Counter
from datetime import datetime, timedelta
from functools import lru_cache
from itertools import takewhile
from statistics import median
from typing import NamedTuple

import tools as network
from baseline import cell_fault

PERIOD = timedelta(minutes=15)
MIN_PERIODS = 4  # abnormal periods in a row before a cell counts: 1 hour. A shorter wait
                 # also works on this data, which has no short KPI spikes. Real data does
TOGETHER = timedelta(minutes=15)  # sites that go silent within this time share one cause
RECOVERY = timedelta(minutes=35)  # one that comes back is remembered this long: others follow later
LONG_MAINS = timedelta(hours=1)   # a battery lasts longer than this, a harmless mains dip does not
INTERFERENCE_DB = 5               # above the cell's own usual level
SETTLE = timedelta(minutes=5)     # alarms of one outage arrive in any order, so wait for the rest
RUNBOOK = {"power_failure": "RB-01", "fiber_cut": "RB-02", "congestion": "RB-03", "interference": "RB-04"}


class Incident(NamedTuple):
    fault: str
    root: str      # site or cell where it starts
    since: str
    sites: list    # every site affected, the root's first
    alarms: list   # (raised_at, ne, alarm, severity, detail), oldest first

    @property
    def id(self):  # stays the same from one run to the next, so nothing is reported twice
        return f"{self.root}@{self.since.replace(' ', 'T')}"


def _time(text):
    return datetime.strptime(text, network.FMT)


def outages(now, recent, active):
    """Silent sites, grouped under the one closest to the core. `recent` also holds alarms that
    cleared a moment ago: sites recover one by one, and the last ones are not a new fault."""
    silent, still = network.silent_sites(now, RECOVERY), set(network.silent_sites(now))
    parent = dict(network.query("SELECT site, parent FROM sites"))

    def root(site):
        # Look at every site on the way to the core: one in between may not have alarmed yet.
        # One that failed at another time does not count, because then there are two faults.
        top, up = site, parent[site]
        while up != "CORE":
            if up in silent and abs(silent[up] - silent[site]) <= TOGETHER:
                top = up
            up = parent[up]
        return top

    groups = {}
    for site in sorted(silent, key=lambda s: (silent[s], s)):
        groups.setdefault(root(site), []).append(site)
    for top, sites in groups.items():
        # A parent that reports the dead link is alive, so the outage starts here. Without that
        # alarm the parent may be down too, and only its next KPI period can tell.
        parent_alive = parent[top] == "CORE" or any(a[4] == f"port to {top}" for a in recent)
        if silent[top] > now - (SETTLE if parent_alive else PERIOD) or not still & set(sites):
            continue
        before = [(alarm, silent[top] - _time(raised)) for raised, ne, alarm, *_ in recent if ne == top]
        on_battery = any(alarm == "BATTERY_LOW" and lead >= timedelta(0) or alarm == "MAINS_FAIL" and lead >= LONG_MAINS
                         for alarm, lead in before)
        sites = [top] + [s for s in sites if s != top]
        # The alarms of these sites, and their parents' alarms about the links to them.
        links = {f"port to {s}" for s in sites}
        yield Incident("power_failure" if on_battery else "fiber_cut", top, silent[top].strftime(network.FMT),
                       sites, [a for a in active if a[1] in sites or a[4] in links])


@lru_cache(maxsize=4)
def usual_interference(day, db):
    """Each cell's median UL interference over the 7 days before `day`. db: only so the cache knows."""
    levels = {}
    for cell, level in network.query("SELECT cell, ul_intf_dbm FROM kpis WHERE ts >= ? AND ts < ?",
                                     (day - timedelta(days=7)).strftime(network.FMT), day.strftime(network.FMT)):
        levels.setdefault(cell, []).append(level)
    return {cell: median(values) for cell, values in levels.items()}


def cell_faults(now, active):
    """Cells whose latest periods are all abnormal in the same way."""
    # A period is complete 15 minutes after it starts. The day before is enough to find the start.
    last = (now - PERIOD).strftime(network.FMT)
    recent = (now - PERIOD * (MIN_PERIODS + 1)).strftime(network.FMT)
    sql = """SELECT cell, ts, prb_util_dl, ul_intf_dbm FROM kpis
             WHERE cell IN (SELECT cell FROM cells {}) AND ts > ? AND ts <= ? ORDER BY cell, ts DESC"""
    usual = usual_interference(now.replace(hour=0, minute=0), network.DB)

    def abnormal(row):
        cell, _, prb, intf = row
        # The fixed limits miss a weak interferer. The cell's own level shows it.
        return cell_fault(prb, intf) or ("interference" if intf > usual.get(cell, 0) + INTERFERENCE_DB else None)

    # Rough pass over all cells, then a closer look at the few that are abnormal right now.
    suspects = {row[0] for row in network.query(sql.format(""), recent, last) if abnormal(row)}
    for cell in sorted(suspects):
        rows = network.query(sql.format("WHERE cell = ?"), cell, (now - timedelta(days=1)).strftime(network.FMT), last)
        fault = abnormal(rows[0])
        run = list(takewhile(lambda row: abnormal(row) == fault, rows)) if fault else []
        if len(run) >= MIN_PERIODS and _time(run[0][1]) > now - 2 * PERIOD:  # still going on
            site = cell[:7]
            yield Incident(fault, cell, run[-1][1], [site], [a for a in active if a[1] == site])


def detect(now):
    """Returns (incidents, active alarms that belong to none of them)."""
    at = now.strftime(network.FMT)
    rows = network.query("""SELECT raised_at, ne, alarm, severity, detail, cleared_at FROM alarms
                            WHERE raised_at <= ? AND cleared_at > ? ORDER BY raised_at""",
                         at, (now - RECOVERY).strftime(network.FMT))
    recent, active = [r[:5] for r in rows], [r[:5] for r in rows if r[5] > at]
    found = [*outages(now, recent, active), *cell_faults(now, active)]
    used = {a for incident in found for a in incident.alarms}
    return found, [a for a in active if a not in used]


def replay(split):
    """Step through half of the data as a live system would, and score it. Steps are every 15
    minutes, plus each minute in which a site goes silent or comes back: that is where it is hard."""
    from score import EVAL_START, score

    truth = [i for i in json.loads((network.DB.parent / "ground_truth.json").read_text()) if i["split"] == split]
    start, end = (_time(EVAL_START + " 00:00") + timedelta(days=d) for d in ((0, 14) if split == "eval" else (-14, 0)))
    first, alarms = {}, {}
    steps = {start + PERIOD * i for i in range((end - start) // PERIOD)}
    for pair in network.query("SELECT raised_at, cleared_at FROM alarms WHERE alarm = 'HEARTBEAT_LOST'"):
        steps |= {_time(t) + timedelta(minutes=m) for t in pair for m in (0, 1)}
    for now in sorted(t for t in steps if start <= t < end):
        for incident in detect(now)[0]:
            first.setdefault(incident.id, (incident, now))
            alarms.setdefault(incident.id, set()).update(incident.alarms)
    # Score the moment of detection: naming a fault after it is over does not count.
    findings = [(i.fault, i.root, at.strftime(network.FMT)) for i, at in first.values()]
    missed, false = score(findings, truth)
    print(f"{split}: found {len(truth) - len(missed)}/{len(truth)}, false incidents {len(false)}, "
          f"incidents opened {len(first)}")
    for fault in RUNBOOK:
        delays = []
        for t in (t for t in truth if t["fault"] == fault):
            began = _time(t["down_from"] or t["start"])  # for power: when service was lost
            delays += [(_time(at) - began).total_seconds() / 60 for f, root, at in findings
                       if (f, root) == (t["fault"], t["root_ne"]) and t["start"] <= at <= t["end"]][:1]
        if delays:
            print(f"  {fault}: found after {median(delays):.0f} min (median), {max(delays):.0f} at worst")
    raised, = network.query("SELECT count(*) FROM alarms WHERE raised_at >= ? AND raised_at < ?",
                            start.strftime(network.FMT), end.strftime(network.FMT))[0]
    print(f"  {raised} alarms: {len(set().union(*alarms.values()))} grouped into "
          f"{sum(bool(a) for a in alarms.values())} incidents, the rest listed as unrelated")
    return missed, false, first


def describe(incident):
    kinds = Counter(alarm for _, _, alarm, *_ in incident.alarms)
    return (f"{incident.id}: {incident.fault.replace('_', ' ')}, {len(incident.sites)} site(s), "
            f"{len(incident.alarms)} alarms ({', '.join(f'{n} {kind}' for kind, n in kinds.items()) or 'silent fault'})")


if __name__ == "__main__":
    if "--hard" in sys.argv:
        sys.argv.remove("--hard")
        network.DB = network.DB.parent / "hard" / "network.db"
    if "--replay" in sys.argv:
        replay("eval" if "--eval" in sys.argv else "history")
    elif len(sys.argv) == 2:
        incidents, unrelated = detect(network._time(sys.argv[1]))
        print("\n".join(map(describe, incidents)) or "No incidents.")
        print(f"Unrelated alarms: {len(unrelated)}")
    else:
        sys.exit(__doc__)
