"""Generate a synthetic LTE network with planted faults.

Writes data/network.db (what the agent may see) and data/ground_truth.json
(the answer key, which only the evaluation may read).

    python generate.py          # data/       clean, for development and the lessons
    python generate.py --hard   # data/hard/  overlapping faults, lost alarms, weak signals, KPI spikes
"""
import json
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

SEED = 42
START = datetime(2026, 6, 1)  # a Monday
DAYS, ROP_MIN = 28, 15  # ROP = PM reporting period
N_SITES, SECTORS = 30, 3
EVAL_FROM_DAY = 14  # incidents from this day on get no ticket
FAULTS = ["power_failure", "fiber_cut", "congestion", "interference"]
OUT = Path(__file__).parent / "data"
LOST_ALARMS = 0.15  # hard data: chance that an alarm of an incident never arrives
SPIKES = 60         # hard data: harmless KPI spikes of 15 to 45 minutes

SCHEMA = """
CREATE TABLE sites (site TEXT PRIMARY KEY, parent TEXT);
CREATE TABLE cells (cell TEXT PRIMARY KEY, site TEXT REFERENCES sites(site));
CREATE TABLE kpis (ts TEXT, cell TEXT REFERENCES cells(cell), users REAL,
    prb_util_dl REAL, dl_thp_mbps REAL, rrc_sr REAL, erab_drop REAL, ul_intf_dbm REAL,
    PRIMARY KEY (cell, ts));
CREATE TABLE alarms (id INTEGER PRIMARY KEY, raised_at TEXT, cleared_at TEXT,
    ne TEXT, alarm TEXT, severity TEXT, detail TEXT);
CREATE TABLE tickets (id INTEGER PRIMARY KEY, opened_at TEXT, closed_at TEXT,
    ne TEXT, symptom TEXT, resolution TEXT);
"""

SEVERITY = {"HEARTBEAT_LOST": "critical", "ETH_LINK_DOWN": "major", "MAINS_FAIL": "major",
            "BATTERY_LOW": "critical", "HIGH_TEMP": "minor", "DOOR_OPEN": "warning"}

TICKET_TEXT = {
    "power_failure": ("Site unreachable, coverage complaints from the area.",
                      "Commercial power outage outlasted the battery. Generator sent, mains later restored."),
    "fiber_cut": ("NE unreachable from OSS, no power alarm beforehand.",
                  "Fiber cut on the backhaul span towards the parent site. Splice completed, link up."),
    "congestion": ("Slow data complaints in the evening, no active alarms.",
                   "Local event drove DL PRB to saturation. Load balancing tuned towards neighbours."),
    "interference": ("Call drops on one sector, load normal, no active alarms.",
                     "External uplink interferer located by field team and switched off."),
}


def stamp(minute):
    return (START + timedelta(minutes=int(minute))).strftime("%Y-%m-%d %H:%M")


def subtree(parent, site):
    """The site plus everything that reaches the core through it."""
    found = [site]
    for s in found:  # grows while iterating: breadth-first walk
        found += [child for child, p in parent.items() if p == s]
    return found


def build_topology(rng):
    """Three hubs on the core; every other site hangs off a site at depth 1 or 2."""
    parent, depth = {}, {"CORE": 0}
    for i in range(1, N_SITES + 1):
        site = f"DHK-{i:03d}"
        candidates = [s for s in parent if depth[s] < 3]
        parent[site] = "CORE" if i <= 3 else str(rng.choice(candidates))
        depth[site] = depth[parent[site]] + 1
    return parent


def plan_incidents(rng, parent, per_day=1):
    """Incidents on days 2-25, every fault type equally often in each half. With two per day
    they often overlap in time, but never on one branch: an outage would hide the other fault."""
    per_half = (EVAL_FROM_DAY - 2) // len(FAULTS) * per_day
    order = [str(f) for _ in range(2) for f in rng.permutation(FAULTS * per_half)]
    incidents = []
    for i, fault in enumerate(order):
        site, hour = str(rng.choice(list(parent))), rng.uniform
        cell = f"{site}-{rng.integers(1, SECTORS + 1)}"
        begin, length = {
            "power_failure": lambda: (hour(0, 10), hour(6, 11)),
            "fiber_cut": lambda: (hour(0, 14), hour(2, 8)),
            "congestion": lambda: (hour(17, 18.5), hour(4, 5)),
            "interference": lambda: (hour(6, 10), hour(6, 12)),
        }[fault]()
        day = 2 + i // per_day
        start = int((day * 24 + begin) * 60)
        while per_day > 1 and any(
                x["start"] - 60 <= start + length * 60 and start <= x["end"] + 60
                and {site, *subtree(parent, site)} & {x["site"], *subtree(parent, x["site"])} for x in incidents):
            site = str(rng.choice(list(parent)))
            cell = f"{site}-{rng.integers(1, SECTORS + 1)}"
        inc = {"id": i + 1, "fault": fault, "start": start, "end": start + int(length * 60),
               "root_ne": cell if fault in ("congestion", "interference") else site,
               "site": site, "split": "history" if day < EVAL_FROM_DAY else "eval",
               "down_from": None, "affected_sites": [site]}
        if fault in ("power_failure", "fiber_cut"):
            battery = int(hour(2, 5) * 60) if fault == "power_failure" else 0
            inc["down_from"] = start + battery
            inc["affected_sites"] = subtree(parent, site)
        incidents.append(inc)
    return incidents


def make_alarms(rng, parent, incidents, lost=0):
    rows = []

    def add(raised, cleared, ne, alarm, detail=""):
        rows.append((stamp(raised), stamp(cleared), ne, alarm, SEVERITY[alarm], detail))

    def is_down(ne, minute):
        return any(inc["down_from"] is not None and ne in inc["affected_sites"]
                   and inc["down_from"] <= minute <= inc["end"] for inc in incidents)

    for inc in incidents:
        if inc["down_from"] is None:
            continue  # congestion and interference are silent: KPIs only
        site, down, end = inc["root_ne"], inc["down_from"], inc["end"]
        if inc["fault"] == "power_failure":
            add(inc["start"], end, site, "MAINS_FAIL")
            add(down - 30, end, site, "BATTERY_LOW")
        # The far end sees the link drop. The isolated NEs can't report anything
        # themselves: the OSS raises HEARTBEAT_LOST on their behalf.
        add(down, end, parent[site], "ETH_LINK_DOWN", f"port to {site}")
        for ne in inc["affected_sites"]:
            add(down + rng.integers(1, 6), end + rng.integers(1, 6), ne, "HEARTBEAT_LOST")

    if lost:
        rows = [row for row in rows if rng.random() >= lost]

    # Background noise, including look-alikes: short mains dips and link flaps.
    for _ in range(DAYS * 8):
        t = int(rng.integers(0, DAYS * 1440 - 240))
        site = str(rng.choice(list(parent)))
        alarm = str(rng.choice(["HIGH_TEMP", "DOOR_OPEN", "MAINS_FAIL", "ETH_LINK_DOWN"]))
        ne, detail = (parent[site], f"port to {site}") if alarm == "ETH_LINK_DOWN" else (site, "")
        if is_down(ne, t) or is_down(site, t):
            continue
        add(t, t + (rng.integers(1, 4) if alarm == "ETH_LINK_DOWN" else rng.integers(5, 60)),
            ne, alarm, detail)
    return sorted(rows)


def make_kpis(rng, cells, incidents, hard=False):
    """Everything follows one hidden variable, load, so the KPIs stay correlated."""
    n_t, n_c = DAYS * 1440 // ROP_MIN, len(cells)
    minutes = np.arange(n_t) * ROP_MIN
    hour = minutes / 60 % 24
    weekend = np.isin(minutes // 1440 % 7, [4, 5])  # Friday, Saturday
    # Evening peak at 20:00, smaller one at 12:00, quiet around 04:00.
    daily = 0.15 + 0.55 * np.exp(-((hour - 20) / 3.5) ** 2) + 0.35 * np.exp(-((hour - 12) / 4) ** 2)
    daily = daily * np.where(weekend, 0.85, 1.0)
    load = daily[:, None] * rng.uniform(0.6, 1.15, n_c) * rng.normal(1, 0.06, (n_t, n_c))

    intf_db = np.zeros((n_t, n_c))
    up = np.ones((n_t, n_c), bool)
    for inc in incidents:
        begin = inc["start"] if inc["down_from"] is None else inc["down_from"]
        window = slice(begin // ROP_MIN, inc["end"] // ROP_MIN + 1)
        if inc["down_from"] is not None:
            up[window, [c for c, (_, s) in enumerate(cells) if s in inc["affected_sites"]]] = False
            continue
        c = [name for name, _ in cells].index(inc["root_ne"])
        if inc["fault"] == "congestion":
            load[window, c] = rng.uniform(1.05 if hard else 1.25, 1.5) * rng.normal(1, 0.04, load[window, c].shape)
        else:
            intf_db[window, c] = rng.uniform(6 if hard else 12, 20) + rng.normal(0, 1, intf_db[window, c].shape)
    for _ in range(SPIKES if hard else 0):
        t, c = rng.integers(0, n_t - 3), rng.integers(n_c)
        window = slice(t, t + rng.integers(1, 4))
        if rng.random() < 0.5:
            load[window, c] = np.maximum(load[window, c], rng.uniform(1.1, 1.4))
        else:
            intf_db[window, c] = np.maximum(intf_db[window, c], rng.uniform(8, 20))

    def noise(sd):
        return rng.normal(0, sd, (n_t, n_c))

    overload = np.clip(load - 0.95, 0, None)
    prb = np.clip(5 + 88 * load + noise(1.5), 1, 100)
    k = {
        "users": np.clip(110 * load + noise(3), 0, None),
        "prb": prb,
        "thp": np.clip((48 - 0.42 * prb) * (1 - 0.02 * intf_db) + noise(1.5), 0.3, None),
        "rrc_sr": np.clip(99.7 - 9 * overload - 0.18 * intf_db - np.abs(noise(0.15)), 0, 100),
        "drop": np.clip(0.25 + 0.8 * overload + 0.17 * intf_db + np.abs(noise(0.08)), 0, 100),
        "ul_intf": -115 + 4 * load + intf_db + noise(0.7),
    }
    k = {name: values.round(2) for name, values in k.items()}
    # A down cell has no row at all. ponytail: no late PM file backfill after recovery.
    return [(stamp(minutes[t]), cells[c][0], *(float(v[t, c]) for v in k.values()))
            for t, c in np.argwhere(up)]


def generate(out=OUT, seed=SEED, hard=False):
    rng = np.random.default_rng(seed)
    parent = build_topology(rng)
    cells = [(f"{s}-{n}", s) for s in parent for n in range(1, SECTORS + 1)]
    incidents = plan_incidents(rng, parent, per_day=2 if hard else 1)
    alarms = make_alarms(rng, parent, incidents, LOST_ALARMS if hard else 0)
    kpis = make_kpis(rng, cells, incidents, hard)
    tickets = [(stamp(i["start"] + 60), stamp(i["end"] + 30), i["root_ne"], *TICKET_TEXT[i["fault"]])
               for i in incidents if i["split"] == "history"]

    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    db = out / "network.db"
    db.unlink(missing_ok=True)
    con = sqlite3.connect(db)
    with con:
        con.executescript(SCHEMA)
        con.executemany("INSERT INTO sites VALUES (?,?)", parent.items())
        con.executemany("INSERT INTO cells VALUES (?,?)", cells)
        con.executemany("INSERT INTO kpis VALUES (?,?,?,?,?,?,?,?)", kpis)
        con.executemany("INSERT INTO alarms (raised_at, cleared_at, ne, alarm, severity, detail) "
                        "VALUES (?,?,?,?,?,?)", alarms)
        con.executemany("INSERT INTO tickets (opened_at, closed_at, ne, symptom, resolution) "
                        "VALUES (?,?,?,?,?)", tickets)
    con.close()

    for inc in incidents:
        del inc["site"]  # planning only: root_ne says it
        for key in ("start", "end", "down_from"):
            inc[key] = None if inc[key] is None else stamp(inc[key])
    (out / "ground_truth.json").write_text(json.dumps(incidents, indent=2))
    return {"sites": len(parent), "cells": len(cells), "kpi rows": len(kpis),
            "alarms": len(alarms), "tickets": len(tickets), "incidents": len(incidents)}


if __name__ == "__main__":
    print(generate(OUT / "hard", hard=True) if "--hard" in sys.argv else generate())
