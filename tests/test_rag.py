import pytest

from app.rag import (
    chunks,
    extract_page,
    keyword_score,
    rerank_hits,
    vector_index_definition,
    vector_search_pipeline,
)


def test_chunks_empty():
    assert chunks("  ") == []


def test_chunks_preserve_end_and_limit_size():
    text = " ".join("token" + str(i) for i in range(80))
    result = chunks(text, size=50, overlap=10)
    assert len(result) > 1
    assert all(len(item) <= 50 for item in result)
    assert "token79" in result[-1]


def test_invalid_overlap():
    with pytest.raises(ValueError):
        chunks("some text", size=10, overlap=10)


def test_vector_index_definition_matches_embedding_model_dimension():
    definition = vector_index_definition(384)
    assert definition["fields"] == [
        {
            "type": "vector",
            "path": "embedding",
            "numDimensions": 384,
            "similarity": "cosine",
        }
    ]


def test_vector_search_pipeline_uses_atlas_vector_search():
    pipeline = vector_search_pipeline([0.1, 0.2, 0.3], 5)
    stage = pipeline[0]["$vectorSearch"]
    assert stage["index"] == "vector_index"
    assert stage["path"] == "embedding"
    assert stage["queryVector"] == [0.1, 0.2, 0.3]
    assert stage["numCandidates"] == 100
    assert stage["limit"] == 5
    assert pipeline[1]["$project"]["score"] == {"$meta": "vectorSearchScore"}


def test_keyword_score_rewards_matching_terms_and_title():
    relevant = keyword_score(
        "async await coroutine",
        "Coroutines and Tasks",
        "An async function can use await to suspend execution.",
    )
    unrelated = keyword_score(
        "async await coroutine",
        "History and License",
        "Python was created in the early 1990s.",
    )

    assert relevant > unrelated
    assert relevant > 0


def test_reranking_can_promote_lexically_relevant_vector_candidate():
    candidates = [
        {
            "url": "https://docs.python.org/3/library/history.html",
            "title": "History and License",
            "text": "Python was created in the early 1990s.",
            "score": 0.93,
            "chunk": 0,
        },
        {
            "url": "https://docs.python.org/3/library/asyncio-task.html",
            "title": "Coroutines and Tasks",
            "text": "An async function can use await to suspend execution. A coroutine is an awaitable.",
            "score": 0.84,
            "chunk": 1,
        },
    ]

    ranked = rerank_hits("async await coroutine", candidates, top_k=2)

    assert ranked[0]["url"].endswith("asyncio-task.html")
    assert ranked[0]["keyword_score"] > ranked[1]["keyword_score"]
    assert ranked[0]["rank"] == 1
    assert ranked[0]["score"] > ranked[1]["score"]


def test_rerank_removes_duplicate_chunks_and_limits_same_url():
    candidates = [
        {"url": "https://docs.python.org/3/a.html", "title": "A", "text": "same text", "score": 0.99},
        {"url": "https://docs.python.org/3/a.html", "title": "A", "text": "same text", "score": 0.98},
        {"url": "https://docs.python.org/3/a.html", "title": "A", "text": "another section", "score": 0.97},
        {"url": "https://docs.python.org/3/a.html", "title": "A", "text": "third section", "score": 0.96},
        {"url": "https://docs.python.org/3/b.html", "title": "B", "text": "different source", "score": 0.90},
    ]

    ranked = rerank_hits("python section", candidates, top_k=5)

    assert len(ranked) == 3
    assert sum(hit["url"].endswith("a.html") for hit in ranked) == 2
    assert len({hit["text"] for hit in ranked}) == len(ranked)


def test_extract_page_decodes_utf8_and_removes_sphinx_controls():
    html = (
        '<html><head><meta charset="utf-8"><title>Python Reference</title></head>'
        '<body><nav>Navigation should disappear</nav><main>'
        '<h1>What’s New in Python</h1><a class="headerlink">¶</a>'
        '<p>Python documentation contains UTF-8 text and searchable explanations. '
        'This content is long enough to pass the page extraction threshold.</p>'
        '</main></body></html>'
    ).encode("utf-8")

    page = extract_page("https://docs.python.org/3/whatsnew.html", html)

    assert page is not None
    assert page["title"] == "What’s New in Python"
    assert "What’s New" in page["text"]
    assert "¶" not in page["text"]
    assert "Navigation should disappear" not in page["text"]


def test_source_limit_is_applied_after_hybrid_scoring():
    candidates = [
        {
            "url": "https://docs.python.org/3/a.html",
            "title": "History",
            "text": "Python was created in the early 1990s.",
            "score": 0.99,
        },
        {
            "url": "https://docs.python.org/3/a.html",
            "title": "Coroutines",
            "text": "An async function can await a coroutine.",
            "score": 0.80,
        },
        {
            "url": "https://docs.python.org/3/a.html",
            "title": "Async execution",
            "text": "Use await inside an async function to suspend a coroutine.",
            "score": 0.90,
        },
    ]

    ranked = rerank_hits("async await coroutine", candidates, top_k=2)

    assert len(ranked) == 2
    assert all("async" in hit["text"].lower() for hit in ranked)


def test_stale_chunk_cleanup_targets_only_refreshed_page_tails():
    from types import SimpleNamespace
    from app.rag import remove_stale_chunks

    class FakeCollection:
        def __init__(self):
            self.filters = []

        def delete_many(self, query):
            self.filters.append(query)
            return SimpleNamespace(deleted_count=2)

    collection = FakeCollection()
    deleted = remove_stale_chunks(
        collection,
        {
            "https://docs.python.org/3/a.html": 4,
            "https://docs.python.org/3/b.html": 2,
        },
    )

    assert deleted == 4
    assert collection.filters == [
        {"url": "https://docs.python.org/3/a.html", "chunk": {"$gte": 4}},
        {"url": "https://docs.python.org/3/b.html", "chunk": {"$gte": 2}},
    ]


def test_stale_chunk_cleanup_does_not_delete_when_no_page_was_refreshed():
    from app.rag import remove_stale_chunks

    class FakeCollection:
        def delete_many(self, query):
            raise AssertionError("No page should be deleted")

    assert remove_stale_chunks(FakeCollection(), {}) == 0
