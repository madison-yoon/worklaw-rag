# 기술 문서

## 1. 프로젝트 정의

Python 3 공식 문서를 대상으로 사용자의 자연어 질문과 의미적으로 가까운 문서 청크를 검색하고, 검색 결과를 근거로 한국어 답변을 생성하는 RAG 웹서비스다.

- 대상 사용자: Python 학습자 및 개발자
- 입력: 자연어 질문, 선택적 Top-K
- 출력: LLM 답변, 원문 제목·URL·유사도·근거 발췌
- 데이터 출처: https://docs.python.org/3/

## 2. 아키텍처

```mermaid
flowchart TD
    A[Python 공식 sitemap] --> B[문서 수집기]
    B --> C[HTML 본문 추출 및 정제]
    C --> D[900자 청킹 / 150자 오버랩]
    D --> E[Sentence Transformers 임베딩 384차원]
    E --> F[(MongoDB Atlas documents)]
    F --> G[Atlas Vector Search Index]
    U[사용자 질문] --> V[질문 임베딩]
    V --> H[$vectorSearch Top-K]
    G --> H
    D --> EV[문서 이벤트 API]
    EV --> E
    H --> R[키워드 재순위화]
    R --> I[검색 문맥 구성]
    I --> J[OpenAI API]
    J --> K[답변 + 출처]
```

## 3. 데이터 흐름

1. Python 공식 sitemap에서 버전 루트 URL을 얻는다. 이 sitemap은 실제 문서가 아닌 버전별 목차만 제공하므로, 각 목차 페이지에서 문서 링크를 두 단계까지 따라간다.
2. HTTPS 및 `docs.python.org` 도메인만 허용하고, 튜토리얼·라이브러리 문서를 색인·라이선스 페이지보다 우선한다.
3. HTML에서 본문을 추출하고 script/style/nav/footer 등 반복 UI를 제거한다.
4. 공백을 정리한 본문을 900자 단위로 나누고 청크 사이에 150자를 중첩한다.
   - 청크 크기 900자: 문단 단위 문맥을 유지하면서 임베딩 모델 입력 길이(384차원 모델의 토큰 제한)를 안전하게 지키는 기준값.
   - 오버랩 150자: 경계에서 문장이 잘려 의미가 끊기는 문제를 줄이기 위한 값(청크 크기의 약 17%).
5. 다국어 Sentence Transformers 모델로 384차원 정규화 임베딩을 생성한다.
6. URL과 청크 순번의 SHA-256을 문서 ID로 사용해 MongoDB에 upsert한다.
7. 질문도 같은 임베딩 모델로 벡터화하고 Atlas `$vectorSearch`로 Top-K를 검색한다.
8. 검색 결과에 질문 키워드의 제목·본문 매칭 보너스를 더해 재순위화한다(`RERANK_ENABLED`로 on/off).
9. 재순위된 청크만 OpenAI API에 전달하고 답변과 출처 정보를 반환한다.

## 4. MongoDB Atlas 설계

| 항목 | 값 |
|---|---|
| Database | worklaw_rag |
| Collection | documents |
| Vector index | vector_index |
| Vector field | embedding |
| Dimensions | 384 |
| Similarity | cosine |

문서 구조 예시:

```json
{
  "_id": "SHA-256(url#chunk)",
  "url": "https://docs.python.org/3/tutorial/...",
  "title": "문서 제목",
  "chunk": 0,
  "text": "정제된 문서 청크",
  "content_hash": "SHA-256(chunk text)",
  "embedding": [0.012, -0.034, 0.056]
}
```

Vector Search는 `$vectorSearch` 집계 단계에서 `embedding`을 대상으로 검색하고 `vectorSearchScore`를 반환한다. 임베딩 모델이 변경되면 차원과 벡터 의미 공간이 달라지므로 기존 벡터를 재생성해야 한다.

## 5. 주요 설계 결정

- Sentence Transformers의 다국어 모델을 사용해 영문 공식 문서와 한국어 질문 간 검색을 지원한다.
- 900자/150자 설정은 초기 기준값이며, 문맥 단절과 검색 단위 크기의 균형을 실험 대상으로 둔다.
- 문서 ID를 결정적으로 생성하고 upsert해 동일 URL·청크의 중복 적재를 방지한다.
- Atlas Vector Search를 유일한 벡터 저장·검색 계층으로 사용한다. 로컬 대체 경로는 두지 않는다.
- LLM에는 검색된 문맥만 전달하고, 근거가 부족한 경우 모른다고 답하도록 지시한다.
- 개선 1회: 벡터 유사도만으로 순위를 정하면 한국어 조사·표기 차이 때문에 제목이 정확히 일치하는 문서가 밀리는 문제가 있다. 질문 토큰의 조사를 제거한 뒤 제목 매칭에 0.15, 본문 매칭에 0.01 가중치를 더해 재순위화한다. 가중치는 원본 점수 차이(약 0.1)를 뒤집을 수 있는 크기로 설정했다.

## 6. 평가와 개선

평가 데이터는 `data/evaluation/questions.json`에 질문과 기대 키워드로 관리한다.

- Recall@K: 기대 키워드가 포함된 관련 청크가 Top-K 안에 하나 이상 검색된 질문의 비율
- MRR: 첫 관련 청크의 순위 역수를 전체 질문에 대해 평균한 값

실행:

```bash
python -m scripts.evaluate
```

평가 전후 결과를 같은 질문 세트와 K 값으로 비교한다. 개선은 청킹 크기·오버랩 또는 Top-K를 한 번에 하나씩 변경하고 재색인한 뒤 수행한다. 측정되지 않은 점수는 결과로 기입하지 않는다.

| 실험 | 수집 페이지 | 청크 수 | Chunk | Overlap | K | Recall@K | MRR |
|---|---:|---:|---:|---:|---:|---:|---:|
| 기준(버전 루트만) | 7 | 14 | 900 | 150 | 5 | 0.6 | 0.5 |
| 개선(실제 문서 링크 2단계 추적) | 150 | 3884 | 900 | 150 | 5 | 0.8 | 0.8 |

수집 대상 확장으로 Recall@5 0.6→0.8, MRR 0.5→0.8 개선을 실측했다. 재순위화 ON/OFF 비교는 두 구성 모두 0.8/0.8로 차이가 없어, 이 질문 세트에서는 재순위화가 순위를 바꾸지 않았다.

재순위화 단위 테스트는 `tests/test_rag.py`에 있으며, RED→GREEN 과정을 통해 제목 매칭 문서가 먼저 나오는 것을 검증했다.

## 7. 실행 및 데모

기존 Conda 환경(Python 3.12 이상)에서 의존성을 설치하고 `.env`에 Atlas URI와 OpenAI 키를 설정한다. `uvicorn app.main:app --reload` 실행 후 웹 화면에서 문서 수집을 수행한다. `/api/health`에서 MongoDB 연결·문서 수·Vector Search 인덱스 준비 상태를 확인한 다음 질문하고 답변·출처를 시연한다.

## 8. 학원 학습 내용 대응

| 학습 요소 | 이 프로젝트의 대응 |
|---|---|
| Pydantic 요청·응답 검증 | `AskRequest`, `DocumentEvent` 모델로 입력 검증 |
| lifespan 외부 클라이언트 관리 | `app/main.py`의 `lifespan`에서 MongoDB 연결·종료 |
| Swagger API 확인 | `/docs`에서 전체 엔드포인트 제공 |
| 이벤트 기반 색인 | `POST /api/documents` upsert/delete → 즉시 임베딩·Atlas 갱신 |
| 검색 → 근거 평가 → 답변 생성 → 출처 | `/api/ask`가 검색 근거와 출처 URL을 함께 반환 |

## 9. 한계

- sitemap과 공식 문서 HTML 구조 변경에 영향을 받는다.
- 키워드 기반 평가는 의미적 관련성과 답변의 사실성을 완전히 측정하지 못한다.
- 벡터 검색은 문서에 존재하는 내용의 검색을 돕지만 생성 답변의 환각을 완전히 제거하지 않는다.
- 재순위화는 간단한 키워드 보정이므로 동음이의어나 조사가 다른 의미로 쓰인 경우 오히려 순위를 왜곡할 수 있다.
- Atlas Vector Search 인덱스 생성·빌드에 시간이 필요하며 Atlas 네트워크·권한 설정에 영향을 받는다.
- 실제 운영 경로는 `RAG_ENGINE=openai`(기본)이며 OpenAI API로 답변을 생성한다.
- 학원 1~5차시 방식의 `RAG_ENGINE=stub` 옵션도 제공한다. 키 없이 전체 흐름을 시연할 수 있고, 근거가 없으면 "찾지 못했습니다"라고 답한다.
- 더미 데이터 유무는 `POST /api/documents`로 문서를 넣고 삭제하여 검색 결과와 답변이 달라지는지 테스트한다(`test_answer_differs_with_and_without_seed_document`).
- OpenAI API 사용량·결제 상태·네트워크 상태에 따라 답변 생성이 실패할 수 있다. 실제 검증 시 검증용 OpenAI 키는 인증에는 성공했으나 `insufficient_quota`(크레딧 소진)로 답변 생성이 거부되어, 답변 생성 경로는 실측하지 못했다. 검색·근거 반환·평가·수집·색인은 실제 Atlas에서 검증되었다.

## 10. 실제 실행 결과 기록

아래는 실제 Atlas·API 호출로 확인한 결과다(측정값만 기록).

```
GET /api/health
{"status":"ok","vector_db":"MongoDB Atlas Vector Search",
 "vector_db_connected":true,"indexed_chunks":4742,
 "vector_index":"vector_index","vector_index_ready":true,
 "api_key_configured":true,"ready":true}

GET /api/evaluation
{"questions":5,"top_k":5,"recall_at_k":0.8,"mrr":0.8}

POST /api/documents (upsert) → {"action":"upsert","id":"python-3-11-release","indexed":true}
POST /api/documents (delete) → {"action":"delete","deleted":1}

POST /api/ask (RAG_ENGINE=stub)
질문: 파이썬 출시 시기
답변: [#1] What's New In Python 3.11 — Python 3.11 was released on October 24, 2022.
출처: https://docs.python.org/3.11/whatsnew/3.11.html
```
