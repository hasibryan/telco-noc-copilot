"""Tests for runbook search. The first run downloads Chroma's embedding model."""
import chromadb
import pytest

import rag
from eval_rag import FRESH, QUESTIONS


@pytest.fixture(scope="module")
def collection():
    return rag.sync(chromadb.EphemeralClient(), "test")[0]


def test_right_runbook_is_nearly_always_in_the_top_two(collection):
    hits = sum(want in [rb for rb, _ in rag.hybrid_rank(collection, q)[:2]]
               for q, want in QUESTIONS + FRESH)
    assert hits >= 27  # of 30: a floor against regressions, not a target


def test_no_shared_word_means_no_keyword_rank():
    assert rag.keyword_rank("xyzzy") == []


def test_empty_query_is_an_error():
    with pytest.raises(ValueError, match="empty"):
        rag.search_runbooks(" ")


def test_sync_embeds_only_changes_and_deletes_what_is_gone(monkeypatch):
    client, files = chromadb.EphemeralClient(), dict(rag.runbooks())
    monkeypatch.setattr(rag, "runbooks", lambda: files)
    assert rag.sync(client, "life")[1:] == (6, 0)
    assert rag.sync(client, "life")[1:] == (0, 0)  # nothing to do the second time

    files["RB-07"] = "# RB-07 DNS failure\n\nNames do not resolve."  # new
    files["RB-06"] += "\nEdited."                                    # changed
    del files["RB-05"]                                               # gone
    index, changed, deleted = rag.sync(client, "life")
    assert (changed, deleted) == (2, 1)
    assert "RB-05-0" not in index.get()["ids"]
    assert rag.vector_rank(index, "name resolution broken")[0][0] == "RB-07"


def test_search_refuses_a_stale_index(monkeypatch, tmp_path):
    client = chromadb.PersistentClient(tmp_path)
    monkeypatch.setattr(rag, "store", lambda: client)
    rag.sync(client)
    assert "RB-02" in rag.search_runbooks("fiber cut")
    edited = {**rag.runbooks(), "RB-02": "changed by someone"}
    monkeypatch.setattr(rag, "runbooks", lambda: edited)
    with pytest.raises(ValueError, match="changed since"):
        rag.search_runbooks("fiber cut")
