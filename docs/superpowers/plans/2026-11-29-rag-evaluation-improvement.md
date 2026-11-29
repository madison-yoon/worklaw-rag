# RAG 평가·개선·검증 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (inline) — steps use checkbox syntax.

**Goal:** 기존 Python 문서 RAG를 평가 가능하고 개선 가능한 상태로 완성하고, MongoDB Atlas + OpenAI 실연결 검증까지 마친다.

**Architecture:** 기존 FastAPI + Sentence Transformers + MongoDB Atlas Vector Search + OpenAI 구조를 유지한다. 청킹·검색 파이프라인은 순수 함수로 테스트하고, 평가는 실제 Atlas 검색 결과로 Recall@K/MRR을 계산한다. 개선은 검색 결과 재순위화(제목·본문 키워드 보정)로 구현하며, 켜고 끌 수 있게 한다.

**Tech Stack:** Python 3.11(실행 환경) / 3.12+ 대상, pytest, FastAPI, pymongo, sentence-transformers, OpenAI

**Spec:** 사용자의 평가지 요구사항(조건 1~4, 기준 1~3) 및 `.env.example` 확정 기술 스택

## Global Constraints

- 자격증명은 `.env`에만 두고 절대 커밋하지 않는다. `.gitignore`에 `.env`가 이미 있다.
- 사용자에게 보이는 텍스트는 한국어로만 쓴다.
- 개선 전/후 점수는 실제 실행 결과만 기록한다. 측정하지 않은 수치는 쓰지 않는다.
- MongoDB Atlas가 유일한 벡터 저장 계층이다.

## Review Focus

- 빈 질문/짧은 질문 → 422 또는 404로 명확히 거부
- 검색 결과가 0건 → LLM 호출 없이 안내
- OpenAI/MongoDB 장애 → 502로 응답(한국어 메시지)
- 벡터 인덱스 미준비 → 명확한 오류
- 평가 스크립트가 빈 hits에서 안전하게 0점 처리

## Tasks

### Task 1: 평가 개선(재순위화) 구현 — TDD

- 파일: `app/rag.py`, `tests/test_rag.py`
- 인터페이스: `rerank_hits(question, hits) -> list[dict]` (원본 리스트 변경 금지, 점수 `rerank_score` 추가)
- Step 1: 테스트 추가(질문 키워드가 제목에 있는 청크가 우선) → RED 확인
- Step 2: `rerank_hits` 구현 → GREEN 확인
- Step 3: `retrieve()`가 `RERANK_ENABLED` 환경값에 따라 재순위 적용
- Step 4: `pytest -q` 전체 통과

### Task 2: `.env.example`/설정 보강

- `app/config.py`에 `rerank_enabled` 추가
- `.env.example`에 `RERANK_ENABLED=true` 추가

### Task 3: MongoDB Atlas 실연결·색인·질의 검증

- `MONGODB_URI`가 있으면: `/api/health` → `POST /api/ingest` → `/api/ask` 순서로 실행
- 없으면: 연결 대기 상태를 명시하고, 나머지 검증은 로컬 단위 테스트로 대체

### Task 4: 기술문서 업데이트

- `docs/TECHNICAL.md`: 개선 전/후 표, 재순위 설계 근거, 한계 추가
- `README.md`: 실행·평가·개선 방법 보강

### Task 5: 커밋/푸시 + 최종 상태 보고

- `git status`, 커밋, `git push`, `git rev-parse HEAD`
- 삭제 파일 없음 명시, 테스트 결과 명시, 최종 HEAD 전체 해시 명시
