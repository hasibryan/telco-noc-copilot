"""The agent's view of the network: three read-only tools.

Each returns a short text digest, never raw rows. The local model reads about 40
tokens a second, and a digest is easier to reason over than a table anyway.

A bad argument raises ValueError with a message the model can act on.
"""
import re
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median

DB = Path(__file__).parent / "data" / "network.db"
FMT = "%Y-%m-%d %H:%M"
# column: (label, how far from usual still counts as normal)
KPIS = {"prb_util_dl": ("PRB %", 12), "dl_thp_mbps": ("throughput Mbps", 6),
        "rrc_sr": ("RRC success %", 1), "erab_drop": ("drop %", 0.5),
        "ul_intf_dbm": ("UL interference dBm", 4)}
NOW = None  # replay clock, a datetime. No tool looks past it. None means no limit.


def query(sql, *params):
    con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def _site(name):
    """Accept a site or a cell name, return a site that exists."""
    match = re.fullmatch(r"(DHK-\d{3})(-\d)?", name.strip().upper())
    if not match or not query("SELECT 1 FROM sites WHERE site=?", match[1]):
        raise ValueError(f"unknown site '{name}'. Use a name like DHK-014.")
    return match[1]


def _time(text):
    try:
        time = datetime.strptime(text.strip().replace("T", " ")[:16], FMT)
    except ValueError:
        raise ValueError(f"bad time '{text}'. Use YYYY-MM-DD HH:MM.") from None
    return min(time, NOW) if NOW else time  # every tool parses times here, so none can skip it


def _detail(text):
    """Alarm text comes from the network, so anyone who can name a port could write to our
    model. Let through only the one form we know."""
    return text if re.fullmatch(r"(port to DHK-\d{3})?", text) else "[unexpected text removed]"


def silent_sites(at, recent=timedelta(0)):
    """{site: silent since} at one moment, plus sites that came back less than `recent` ago.
    Two independent signs: the heartbeat alarm, and KPIs that stopped. Alarms get lost."""
    now = at.strftime(FMT)
    silent = {ne: datetime.strptime(raised, FMT) for ne, raised in query(
        """SELECT ne, raised_at FROM alarms WHERE alarm = 'HEARTBEAT_LOST' AND raised_at <= ? AND cleared_at >= ?
           ORDER BY raised_at""", now, (at - recent).strftime(FMT))}
    # The latest 15-minute period that is complete by now.
    last = at - timedelta(minutes=15 + at.minute % 15)
    gaps = {site for site, in query("""SELECT site FROM cells c GROUP BY site HAVING NOT max(EXISTS(
                                       SELECT 1 FROM kpis k WHERE k.cell = c.cell AND k.ts = ?))""", last.strftime(FMT))}
    # The gap outlives the outage by up to 30 minutes, so a site whose alarm just cleared is back.
    back = {ne for ne, in query("""SELECT ne FROM alarms WHERE alarm = 'HEARTBEAT_LOST' AND cleared_at > ?
                                   AND raised_at <= ?""", (at - timedelta(minutes=35)).strftime(FMT), now)}
    for site in gaps - back:
        seen, = query("SELECT max(ts) FROM kpis JOIN cells USING (cell) WHERE site = ? AND ts < ?",
                      site, last.strftime(FMT))[0]
        if seen:  # it stopped during the period after the last one seen, known when that one ended
            silent[site] = datetime.strptime(seen, FMT) + timedelta(minutes=30)
    return silent


def _window(start, end):
    a, b = _time(start), _time(end)
    if a == NOW:  # it was now or later, and _time() cut it back
        raise ValueError(f"there is no data after {NOW:{FMT}}, the current time. Use an earlier start, "
                         f"such as {NOW - timedelta(hours=4):{FMT}}.")
    if not timedelta(0) < b - a <= timedelta(hours=24):
        raise ValueError("end must be after start, and at most 24 hours later.")
    return a, b


def get_alarms(site: str, start: str, end: str) -> str:
    """List alarms active in a time window (max 24 h) that were raised by a site,
    or raised by its parent about the link to it. Times are YYYY-MM-DD HH:MM."""
    site, (a, b) = _site(site), _window(start, end)
    rows = query("""SELECT raised_at, cleared_at, ne, alarm, severity, detail FROM alarms
                    WHERE (ne = ? OR detail LIKE ?) AND raised_at <= ? AND cleared_at >= ?
                    ORDER BY raised_at""",
                 site, f"port to {site}%", b.strftime(FMT), a.strftime(FMT))
    if not rows:
        return f"No alarms for {site} in this window."
    lines = []
    for raised, cleared, ne, alarm, severity, detail in rows:
        # An alarm still active at the end of the window must not reveal its future.
        state = f"cleared {cleared}" if cleared <= b.strftime(FMT) else "STILL ACTIVE"
        lines.append(f"{raised} {ne} {alarm} ({severity}) {_detail(detail)}".rstrip() + f", {state}")
    return "\n".join(lines)


def get_kpis(site: str, start: str, end: str) -> str:
    """Compare the KPIs of a site's cells in a time window (max 24 h) with their usual
    level at the same hours over the previous 7 days. Also reports missing data.
    Times are YYYY-MM-DD HH:MM."""
    site, (a, b) = _site(site), _window(start, end)
    columns = ", ".join(KPIS)
    expected = int((b - a).total_seconds() // 900)
    lines = []
    for (cell,) in query("SELECT cell FROM cells WHERE site=? ORDER BY cell", site):
        def rows(days_back):
            shift = timedelta(days=days_back)
            return query(f"SELECT {columns} FROM kpis WHERE cell=? AND ts>=? AND ts<?", cell,
                         (a - shift).strftime(FMT), (b - shift).strftime(FMT))

        now = rows(0)
        if not now:
            lines.append(f"{cell}: NO DATA (0 of {expected} periods), the cell is not reporting")
            continue
        usual = [r for day in range(1, 8) for r in rows(day)]
        parts = []
        for i, (label, tolerance) in enumerate(KPIS.values()):
            value = median(r[i] for r in now)
            text = f"{label} {value:.1f}"
            if usual:
                normal = median(r[i] for r in usual)
                # Say it in words: small models misjudge which of two numbers is larger.
                word = ("normal" if abs(value - normal) <= tolerance
                        else "ABOVE" if value > normal else "BELOW")
                text += f" ({word}, usual {normal:.1f})"
            parts.append(text)
        lines.append(f"{cell}: {', '.join(parts)}; data {len(now)} of {expected} periods")
    return "\n".join(lines)


def get_path(site: str, time: str) -> str:
    """Show the backhaul path from a site up to the core at one moment: which sites on
    it are silent or reporting. An outage starts at the silent site closest to the core.
    Time is YYYY-MM-DD HH:MM."""
    site, silent = _site(site), silent_sites(_time(time))
    parent = dict(query("SELECT site, parent FROM sites"))
    path = [site]
    while parent[path[-1]] != "CORE":
        path.append(parent[path[-1]])
    hops = [f"{s} ({'SILENT' if s in silent else 'reporting'})" for s in path]
    text = "Path: " + " -> ".join(hops + ["CORE"])
    down = [s for s in path if s in silent]
    if down:
        text += f"\nSilent site closest to the core: {down[-1]}."
    return text + f"\nSilent sites in the whole network: {len(silent)} of {len(parent)}."


TOOLS = [get_alarms, get_kpis, get_path]
