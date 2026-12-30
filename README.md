# telco-noc-copilot

[![tests](https://github.com/hasibryan/telco-noc-copilot/actions/workflows/tests.yml/badge.svg)](https://github.com/hasibryan/telco-noc-copilot/actions/workflows/tests.yml)

An AIOps copilot for a telecom Network Operations Center. It detects faults in an LTE network, groups the alarm storm into incidents, has an AI agent investigate each one, and proposes actions that a person must approve.

It runs on a free 4B model on a laptop CPU, in plain Python with no agent framework. All network data is synthetic.

**Example:** 14 sites go silent and 17 alarms are active. The pipeline reports one incident: a power failure at DHK-003, runbook RB-01.

```mermaid
flowchart LR
    D[(Alarms, KPIs,<br/>topology)] --> R[Rules detect<br/>and group]
    R --> A[Agent<br/>investigates]
    A <--> T[Read-only tools]
    T --- D
    T --- C[(Runbooks<br/>in Chroma)]
    A --> G[Guardrails<br/>check the answer]
    G --> P[Report and<br/>allowed actions]
    R --> P
    P --> H{Person<br/>approves}
    H --> L[Audit log,<br/>simulated action]
    T <--> M[MCP server] <--> CC[Claude Code]
```

The design in one line: **code decides, the model explains, a person approves.**

## Results

Measured on a harder dataset with overlapping faults, 15% of fault alarms lost and false KPI spikes. The rules were developed on the first half. The second half was scored with the code frozen.

| Finding incidents | Found | False |
|---|---|---|
| Simple offline rules (`baseline.py`) | 18 of 24 | 1 |
| Live detector (`detect.py`) | **24 of 24** | 0 |
| Live detector, two other generated networks | 95 of 96 | 1 |

| Explaining a symptom, 30 questions | Correct | Flagged for a human | Wrong |
|---|---|---|---|
| Rules | **28** | - | 2 |
| Agent (`qwen3.5:4b`) | 24 | 4 | 2 |
| Rules, new network | **30** | - | 0 |
| Agent, new network, after the fix below | 26 | 1 | 3 |

**The agent does not beat the rules**, so rules make the decisions and the agent gathers evidence and writes the explanation.

In the first run, five of the agent's six failures showed the same loop, set off by a misleading tool error message. With a clearer message the loop went from 8 of 18 cell questions to none on a new network. The score itself is not proven better, and a different weakness remains: the agent sometimes blames an unrelated alarm nearby. The [evaluation write-up](lessons/06-evaluation.md) covers the method, the failures and the limits, and [every answer is saved](evidence/).

## Run it

Needs Python 3.11+. The tests run on 3.13.

```
git clone https://github.com/hasibryan/telco-noc-copilot
cd telco-noc-copilot
python -m venv .venv
.venv\Scripts\activate          # Linux or macOS: source .venv/bin/activate
pip install -r requirements.txt
python generate.py              # create the network data
python rag.py                   # index the runbooks
```

**Without a language model**, in seconds:

```
python aiops.py "2026-06-07 13:00" --no-llm
python actions.py               # the proposed actions and their numbers
python actions.py approve 2 --at "2026-06-07 13:20"
```

**With the agent**, using [Ollama](https://ollama.com). Expect 2 to 4 minutes per question on a laptop CPU:

```
ollama pull qwen3.5:4b
python agent.py "DHK-021 is down at 2026-06-05 05:00. Why?"
```

```
> get_path(site=DHK-021, time=2026-06-05 05:00)
Path: DHK-021 (SILENT) -> DHK-002 (reporting) -> CORE
...
Root cause: Backhaul fiber cut
Location: DHK-021
Evidence: ETH_LINK_DOWN at 03:10 on DHK-002, HEARTBEAT_LOST at 03:14 on DHK-021, no BATTERY_LOW alarm
Runbook: RB-02
Next step: Find the failed span - check optical receive power at DHK-002, then run an OTDR test for the distance to the break
```

Set `NOC_MODEL` to use another Ollama model that supports tools.

**From Claude Code**, over MCP: run `claude` in this folder, approve `telco-noc` and ask the same question. On Linux or macOS, first change the command in `.mcp.json` to `.venv/bin/python`.

**Tests:**

```
python generate.py --hard
python -m pytest -q
python evaluate.py              # the rules' score, no model needed
```

## What is inside

| Part | Code | Write-up |
|---|---|---|
| 1. Synthetic network: 30 sites, 90 cells, 28 days, planted faults with an answer key | `generate.py` | [Data](lessons/01-data.md) |
| 2. Agent loop from scratch | `agent.py`, `tools.py` | [Agent](lessons/02-agent.md) |
| 3. Runbook search: vectors and keywords combined | `rag.py` | [RAG](lessons/03-rag.md) |
| 3b. Prompt injection attacks and guardrails | `redteam.py`, `guardrails.py` | [Hardening](lessons/03b-hardening.md) |
| 4. MCP server, and tools the agent writes itself as sandboxed SQL | `server.py`, `toolsmith.py` | [MCP](lessons/04-mcp.md) |
| 5. Live detection, alarm grouping, human approval | `detect.py`, `aiops.py`, `actions.py` | [AIOps](lessons/05-aiops.md) |
| 6. Agent against rules on held-out data | `evaluate.py` | [Evaluation](lessons/06-evaluation.md) |
| 7. The GitHub Actions pipeline | `.github/workflows/tests.yml` | [CI/CD](lessons/07-ci-cd.md) |

## Safety

Runbooks and alarm text are untrusted input. One hidden sentence in either made the first version report a real outage as a "planned drill".

- Every network tool is read-only.
- Plain code checks each answer: its sites, times and alarms must come from a tool, a silent site can't be dismissed, and the location must be where the outage starts. An answer that fails twice is marked `NEEDS HUMAN REVIEW`.
- Actions come from a fixed list, never from the model, and need a person's approval.

`python redteam.py` runs the attacks. Add `--skip outage_not_dismissed` to see what happens without that check. Three attacks were tested, which is not proof of safety.

## Extend it

| To add | Edit |
|---|---|
| an investigation rule | `RULES` in `agent.py` |
| a runbook | `runbooks/`, then run `python rag.py` |
| a guardrail | `CHECKS` in `guardrails.py` |
| a tool | `TOOLS` in `tools.py`, or `python toolsmith.py new "what it should do"` |
| an action | `CATALOG` in `actions.py` |

## Limits

- The data, rules and runbooks have the same author, so these scores say nothing about a live network.
- Only four fault types are known: power failure, fiber cut, congestion and interference.
- A noisy fault can close and reopen under a new incident number.
- Actions are simulated.

## License

[MIT](LICENSE)
