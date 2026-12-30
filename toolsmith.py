"""Tools the agent writes for itself. A built tool is one SQL SELECT, never Python.

Running Python written by a model needs a real sandbox (a container or a VM). One SELECT does
not: SQLite asks our code before it touches any table or function, so we can refuse the rest.

    python toolsmith.py new "list the sites fed directly by a site"    # the model writes it, you approve
    python toolsmith.py                 # list the approved tools
    python toolsmith.py remove NAME     # delete one
"""
import inspect
import json
import re
import secrets
import sqlite3
import sys
from pathlib import Path

import tools as network

STORE = Path(__file__).parent / "built_tools.json"  # approved tools, kept in git like other code
MAX_ROWS = 30
MAX_STEPS = 20_000_000  # SQLite instructions, about a second

# What built tools see instead of the real tables. The replay clock and the alarm-text filter
# live here, so a query cannot forget them. Tickets are left out: free text, and resolutions
# would reveal the future.
VIEWS = {
    "sites": "SELECT site, parent FROM main.sites",
    "cells": "SELECT cell, site FROM main.cells",
    "kpis": "SELECT * FROM main.kpis WHERE ts < '{now}'",
    "alarms": """SELECT raised_at, CASE WHEN cleared_at <= '{now}' THEN cleared_at END AS cleared_at,
                 ne, alarm, severity,
                 CASE WHEN detail = '' OR detail GLOB 'port to DHK-[0-9][0-9][0-9]' THEN detail
                 ELSE '[unexpected text removed]' END AS detail
                 FROM main.alarms WHERE raised_at <= '{now}'""",
}
FUNCTIONS = {"count", "sum", "avg", "min", "max", "total", "round", "abs", "coalesce", "ifnull", "upper",
             "lower", "substr", "length", "like", "glob", "group_concat", "date", "time", "datetime",
             "strftime", "julianday", "row_number", "rank", "lag", "lead"}


def _connect():
    """A connection that can only read the views. Returns it with a list of the views it read."""
    con = sqlite3.connect(f"file:{network.DB.as_posix()}?mode=ro", uri=True)
    now = network.NOW.strftime(network.FMT) if network.NOW else "9999"
    # Two layers. Only the inner views may read the real tables, and their names are random: a
    # query could otherwise call its own subquery "alarms" and pass for the trusted view.
    secret = secrets.token_hex(8)
    for name, sql in VIEWS.items():
        con.execute(f"CREATE TEMP VIEW {name}_{secret} AS {sql.format(now=now)}")
        con.execute(f"CREATE TEMP VIEW {name} AS SELECT * FROM {name}_{secret}")
    hidden = {name for name, in con.execute("SELECT name FROM main.sqlite_master")} - set(VIEWS)
    used = []

    def allow(action, arg1, arg2, database, source):
        if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE):
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_FUNCTION and arg2.lower() in FUNCTIONS:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ:  # arg1 is the table, source is the view reading it
            # SQLite passes names as the query spelled them, and no database if none was written.
            table, database = arg1.lower(), (database or "").lower()
            if table in VIEWS and (source or "").endswith(secret):
                used.append(table)
                return sqlite3.SQLITE_OK
            if database != "main" and table not in hidden and not table.startswith(("sqlite_", "pragma_")):
                return sqlite3.SQLITE_OK  # our views, or the query's own subqueries
        return sqlite3.SQLITE_DENY

    con.set_authorizer(allow)
    con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 100_000)  # no giant strings
    con.set_progress_handler(lambda: 1, MAX_STEPS)      # stop a query that never ends
    return con, used


def execute(sql, args):
    con, _ = _connect()
    try:
        cursor = con.execute(sql, args)
        rows = cursor.fetchmany(MAX_ROWS + 1)
    except sqlite3.Error as e:
        raise ValueError(f"query failed: {e}") from None
    finally:
        con.close()
    if not rows:
        return "No rows."
    lines = [" | ".join(column[0] for column in cursor.description)]
    lines += [" | ".join(str(value)[:200] for value in row) for row in rows[:MAX_ROWS]]
    return "\n".join(lines + ["(more rows not shown)"] * (len(rows) > MAX_ROWS))


def check(name, description, sql):
    """Validate a proposal without running it. Returns the spec, or raises ValueError."""
    if not re.fullmatch(r"[a-z][a-z0-9_]{2,40}", name):
        raise ValueError("name must be lower case letters, digits and underscores.")
    if not description.strip():
        raise ValueError("description is empty.")
    params = list(dict.fromkeys(re.findall(r":([a-z_]+)", sql)))
    con, used = _connect()
    try:
        con.execute("EXPLAIN " + sql, dict.fromkeys(params))  # compiles it, so the rules above apply
    except (sqlite3.Error, sqlite3.Warning) as e:
        raise ValueError(f"SQL refused: {e}. Write one SELECT over {', '.join(VIEWS)}.") from None
    finally:
        con.close()
    if not used:
        raise ValueError("the query reads no table, so its result would not be evidence.")
    return {"name": name, "description": " ".join(description.split()), "params": params, "sql": sql.strip()}


def to_function(spec):
    """Turn a spec into a function that looks like our hand-written tools."""
    signature = inspect.Signature([inspect.Parameter(p, inspect.Parameter.KEYWORD_ONLY, annotation=str)
                                   for p in spec["params"]], return_annotation=str)

    def tool(**args):
        signature.bind(**args)  # TypeError on missing or unknown arguments
        return execute(spec["sql"], args)

    tool.__name__, tool.__doc__, tool.__signature__ = spec["name"], spec["description"], signature
    return tool


def specs():
    return json.loads(STORE.read_text(encoding="utf-8")) if STORE.exists() else []


def load():
    """The approved tools. Checked again on loading, because the file may have been edited."""
    return [to_function(check(s["name"], s["description"], s["sql"])) for s in specs()]


def save(items):
    STORE.write_text(json.dumps(items, indent=2), encoding="utf-8")


def ask_human(spec):
    """Show everything that will be trusted from now on. Anything but y means no."""
    print(f"\n=== The agent wants a new tool ===\n{spec['name']}({', '.join(spec['params'])})\n"
          f"{spec['description']}\n\n{spec['sql']}\n")
    try:
        return input("Approve and save it? [y/N] ").strip().lower() == "y"
    except EOFError:  # nobody at the keyboard
        return False


def proposer(tools, approve):
    """Make the propose_tool tool. An approved tool joins `tools`, so the next step can call it."""
    def propose_tool(name: str, description: str, sql: str) -> str:
        """Create a new tool when no existing tool can answer. Write one SQLite SELECT with
        :parameters, for example WHERE site = :site. A human must approve it.
        Tables: sites(site, parent), where parent is the next site towards the core, or 'CORE';
        cells(cell, site); alarms(raised_at, cleared_at, ne, alarm, severity, detail), where ne is
        a site and cleared_at is NULL while active; kpis(ts, cell, users, prb_util_dl, dl_thp_mbps,
        rrc_sr, erab_drop, ul_intf_dbm). Times are text, YYYY-MM-DD HH:MM."""
        if name in {fn.__name__ for fn in tools}:
            raise ValueError(f"a tool named {name} already exists.")
        spec = check(name, description, sql)
        if not approve(spec):
            return "The human said no. Continue with the tools you have."
        save(specs() + [spec])
        tools.append(to_function(spec))
        return f"Approved. You can now call {name}({', '.join(spec['params'])})."
    return propose_tool


def new(request, chat=None, approve=ask_human, log=print):
    """Have the model write one tool. Offering it a single tool to call keeps a small model on task."""
    import agent  # here, because agent imports this module
    tools = [*agent.TOOLS, *load()]
    propose = proposer(tools, approve)
    messages = [{"role": "system", "content": "You write SQLite queries as tools for a telecom NOC. Call "
                 "propose_tool once. If it returns an error, correct the SQL and call it again."},
                {"role": "user", "content": f"Create a tool: {request}"}]
    return agent.investigate(messages, chat or agent.ollama_chat, [propose], log)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "new":
        print("\n" + new(sys.argv[2]) + "\n\nApproved tools:")
    elif len(sys.argv) == 3 and sys.argv[1] == "remove":
        save([s for s in specs() if s["name"] != sys.argv[2]])
    elif len(sys.argv) != 1:
        sys.exit(__doc__)
    for s in specs():
        print(f"{s['name']}({', '.join(s['params'])}): {s['description']}\n  {s['sql']}\n")
