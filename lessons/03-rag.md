# Part 3: RAG with Chroma

```
python rag.py                                   # build the index
python rag.py "link down but no battery alarm"  # try a search
python eval_rag.py                              # measure search quality
```

## The problem

In part 2 the agent saw all the evidence of a fiber cut and answered "the ETH_LINK_DOWN alarm caused the outage". It lacked one rule: a dead link with no battery alarm beforehand means a fiber cut. That rule is in runbook RB-02.

**RAG** (retrieval-augmented generation) means: search your documents, put the best matches into the conversation, and let the model answer from them. The model isn't retrained. To change what it knows, edit a text file and sync the index.

## How Chroma works

An **embedding** turns text into a list of numbers, 384 of them with this model, so that texts with similar meaning get similar numbers. A **vector database** stores them and finds the closest ones.

```python
import chromadb

client = chromadb.PersistentClient("data/chroma")            # a folder, no server
runbooks = client.create_collection(
    "runbooks", configuration={"hnsw": {"space": "cosine"}})  # how to measure closeness
runbooks.add(ids=["RB-02"], documents=["Backhaul fiber cut ..."],
             metadatas=[{"runbook": "RB-02"}])                # Chroma embeds the text
runbooks.query(query_texts=["cable broken"], n_results=2)     # Chroma embeds this too
```

| Term | Meaning |
|---|---|
| Client | the connection. `PersistentClient` keeps data on disk, `EphemeralClient` in memory for tests |
| Collection | like a table: texts, their vectors and metadata |
| Distance | 0 means same direction. Smaller is closer |
| Embedding model | Chroma's default is `all-MiniLM-L6-v2`, small and fine on a CPU. It reads at most 256 tokens and ignores the rest |

Always use the same embedding model for indexing and searching. Vectors from two models can't be compared.

## Measure before you trust

`eval_rag.py` has 30 questions with a known right runbook. The first 18 were written before anything ran. The other 12 were added before hybrid search was tried.

| Method | Right one first | Right one in top 2 |
|---|---|---|
| Keywords | 19 / 30 | 27 / 30 |
| Vectors, whole runbooks | 22 / 30 | 28 / 30 |
| Vectors, split by section | 21 / 30 | 25 / 30 |
| **Hybrid** (keywords + vectors) | **24 / 30** | 28 / 30 |

What this shows:

**Vectors were not automatically better.** On the first 18 questions, plain keywords won. Alarm names such as `ETH_LINK_DOWN` are exact strings, which keywords match perfectly. Vectors won when the wording differed: "equipment too hot" shares no useful word with the high-temperature runbook.

**Hybrid combines both.** It merges the two rankings by position, a method called reciprocal rank fusion. It is best at placing the right runbook first, but ties with vectors on top 2. With 30 questions, a gap of one or two is not proof.

**Splitting made it worse.** Most tutorials cut documents into chunks. Ours have 135 to 200 tokens, so they fit whole, and cutting them separates symptoms from context. Chunk long documents, and measure whether it helps.

**Vectors are weak at "no".** The query "link down but **no** battery alarm" ranks the *power failure* runbook first, because it is about batteries. So the agent gets the top two and must compare them with its evidence. Search finds candidates; the model decides.

**There is no clean cut-off.** The closest distance was 0.34 to 0.81 for real questions and 0.79 to 0.95 for unrelated ones. They overlap, so a fixed limit would drop some good matches. The prompt tells the model that perhaps neither runbook fits.

## How it plugs into the agent

`search_runbooks` is one more tool. The loop didn't change: the agent decides when to search and writes its own query from the evidence. This is often called *agentic RAG*. Classic RAG always searches first, using the user's words. "DHK-021 is down" would be a poor query, while the agent searched for "link down, no battery alarm, heartbeat lost".

## Before and after

| | Fiber cut at DHK-021 |
|---|---|
| Part 2 | "The ETH_LINK_DOWN alarm on DHK-002 caused the loss of connectivity" |
| Part 3 | "Backhaul fiber cut", RB-02, "check optical receive power at DHK-002, then run an OTDR test" |

The model also explained why it rejected RB-01: no BATTERY_LOW before the link dropped.

All six questions tried got the right cause, location and runbook: two fiber cuts, one each of power failure, congestion and interference, and a healthy site where it correctly chose no runbook. All come from the history half, and five were used while building, so this is still a smoke test. The real evaluation is [part 6](06-evaluation.md).

Two things seen in the traces:

- **It recovered from its own mistake.** For DHK-029 it asked for a window that starts and ends at 14:00, got our error text back, and retried with a valid window.
- **It still slips on numbers.** In the interference case it wrote that PRB of 33.4% is "below usual (33.4% vs 32.4%)". The conclusion was right, the comparison wasn't. Tools should state "above" or "below" themselves, so that the model doesn't have to compare.

The cost is time: 92 to 186 seconds per question, against 79 to 104 before, because the model reads about 400 more tokens and makes one more call.

## Choices we made

- **Past tickets are not indexed.** All 12 come from four text templates, so they add nothing that the runbooks don't say. With real tickets this would be the most valuable source, filtered by date so that the agent can't read the future.
- **The index is synced, not rebuilt.** `python rag.py` embeds only changed files and deletes vectors whose file is gone. The first version rebuilt everything, which left dead folders on disk; see [part 3b](03b-hardening.md).
- **`tokenizers` is pinned below 1.0.** Version 1.0 removed a method that Chroma 1.5.9 still calls.

## Interview questions this part answers

- **RAG or fine-tuning?** RAG for facts that change and need a source. Fine-tuning for style or format.
- **How do you know your RAG works?** Measure the search on its own, with labelled questions, before judging the answers.
- **When do vectors fail?** Exact codes and negation. Hybrid search helps with the first; letting the model compare several results helps with the second.
