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
