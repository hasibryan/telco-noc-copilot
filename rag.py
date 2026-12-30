"""Runbook search: Chroma vectors combined with keywords.

    python rag.py                                   # sync the index, after editing runbooks/
    python rag.py "link down but no battery alarm"  # try a search

Vectors come from Chroma's default model, all-MiniLM-L6-v2, on the CPU.
"""
import hashlib
import math
import re
import sys
from collections import Counter
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).parent
STORE = ROOT / "data" / "chroma"
COLLECTION = "runbooks"
MODEL = "all-MiniLM-L6-v2"  # part of each hash, so changing the model re-embeds everything


def runbooks():
    """{'RB-01': full text, ...}"""
    return {p.name[:5]: p.read_text(encoding="utf-8") for p in sorted((ROOT / "runbooks").glob("RB-*.md"))}


@lru_cache(maxsize=1)
def _embedder():
    from chromadb.utils.embedding_functions import ONNXMiniLM_L6_V2
    return ONNXMiniLM_L6_V2()


def embed(texts):
    """Chroma's own default loads the model again on every call. Keeping one instance gives
    the same vectors about four times faster."""
    return _embedder()(texts)


def pending(collection, split=lambda text: [text]):
    """What the index lacks compared with the files: ({id: (runbook, text, hash)}, [stale ids])."""
    wanted = {}
    for rb, text in runbooks().items():
        for i, piece in enumerate(split(text)):
            wanted[f"{rb}-{i}"] = (rb, piece, hashlib.sha256(f"{MODEL}\n{piece}".encode()).hexdigest())
    have = collection.get(include=["metadatas"])
    hashes = {id_: (meta or {}).get("hash") for id_, meta in zip(have["ids"], have["metadatas"])}
    changed = {id_: item for id_, item in wanted.items() if hashes.get(id_) != item[2]}
    return changed, [id_ for id_ in hashes if id_ not in wanted]


def sync(client, name=COLLECTION, split=lambda text: [text]):
    """Make the index match the files: embed what is new or changed, delete what is gone.
    Runbooks are short enough to index whole; pass split to cut them into pieces."""
    collection = client.get_or_create_collection(name, configuration={"hnsw": {"space": "cosine"}})
    changed, stale = pending(collection, split)
    if changed:
        rbs, texts, hashes = zip(*changed.values())
        collection.upsert(ids=list(changed), documents=list(texts), embeddings=embed(list(texts)),
                          metadatas=[{"runbook": rb, "hash": h} for rb, h in zip(rbs, hashes)])
    if stale:
        collection.delete(ids=stale)
    return collection, len(changed), len(stale)


def vector_rank(collection, query):
    """Runbooks from best to worst as [(id, distance)], scored by their closest piece."""
    # ponytail: fetches every vector, fine for tens of runbooks. Use a fixed n_results beyond that.
    hits = collection.query(query_embeddings=embed([query]), n_results=collection.count())
    best = {}
    for meta, distance in zip(hits["metadatas"][0], hits["distances"][0]):
        best.setdefault(meta["runbook"], distance)  # hits arrive closest first
    return list(best.items())


def keyword_rank(query):
    """Plain word matching, with rare words counting more (TF-IDF style)."""
    def words(text):
        return set(re.findall(r"[a-z0-9_]+", text.lower()))

    docs = {rb: words(text) for rb, text in runbooks().items()}
    seen_in = Counter(w for d in docs.values() for w in d)
    scores = {rb: sum(math.log(1 + len(docs) / seen_in[w]) for w in words(query) & d)
              for rb, d in docs.items()}
    # No shared word means no opinion: such a runbook must not earn a place in the ranking.
    return sorted(((rb, s) for rb, s in scores.items() if s), key=lambda item: -item[1])


def hybrid_rank(collection, query):
    """Merge both rankings by position (reciprocal rank fusion). Positions are comparable,
    whereas a distance and a keyword score are not. 60 is the customary constant."""
    scores = Counter()
    for ranking in (vector_rank(collection, query), keyword_rank(query)):
        for place, (rb, _) in enumerate(ranking, start=1):
            scores[rb] += 1 / (60 + place)
    return scores.most_common()


@lru_cache(maxsize=1)
def store():
    import chromadb  # slow import, so only when a search needs it
    return chromadb.PersistentClient(STORE, settings=chromadb.Settings(anonymized_telemetry=False))


def search_runbooks(query: str) -> str:
    """Search the NOC runbooks and return the two best matches in full. Describe the
    symptoms you saw, including what is absent, for example 'link down, no battery alarm'."""
    if not query.strip():
        raise ValueError("query is empty. Describe the symptoms.")
    collection = store().get_or_create_collection(COLLECTION, configuration={"hnsw": {"space": "cosine"}})
    if any(pending(collection)):
        # Refuse rather than sync here: publishing a runbook must stay a deliberate step.
        raise ValueError("runbooks changed since they were indexed. An engineer must run: python rag.py")
    texts = runbooks()
    return "\n\n".join(texts[rb].strip() for rb, _ in hybrid_rank(collection, query)[:2])


if __name__ == "__main__":
    index, changed, deleted = sync(store()) if len(sys.argv) == 1 else (store().get_collection(COLLECTION), 0, 0)
    if len(sys.argv) > 1:
        for rb, distance in vector_rank(index, sys.argv[1]):
            print(f"{distance:.3f}  {rb}")
    else:
        print(f"embedded {changed}, deleted {deleted}, total {index.count()}")
