from fastapi.testclient import TestClient

from app import main


def test_ask_keeps_retrieved_sources_when_openai_generation_is_unavailable(monkeypatch):
    hits = [
        {
            "title": "Coroutines and Tasks",
            "url": "https://docs.python.org/3/library/asyncio-task.html",
            "text": "An async function can use await to suspend execution.",
            "score": 0.83,
            "vector_score": 0.84,
            "keyword_score": 0.79,
            "rank": 1,
            "chunk": 2,
            "candidate_count": 32,
        }
    ]

    monkeypatch.setattr(main, "retrieve", lambda question, top_k: hits)

    def fail_generation(question, documents):
        raise RuntimeError("OPENAI_API_KEY is not configured")

    monkeypatch.setattr(main, "answer", fail_generation)
    response = TestClient(main.app).post(
        "/api/ask",
        json={"question": "async await coroutine"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["answer"] is None
    assert payload["generation_status"] == "unavailable"
    assert "OPENAI_API_KEY" in payload["generation_message"]
    assert payload["retrieval"]["candidate_count"] == 32
    assert payload["retrieval"]["reranked_count"] == 1
    assert payload["sources"][0]["title"] == "Coroutines and Tasks"
    assert payload["sources"][0]["vector_score"] == 0.84
    assert payload["sources"][0]["keyword_score"] == 0.79


def test_ask_returns_not_found_when_atlas_has_no_documents(monkeypatch):
    monkeypatch.setattr(main, "retrieve", lambda question, top_k: [])

    response = TestClient(main.app).post(
        "/api/ask",
        json={"question": "Python iterator"},
    )

    assert response.status_code == 404
    assert "검색할 문서가 없습니다" in response.json()["detail"]


def test_ask_keeps_sources_when_generation_raises_unexpected_error(monkeypatch):
    hit = {
        "title": "Python tutorial",
        "url": "https://docs.python.org/3/tutorial/index.html",
        "text": "The Python tutorial introduces the language.",
        "score": 0.72,
        "vector_score": 0.75,
        "keyword_score": 0.61,
        "rank": 1,
        "chunk": 0,
        "candidate_count": 25,
    }
    monkeypatch.setattr(main, "retrieve", lambda question, top_k: [hit])

    def fail_generation(question, documents):
        raise ValueError("unexpected response payload")

    monkeypatch.setattr(main, "answer", fail_generation)
    response = TestClient(main.app).post(
        "/api/ask",
        json={"question": "Python tutorial"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["answer"] is None
    assert payload["generation_status"] == "unavailable"
    assert "예상하지 못한 오류" in payload["generation_message"]
    assert payload["sources"][0]["url"] == hit["url"]


def test_home_serves_new_workspace_without_html_cache():
    response = TestClient(main.app).get("/")

    assert response.status_code == 200
    assert "DOCS<span>LAB</span>" in response.text
    assert "DOCUMENT Q&A" in response.text
    assert "문서 검색하기" in response.text
    assert response.headers["cache-control"] == "no-store, no-cache, must-revalidate, max-age=0"
    assert response.headers["x-worklaw-rag-build"] == main.FRONTEND_BUILD


def test_version_endpoint_identifies_expected_runtime_build():
    response = TestClient(main.app).get("/api/version")

    assert response.status_code == 200
    payload = response.json()
    assert payload["service"] == "worklaw-rag"
    assert payload["application_version"] == "2.2.0"
    assert payload["frontend_build"] == main.FRONTEND_BUILD
    assert payload["generation_failure_mode"] == "sources-preserved-answer-null"
