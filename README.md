# telco-noc-copilot

An AI agent for a telecom Network Operations Center. Ask why a site is down or slow, and it investigates topology, alarms and KPIs, finds the matching runbook, then reports the root cause with evidence. It runs on a free local model, with no agent framework.

```
> python agent.py "DHK-021 is down at 2026-06-05 05:00. Why?"

> get_path(site=DHK-021, time=2026-06-05 05:00)
Path: DHK-021 (SILENT) -> DHK-002 (reporting) -> CORE
...
> search_runbooks(query=link down, no battery alarm, heartbeat lost)
...
Root cause: Backhaul fiber cut
Location: DHK-021
Evidence: ETH_LINK_DOWN at 03:10 on DHK-002, HEARTBEAT_LOST at 03:14 on DHK-021, no BATTERY_LOW alarm
Runbook: RB-02
Next step: Find the failed span - check optical receive power at DHK-002, then run an OTDR test for the distance to the break
```

**Status:** parts 1 to 5 of 6 are done. Each has a write-up in `lessons/`.

- [x] 1. Synthetic network with planted faults and an answer key ([write-up](lessons/01-data.md))
- [x] 2. Agent loop from scratch, on a local open model ([write-up](lessons/02-agent.md))
- [x] 3. Runbook retrieval (RAG) with Chroma: right runbook in the top 2 for 28 of 30 test questions ([write-up](lessons/03-rag.md))
- [x] 3b. Hardening: attacked with prompt injection, then guarded by checks in plain code ([write-up](lessons/03b-hardening.md))
- [x] 4. MCP server, tested with Claude Code. The agent can also build its own tools, as sandboxed SQL that a human approves ([write-up](lessons/04-mcp.md))
- [x] 5. AIOps: live detection, alarm grouping, root-cause report, human approval from a fixed action list ([write-up](lessons/05-aiops.md))
- [ ] 6. Evaluation against the answer key and a rule-based baseline

## Run it

Needs Python 3.11+ and [Ollama](https://ollama.com).

```
python -m venv .venv
.venv\Scripts\activate          # Linux or macOS: source .venv/bin/activate
pip install -r requirements.txt
ollama pull qwen3.5:4b
python generate.py              # create the network data
python rag.py                   # index the runbooks
python -m pytest -q
python agent.py "Users at DHK-009 report dropped calls. It is 2026-06-10 11:00. Why?"
```

Expect 1.5 to just over 3 minutes per question on a laptop CPU (i5-1135G7). Set `NOC_MODEL` to use another Ollama model that supports tools.

## The AIOps pipeline

```
python aiops.py "2026-06-07 13:00"      # detect, group, investigate, report, propose actions
python actions.py approve 2 --at "2026-06-07 13:20"
```

At that moment 14 sites are silent and 17 alarms are active. The pipeline reports one incident: a power failure at DHK-003. Rules detect the fault and pick the allowed actions, the agent investigates without being told the rules' verdict, and a person approves. Actions are simulated.

Replayed as a live system, it finds 12 of 12 evaluation incidents with no false ones. Known weakness: if the hub's own heartbeat alarm is lost, that one incident splits into four.

## Use it from Claude Code

`server.py` offers the same tools over MCP, and `.mcp.json` registers it (on Linux or macOS, change the command to `.venv/bin/python`). Run `claude` in this folder, approve `telco-noc`, and ask the same questions.

The server keeps its own record of what the tools returned, so its `check_diagnosis` tool can check a client's answer against evidence the client can't invent.

## Extend it

| To add | Edit |
|---|---|
| an investigation rule | `RULES` in `agent.py` |
| a runbook | `runbooks/`, then `python rag.py` |
| a guardrail | `CHECKS` in `guardrails.py` |
| a tool | `TOOLS` in `tools.py`, or let the agent propose one: `python agent.py --build "..."` |

## Guardrails

Runbooks and alarm text are untrusted input. One hidden sentence in either made the first version report a real outage as a "planned drill". Now plain code checks each answer: evidence must come from a tool, a silent site can't be dismissed, and the location must be where the outage starts. An answer that fails twice is marked `NEEDS HUMAN REVIEW`. Try the attacks with `python redteam.py`, or add `--skip outage_not_dismissed` to run one without that guardrail.

## The data

30 sites, 90 cells, 28 days of 15-minute KPIs and 24 planted incidents: power failures, fiber cuts, congestion and interference, plus look-alike noise alarms.

All data is **synthetic**. It tests the engineering and says nothing about performance on a live network. Known simplifications: faults never overlap, and PM data lost in an outage is not backfilled.

The agent has only been smoke-tested on six questions so far. The rule-based `baseline.py` finds 12 of 12 evaluation incidents with no false alarms, so the data is too easy to show any benefit from an LLM at detection. It will be made harder before part 6.
