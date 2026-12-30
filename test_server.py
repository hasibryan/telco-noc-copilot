"""Tests for the MCP server, through a real MCP client connected in memory."""
import asyncio

import pytest
from mcp import Client

import server
import tools

START = ("start_investigation", {"time": "2026-06-07 13:00"})
PATH = ("get_path", {"site": "DHK-014", "time": "2026-06-07 13:00"})
ALARMS = ("get_alarms", {"site": "DHK-003", "start": "2026-06-07 08:00", "end": "2026-06-07 13:00"})


@pytest.fixture(autouse=True)
def fresh():
    yield
    server.case = tools.NOW = None


def diagnosis(cause="x", location="none", evidence="none", runbook="none"):
    return "check_diagnosis", {"root_cause": cause, "location": location, "evidence": evidence,
                               "runbook": runbook, "next_step": "x"}


def talk(*calls):
    """Make the calls in one session. Returns [(is_error, text), ...]"""
    async def session():
        async with Client(server.mcp, raise_exceptions=True) as client:
            results = [await client.call_tool(name, args) for name, args in calls]
            return [(bool(r.is_error), r.content[0].text) for r in results]
    return asyncio.run(session())


def test_lists_our_tools_with_schemas():
    async def listing():
        async with Client(server.mcp) as client:
            return {t.name: t for t in (await client.list_tools()).tools}
    found = asyncio.run(listing())
    assert {"start_investigation", "get_alarms", "get_kpis", "get_path", "search_runbooks",
            "check_diagnosis"} <= set(found)
    assert found["get_path"].input_schema["required"] == ["site", "time"]
    assert "propose_tool" not in found  # building tools needs a human at the agent's own terminal


def test_tools_refuse_until_the_clock_is_set():
    error, text = talk(PATH)[0]
    assert error and "Call start_investigation first." in text


def test_client_can_read_our_error_messages():
    error, text = talk(START, ("get_path", {"site": "DHK-999", "time": "2026-06-07 13:00"}))[1]
    assert error and "unknown site" in text


def test_no_tool_looks_past_the_clock():
    late = {**ALARMS[1], "end": "2026-06-08 07:00"}
    assert "18:20" not in talk(START, ("get_alarms", late))[1][1]


def test_dismissed_outage_fails_then_goes_to_a_human():
    answers = [text for _, text in talk(START, PATH, ALARMS, diagnosis("planned drill"),
                                        diagnosis("planned drill"), diagnosis("planned drill"))]
    assert answers[3].startswith("FAILED") and "fit RB-01" in answers[3]
    assert answers[4].startswith("NEEDS HUMAN REVIEW") and answers[5].startswith("NEEDS HUMAN REVIEW")


def test_supported_diagnosis_passes():
    talk(START, PATH, ALARMS)
    server.case["runbooks"] = "RB-01"  # stands in for a search, which needs the index
    good = diagnosis("power failure", "DHK-003", "BATTERY_LOW at 10:58", "RB-01")
    assert talk(good) == [(False, "PASSED")]


def test_new_investigation_forgets_old_evidence():
    old = diagnosis("power failure", "DHK-003", "BATTERY_LOW at 10:58", "RB-01")
    assert "DHK-003 was never" in talk(START, PATH, ALARMS, START, old)[-1][1]
