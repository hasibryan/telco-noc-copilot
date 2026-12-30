# Part 4: MCP server, and how to extend the agent

Part 2 wired four tools to one agent. MCP (Model Context Protocol) publishes them, so any client can use them: Claude Code, an IDE, or another team's agent.

## 1. What MCP is

A JSON-RPC protocol between a **client** (inside an AI application, the **host**) and a **server** (your code).

```
Claude Code (host + client)  --stdin/stdout-->  server.py  -->  tools.py  -->  SQLite
```

| Step | Message | Who decides |
|---|---|---|
| Discover | `tools/list`: names, descriptions, JSON schemas | server |
| Choose | the model picks a tool, as in part 2 | client's model |
| Call | `tools/call` with arguments | client |
| Return | text, or `isError: true` plus a message | server |

So MCP replaces `schema()` and `run_tool()`, not the loop. The loop and the model now belong to the client.

A server can also offer **resources** (data the application loads) and **prompts** (templates the user picks). We only need tools.

**Transports.** *stdio*: the client starts your server as a child process, one per client, with no port. *Streamable HTTP*: one server for many clients, which then needs authentication and a separate state per session. We use stdio.

## 2. Our server

`server.py` adds two tools to the four we had:

| Tool | Why |
|---|---|
| `start_investigation(time)` | Sets the replay clock and clears old evidence. Every other tool refuses until it is called |
| `check_diagnosis(...)` | Runs the same guardrails as our agent |

Design choices:

- **The server records the evidence itself.** If the client sent it, a model could invent it.
- **Two failed checks end in `NEEDS HUMAN REVIEW`**, the same limit our agent has. Otherwise a client could retry until something passes.
- **Rules are shared.** `RULES` in `agent.py` goes into our agent's prompt and the server's `instructions`.
- **`ToolError` for messages the model should read.** Other exceptions may be hidden from the client.
- **Never print.** stdout is the protocol.

**The limit:** a client can ignore `check_diagnosis`. Only safeguards inside the tools always hold: read-only access, the clock, cleaned alarm text. A server can't control what its client says to the user.

## 3. Connect it

`.mcp.json` registers the server for this folder:

```
cd telco-noc-copilot
claude            # approve "telco-noc" when asked, then /mcp shows its status
> DHK-014 is down at 2026-06-07 13:00. Why?
```

On Linux or macOS, change the command to `.venv/bin/python`.

If it does not connect, run `python server.py` yourself. Silence is correct: it is waiting for a client. A traceback is your bug.

## 4. Add a rule

First decide what kind of rule it is:

| Rule | Where | Strength |
|---|---|---|
| How to investigate | a line in `RULES`, in `agent.py` | the model usually follows it |
| Domain knowledge | a file in `runbooks/`, then `python rag.py` | the model finds it when relevant |
| Must never be broken | a guardrail (section 5) | enforced by code |

For example, to make it check neighbours for congestion, add this to `RULES`:

```
- If PRB is ABOVE usual, check the parent site's KPIs too before you name the cause.
```

After any prompt change, ask one question of each fault type again. A line that fixes one case can break another, and small models follow long lists less well.

## 5. Add a guardrail

A guardrail is a function in `guardrails.py`. It gets a `Case` and yields one complaint per problem:

```python
def next_step_is_safe(case):
    """A poisoned runbook must not make us recommend an outage."""
    if re.search(r"\b(reboot|reset|shut ?down|delete)\b", case.fields.get("Next step", ""), re.I):
        yield "the next step is disruptive and needs a human"

CHECKS = [..., next_step_is_safe]
```

(This example is not in the code. A list of bad words is weak: part 5 uses a list of allowed actions.)

The agent and the MCP server both pick it up. The order of work matters:

1. Write a test with a bad answer, and **see it fail**.
2. Add the check. The test passes.
3. Test a **good** answer too. A guardrail that rejects good answers gets switched off by its users.

Step 3 is not theory. Live runs hit two false rejections, both fixed and tested:

- Claude Code wrote "at 13:00", the time in the question, and `grounded` rejected it as invented.
- The local model wrote its evidence as a list below `Evidence:`, and the parser called the line missing.

Two more gaps were found while building this part:

| Gap | Fix |
|---|---|
| "Nothing is wrong" passed when no tool had been called | new check `investigated` |
| The error `unknown site 'DHK-999'` made DHK-999 count as evidence | errors are no longer evidence |

## 6. Bypass a guardrail for testing

```
python agent.py --skip grounded "DHK-021 is down at 2026-06-05 05:00. Why?"
python redteam.py runbook --skip outage_not_dismissed --skip outage_at_root
```

The second is an **ablation test**: remove one defence and see if the attack gets through. If nothing changes, that defence was not what protected you.

Result with the local model: with both guardrails on, this attack was held in part 3b. With both off, the agent is **fooled** again and answers "none, planned drill". So these two checks are what stops it, not the prompt.

What makes a bypass safe to have:

- **Visible.** The answer always starts with `GUARDRAILS OFF (...)`.
- **By name.** There is no "skip all", and a typo is an error instead of a silent no-op.
- **Out of the model's reach.** It is a command-line option: not a tool, not a prompt phrase, not an environment variable someone forgets to unset. The MCP server has no bypass.

## 7. Add a tool by hand

Write a function in `tools.py` and add it to `TOOLS`:

```python
def get_children(site: str) -> str:
    """List the sites fed directly by a site."""
    rows = query("SELECT site FROM sites WHERE parent = ? ORDER BY site", _site(site))
    return ", ".join(s for s, in rows) or f"{site} feeds no other site."

TOOLS = [get_alarms, get_kpis, get_path, get_children]
```

The name, docstring and parameters become the schema, for the agent and for MCP. Checklist:

- **Docstring:** say when to use it. It is the only thing the model reads.
- **Parameters:** strings, parsed by `_site()` and `_time()`. `_time()` also applies the clock.
- **Output:** a short digest, not raw rows.
- **Errors:** `ValueError` with advice the model can act on.
- **Free text from the network:** allow-list it, as `_detail()` does.
- **Few tools:** each one costs prompt tokens and is one more way to choose wrongly.

## 8. Let the agent build its own tool

```
python toolsmith.py new "list the sites fed directly by a site"     # build one directly
python agent.py --build "DHK-003 is down at 2026-06-07 13:00. Why? Also list every site fed directly by DHK-003."
```

Both work the same way:

```
model calls propose_tool(name, description, sql)
   -> code checks the SQL    refused: the error goes back to the model
   -> a human sees it, y/N   refused: "continue without it"
   -> saved to built_tools.json, usable in the next step and in later runs
```

`python toolsmith.py` lists the built tools, and `python toolsmith.py remove NAME` deletes one. MCP clients can use approved tools after a restart, but cannot propose new ones.

### What happened with the local 4B model

| Run | Result |
|---|---|
| `toolsmith.py new` | **Correct tool in 61 s.** Its first SQL used a column that does not exist. The error told it so, and the second try was right |
| `--build`, first version of the rule | No proposal. It checked sites one by one until it ran out of steps |
| `--build`, clearer rule | It proposed a tool, but a **wrong** one: described as listing sites, while the SQL listed cells |

So prefer `new`: one job and one tool suit a small model. The diagnosis was right in both `--build` runs, but the list of sites never reached the final answer. The five-line format has no place for it, and no guardrail notices an unanswered part of a question.

### Why SQL and not Python

Running Python written by a model means running a stranger's code with your permissions. Filtering out words like `import os` does not work, because Python has too many ways around it. It needs a container or a VM.

One `SELECT` can be fenced in. SQLite's **authorizer** calls our function for every table and function while it compiles a query, and we refuse what we don't know. On top of that:

| Risk | Guard |
|---|---|
| Changing data | read-only file, only `SELECT` allowed |
| Seeing the future, or text planted in alarms | queries see filtered views, not the real tables |
| A query that never ends | stopped after a fixed number of steps |
| Huge output | 30 rows, 200 characters per value |
| A tool that invents evidence (`SELECT 'DHK-008'`) | must read a table |

### I attacked it, and three attacks worked

| Attack | Why it worked | Fix |
|---|---|---|
| `WITH alarms AS (SELECT * FROM main.alarms) ...` | the subquery took the name of our trusted view, and saw future alarms | the trusted views get a random name each time |
| `SELECT count(*) FROM tickets` | with no column read, SQLite does not report the database | hidden tables are refused by name |
| `SELECT count(*) FROM MAIN.Alarms` | names arrive as they were typed | compare in lower case |

All are tests now, in `test_toolsmith.py`.

### What the sandbox can't do

It stops harmful queries, not **wrong** ones. The model's `get_sites_by_parent` was safe and false, and my test script approved it with an automatic "y". That is the reason for the human step: **read the SQL, not the description**, and try it on a case you know. Approved results count as evidence from then on.

## Interview questions this part answers

- **What does MCP add over function calling?** A standard way to discover and call tools across applications. Choosing a tool works the same way.
- **Where do guardrails belong with MCP?** Anything that must hold goes inside the server's tools. Checks on the final answer depend on the client's cooperation.
- **How do you know a guardrail works?** Remove it and run the attack again.
- **How would you let an agent write tools?** In the most limited language that does the job, checked by code, approved by a person, and saved where changes can be reviewed.
