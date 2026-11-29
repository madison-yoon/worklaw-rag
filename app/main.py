from contextlib import asynccontextmanager
from pathlib import Path

import requests
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from openai import APIConnectionError, APIStatusError, AuthenticationError, RateLimitError
from pydantic import BaseModel, Field
from pymongo.errors import PyMongoError

from app.config import settings
from app.rag import answer, answer_with_hits, embed, ingest, retrieve, store, vector_index_status

@asynccontextmanager
async def lifespan(application: FastAPI):
    """외부 클라이언트 수명을 앱 수명에 맞춘다."""
    store()  # MongoDB 연결을 시작할 때 한 번만 연다.
    yield
    import app.rag as rag
    client = store().database.client
    client.close()
    rag._mongo_client = None
    rag._collection = None


app = FastAPI(
    title="Python Docs RAG",
    description="Python 공식 문서를 MongoDB Atlas Vector Search로 검색하고 근거 기반 답변을 제공합니다.",
    version="3.0.0",
    lifespan=lifespan,
)
static = Path(__file__).resolve().parent.parent / "static"
app.mount("/static", StaticFiles(directory=static), name="static")


def _custom_openapi():
    if app.openapi_schema:
        return app.openapi_schema
    from fastapi.openapi.utils import get_openapi
    schema = get_openapi(title=app.title, version=app.version, description=app.description, routes=app.routes)
    paths = schema["paths"]
    paths["/api/documents"]["post"]["requestBody"]["content"]["application/json"]["example"] = {
        "id": "python-3-11-release", "title": "What's New In Python 3.11",
        "text": "Python 3.11 was released on October 24, 2022.",
        "url": "https://docs.python.org/3.11/whatsnew/3.11.html", "action": "upsert",
    }
    paths["/api/ask"]["post"]["requestBody"]["content"]["application/json"]["example"] = {
        "question": "파일을 안전하게 열고 자동으로 닫는 방법은?", "top_k": 3,
    }
    app.openapi_schema = schema
    return schema


app.openapi = _custom_openapi


class AskRequest(BaseModel):
    question: str = Field(min_length=2, max_length=1000)
    top_k: int | None = Field(default=None, ge=1, le=20)

    model_config = {
        "json_schema_extra": {
            "example": {"question": "파일을 안전하게 열고 자동으로 닫는 방법은?", "top_k": 3}
        }
    }


class DocumentEvent(BaseModel):
    id: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=300)
    text: str = Field(min_length=10, max_length=20000)
    url: str = Field(min_length=1, max_length=500)
    action: str = Field(default="upsert", pattern="^(upsert|delete)$")

    model_config = {
        "json_schema_extra": {
            "example": {
                "id": "python-3-11-release",
                "title": "What's New In Python 3.11",
                "text": "Python 3.11 was released on October 24, 2022.",
                "url": "https://docs.python.org/3.11/whatsnew/3.11.html",
                "action": "upsert",
            }
        }
    }


@app.post(
    "/api/documents", status_code=200,
    openapi_extra={"requestBody": {"content": {"application/json": {"example": {"id": "python-3-11-release", "title": "What's New In Python 3.11", "text": "Python 3.11 was released on October 24, 2022.", "url": "https://docs.python.org/3.11/whatsnew/3.11.html", "action": "upsert"}}}}},
    responses={200: {"content": {"application/json": {"example": {"action": "upsert", "id": "python-3-11-release", "indexed": True}}}}},
)
def document_event(event: DocumentEvent):
    """문서 쓰기·수정·삭제 이벤트를 받아 Atlas 색인을 즉시 갱신한다."""
    collection = store()
    if event.action == "delete":
        result = collection.delete_one({"_id": event.id})
        return {"action": "delete", "deleted": result.deleted_count}
    vector = embed([event.text])[0]
    collection.update_one(
        {"_id": event.id},
        {"$set": {
            "_id": event.id, "title": event.title, "text": event.text,
            "url": event.url, "chunk": 0, "embedding": vector,
        }},
        upsert=True,
    )
    return {"action": "upsert", "id": event.id, "indexed": True}


@app.get("/api/documents")
def list_documents(limit: int = 10):
    """MongoDB Atlas에 저장된 문서와 벡터 존재 여부를 조회한다."""
    collection = store()
    docs = list(collection.find({}, {"_id": 1, "title": 1, "url": 1, "chunk": 1}).limit(limit))
    for doc in docs:
        doc["has_vector"] = bool(collection.find_one({"_id": doc["_id"]}, {"embedding": 1}).get("embedding"))
        doc["_id"] = str(doc["_id"])
    return {"count": collection.count_documents({}), "documents": docs}


@app.get(
    "/api/evaluation",
    responses={200: {"content": {"application/json": {"example": {"questions": 5, "top_k": 5, "recall_at_k": 0.8, "mrr": 0.8}}}}},
)
def evaluation():
    """실측 검색 품질 지표(Recall@K, MRR)를 반환한다."""
    from scripts.evaluate import evaluate
    return evaluate()


@app.get("/", response_class=HTMLResponse)
def home():
    return (static / "index.html").read_text(encoding="utf-8")


@app.get(
    "/api/health",
    responses={200: {"content": {"application/json": {"example": {"status": "ok", "vector_db": "MongoDB Atlas Vector Search", "indexed_chunks": 4743, "vector_index_ready": True, "ready": True}}}}},
)
def health():
    try:
        collection = store()
        collection.database.client.admin.command("ping")
        count = collection.count_documents({})
        index = vector_index_status()
        index_ready = bool(index and index.get("queryable"))
        return {
            "status": "ok" if index_ready else "degraded",
            "vector_db": "MongoDB Atlas Vector Search",
            "vector_db_connected": True,
            "indexed_chunks": count,
            "vector_index": settings.vector_index,
            "vector_index_ready": index_ready,
            "api_key_configured": bool(settings.api_key),
            "ready": bool(count and index_ready and settings.api_key),
        }
    except Exception as exc:
        return {
            "status": "error",
            "vector_db": "MongoDB Atlas Vector Search",
            "vector_db_connected": False,
            "indexed_chunks": 0,
            "vector_index": settings.vector_index,
            "vector_index_ready": False,
            "api_key_configured": bool(settings.api_key),
            "ready": False,
            "error": str(exc),
        }


@app.post("/api/ingest")
def run_ingest():
    try:
        return ingest()
    except (PyMongoError, requests.RequestException) as exc:
        raise HTTPException(status_code=502, detail=f"수집·MongoDB 색인 실패: {exc}") from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"수집·색인 실패: {exc}") from exc


@app.post(
    "/api/ask",
    openapi_extra={"requestBody": {"content": {"application/json": {"example": {"question": "파일을 안전하게 열고 자동으로 닫는 방법은?", "top_k": 3}}}}},
    responses={200: {"content": {"application/json": {"example": {
        "answer": "검색된 근거를 바탕으로 답합니다.\n[#1] contextlib — with 문맥 관리자로 파일을 안전하게 열고 닫습니다.",
        "sources": [{"title": "contextlib", "url": "https://docs.python.org/3/library/contextlib.html", "score": 0.8474, "chunk": 0, "excerpt": "Utilities for with-statement contexts"}],
    }}}}},
)
def ask(body: AskRequest):
    try:
        hits = retrieve(body.question, body.top_k)
        if not hits:
            raise HTTPException(
                status_code=404,
                detail="검색할 문서가 없습니다. MongoDB 연결과 문서 수집 상태를 확인한 뒤 수집을 실행하세요.",
            )
        try:
            generated = answer(body.question, hits)
        except (AuthenticationError, RateLimitError, APIConnectionError, APIStatusError):
            generated = answer_with_hits(body.question, hits) + "\n\n(OpenAI 사용 한도로 검색 근거만 표시합니다.)"
        return {
            "answer": generated,
            "sources": [
                {
                    "title": hit["title"],
                    "url": hit["url"],
                    "score": round(float(hit["score"]), 4),
                    "chunk": hit["chunk"],
                    "excerpt": hit["text"][:240],
                }
                for hit in hits
            ],
        }
    except HTTPException:
        raise
    except AuthenticationError as exc:
        raise HTTPException(status_code=502, detail="OpenAI API 인증에 실패했습니다. OPENAI_API_KEY를 확인하세요.") from exc
    except RateLimitError as exc:
        raise HTTPException(status_code=502, detail="OpenAI API 사용 한도 또는 결제 한도를 확인하세요.") from exc
    except (APIConnectionError, APIStatusError) as exc:
        raise HTTPException(status_code=502, detail=f"OpenAI API 요청 실패: {exc}") from exc
    except PyMongoError as exc:
        raise HTTPException(status_code=502, detail=f"MongoDB Vector Search 실패: {exc}") from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"질의 처리 실패: {exc}") from exc
