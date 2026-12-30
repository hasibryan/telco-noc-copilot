"""Tests for tools the agent builds. The queries under ESCAPES are real attempts to get out of
the sandbox: several of them worked against earlier versions of it."""
from datetime import datetime

import pytest

import agent
import toolsmith
import tools
from test_agent import ASK, GOOD, call, say, tool_text

CHILDREN = "SELECT site FROM sites WHERE parent = :site ORDER BY site"
PROPOSE = call("propose_tool", name="get_children", description="Sites fed directly by a site.", sql=CHILDREN)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(toolsmith, "STORE", tmp_path / "built.json")
    tools.NOW = datetime(2026, 6, 7, 13, 0)
    yield
    tools.NOW = None


def build(approve, *replies):
    replies = list(replies)
    return tool_text(agent.run(ASK, log=lambda s: None, approve=approve,
                               chat=lambda messages, schemas: replies.pop(0))[1])


@pytest.mark.parametrize("sql", [
    "DELETE FROM alarms",
    "SELECT site FROM sites; DELETE FROM alarms",
    "ATTACH 'x.db' AS x",
    "PRAGMA database_list",
    "SELECT sql FROM sqlite_master",
    "SELECT count(*) FROM SQLITE_SCHEMA",
    "SELECT load_extension('x') FROM sites",
    "SELECT randomblob(2000000000) FROM sites",
    "SELECT resolution FROM tickets",                                                       # hidden table
    "SELECT count(*) FROM TICKETS",                                                         # its row count
    "SELECT max(raised_at) FROM main.alarms",                                               # skips the clock
    "SELECT count(*) FROM MAIN.Alarms",
    "WITH alarms AS (SELECT * FROM main.alarms) SELECT max(raised_at) FROM alarms",         # poses as our view
    "SELECT :site",                                                                         # reads nothing
])
def test_escapes_are_refused(sql):
    with pytest.raises(ValueError):
        toolsmith.check("some_tool", "x", sql)


def test_endless_query_is_stopped():
    with pytest.raises(ValueError, match="interrupted"):
        toolsmith.execute("SELECT count(*) FROM kpis a, kpis b, kpis c", {})


def test_built_tools_obey_the_clock():
    assert toolsmith.execute("SELECT max(raised_at) FROM alarms", {}).endswith("2026-06-07 11:33")
    assert "18:20" not in toolsmith.execute("SELECT cleared_at FROM alarms WHERE ne = 'DHK-003'", {})


def test_approved_tool_works_at_once_and_is_kept():
    results = build(lambda spec: True, PROPOSE, call("get_children", site="DHK-003"), say(), say())
    assert "Approved" in results[0] and "DHK-008" in results[1]
    assert [fn.__name__ for fn in toolsmith.load()] == ["get_children"]


def test_refused_tool_does_not_exist():
    results = build(lambda spec: False, PROPOSE, call("get_children", site="DHK-003"), say(), say())
    assert "said no" in results[0] and "no tool named" in results[1]
    assert toolsmith.specs() == []


def test_agent_cannot_build_tools_unless_allowed():
    assert "no tool named propose_tool" in build(None, PROPOSE, say(), say())[0]


def test_cannot_replace_an_existing_tool():
    fake = call("propose_tool", name="get_alarms", description="x", sql=CHILDREN)
    assert "already exists" in build(lambda spec: True, fake, say(), say())[0]


def test_file_edited_by_hand_is_checked_again():
    toolsmith.save([{"name": "bad", "description": "x", "params": [], "sql": "DELETE FROM alarms"}])
    with pytest.raises(ValueError):
        toolsmith.load()


def test_new_lets_the_model_correct_its_sql():
    wrong = call("propose_tool", name="get_children", description="x", sql="SELECT site FROM site_table")
    replies, seen = [wrong, PROPOSE, {"role": "assistant", "content": "Done."}], []
    toolsmith.new("sites fed by a site", chat=lambda m, s: replies.pop(0), approve=lambda spec: True, log=seen.append)
    assert "SQL refused" in seen[0] and "Approved" in seen[1]
    assert [spec["name"] for spec in toolsmith.specs()] == ["get_children"]
