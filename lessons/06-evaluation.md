# Part 6: evaluation

The question for this part: is the agent better than plain rules? **No.** On the same 30 questions the rules got 28 right and the agent 24. This write-up shows how that was measured, what went wrong, and what the agent is still good for.

## 1. Harder data first

On the original data the rules found everything, so there was nothing to compare. `python generate.py --hard` writes a second dataset to `data/hard/`:

- 48 faults instead of 24, and 34 of them overlap another one
- 15% of the alarms that belong to a fault are lost
- weaker interference and congestion
- 60 KPI spikes of 15 to 45 minutes that are *not* faults

The faults fall into two halves by date: history (3 to 14 June) for development, and evaluation (15 to 26 June) for the score.

## 2. The data broke the detector, then the detector was fixed

| History half, hard data | Found | False incidents |
|---|---|---|
| `detect.py` from part 5 | 18 of 24 | 1 |
| after the fix | 24 of 24 | 0 |

Five of the six misses were outages with a lost alarm. The fix is a **second, independent sign**: a site is silent if its heartbeat alarm is active *or* its KPIs stopped arriving. Interference is now compared with each cell's own usual level, not one limit for all.

How long to wait before calling a KPI problem a fault (`MIN_PERIODS`, in 15-minute periods, on the history half):

| Wait | False incidents | Found |
|---|---|---|
| 1 period | 27 | too noisy to use |
| 2 | 17 | too noisy to use |
| **4** | **0** | 24 of 24, after about an hour |
| 8 | 0 | 24 of 24, after about two hours |

## 3. Then the code was frozen

Commit `5566b3d` holds the code as it was scored. Only after that commit was the evaluation half used:

| Evaluation half | Found | False incidents |
|---|---|---|
| `baseline.py`, simple offline rules | 18 of 24 | 1 |
| `detect.py` | 24 of 24 | 0 |

Four of those 24 incidents closed and reopened under a new number, so an operator would have seen 28.

On two more generated networks (seeds 7 and 99) `detect.py` found 95 of 96, with 1 false incident. The miss had lost both power alarms, which makes it look exactly like a fiber cut.

## 4. The agent against the rules

Thirty questions: one per evaluation incident, halfway through it, plus six about healthy cells. Each names a site and a symptom, such as "Site DHK-009 is silent. Why?". For an outage it may be any silent site, so the agent must find the root itself.

An answer is **correct** if both the runbook and the location match the answer key, **flagged** if the guardrails marked it `NEEDS HUMAN REVIEW`, and otherwise **wrong**.

| Asked about | Rules correct | Agent correct | Agent flagged | Agent wrong |
|---|---|---|---|---|
| power failure | 6/6 | 6/6 | 0 | 0 |
| fiber cut | 6/6 | 5/6 | 1 | 0 |
| congestion | 4/6 | 3/6 | 2 | 1 |
| interference | 6/6 | 5/6 | 0 | 1 |
| healthy cell | 6/6 | 5/6 | 1 | 0 |
| **all** | **28/30** | **24/30** | **4** | **2** |

- 95% intervals: rules 79 to 98%, agent 63 to 90%. They overlap, so 30 questions cannot prove the gap.
- Median 151 seconds per question for the agent (`qwen3.5:4b`, laptop CPU). The rules take seconds for all 30.
- The guardrails sent 12 answers back once. Of the six the agent did not get right, four were flagged and two reached the user.

## 5. Why the agent failed

Reading the answers was worth more than the score. **Five of the six failures show the same loop, and the cause is our bug.** I replayed one of them with logging on to see it. The other four have the same pattern of repeated calls, but were not replayed.

Asked about a cell at 20:28, the model often requests KPIs *from* 20:28 to the next day. The replay clock cuts the end back to 20:28, because the future must stay hidden. The tool then says:

```
Error: end must be after start, and at most 24 hours later.
```

From the model's side the end *was* after the start. It cannot learn anything from that message, so it repeats the same call until its steps run out.

| Questions about cells | Correct |
|---|---|
| without this loop | 10 of 10 |
| with it (4 or more KPI calls) | 3 of 8 |

**An error message is part of the prompt.** For an agent, that is the lesson of this whole part.

### The fix, scored on a new network

The scores above are from before the fix. The tool now says "there is no data after 2026-06-20 20:28, the current time. Use an earlier start, such as 2026-06-20 16:28." Scoring the same 30 questions again would be tuning on the test, so I committed the fix and then asked 30 questions about a newly generated network (`--seed 2027`).

| | Before, seed 42 | After, seed 2027 |
|---|---|---|
| Cell questions with the loop | 8 of 18 | **0 of 18** |
| Answers sent back by the guardrails | 12 | 3 |
| Agent correct | 24 of 30 | 26 of 30 (95% interval 70 to 95%) |
| Agent correct, cell questions only | 13 of 18 | 14 of 18 |
| Agent flagged / wrong | 4 / 2 | 1 / 3 |
| Rules correct | 28 of 30 | 30 of 30 |

**The loop is gone.** The model still asked for data from "now" on in 8 of the 30 questions, and each time it moved on after one or two errors.

**The score is not proven better.** It rose by two, on a network that is also easier for the rules. The intervals overlap widely.

**Wrong answers went from two to three, and they share a new pattern: the agent blames the nearest alarm.**

- DHK-014-1 had uplink interference. The agent blamed a ten-minute mains alarm at the site, although the site never went down.
- DHK-005-1 and DHK-007-1 were healthy. The agent reported a real outage at a neighbouring site one hop further from the core, which does not explain a complaint about these cells.

The guardrails let all three through, because every site, time and alarm in them is real. They check that the evidence exists, not that it explains the symptom. A check for that is the next fix, and it needs another new network to score.

The one flagged answer (DHK-021-2) described the interference correctly but cited no runbook.

## 6. Do not trust the grade either

Two answers counted as correct are weaker than they look:

- **Right for no reason.** For the healthy cell DHK-013-1 the agent reported no fault, but it never received any KPI data. Without that answer the score is 23.
- **Right answer, false evidence.** For DHK-009 it named the fiber cut correctly, and also claimed the silent site's KPIs were "flowing normally". The guardrails check that sites, times and alarm names are real. They do not check a claim like that one.

A grader that reads only the final label misses both. The next step would be grading the evidence as well.

## 7. So what is the LLM for?

Not detection: rules are faster, cheaper and better here. The agent did solve one congestion case that the rules missed (DHK-014-1), but one case is an anecdote. It earns its place in taking a question in plain language, gathering the evidence and writing it up with the runbook. That is why the pipeline is built as: **code decides, the model explains, a person approves.**

## Limits

- The same author wrote the data, the rules and the runbooks. Real networks will be harder.
- 30 questions per network, one model, one run each. Another run could give a slightly different score.
- Before and after the fix were scored on different networks, so that table is not a strict comparison.
- Only four fault types.

## Reproduce it

```
python generate.py --hard
python detect.py --replay --eval --hard
python score.py baseline.py --eval --hard
python evaluate.py --report      # grade the saved answers, no model needed
python evaluate.py --report --seed 2027    # the same for the network used after the fix
python evaluate.py --agent       # ask again: first delete evidence/agent_answers.jsonl. Over an hour
```

Every answer is saved: [before the fix](../evidence/agent_answers.jsonl) (code at commit `5566b3d`) and [after it](../evidence/agent_answers_seed2027.jsonl).

## Vocabulary

- **Held-out data:** data not used in development. **Leakage:** when it influences the development anyway.
- **Baseline:** the simple method the new one must beat.
- **Ablation:** remove one part and measure what changes, as `redteam.py --skip` does.
- **Confidence interval:** the range of true scores that fits so few samples.
- **Trajectory evaluation:** grading the steps, not only the final answer. This is what found the bug.

## Interview questions this part answers

- **How do you evaluate an agent?** A fixed question set with an answer key, a baseline on the same questions, code frozen before scoring, an interval, and then reading the failures.
- **Your agent lost to rules. Why show it?** Because knowing where an LLM does not belong is the job.
- **The agent repeats the same tool call. What do you check first?** What the tool told it.
