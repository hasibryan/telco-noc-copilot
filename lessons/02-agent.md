# Part 2: an agent from scratch

```
python agent.py "DHK-014 is down at 2026-06-07 13:00. Why?"
```

## The loop is the agent

Everything in `agent.py` serves these lines, simplified here:

```python
messages = [system, question]
while True:
    reply = chat(messages, tool_schemas)
    messages.append(reply)
    if not reply.tool_calls:
        return reply.content              # no tool wanted: this is the answer
    for call in reply.tool_calls:
        messages.append(run_tool(call))   # our code runs it, not the model
```

Frameworks such as LangGraph add state, retries and branching around the same loop.

Three facts explain most agent behaviour:

1. **The model is stateless.** It remembers nothing between calls. `messages` is its whole memory, resent every time.
2. **The model only produces text.** A "tool call" is JSON naming a function and its arguments. Our code decides whether to run it, so this is where security lives.
3. **The model chooses the path.** Nothing in the code says "check topology, then alarms". That is the difference between an agent and a script.

## How the model learns about the tools

`schema()` turns a Python function into JSON: name, docstring, parameters. **The docstring is therefore part of the prompt.** `get_path` says "An outage starts at the silent site closest to the core", which steers the model as much as the system prompt does.

## A real run

Question: *DHK-014 is down at 2026-06-07 13:00. Why?*

| Step | Model asked for | It learned |
|---|---|---|
| 1 | `get_path(DHK-014)` | DHK-014, DHK-007 and DHK-003 are all silent; DHK-003 is closest to the core |
| 2 | `get_alarms(DHK-003)` | MAINS_FAIL 08:19, BATTERY_LOW 10:58, link down 11:28 |
| 3 | `get_kpis(DHK-003)` | no data from any cell |
| 4 | no tool | "Mains power failure at DHK-003 caused battery backup to deplete" |

It was asked about one site and found the cause two hops away. That took 104 seconds, including loading the model.

## Design choices

**Tools return digests.** On the development laptop (i5-1135G7, no GPU) the model reads about 43 tokens per second and writes about 7. `get_kpis` returns "UL interference -99.9 (usual -113.7)" per cell instead of hundreds of numbers. Python does the arithmetic, the model does the reasoning.

**Errors go back to the model.** A wrong site name returns "Error: unknown site 'DHK-999'. Use a name like DHK-014." The model can read that and try again. A crash would end the investigation.

**The loop always ends.** There is a limit of 8 steps, and an identical repeated call gets a warning instead of a rerun. After the limit, the model is asked once more with no tools, so it must answer.

**Tools are read-only.** The database is opened with `mode=ro`. A prompt saying "never delete" is a request; a read-only connection is a guarantee.

**The loop is tested without an LLM.** `chat` is a parameter, so `test_agent.py` passes in a scripted fake. The tests take under a second and never vary.

## First results

Five hand-picked questions on history incidents. This is a smoke test, not an evaluation:

| Case | Location | Cause |
|---|---|---|
| Power failure at a hub, asked about a far site | right | right |
| Congestion | right | right |
| Interference | right | right |
| Healthy site | - | right: "No fault detected" |
| Fiber cut | right | **incomplete** |

For the fiber cut it answered "the ETH_LINK_DOWN alarm caused the loss of connectivity". That repeats the symptom. The model saw the right evidence but not our rule that a dead link with no battery alarm means a fiber cut. That rule is in runbook RB-02, which the agent can't read yet. **Part 3, RAG, addresses this.**

## Known limits

Both were fixed in [part 3b](03b-hardening.md):

- The agent had no clock. In the run above it asked for alarms up to 14:00 when "now" was 13:00.
- A conversation that outgrows `num_ctx` (8192 tokens here) makes Ollama return HTTP 400, which crashed the agent.

## Interview questions this part answers

- **What is an agent?** A model choosing tool calls in a loop until it can answer.
- **How do you stop it from doing damage?** Limit what the tools can do. Don't rely on the prompt.
- **How do you test something non-deterministic?** Test the loop with a fake model, and measure the real model separately on labelled cases.
