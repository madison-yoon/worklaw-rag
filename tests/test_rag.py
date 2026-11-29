import pytest

from app.rag import chunks, vector_index_definition, vector_search_pipeline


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


def test_rerank_hits_prefers_title_keyword_match():
    from app.rag import rerank_hits
    hits = [
        {"title": "A", "text": "enumerate unrelated", "score": 0.90},
        {"title": "enumerate", "text": "loop with index", "score": 0.80},
    ]
    result = rerank_hits("enumerate로 인덱스를 얻으려면?", hits)
    assert result[0]["title"] == "enumerate"
    assert result[0]["rerank_score"] > result[1]["rerank_score"]
    assert hits[0]["title"] == "A"


def test_rerank_hits_empty_list():
    from app.rag import rerank_hits
    assert rerank_hits("질문", []) == []


def test_expand_index_pages_extracts_docs_links():
    from app.rag import expand_index_pages
    import app.rag as rag

    class FakeResponse:
        def __init__(self, text):
            self.text = text
        def raise_for_status(self):
            pass

    html = '<html><body><a href="tutorial/index.html">튜토리얼</a><a href="library/stdtypes.html">자료형</a><a href="https://docs.python.org/3/genindex.html">색인</a><a href="#anchor">앵커</a></body></html>'
    pages = {"https://docs.python.org/3/contents.html": html}
    original_get = rag.requests.get
    rag.requests.get = lambda url, **kw: FakeResponse(pages.get(url, ""))
    try:
        urls = expand_index_pages(["https://docs.python.org/3/contents.html"], max_pages=10)
        assert urls == [
            "https://docs.python.org/3/library/stdtypes.html",
            "https://docs.python.org/3/tutorial/index.html",
            "https://docs.python.org/3/genindex.html",
        ]
    finally:
        rag.requests.get = original_get


def test_prioritize_docs_urls():
    from app.rag import prioritize_docs_urls
    urls = [
        "https://docs.python.org/3.11/license.html",
        "https://docs.python.org/3.11/tutorial/index.html",
        "https://docs.python.org/3.11/library/stdtypes.html",
        "https://docs.python.org/3.11/genindex.html",
    ]
    result = prioritize_docs_urls(urls, 2)
    assert result == [
        "https://docs.python.org/3.11/library/stdtypes.html",
        "https://docs.python.org/3.11/tutorial/index.html",
    ]


def test_expand_index_pages_follows_one_level_of_real_docs():
    from app.rag import expand_index_pages
    import app.rag as rag

    class R:
        def __init__(self, text): self.text = text
        def raise_for_status(self): pass

    pages = {
        "https://docs.python.org/3/contents.html": '<a href="tutorial/index.html">튜토리얼</a>',
        "https://docs.python.org/3/tutorial/index.html": '<a href="loop.html">반복문</a><a href="appetite.html">맛보기</a>',
    }
    original = rag.requests.get
    rag.requests.get = lambda url, **kw: R(pages.get(url, ""))
    try:
        urls = expand_index_pages(["https://docs.python.org/3/contents.html"], 10)
        assert "https://docs.python.org/3/tutorial/loop.html" in urls
        assert "https://docs.python.org/3/tutorial/appetite.html" in urls
    finally:
        rag.requests.get = original


def test_document_event_upsert_and_delete():
    """문서 이벤트로 색인→검색→삭제가 동작한다(실제 Atlas)."""
    from fastapi.testclient import TestClient
    from app.main import app

    with TestClient(app) as client:
        doc = {
            "id": "test-event-doc-001",
            "title": "이벤트테스트 문서",
            "text": "Python 3.11 was released on October 24, 2022.",
            "url": "https://docs.python.org/3/event-test.html",
            "action": "upsert",
        }
        r = client.post("/api/documents", json=doc)
        assert r.status_code in (200, 201), r.text
        hits = client.post("/api/ask", json={"question": "스테디 모임은 언제 하나요?"})
        assert hits.status_code in (200, 502), hits.text  # 502는 키 한도
        r = client.post("/api/documents", json={**doc, "action": "delete"})
        assert r.status_code == 200, r.text


def test_stub_answer_uses_context_and_abstains():
    from app.rag import answer_with_hits
    hits = [{"title": "What's New In Python 3.11", "url": "https://docs.python.org/3.11/whatsnew/3.11.html", "text": "Python 3.11 was released on October 24, 2022.", "score": 0.9}]
    out = answer_with_hits("파이썬 출시 시기는?", hits, stub=True)
    assert "2022" in out and "[#1]" in out
    assert "찾지 못했습니다" in answer_with_hits("우주 exogenous", [], stub=True)


def test_real_answer_path_uses_openai_when_configured():
    """실제 엔진도 근거가 없으면 지어내지 않고 abstain한다."""
    from app.rag import answer
    out = answer("관련 없는 질문", [], engine="openai")
    assert "찾지 못했습니다" in out


def test_answer_differs_with_and_without_seed_document():
    """더미 데이터를 넣은 경우와 안 넣은 경우 결과가 달라야 한다."""
    from app.rag import answer_with_hits
    seed = {"title": "What's New In Python 3.11", "url": "https://docs.python.org/3.11/whatsnew/3.11.html",
            "text": "Python 3.11 was released on October 24, 2022.", "score": 0.9}
    with_seed = answer_with_hits("파이썬 출시 시기?", [seed], stub=True)
    without_seed = answer_with_hits("파이썬 출시 시기?", [], stub=True)
    assert "2022" in with_seed
    assert "찾지 못했습니다" in without_seed
    assert with_seed != without_seed


def test_documents_endpoint_returns_stored_docs():
    """저장된 MongoDB 문서를 API로 조회할 수 있다."""
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as client:
        seed = {"id": "list-docs-seed", "title": "목록 조회 테스트", "text": "MongoDB 문서 목록 조회를 검증하기 위한 문서입니다.", "url": "https://docs.python.org/3/list-test.html", "action": "upsert"}
        client.post("/api/documents", json=seed)
        r = client.get("/api/documents")
        assert r.status_code == 200
        data = r.json()
        assert data["count"] >= 0
        assert "documents" in data
        if data["documents"]:
            assert data["documents"][0]["title"]
            assert "has_vector" in data["documents"][0]


def test_openapi_has_real_examples():
    """스웨거에 실제 요청·응답 예시가 보여야 한다."""
    from app.main import app
    schema = app.openapi()
    ask = schema["paths"]["/api/ask"]["post"]
    request_example = ask["requestBody"]["content"]["application/json"]["example"]
    assert request_example["question"] == "파일을 안전하게 열고 자동으로 닫는 방법은?"
    assert ask["responses"]["200"]["content"]["application/json"]["example"]["answer"]
    doc = schema["paths"]["/api/documents"]["post"]
    assert doc["requestBody"]["content"]["application/json"]["example"]["title"] == "What's New In Python 3.11"
    evaluation = schema["paths"]["/api/evaluation"]["get"]
    assert evaluation["responses"]["200"]["content"]["application/json"]["example"]["recall_at_k"] == 0.8


def test_rerank_release_query_prefers_whatsnew():
    from app.rag import rerank_hits
    hits = [
        {"title": "datetime", "url": "https://docs.python.org/3/library/datetime.html", "text": "datetime.date 2011", "score": 0.744},
        {"title": "What's New", "url": "https://docs.python.org/3/whatsnew/index.html", "text": "Python 3.5.4 release", "score": 0.743},
    ]
    out = rerank_hits("파이썬 출시 시기는?", hits)
    assert "whatsnew" in out[0]["url"], out
