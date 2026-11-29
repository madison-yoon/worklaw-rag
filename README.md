# Python Docs RAG

Python 3 공식 문서를 수집·정제하고 Sentence Transformers로 임베딩한 뒤 MongoDB Atlas Vector Search로 검색하는 한국어 RAG 웹서비스입니다. 검색 후보는 키워드 일치도로 한 번 더 재순위화하며, 최종 근거만 OpenAI API에 전달해 한국어 답변과 원문 출처를 반환합니다.

## 기술 구성

- Python 3.12 이상 / 기존 Conda 환경
- FastAPI + HTML/CSS/JavaScript
- Sentence Transformers: `paraphrase-multilingual-MiniLM-L12-v2` (384차원)
- MongoDB Atlas Vector Search
- OpenAI API

## 환경 설정

프로젝트에서 사용 중인 Conda 환경을 활성화한 상태에서 진행합니다. 새 venv는 만들지 않습니다.

```bash
python --version
pip install -r requirements.txt
```

`.env`가 아직 없을 때만 예제 파일을 복사합니다.

```bash
test -f .env || cp .env.example .env
```

기존 `.env`가 있다면 덮어쓰지 말고 아래 MongoDB 항목만 추가하거나 수정합니다. 실제 MongoDB 비밀번호와 OpenAI 키는 GitHub에 올리지 않습니다.

```dotenv
MONGODB_URI=mongodb+srv://<db_username>:<db_password>@worklaw-rag.vcgem0k.mongodb.net/?retryWrites=true&w=majority
MONGODB_DATABASE=worklaw_rag
MONGODB_COLLECTION=documents
MONGODB_VECTOR_INDEX=vector_index
MONGODB_VECTOR_FIELD=embedding
OPENAI_API_KEY=<실제 OpenAI API 키>
```

Atlas 데이터베이스 사용자는 해당 데이터베이스에 읽기·쓰기 권한이 있어야 하며, Atlas Network Access에서 현재 접속 환경의 IP가 허용되어야 합니다. 계정 비밀번호에 특수문자가 있다면 URI 인코딩이 필요합니다.

## 실행 중인 서버 버전 확인

화면이 이전 디자인으로 표시되거나 검색 결과가 답변에 그대로 나오는 경우, 브라우저 캐시뿐 아니라 이전 Uvicorn 프로세스가 계속 실행 중인지 확인해야 합니다. 서버는 시작할 때 Python 모듈을 메모리에 올리므로 Git에서 코드를 내려받은 뒤에는 프로세스를 완전히 재시작해야 합니다.

Windows CMD에서 프로젝트 폴더와 기존 Conda 환경을 확인한 다음 실행합니다.

```cmd
python -m scripts.diagnose_runtime
```

진단 결과의 `Expected UI build`와 `Running UI build`가 모두 `rag-workspace-20261129-02`로 일치해야 합니다. 일치하지 않으면 현재 8000번 포트를 점유한 서버가 이 프로젝트의 최신 코드가 아닙니다. 기존 Uvicorn 터미널에서 `Ctrl+C`로 종료하고, 프로젝트 폴더에서 다음 명령으로 다시 실행합니다.

```cmd
python -m uvicorn app.main:app --reload
```

서버를 재시작한 뒤 새 CMD 창에서 진단 명령을 다시 실행합니다. `/api/version`에서도 실제 실행 중인 애플리케이션 버전과 프론트엔드 빌드를 확인할 수 있습니다.

## 실행

```bash
uvicorn app.main:app --reload
```

- 웹 화면: http://127.0.0.1:8000
- Swagger: http://127.0.0.1:8000/docs
- 상태 확인: http://127.0.0.1:8000/api/health

웹 화면에서 **문서 수집 및 색인**을 실행합니다. 첫 실행은 임베딩 모델 다운로드와 Atlas Vector Search 인덱스 생성으로 시간이 걸릴 수 있습니다. 인덱스가 준비된 뒤 질문을 입력하면 실제 Atlas 검색 결과와 OpenAI 답변이 표시됩니다.

## MongoDB Vector Search 인덱스

애플리케이션은 수집 시 아래 정의로 Vector Search 인덱스 `vector_index`를 생성합니다. Atlas 계정 권한이나 클러스터 설정으로 자동 생성이 제한되면 Atlas UI에서 JSON 파일 `atlas-vector-index.json`을 사용해 다음 설정으로 생성합니다.

- Database: `worklaw_rag`
- Collection: `documents`
- Index name: `vector_index`
- Index type: Vector Search
- Vector field: `embedding`
- Dimensions: `384`
- Similarity: `cosine`

## 실제 RAG 처리 흐름

```text
Python 공식 sitemap
  → HTML 원본 바이트 수집 및 본문 정제
  → 900자 청킹 / 150자 중첩
  → Sentence Transformers 임베딩 (384차원)
  → MongoDB Atlas documents 저장
  → 질문 임베딩
  → Atlas Vector Search 후보 25~80개 조회
  → 벡터 유사도 + 키워드 점수 재순위화
  → 중복 청크 제거 및 URL별 최대 2개 선택
  → 검색된 근거만 OpenAI에 전달
  → 답변의 [1], [2] 인용을 원문 URL과 연결
```

재순위화 점수는 다음과 같이 계산합니다.

```text
final_score = vector_score × 0.78 + keyword_score × 0.22
```

- `vector_score`: MongoDB Atlas Vector Search가 반환한 유사도
- `keyword_score`: 질문 토큰의 본문 일치율, 제목 일치율, 전체 구문 일치 보정값
- 동일 텍스트 청크는 한 번만 사용하고, 한 URL에서 최종 근거가 3개 이상 선택되지 않도록 제한합니다.
- 최종 점수와 벡터·키워드 점수를 각각 API와 화면에 표시합니다.

기존 색인 데이터의 문자 깨짐을 바로잡으려면 문서 수집 및 색인을 다시 실행해야 합니다. 정상 수집된 URL의 새 청크는 upsert하고, 해당 URL에서 청크 수가 줄어든 경우 더 이상 유효하지 않은 뒷부분 청크만 제거합니다. 요청 실패 또는 미수집 페이지의 기존 데이터는 삭제하지 않습니다.

OpenAI API 생성 단계가 사용 한도·인증·연결 문제로 실패하더라도 검색 성공 여부는 보존합니다. 이때 API는 `answer: null`, `generation_status: unavailable`과 오류 안내를 반환하고 검색 근거를 `sources`로 별도 제공합니다. 원문 검색 결과를 생성 답변인 것처럼 대체하지 않습니다.

## API

- `GET /api/health`: MongoDB 연결, 문서 수, Vector Search 인덱스, OpenAI 설정 상태
- `POST /api/ingest`: 공식 문서 수집·청킹·임베딩·MongoDB 저장
- `POST /api/ask`: Atlas 벡터 검색, 키워드 재순위화, OpenAI 답변 생성 및 출처 반환

`POST /api/ask`의 정상 응답은 `answer`, `generation_status`, `sources`, `retrieval`을 포함합니다. `sources`에는 문서 제목·URL·청크 번호·발췌문과 최종·벡터·키워드 점수가 담깁니다.

## 검색 평가와 테스트

`python -m scripts.evaluate`로 Recall@K와 MRR을 계산합니다. 평가 질문과 기대 키워드는 `data/evaluation/questions.json`에 별도로 관리합니다. 검색 품질 개선 전후 점수는 실제 MongoDB 색인과 평가 실행 결과를 기록하며, 실행하지 않은 수치는 기입하지 않습니다.

```bash
python -m pytest -q
python -m scripts.evaluate
```

단위 테스트는 MongoDB Atlas나 OpenAI API를 호출하지 않고 청킹·재순위화·중복 제거·문서 인코딩 처리·API 실패 응답을 검증합니다. 실제 벡터 검색과 답변 품질은 로컬 `.env` 및 Atlas 색인이 연결된 환경에서 평가합니다.

## 한계

공식 문서의 sitemap 및 HTML 구조 변경에 영향을 받습니다. 키워드 점수는 정확한 용어가 질문에 포함된 경우 유용하지만, 의미적 동의어 판단은 임베딩 검색에 의존합니다. 키워드 기반 Recall@K·MRR은 의미적 정답성과 생성 답변의 사실성을 완전히 측정하지 못합니다. Vector Search 인덱스 빌드, Atlas 네트워크·권한, OpenAI API 사용량과 상태도 실행 결과에 영향을 줍니다.
