# 기술 문서

## 1. 프로젝트 정의

Python 3 공식 문서를 대상으로 사용자의 자연어 질문과 의미적으로 가까운 문서 청크를 검색하고, 검색 근거를 재순위화한 뒤 OpenAI API로 한국어 답변을 생성하는 문서 RAG 웹서비스다.

- 대상 사용자: Python 학습자 및 개발자
- 입력: 자연어 질문, 선택적 Top-K
- 출력: 생성 답변, 원문 제목·URL·점수·근거 발췌
- 데이터 출처: https://docs.python.org/3/

## 2. 아키텍처

Python 공식 sitemap → HTML 원본 바이트 수집 및 정제 → 900자 청킹 / 150자 중첩 → Sentence Transformers 임베딩 → MongoDB Atlas 저장 → 질문 임베딩 → Atlas Vector Search 후보 검색 → 키워드 재순위화 → 중복 및 URL 다양성 필터 → OpenAI 답변 생성 → 출처 인용

## 3. 데이터 수집·색인

1. Python 공식 sitemap에서 문서 URL을 동적으로 수집한다.
2. HTTPS 및 docs.python.org 도메인만 허용한다.
3. HTML 응답의 원본 바이트를 BeautifulSoup에 전달해 문서가 선언한 문자 인코딩을 반영한다.
4. 본문에서 script/style/nav/footer, Sphinx 사이드바·이동 링크·중복 목차를 제거한다.
5. 공백을 정리한 본문을 900자 단위로 나누고 청크 사이에 150자를 중첩한다.
6. 다국어 Sentence Transformers 모델로 384차원 정규화 임베딩을 생성한다.
7. URL과 청크 순번의 SHA-256을 문서 ID로 사용해 MongoDB에 upsert한다.
8. 정상 수집된 URL의 기존 청크 중 새 청크 수를 초과하는 뒷부분 청크를 삭제한다. 수집에 실패했거나 이번 실행에서 발견하지 못한 URL의 데이터는 삭제하지 않는다.

## 4. MongoDB Atlas 설계

| 항목 | 값 |
|---|---|
| Database | worklaw_rag |
| Collection | documents |
| Vector index | vector_index |
| Vector field | embedding |
| Dimensions | 384 |
| Similarity | cosine |

문서 구조는 URL, 제목, 청크 번호, 정제 본문, 본문 해시, 384차원 임베딩으로 구성한다. 임베딩 모델이 변경되면 차원과 벡터 의미 공간이 달라지므로 기존 벡터를 재생성해야 한다.

## 5. 질의 검색과 재순위화

1. 사용자 질문을 색인에 사용한 임베딩 모델과 동일한 모델로 벡터화한다.
2. Atlas Vector Search에서 후보를 검색한다. 요청 Top-K가 5이면 최소 25개, 최대 80개까지 후보를 가져온다.
3. 후보마다 질문과 문서의 토큰 일치율, 제목 일치율, 구문 일치 여부로 키워드 점수를 계산한다.
4. 벡터 점수와 키워드 점수를 결합해 최종 순위를 정한다.
5. 동일한 텍스트 청크는 제거하고 같은 URL에서 최대 2개 청크만 최종 결과에 포함한다.
6. 최종 근거를 OpenAI에 전달하고 답변의 [1], [2] 인용을 검색 출처와 연결한다.

재순위화 공식:

final_score = vector_score × 0.78 + keyword_score × 0.22

- vector_score: Atlas Vector Search가 반환한 벡터 유사도
- keyword_score: 질문 토큰의 본문 일치율(82%), 제목 일치율(10%), 전체 구문 일치 보정(최대 8%)
- score: 두 점수의 가중 합계
- 최종 결과에는 rank, vector_score, keyword_score, score를 보존한다.

이 방식은 Atlas 벡터 검색을 대체하지 않는다. 벡터 검색으로 의미적으로 관련 있는 후보를 먼저 찾고, 질문에 명시된 API명·키워드가 후보에 포함되어 있는지 확인하는 2단계 검색이다.

## 6. 답변 생성 및 실패 처리

LLM에는 최종 검색 근거만 전달한다. 시스템 지침은 다음과 같다.

- 질문에 먼저 직접 답하고 자연스러운 한국어 Markdown으로 작성한다.
- 핵심 설명에 검색 근거 번호를 인용한다.
- 검색 문맥에 없는 내용은 추측하지 않는다.
- 검색 청크를 통째로 복사하거나 문서 목록을 답변으로 나열하지 않는다.
- 근거가 부족한 경우 확인 가능한 부분과 확인되지 않은 부분을 구분한다.

검색과 생성을 서로 다른 단계로 관리한다. Atlas 검색에 성공한 뒤 OpenAI 인증·사용 한도·연결·상태 오류가 발생하면 검색 결과는 유지하고 다음 구조로 응답한다.

- answer: null
- generation_status: unavailable
- generation_message: 실제 생성 실패를 설명하는 메시지
- sources: 검색된 공식 문서와 발췌
- retrieval: 후보 수, 최종 근거 수, 검색 전략

따라서 검색된 원문 발췌가 생성 답변처럼 표시되지 않는다. 화면은 답변 생성 여부와 검색 근거를 독립적으로 렌더링한다.

## 7. 주요 API

- GET /api/health: MongoDB 연결, 문서 수, Vector Search 인덱스, OpenAI 설정 상태
- POST /api/ingest: 공식 문서 수집·청킹·임베딩·MongoDB 저장
- POST /api/ask: Atlas 후보 검색, 키워드 재순위화, OpenAI 답변 생성 및 출처 반환

POST /api/ask의 각 출처는 제목, URL, 청크 번호, 발췌문, 최종 점수, 벡터 점수, 키워드 점수를 포함한다. 답변의 [n] 인용은 화면에서 해당 원문을 여는 링크로 렌더링한다.

## 8. 평가와 테스트

평가 데이터는 data/evaluation/questions.json에 질문과 기대 키워드로 관리한다.

- Recall@K: 기대 키워드가 포함된 관련 청크가 Top-K 안에 하나 이상 검색된 질문의 비율
- MRR: 첫 관련 청크의 순위 역수를 전체 질문에 대해 평균한 값

실행 명령은 다음과 같다.

- python -m pytest -q
- python -m scripts.evaluate

단위 테스트는 MongoDB Atlas나 OpenAI API를 호출하지 않고 청킹·재순위화·중복 제거·문서 문자 디코딩·API의 생성 실패 분리를 검증한다. 실제 검색 품질 평가는 로컬 .env 및 Atlas 색인이 연결된 환경에서 실행한다. 측정하지 않은 Recall@K·MRR 값은 결과로 기입하지 않는다.

## 9. 한계

- sitemap과 공식 문서 HTML 구조 변경에 영향을 받는다.
- 키워드 점수는 질문의 명시적 용어가 포함된 문서를 재정렬하는 데 유리하지만, 동의어나 형태 변화는 임베딩 검색의 의미적 유사도에 의존한다.
- 키워드 기반 Recall@K·MRR은 의미적 정답성과 생성 답변의 사실성을 완전히 측정하지 못한다.
- Vector Search 인덱스 생성·빌드에 시간이 필요하며 Atlas 네트워크·권한 설정에 영향을 받는다.
- OpenAI API 사용량·결제 상태·네트워크 상태에 따라 답변 생성이 실패할 수 있다.
