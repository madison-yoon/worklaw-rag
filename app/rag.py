import hashlib
import re
import time
import xml.etree.ElementTree as ET
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from openai import OpenAI
from pymongo import MongoClient, UpdateOne
from pymongo.collection import Collection
from pymongo.operations import SearchIndexModel

from app.config import settings

_model = None
_mongo_client: MongoClient | None = None
_collection: Collection | None = None

_TOKEN_PATTERN = re.compile(r"[a-z][a-z0-9_]*|[가-힣]{2,}|[0-9]+", re.IGNORECASE)
_STOP_WORDS = {
    "about", "after", "also", "are", "can", "could", "does", "for", "from",
    "how", "into", "that", "the", "this", "what", "when", "where", "which",
    "with", "would", "하고", "하는", "하면", "에서", "으로", "이란", "이란",
    "무엇", "방법", "어떻게", "차이", "설명", "알려줘", "알려주세요",
}


def chunks(text: str, size: int | None = None, overlap: int | None = None) -> list[str]:
    size = settings.chunk_size if size is None else size
    overlap = settings.overlap if overlap is None else overlap
    if size <= 0 or overlap < 0 or overlap >= size:
        raise ValueError("청크 크기는 양수이고 오버랩은 0 이상 청크 크기 미만이어야 합니다.")

    text = " ".join(text.split())
    result: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            boundary = text.rfind(" ", start + size // 2, end)
            if boundary > start:
                end = boundary
        part = text[start:end].strip()
        if part:
            result.append(part)
        if end == len(text):
            break
        start = max(end - overlap, start + 1)
    return result


def tokenize(text: str) -> list[str]:
    return [
        token.casefold()
        for token in _TOKEN_PATTERN.findall(text)
        if token.casefold() not in _STOP_WORDS
    ]


def keyword_score(question: str, title: str, text: str) -> float:
    query_tokens = set(tokenize(question))
    if not query_tokens:
        return 0.0

    title_tokens = set(tokenize(title))
    document_tokens = set(tokenize(text))
    matched = query_tokens & document_tokens
    title_matched = query_tokens & title_tokens

    coverage = len(matched) / len(query_tokens)
    title_coverage = len(title_matched) / len(query_tokens)
    normalized_question = " ".join(question.casefold().split())
    normalized_document = f"{title} {text}".casefold()
    phrase_bonus = 0.08 if len(normalized_question) >= 5 and normalized_question in normalized_document else 0.0

    return min(1.0, (coverage * 0.82) + (title_coverage * 0.10) + phrase_bonus)


def rerank_hits(
    question: str,
    candidates: list[dict],
    top_k: int,
    vector_weight: float = 0.78,
) -> list[dict]:
    if not 0.0 <= vector_weight <= 1.0:
        raise ValueError("vector_weight는 0과 1 사이여야 합니다.")

    ranked: list[dict] = []
    seen_chunks: set[str] = set()

    for candidate in candidates:
        text = str(candidate.get("text") or "")
        title = str(candidate.get("title") or "제목 없는 문서")
        normalized_text = " ".join(text.casefold().split())
        fingerprint = hashlib.sha256(normalized_text.encode("utf-8")).hexdigest()

        if not text.strip() or fingerprint in seen_chunks:
            continue

        vector_score = max(0.0, min(1.0, float(candidate.get("score", 0.0))))
        lexical_score = keyword_score(question, title, text)
        combined_score = (vector_weight * vector_score) + ((1.0 - vector_weight) * lexical_score)

        ranked.append({
            **candidate,
            "title": title,
            "vector_score": round(vector_score, 4),
            "keyword_score": round(lexical_score, 4),
            "score": round(combined_score, 4),
        })
        seen_chunks.add(fingerprint)

    # Apply source diversity after hybrid scoring so a better keyword match
    # from the same URL is not discarded merely because it ranked lower by vector score.
    ranked.sort(key=lambda item: (item["score"], item["vector_score"]), reverse=True)
    selected: list[dict] = []
    per_url: dict[str, int] = {}
    for item in ranked:
        url = str(item.get("url") or "")
        if url and per_url.get(url, 0) >= 2:
            continue
        selected.append(item)
        if url:
            per_url[url] = per_url.get(url, 0) + 1
        if len(selected) >= max(1, top_k):
            break

    for position, item in enumerate(selected, start=1):
        item["rank"] = position
    return selected


def embed(texts: list[str]) -> list[list[float]]:
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer

        _model = SentenceTransformer(settings.embedding_model)
    vectors = _model.encode(
        texts,
        normalize_embeddings=True,
        show_progress_bar=False,
        convert_to_numpy=True,
    )
    return vectors.tolist()


def store() -> Collection:
    global _mongo_client, _collection
    if not settings.mongodb_uri:
        raise RuntimeError("MONGODB_URI가 .env에 설정되지 않았습니다.")
    if _collection is None:
        _mongo_client = MongoClient(
            settings.mongodb_uri,
            serverSelectionTimeoutMS=settings.mongo_timeout_ms,
            connectTimeoutMS=settings.mongo_timeout_ms,
            appname="WorklawRAG",
        )
        _mongo_client.admin.command("ping")
        _collection = _mongo_client[settings.mongodb_database][settings.mongodb_collection]
    return _collection


def vector_index_definition(dimensions: int) -> dict:
    return {
        "fields": [
            {
                "type": "vector",
                "path": settings.vector_field,
                "numDimensions": dimensions,
                "similarity": "cosine",
            }
        ]
    }


def vector_index_status() -> dict | None:
    collection = store()
    return next(
        (item for item in collection.list_search_indexes() if item.get("name") == settings.vector_index),
        None,
    )


def ensure_vector_index(dimensions: int) -> dict:
    collection = store()
    existing = vector_index_status()
    if existing:
        if existing.get("type") not in (None, "vectorSearch"):
            raise RuntimeError(
                f"'{settings.vector_index}' 이름의 인덱스가 Vector Search 타입이 아닙니다."
            )
        return {
            "name": settings.vector_index,
            "created": False,
            "queryable": bool(existing.get("queryable")),
        }

    model = SearchIndexModel(
        definition=vector_index_definition(dimensions),
        name=settings.vector_index,
        type="vectorSearch",
    )
    collection.create_search_index(model=model)
    return {"name": settings.vector_index, "created": True, "queryable": False}


def wait_for_vector_index(timeout_seconds: int = 90) -> bool:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        status = vector_index_status()
        if status and status.get("queryable"):
            return True
        time.sleep(2)
    return False


def discover_urls() -> list[str]:
    response = requests.get(settings.sitemap, timeout=settings.timeout)
    response.raise_for_status()
    root = ET.fromstring(response.content)
    namespace = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    urls = [node.text for node in root.findall(".//s:loc", namespace) if node.text]

    if urls and urlparse(urls[0]).path.endswith(".xml"):
        nested_urls: list[str] = []
        for url in urls:
            nested_response = requests.get(url, timeout=settings.timeout)
            nested_response.raise_for_status()
            nested_root = ET.fromstring(nested_response.content)
            nested_urls.extend(
                node.text for node in nested_root.findall(".//s:loc", namespace) if node.text
            )
        urls = nested_urls

    return [
        url for url in urls
        if urlparse(url).scheme == "https"
        and urlparse(url).netloc == "docs.python.org"
    ][: settings.max_pages]


def extract_page(url: str, html: bytes | str) -> dict | None:
    soup = BeautifulSoup(html, "html.parser")
    main = (
        soup.select_one("main")
        or soup.select_one("div.body")
        or soup.select_one("div.document")
        or soup.body
    )
    if not main:
        return None

    for tag in main.select(
        "script, style, nav, footer, header, .related, .sphinxsidebar, "
        ".breadcrumb, .headerlink, .viewcode-link, .toctree-wrapper"
    ):
        tag.decompose()

    heading = main.select_one("h1") or soup.select_one("title")
    title = heading.get_text(" ", strip=True) if heading else url
    text = main.get_text(" ", strip=True).replace("¶", " ")
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) < 120:
        return None

    return {"url": url, "title": title, "text": text}


def read_page(url: str) -> dict | None:
    response = requests.get(
        url,
        timeout=settings.timeout,
        headers={"User-Agent": "WorklawRAG/1.0 (educational project)"},
    )
    response.raise_for_status()
    # BeautifulSoup receives the original bytes and can honor the page's declared
    # charset instead of relying on requests' ISO-8859-1 fallback.
    return extract_page(url, response.content)


def remove_stale_chunks(collection: Collection, page_chunk_counts: dict[str, int]) -> int:
    deleted = 0
    for url, current_chunk_count in page_chunk_counts.items():
        result = collection.delete_many({
            "url": url,
            "chunk": {"$gte": current_chunk_count},
        })
        deleted += result.deleted_count
    return deleted


def ingest() -> dict:
    urls = discover_urls()
    pending: list[dict] = []
    page_chunk_counts: dict[str, int] = {}
    fetched = 0
    failed = 0

    for url in urls:
        try:
            page = read_page(url)
            if not page:
                continue
            fetched += 1
            page_chunks = chunks(page["text"])
            page_chunk_counts[url] = len(page_chunks)
            for index, part in enumerate(page_chunks):
                document_id = hashlib.sha256(f"{url}#{index}".encode("utf-8")).hexdigest()
                pending.append({
                    "_id": document_id,
                    "url": url,
                    "title": page["title"],
                    "chunk": index,
                    "text": part,
                    "content_hash": hashlib.sha256(part.encode("utf-8")).hexdigest(),
                })
        except requests.RequestException:
            failed += 1

    if not pending:
        return {
            "pages_discovered": len(urls),
            "pages_fetched": fetched,
            "pages_failed": failed,
            "chunks_indexed": 0,
            "documents_inserted_or_updated": 0,
            "message": "저장할 문서 청크가 없습니다. 수집 URL과 문서 응답을 확인하세요.",
        }

    collection = store()
    dimensions = len(embed([pending[0]["text"]])[0])
    indexed = 0

    for offset in range(0, len(pending), 64):
        batch = pending[offset: offset + 64]
        vectors = embed([item["text"] for item in batch])
        operations = [
            UpdateOne(
                {"_id": item["_id"]},
                {"$set": {**item, settings.vector_field: vector}},
                upsert=True,
            )
            for item, vector in zip(batch, vectors)
        ]
        result = collection.bulk_write(operations, ordered=False)
        indexed += result.upserted_count + result.modified_count

    # Remove only obsolete trailing chunks for pages fetched and refreshed successfully.
    # Failed or undiscovered pages are left untouched.
    stale_chunks_deleted = remove_stale_chunks(collection, page_chunk_counts)
    index_status = ensure_vector_index(dimensions)
    index_ready = wait_for_vector_index()
    return {
        "pages_discovered": len(urls),
        "pages_fetched": fetched,
        "pages_failed": failed,
        "chunks_indexed": len(pending),
        "documents_inserted_or_updated": indexed,
        "stale_chunks_deleted": stale_chunks_deleted,
        "vector_index": {**index_status, "queryable": index_ready},
    }


def vector_search_pipeline(question_vector: list[float], candidate_limit: int) -> list[dict]:
    return [
        {
            "$vectorSearch": {
                "index": settings.vector_index,
                "path": settings.vector_field,
                "queryVector": question_vector,
                "numCandidates": min(max(candidate_limit * 20, 100), 10000),
                "limit": candidate_limit,
            }
        },
        {
            "$project": {
                "_id": 0,
                "url": 1,
                "title": 1,
                "chunk": 1,
                "text": 1,
                "score": {"$meta": "vectorSearchScore"},
            }
        },
    ]


def retrieve(question: str, top_k: int | None = None) -> list[dict]:
    collection = store()
    count = collection.count_documents({})
    if count == 0:
        return []

    index_status = vector_index_status()
    if not index_status or not index_status.get("queryable"):
        raise RuntimeError(
            f"MongoDB Atlas Vector Search 인덱스 '{settings.vector_index}'가 아직 준비되지 않았습니다."
        )

    requested = min(max(top_k or settings.top_k, 1), 20)
    candidate_limit = min(count, max(requested * 8, 25))
    question_vector = embed([question])[0]
    candidates = list(
        collection.aggregate(vector_search_pipeline(question_vector, candidate_limit))
    )
    ranked = rerank_hits(question, candidates, requested)
    for hit in ranked:
        hit["candidate_count"] = len(candidates)
    return ranked


def answer(question: str, hits: list[dict]) -> str:
    if not settings.api_key:
        raise RuntimeError("OPENAI_API_KEY가 .env에 설정되지 않았습니다.")
    if not hits:
        raise ValueError("답변을 생성할 검색 근거가 없습니다.")

    context = "\n\n".join(
        f"[{index + 1}] {hit['title']} | {hit['url']} | 청크 {hit.get('chunk', '-')}\n{hit['text']}"
        for index, hit in enumerate(hits)
    )
    client = OpenAI(
        api_key=settings.api_key,
        base_url=settings.base_url,
        timeout=max(settings.timeout, 10),
        max_retries=1,
    )
    response = client.chat.completions.create(
        model=settings.llm_model,
        temperature=0.1,
        messages=[
            {
                "role": "system",
                "content": (
                    "당신은 Python 공식 문서만을 근거로 답하는 기술 문서 Q&A 도우미다. "
                    "사용자 질문에 먼저 직접 답하고, 필요한 경우 단계별 설명이나 짧은 코드 예시를 제공한다. "
                    "반드시 검색 문맥에 실제로 적힌 사실만 사용한다. 문맥에 없는 동작·인자·버전 정보는 추측하지 않는다. "
                    "각 핵심 설명 문장 끝에 근거 번호 [1], [2]를 붙인다. "
                    "검색 청크를 통째로 복사하거나 검색 결과 목록을 답변처럼 나열하지 않는다. "
                    "근거가 부족하면 확인 가능한 부분과 공식 문서에서 확인되지 않은 부분을 구분해 말한다. "
                    "답변은 자연스러운 한국어 Markdown으로 작성한다."
                ),
            },
            {
                "role": "user",
                "content": f"질문:\n{question}\n\n검색된 공식 문서 근거:\n{context}",
            },
        ],
    )
    content = response.choices[0].message.content
    if not content or not content.strip():
        raise RuntimeError("OpenAI API가 빈 답변을 반환했습니다.")
    return content.strip()
