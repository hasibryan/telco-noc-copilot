# Part 5: AIOps, from alarms to an approved action

Until now somebody had to ask a question. AIOps starts from the data: it notices the fault, groups the alarms, explains the cause and offers an action.

```
alarms, KPIs -> detect -> correlate -> investigate -> report -> propose -> PERSON -> act
                \---- detect.py ---/   \------- aiops.py -------/ \--- actions.py ----/
                      rules             agent (LLM) + rules          rules + person
```

| Question | Who answers |
|---|---|
| Is there a fault? Where? What type? | rules |
| Why, with what evidence? | the agent, checked by the guardrails |
| What may be done? | a fixed list in code |
| Do it? | a person |

The model has no say in detection or action. It is the slowest and least predictable part, so the pipeline still works without it.

## 1. Run it

```
python detect.py "2026-06-07 13:00"            # what is wrong right now
python aiops.py "2026-06-07 13:00"             # full pipeline, about 2 to 3 minutes per incident here
python aiops.py "2026-06-07 13:00" --no-llm    # rules only, about a second
python actions.py                              # what is waiting for approval
python actions.py approve 2 --at "2026-06-07 13:20"
```

Reports go to `data/reports/`. The time is the replay clock. A live system would run this every minute with the real time.

## 2. Detection as a live system

`baseline.py` sees the whole month at once. `detect(now)` sees only what was known at `now`, which adds three problems:

- **Is it over yet?** Only alarms still active count, and a KPI run must reach the present.
- **Is the period complete?** The 12:45 KPI period is only usable from 13:00.
- **Is it the same incident as a minute ago?** Its ID is the root plus the start time (`DHK-003@2026-06-07T11:29`), so repeated runs on an open incident do not open it again. On the harder data of part 6 a noisy fault can still close for a moment and reopen under a new ID.

**How long to wait before raising a cell fault** is a trade between speed and false alarms:

| Abnormal periods in a row | Found after (median, congestion) | False incidents |
|---|---|---|
| 1 | 10 min | 0 |
| 2 | 25 min | 0 |
| 4 (used) | 55 min | 0 |
| 8 | 115 min | 0 |

This data can't settle it: there are no short KPI spikes, so even 1 looks perfect. I chose 4 because real KPIs do have them. **When a test can't tell your options apart, the test is too easy.** With the spikes of [part 6](06-evaluation.md), 1 and 2 give 27 and 17 false incidents, and 4 gives none.

## 3. Correlation: 17 alarms, one incident

A hub fails and 14 sites go silent. The operator needs one line, not 17.

The rule is topological: from each silent site, climb towards the core and take the last silent site found on the way. Sites with the same top belong together, along with their parents' link alarms. If two sites went silent more than 15 minutes apart, they are separate faults, even on the same branch.

### The bug that only a replay finds

The first version passed on a settled outage and failed in the middle of one. At 11:30 it opened two extra "fiber cuts":

| Problem | Fix |
|---|---|
| Alarms arrive out of order. A site behind the hub alarmed before the site in between | climb past sites that have not alarmed yet |
| The top site itself may alarm late | wait 5 minutes for the storm to settle (a hold-down timer) |
| Sites recover one by one. The last ones look like a new fault | keep sites grouped for 35 minutes after they clear |

So test the transitions, not only the steady state. `replay()` also steps through every minute in which a site goes silent or comes back.

## 4. Results

| | History half | Evaluation half |
|---|---|---|
| Incidents found | 12 of 12 | 12 of 12 |
| False incidents | 0 | 0 |
| Alarms in the period | 154 | 133 |
| Outage found after (median) | 6 to 21 min | 18 to 19 min |
| Cell fault found after (median) | 53 to 55 min | 46 to 54 min |

The bugs above were fixed on the history half. The evaluation half was run once. Outage times look slow because the replay mostly steps every 15 minutes. A live system running each minute would need about 5 to 10.

This is synthetic data with clean faults. It shows the pipeline works, not how it would do on a real network.

## 5. The agent as a second opinion

The agent is asked only about the symptom: "Site DHK-003 is silent. It is 2026-06-07 13:00. Why?". If the question contained the rules' verdict, a model would tend to agree with it, and its agreement would mean nothing.

The report then says `agrees with the rules` or `DISAGREES` with the reason. A disagreement is a **warning, not a stop**: a generator must not wait for a language model.

Live runs with the local 4B model, one incident of each type:

| Incident | Agent | Time |
|---|---|---|
| DHK-003 power failure | agrees | 115 s |
| DHK-021 fiber cut | agrees | 174 s |
| DHK-009-3 interference | agrees | 141 s |
| DHK-020-2 congestion | agrees | 162 s |

Four runs on incidents used throughout development are a smoke test. [Part 6](06-evaluation.md) measures it properly.

**Agreement is weaker than it looks.** Both read the same alarms, so when an alarm is lost, both can be wrong together.

## 6. Actions and approval

In part 3b the `Next step` line was unchecked, so a poisoned runbook could suggest something harmful. That is now closed:

- **The agent's `Next step` is left out of the report.**
- **`CATALOG` lists every action that exists**, each tied to one fault type. The target is the incident's root. A model can't add, choose or word an action.
- **All actions are requests to people.** None changes the network, and "executing" is simulated: it writes to a log.

Approval has its own ways to go wrong:

| Risk | Guard |
|---|---|
| The fault ended while the action waited | approval runs detection again. If the incident is closed, the action expires |
| Approved twice, two teams sent | only a pending action can be approved |
| Every run proposes it again | same incident and action, same number |
| Someone edits the log to add an action | checked against `CATALOG` and the live incident at approval |
| "Who approved this?" | an append-only log with name and time |

The log is a list of events, and the state is computed by replaying it. That is **event sourcing**, and it gives you the audit trail for free. It is still a plain file: someone with access could delete lines. Production needs a database with restricted writes and real user accounts.

**Approval fatigue** is the human weak point. People who see 50 requests a day approve without reading. Keep the list short, group alarms first, and show the evidence next to the button.

## 7. Breaking it

One lost alarm, at 13:00 in the DHK-003 power failure, with the code as it was when this part was finished:

| Lost alarm | Result |
|---|---|
| HEARTBEAT_LOST at DHK-007 (a hub in the middle) | still one incident, right cause |
| BATTERY_LOW at DHK-003 | one incident, **wrong cause**: fiber cut |
| HEARTBEAT_LOST at DHK-003 (the root) | **four incidents**, all "fiber cut" |

The last one would offer four splicing jobs for a power failure. The fix is a second source: DHK-003 also stops sending KPIs, and missing data does not depend on an alarm. [Part 6](06-evaluation.md) adds it, and all three cases now give one incident with the right cause.

Other limits:

- Two faults on one branch within 15 minutes are merged into one.
- The PRB limit is the same for every cell. (So was the interference limit, until part 6.)
- Only four fault types are known. Anything else is not detected at all.

## Vocabulary

- **Event correlation:** grouping alarms that share a cause. **Alarm compression:** how many alarms per incident.
- **MTTD / MTTR:** mean time to detect / to repair. This pipeline improves the first and speeds up diagnosis in the second.
- **Hold-down timer:** a wait before acting, so that a burst can settle.
- **Human in the loop:** a person must approve. **On the loop:** the system acts, a person can stop it. **Closed loop:** no person.
- **Idempotent:** doing it twice has the same effect as doing it once.
- **Shadow mode:** the system runs next to the operators and only its suggestions are compared. This is how you would introduce it.

## Interview questions this part answers

- **Where does the LLM belong in AIOps?** Explaining and summarising. Detection and permission to act stay in code, because they must be predictable, fast and testable.
- **How do you group alarms?** By topology and time. Then test it while the storm is still arriving.
- **How do you make agent actions safe?** A fixed list, chosen by code, approved by a person, checked again at the moment of approval.
- **Your agent agrees with your rules 100% of the time. Is that good?** Not proof of anything if both read the same data.
