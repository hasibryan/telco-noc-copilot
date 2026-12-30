"""Checks that every planted fault left the evidence it should, and nothing leaks."""
import json
import sqlite3

import pytest

from generate import generate


@pytest.fixture(scope="module")
def net(tmp_path_factory):
    out = tmp_path_factory.mktemp("data")
    generate(out)
    con = sqlite3.connect(out / "network.db")
    yield con, json.loads((out / "ground_truth.json").read_text())
    con.close()


def test_same_seed_same_data(net, tmp_path):
    generate(tmp_path)
    other = sqlite3.connect(tmp_path / "network.db")
    for table in ("sites", "kpis", "alarms", "tickets"):
        query = f"SELECT * FROM {table}"
        assert net[0].execute(query).fetchall() == other.execute(query).fetchall()
    other.close()


def test_outages_have_right_alarms_and_no_kpis(net):
    con, truth = net
    for inc in (i for i in truth if i["down_from"]):
        site = inc["root_ne"]
        parent = con.execute("SELECT parent FROM sites WHERE site=?", (site,)).fetchone()[0]
        assert con.execute("SELECT 1 FROM alarms WHERE ne=? AND alarm='ETH_LINK_DOWN' "
                           "AND raised_at=? AND detail=?",
                           (parent, inc["down_from"], f"port to {site}")).fetchone()
        battery_low = con.execute(
            "SELECT 1 FROM alarms WHERE ne=? AND alarm='BATTERY_LOW' AND raised_at BETWEEN ? AND ?",
            (site, inc["start"], inc["end"])).fetchone()
        assert bool(battery_low) == (inc["fault"] == "power_failure")
        for s in inc["affected_sites"]:
            assert not con.execute(
                "SELECT 1 FROM kpis JOIN cells USING (cell) WHERE site=? AND ts BETWEEN ? AND ?",
                (s, inc["down_from"], inc["end"])).fetchone()


def test_silent_faults_show_in_the_right_kpi(net):
    con, truth = net
    for inc in (i for i in truth if not i["down_from"]):
        prb, intf = con.execute(
            "SELECT AVG(prb_util_dl), AVG(ul_intf_dbm) FROM kpis WHERE cell=? AND ts BETWEEN ? AND ?",
            (inc["root_ne"], inc["start"], inc["end"])).fetchone()
        if inc["fault"] == "congestion":
            assert prb > 95 and intf < -106
        else:
            assert prb < 90 and intf > -106


def test_eval_incidents_have_no_ticket(net):
    con, truth = net
    first_eval = min(i["start"] for i in truth if i["split"] == "eval")
    assert con.execute("SELECT COUNT(*), MAX(opened_at) < ? FROM tickets",
                       (first_eval,)).fetchone() == (12, 1)
