from pathlib import Path

import requests
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from openai import APIConnectionError, APIStatusError, AuthenticationError, RateLimitError
from pydantic import BaseModel, Field
from pymongo.errors import PyMongoError

from app.config import settings
from app.rag import answer, ingest, retrieve, store, vector_index_status

APP_VERSION = "2.2.0"
FRONTEND_BUILD = "rag-workspace-20261129-02"

app = FastAPI(
    title="Python Docs RAG",
    description="Python 공식 문서를 MongoDB Atlas Vector Search로 검색하고 근거 기반 답변을 제공합니다.",
    version=APP_VERSION,
)
static = Path(__file__).resolve().parent.parent / "static"
app.mount("/static", StaticFiles(directory=static), name="static")


class AskRequest(BaseModel):
    question: str = Field(min_length=2, max_length=1000)
    top_k: int | None = Field(default=None, ge=1, le=20)


@app.get("/", response_class=HTMLResponse)
def home():
    response = HTMLResponse(
        content=(static / "index.html").read_text(encoding="utf-8"),
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "X-Worklaw-RAG-Build": FRONTEND_BUILD,
        },
    )
    return response


@app.get("/api/version")
def version():
    return {
        "service": "worklaw-rag",
        "application_version": APP_VERSION,
        "frontend_build": FRONTEND_BUILD,
        "retrieval_pipeline": "atlas-vector-search+keyword-reranking",
        "generation_failure_mode": "sources-preserved-answer-null",
    }


@app.get("/api/health")
def health():
    configuration = {
        "mongodb_uri_configured": bool(settings.mongodb_uri),
        "openai_api_key_configured": bool(settings.api_key),
        "embedding_model": settings.embedding_model,
        "llm_model": settings.llm_model,
        "vector_index": settings.vector_index,
    }
    try:
        collection = store()
        collection.database.client.admin.command("ping")
        count = collection.count_documents({})
        index = vector_index_status()
        index_ready = bool(index and index.get("queryable"))
        database_ready = count > 0
        ready = bool(database_ready and index_ready and settings.api_key)
        return {
            "status": "ready" if ready else "degraded",
            "application_version": APP_VERSION,
            "frontend_build": FRONTEND_BUILD,
            "vector_db": "MongoDB Atlas Vector Search",
            "vector_db_connected": True,
            "indexed_chunks": count,
            "vector_index": settings.vector_index,
            "vector_index_ready": index_ready,
            "openai_api_configured": bool(settings.api_key),
            "ready": ready,
            "configuration": configuration,
        }
    except Exception as exc:
        return {
            "status": "unavailable",
            "application_version": APP_VERSION,
            "frontend_build": FRONTEND_BUILD,
            "vector_db": "MongoDB Atlas Vector Search",
            "vector_db_connected": False,
            "indexed_chunks": 0,
            "vector_index": settings.vector_index,
            "vector_index_ready": False,
            "openai_api_configured": bool(settings.api_key),
            "ready": False,
            "configuration": configuration,
            # Do not expose connection strings or provider exception details.
            "error": type(exc).__name__,
        }


@app.post("/api/ingest")
def run_ingest():
    try:
        return ingest()
    except (PyMongoError, requests.RequestException) as exc:
        raise HTTPException(
            status_code=502,
            detail=f"공식 문서 수집 또는 MongoDB 색인에 실패했습니다. ({type(exc).__name__})",
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"문서 수집·색인에 실패했습니다. ({type(exc).__name__})",
        ) from exc


def source_payload(hit: dict, index: int) -> dict:
    return {
        "citation": index + 1,
        "title": hit.get("title") or "제목 없는 문서",
        "url": hit["url"],
        "score": round(float(hit.get("score", 0.0)), 4),
        "vector_score": round(float(hit.get("vector_score", 0.0)), 4),
        "keyword_score": round(float(hit.get("keyword_score", 0.0)), 4),
        "rank": int(hit.get("rank", index + 1)),
        "chunk": hit.get("chunk"),
        "excerpt": str(hit.get("text") or "")[:360],
    }


@app.post("/api/ask")
def ask(body: AskRequest):
    try:
        hits = retrieve(body.question, body.top_k)
        if not hits:
            raise HTTPException(
                status_code=404,
                detail="검색할 문서가 없습니다. MongoDB 연결과 공식 문서 색인 상태를 확인하세요.",
            )

        sources = [source_payload(hit, index) for index, hit in enumerate(hits)]
        candidate_count = max((int(hit.get("candidate_count", 0)) for hit in hits), default=0)

        generated = None
        generation_status = "completed"
        generation_message = None
        try:
            generated = answer(body.question, hits)
        except AuthenticationError:
            generation_status = "unavailable"
            generation_message = "검색은 완료했지만 OpenAI 인증에 실패했습니다. OPENAI_API_KEY를 확인하세요."
        except RateLimitError:
            generation_status = "unavailable"
            generation_message = "검색은 완료했지만 OpenAI 사용 한도 또는 결제 한도 때문에 답변을 생성하지 못했습니다."
        except APIConnectionError:
            generation_status = "unavailable"
            generation_message = "검색은 완료했지만 OpenAI API에 연결하지 못했습니다."
        except APIStatusError as exc:
            generation_status = "unavailable"
            generation_message = f"검색은 완료했지만 OpenAI API가 요청을 처리하지 못했습니다. (HTTP {exc.status_code})"
        except RuntimeError as exc:
            generation_status = "unavailable"
            generation_message = str(exc) if "OPENAI_API_KEY" in str(exc) else "검색은 완료했지만 답변 생성 단계에서 오류가 발생했습니다."
        except Exception:
            generation_status = "unavailable"
            generation_message = "검색은 완료했지만 답변 생성 단계에서 예상하지 못한 오류가 발생했습니다."

        return {
            "answer": generated,
            "generation_status": generation_status,
            "generation_message": generation_message,
            "sources": sources,
            "retrieval": {
                "candidate_count": candidate_count,
                "reranked_count": len(hits),
                "strategy": "MongoDB Atlas Vector Search + keyword reranking",
            },
        }
    except HTTPException:
        raise
    except PyMongoError as exc:
        raise HTTPException(
            status_code=502,
            detail=f"MongoDB Atlas Vector Search에 실패했습니다. ({type(exc).__name__})",
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"질의 검색 단계에서 오류가 발생했습니다. ({type(exc).__name__})",
        ) from exc
