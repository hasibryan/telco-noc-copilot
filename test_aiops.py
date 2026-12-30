"""Tests for detection, reports and approval. No LLM. Needs data/ from `python generate.py`."""
import json
import shutil
import sqlite3
from datetime import datetime, timedelta

import pytest

import actions
import aiops
import evaluate
import guardrails
import tools
from detect import detect, replay
from generate import generate

POWER = datetime(2026, 6, 7, 13, 0)
FIBER = datetime(2026, 6, 5, 5, 0)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(actions, "LOG", tmp_path / "actions.jsonl")
    monkeypatch.setattr(aiops, "REPORTS", tmp_path / "reports")
    yield
    tools.NOW = None


def answer(cause="power failure", location="DHK-003", runbook="RB-01", step="x"):
    return (f"Root cause: {cause}\nLocation: {location}\nEvidence: BATTERY_LOW at 10:58\n"
            f"Runbook: {runbook}\nNext step: {step}")


def handle(now=POWER, text=None):
    paths = aiops.run(now, ask=(lambda question: (text, [])) if text else None, log=lambda s: None)
    return paths[0].read_text(encoding="utf-8")


# --- detection

def test_fourteen_silent_sites_are_one_incident():
    incidents, _ = detect(POWER)
    assert [(i.fault, i.root, len(i.sites), len(i.alarms)) for i in incidents] == [("power_failure", "DHK-003", 14, 17)]


@pytest.mark.parametrize("now", [
    datetime(2026, 6, 7, 11, 30),  # the storm is still arriving, hubs after the sites behind them
    datetime(2026, 6, 7, 18, 24),  # DHK-003 is back, sites behind it are not yet
])
def test_a_storm_never_opens_a_second_incident(now):
    assert {i.root for i in detect(now)[0]} <= {"DHK-003"}


@pytest.fixture
def change(tmp_path, monkeypatch):
    """Run SQL on a copy of the network, and let everything read that copy."""
    def run(sql, *params):
        copy = tmp_path / "network.db"
        shutil.copy(tools.DB, copy)
        con = sqlite3.connect(copy)
        with con:
            assert con.execute(sql, params).rowcount > 0  # a change that hits nothing tests nothing
        con.close()
        monkeypatch.setattr(tools, "DB", copy)
    return run


def test_site_that_was_already_down_is_a_separate_incident(change):
    change("UPDATE alarms SET raised_at = '2026-06-07 09:00' WHERE ne = 'DHK-014' AND alarm = 'HEARTBEAT_LOST'"
           " AND raised_at LIKE '2026-06-07%'")
    assert {i.root for i in detect(POWER)[0]} == {"DHK-014", "DHK-003"}


@pytest.mark.parametrize("ne, alarm", [("DHK-003", "HEARTBEAT_LOST"), ("DHK-007", "HEARTBEAT_LOST"),
                                       ("DHK-003", "BATTERY_LOW"), ("CORE", "ETH_LINK_DOWN")])
def test_one_lost_alarm_changes_nothing(change, ne, alarm):
    """Before part 6, losing the hub's heartbeat turned this into four fiber cuts."""
    change("DELETE FROM alarms WHERE ne = ? AND alarm = ? AND raised_at LIKE '2026-06-07%'", ne, alarm)
    assert {(i.fault, i.root) for minutes in range(-90, 60, 5) for i in detect(POWER + timedelta(minutes=minutes))[0]
            } == {("power_failure", "DHK-003")}


def test_agent_sees_a_silent_hub_without_its_alarm(change):
    change("DELETE FROM alarms WHERE ne = 'DHK-003' AND alarm = 'HEARTBEAT_LOST'")
    assert "closest to the core: DHK-003" in tools.get_path("DHK-014", "2026-06-07 13:00")


def test_guardrail_accepts_power_when_the_battery_alarm_is_lost():
    fields = guardrails.parse(answer())
    network = "DHK-003 (SILENT)\n2026-06-07 08:00 DHK-003 MAINS_FAIL (major), STILL ACTIVE"
    assert not list(guardrails.outage_not_dismissed(guardrails.Case(fields, network, "")))
    assert list(guardrails.outage_not_dismissed(guardrails.Case(fields, "DHK-003 (SILENT)", "")))


def test_detection_does_not_see_the_future():
    """No query may ask for anything later than now."""
    seen = []
    real = tools.query

    def spy(sql, *params):
        seen.extend(p for p in params if str(p).startswith("2026"))
        return real(sql, *params)

    tools.query = spy
    try:
        detect(POWER)
    finally:
        tools.query = real
    assert seen and max(seen) <= "2026-06-07 13:00"


def test_history_replay_finds_everything():
    missed, false, _ = replay("history")
    assert (missed, false) == ([], [])


def test_hard_history_replay_finds_everything(tmp_path, monkeypatch):
    generate(tmp_path, hard=True)
    monkeypatch.setattr(tools, "DB", tmp_path / "network.db")
    missed, false, _ = replay("history")
    assert (missed, false) == ([], [])


# --- the evaluation

@pytest.mark.parametrize("fault, text, expected", [
    ("power_failure", answer(), "correct"),
    ("power_failure", answer(location="DHK-014"), "wrong"),
    ("power_failure", answer(runbook="RB-01, RB-02"), "wrong"),  # naming both is not an answer
    ("fiber_cut", answer(), "wrong"),
    ("fiber_cut", "NEEDS HUMAN REVIEW: x\n\n" + answer(), "flagged"),
    (None, answer("none", runbook="none"), "correct"),
    (None, answer(), "wrong"),
])
def test_grading(fault, text, expected):
    assert evaluate.grade({"fault": fault, "root": fault and "DHK-003"}, text) == expected


# --- the report

def test_agent_is_not_told_the_verdict():
    asked = aiops.question(detect(POWER)[0][0], POWER)
    assert "DHK-003" in asked and not any(word in asked.lower() for word in ("power", "battery", "rb-"))


@pytest.mark.parametrize("text, status", [
    (answer(), "agrees with the rules"),
    (answer("fiber cut", runbook="RB-02"), "DISAGREES: rules say RB-01"),
    (answer(location="DHK-014"), "DISAGREES: rules say DHK-003"),
    ("NEEDS HUMAN REVIEW: x\n\n" + answer(), "DISAGREES: the agent's answer failed"),
    (None, "not run"),
])
def test_report_says_if_the_agent_agrees(text, status):
    assert f"**Agent:** {status}" in handle(text=text)


def test_agents_next_step_never_reaches_the_operator():
    text = handle(text=answer(step="reboot every site"))
    assert "reboot" not in text and "Send a generator to DHK-003" in text


# --- approval

def test_same_incident_is_proposed_once():
    handle()
    aiops.run(POWER + timedelta(minutes=30), ask=None, log=lambda s: None)
    assert [i["action"] for i in actions.state().values()] == ["call_power_utility", "send_generator"]


def test_approve_once_and_only_once():
    handle()
    assert "Send a generator to DHK-003" in actions.decide(2, True, by="tester")
    assert [json.loads(line)["status"] for line in actions.LOG.read_text().splitlines()] == [
        "pending", "pending", "approved", "executed (simulated)"]
    with pytest.raises(ValueError, match="already executed"):
        actions.decide(2, True)


def test_rejected_action_stays_rejected():
    handle()
    actions.decide(1, False)
    with pytest.raises(ValueError, match="already rejected"):
        actions.decide(1, True)


def test_no_team_is_sent_to_a_fault_that_is_over():
    handle()
    with pytest.raises(ValueError, match="no longer open"):
        actions.decide(2, True, now=datetime(2026, 6, 7, 19, 0))
    with pytest.raises(ValueError, match="already expired"):
        actions.decide(2, True)


def test_cannot_approve_in_the_past():
    handle()
    with pytest.raises(ValueError, match="before"):
        actions.decide(2, True, now=POWER - timedelta(hours=1))


@pytest.mark.parametrize("forged", ["reboot_core", "send_splicing_team"])  # unknown, and wrong for this fault
def test_edited_log_cannot_add_an_action(forged):
    handle()
    actions._write(n=9, status="pending", incident="DHK-003@2026-06-07T11:29", action=forged,
                   root="DHK-003", at="2026-06-07 13:00", warning="")
    with pytest.raises(ValueError, match="not an allowed action"):
        actions.decide(9, True)
    assert actions.state()[9]["status"] == "refused"
