"""Rule-based fault finder, no LLM. The bar that the agent is compared with."""
from itertools import groupby

MIN_ROPS = 8  # 2 hours of 15-minute periods: longer than any noise in this data


def outages(con):
    """A dead link whose far end also went silent. BATTERY_LOW there means power."""
    return con.execute("""
        SELECT CASE WHEN EXISTS (
                   SELECT 1 FROM alarms b WHERE b.alarm = 'BATTERY_LOW' AND b.ne = h.ne
                   AND b.raised_at <= l.raised_at AND b.cleared_at >= l.raised_at)
               THEN 'power_failure' ELSE 'fiber_cut' END,
               h.ne, l.raised_at
        FROM alarms l JOIN alarms h
          ON h.alarm = 'HEARTBEAT_LOST' AND l.detail = 'port to ' || h.ne
         AND h.raised_at BETWEEN l.raised_at AND datetime(l.raised_at, '+10 minutes')
        WHERE l.alarm = 'ETH_LINK_DOWN'""").fetchall()


def cell_fault(prb, intf):
    """What one 15-minute period of KPIs points to, or None."""
    return "interference" if intf > -106 else "congestion" if prb > 95 else None


def silent_faults(con):
    """A run of consecutive abnormal periods on one cell."""
    rows = con.execute("SELECT cell, ts, prb_util_dl, ul_intf_dbm FROM kpis ORDER BY cell, ts")

    def state(row):
        cell, _, prb, intf = row
        return cell, cell_fault(prb, intf)

    for (cell, fault), run in groupby(rows, key=state):
        run = list(run)
        if fault and len(run) >= MIN_ROPS:
            yield fault, cell, run[1][1]  # the first period may start before the fault did


def find_incidents(con):
    return [*outages(con), *silent_faults(con)]
