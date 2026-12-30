# Part 1: data with an answer key

```
python generate.py                  # writes data/
python score.py baseline.py --eval  # rule-based result: 12/12
```

30 LTE sites, 90 cells, 28 days of 15-minute PM data, 24 planted incidents:

| Fault | Alarms | KPIs |
|---|---|---|
| Power failure | MAINS_FAIL, BATTERY_LOW, then link and heartbeat loss | rows missing |
| Fiber cut | ETH_LINK_DOWN on the **parent**, HEARTBEAT_LOST on everything behind it | rows missing |
| Congestion | none | PRB near 100%, throughput collapses |
| Interference | none | UL interference +12 to 20 dB, drops up, PRB normal |

## Four design decisions

**1. The answer key lives outside the database.** The agent can never reach `ground_truth.json`. If a tool can read the labels, the score measures reading, not diagnosis. This is *leakage*.

**2. The split is by time.** Incidents in the first 14 days have resolved tickets; later ones have none. The agent may learn from the past but is scored on the future, as in a real NOC.

**3. The noise includes look-alikes.** Of 61 MAINS_FAIL alarms, only 6 lead to an outage. Most link alarms are flaps. Without decoys, an agent that shouts "power failure" at every mains alarm would look good.

**4. A fixed seed.** Same seed, same data. When a score changes, the prompt or model changed, not the data.

## Three lessons that shape the agent

**An alarm storm is one fact.** On 2026-06-07, 14 sites go silent within minutes because DHK-003, a hub, lost power. Heartbeat order says nothing about cause, since polling delay is random. Topology does: the root is the silent site closest to the core. So the agent's tool returns that conclusion, not 14 alarm rows.

**Averages hide outages.** During that outage the network's average RRC success is 99.58%, against 99.56% a week later. Down cells send no rows and `AVG` ignores what isn't there. Only the number of reporting cells, 48 of 90, shows the problem. So the KPI tool always reports how much data it had.

**Rules already win at detection.** `baseline.py` finds 12 of 12 with no false alarms, because the same author wrote the faults and the rules, and faults never overlap. An LLM can't beat that, so rules will detect while the LLM investigates and explains. [Part 6](06-evaluation.md) uses harder data: `python generate.py --hard`.
