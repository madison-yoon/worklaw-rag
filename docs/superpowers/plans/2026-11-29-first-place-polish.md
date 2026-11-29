# 1등 목표 보강 계획 — 최초 평가지 기준 대응

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (inline).

**Goal:** 최초 평가지 3개 기준을 모두 충족하고, 학원 학습 내용(이벤트 기반 색인, lifespan, Pydantic, Swagger)을 반영해 데모·문서·평가를 완성한다.

**Architecture:** 기존 FastAPI + Atlas Vector Search 유지. `lifespan`으로 MongoDB·임베딩 모델 수명 관리, `POST /api/documents`로 문서 추가/수정/삭제 이벤트를 받아 즉시 재색인, `GET /api/evaluation`으로 실측 지표 제공. 프런트에 평가 결과·도메인 정의 표시.

**Tech Stack:** FastAPI, Pydantic v2, pymongo, Sentence Transformers, OpenAI, pytest

**Spec:** 최초 평가지(조건 1~4, 기준 1~3), 학원 학습 페이지(게시판 RAG 이벤트 기반 색인), 학생 제출물(압축파일+캡처+기술문서)

## Global Constraints

- 한국어만 사용자에게 노출
- 자격증명은 `.env`에만, 커밋 금지
- 측정하지 않은 수치는 기입 금지
- Atlas가 유일한 벡터 저장소

## Tasks

### Task 1: lifespan + Pydantic 이벤트 기반 색인 API

- `app/main.py`: `lifespan` 컨텍스트에서 `store()` 초기화, 종료 시 클라이언트 정리
- `POST /api/documents`: `{id?, title, text, url, action: upsert|delete}` — upsert 시 즉시 임베딩+Atlas 저장, delete 시 문서 삭제
- TDD: `TestClient`로 upsert→검색→delete→미검증 확인

### Task 2: 평가 결과 API + 프런트 표시

- `GET /api/evaluation`: `scripts.evaluate.evaluate()` 결과 반환(실측값)
- 프런트에 "도메인/사용자/입출력"과 평가 지표 표시

### Task 3: 기술문서 최종화

- 아키텍처 다이어그램에 이벤트 경로 추가
- 학습 내용 대응 표 추가
- 실행 결과(실측 수치) 명시

### Task 4: 검증·커밋·푸시

- `pytest -q`, ad-hoc 검증 스크립트, 커밋, 푸시
