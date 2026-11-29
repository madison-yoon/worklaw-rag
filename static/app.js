const FRONTEND_BUILD = "rag-workspace-20261129-02";
const $ = (selector) => document.querySelector(selector);

const statusPanel = $("#connection-status");
const statusText = $("#status-text");
const collectionDot = $("#collection-dot");
const chunkCount = $("#chunk-count");
const indexState = $("#index-state");
const ingestButton = $("#ingest");
const askForm = $("#ask-form");
const askButton = $("#ask");
const questionInput = $("#question");
const workspace = $("#workspace");
const emptyState = $("#empty-state");
const answerContent = $("#answer-content");
const generationBadge = $("#generation-badge");
const generationMessage = $("#generation-message");
const sourcesList = $("#sources-list");
const sourceCount = $("#source-count");
const retrievalMeta = $("#retrieval-meta");

function setConnectionState(state, message) {
  statusPanel.dataset.state = state;
  collectionDot.dataset.state = state;
  statusText.textContent = message;
}

async function readJson(response) {
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data.detail || ("요청에 실패했습니다. (HTTP " + response.status + ")"));
  }
  return data;
}

async function refreshHealth() {
  try {
    const response = await fetch("/api/health", {
      cache: "no-store",
      headers: { Accept: "application/json", "Cache-Control": "no-cache" },
    });
    const data = await readJson(response);

    if (data.frontend_build !== FRONTEND_BUILD) {
      setConnectionState(
        "error",
        "실행 서버 버전 불일치 · " + String(data.frontend_build || "구버전 API"),
      );
      return;
    }

    chunkCount.textContent = Number(data.indexed_chunks || 0).toLocaleString("ko-KR");
    indexState.textContent = data.vector_index_ready ? "준비 완료" : "준비 중";

    if (!data.vector_db_connected) {
      setConnectionState("error", "MongoDB Atlas 연결 안 됨");
      indexState.textContent = "연결 확인 필요";
      return;
    }

    if (!data.vector_index_ready) {
      setConnectionState("warning", "Atlas 연결됨 · 벡터 인덱스 준비 필요");
      return;
    }

    if (!data.openai_api_configured) {
      setConnectionState("warning", "Atlas 연결됨 · OpenAI 키 확인 필요");
      return;
    }

    setConnectionState("ready", "Atlas 연결됨 · " + Number(data.indexed_chunks || 0).toLocaleString("ko-KR") + "개 청크");
  } catch (error) {
    setConnectionState("error", error.message);
  }
}

function appendInline(parent, text, sources) {
  const pattern = /(\*\*[^*]+\*\*|\x60[^\x60]+\x60|\[(\d+)\])/g;
  let cursor = 0;
  let match;

  while ((match = pattern.exec(text)) !== null) {
    if (match.index > cursor) {
      parent.append(document.createTextNode(text.slice(cursor, match.index)));
    }

    const token = match[0];
    if (token.startsWith("**")) {
      const strong = document.createElement("strong");
      strong.textContent = token.slice(2, -2);
      parent.append(strong);
    } else if (token.charAt(0) === "\x60") {
      const code = document.createElement("code");
      code.textContent = token.slice(1, -1);
      parent.append(code);
    } else {
      const citationNumber = Number(match[2]);
      const source = sources[citationNumber - 1];
      if (source) {
        const citation = document.createElement("a");
        citation.className = "inline-citation";
        citation.href = source.url;
        citation.target = "_blank";
        citation.rel = "noopener noreferrer";
        citation.textContent = "[" + citationNumber + "]";
        citation.setAttribute("aria-label", citationNumber + "번 근거 문서 열기");
        parent.append(citation);
      } else {
        parent.append(document.createTextNode(token));
      }
    }
    cursor = pattern.lastIndex;
  }

  if (cursor < text.length) {
    parent.append(document.createTextNode(text.slice(cursor)));
  }
}

function renderMarkdown(markdown, sources) {
  const fragment = document.createDocumentFragment();
  const lines = String(markdown || "").replace(/\r\n/g, "\n").split("\n");
  let paragraph = [];
  let list = null;
  let codeLines = null;

  const flushParagraph = () => {
    if (!paragraph.length) return;
    const p = document.createElement("p");
    appendInline(p, paragraph.join(" "), sources);
    fragment.append(p);
    paragraph = [];
  };

  const flushList = () => {
    if (list) {
      fragment.append(list);
      list = null;
    }
  };

  for (const line of lines) {
    const trimmed = line.trim();

    if (trimmed.startsWith("\x60\x60\x60")) {
      flushParagraph();
      flushList();
      if (codeLines) {
        const pre = document.createElement("pre");
        const code = document.createElement("code");
        code.textContent = codeLines.join("\n");
        pre.append(code);
        fragment.append(pre);
        codeLines = null;
      } else {
        codeLines = [];
      }
      continue;
    }

    if (codeLines) {
      codeLines.push(line);
      continue;
    }

    if (!trimmed) {
      flushParagraph();
      flushList();
      continue;
    }

    const heading = trimmed.match(/^(#{1,3})\s+(.+)$/);
    if (heading) {
      flushParagraph();
      flushList();
      const element = document.createElement("h" + Math.min(heading[1].length + 1, 4));
      appendInline(element, heading[2], sources);
      fragment.append(element);
      continue;
    }

    const unordered = trimmed.match(/^[-*]\s+(.+)$/);
    const ordered = trimmed.match(/^\d+[.)]\s+(.+)$/);
    if (unordered || ordered) {
      flushParagraph();
      const wantedTag = unordered ? "ul" : "ol";
      if (!list || list.tagName.toLowerCase() !== wantedTag) {
        flushList();
        list = document.createElement(wantedTag);
      }
      const item = document.createElement("li");
      appendInline(item, (unordered || ordered)[1], sources);
      list.append(item);
      continue;
    }

    if (trimmed.startsWith("> ")) {
      flushParagraph();
      flushList();
      const quote = document.createElement("blockquote");
      appendInline(quote, trimmed.slice(2), sources);
      fragment.append(quote);
      continue;
    }

    flushList();
    paragraph.push(trimmed);
  }

  flushParagraph();
  flushList();

  if (codeLines) {
    const pre = document.createElement("pre");
    const code = document.createElement("code");
    code.textContent = codeLines.join("\n");
    pre.append(code);
    fragment.append(pre);
  }

  answerContent.replaceChildren(fragment);
}

function renderSources(sources) {
  sourcesList.replaceChildren();
  sourceCount.textContent = sources.length + "개 문서";

  sources.forEach((source, index) => {
    const card = document.createElement("article");
    card.className = "source-card";

    const rank = document.createElement("div");
    rank.className = "source-rank";
    rank.textContent = String(index + 1).padStart(2, "0");

    const content = document.createElement("div");
    content.className = "source-main";

    const sourceType = document.createElement("span");
    sourceType.className = "source-type";
    sourceType.textContent = "PYTHON DOCUMENTATION";

    const title = document.createElement("a");
    title.className = "source-title";
    title.href = source.url;
    title.target = "_blank";
    title.rel = "noopener noreferrer";
    title.textContent = source.title || "제목 없는 문서";

    const url = document.createElement("p");
    url.className = "source-url";
    url.textContent = source.url;

    const excerpt = document.createElement("p");
    excerpt.className = "source-excerpt";
    excerpt.textContent = source.excerpt || "표시할 문서 발췌가 없습니다.";

    content.append(sourceType, title, url, excerpt);

    const scores = document.createElement("div");
    scores.className = "source-scores";

    const finalScore = document.createElement("strong");
    finalScore.className = "final-score";
    finalScore.textContent = Number(source.score || 0).toFixed(3);

    const vectorScore = document.createElement("span");
    vectorScore.textContent = "벡터 " + Number(source.vector_score || 0).toFixed(3);

    const keywordScore = document.createElement("span");
    keywordScore.textContent = "키워드 " + Number(source.keyword_score || 0).toFixed(3);

    scores.append(finalScore, vectorScore, keywordScore);
    card.append(rank, content, scores);
    sourcesList.append(card);
  });
}

function showGenerationState(data) {
  const isGenerated = data.generation_status === "completed" && Boolean(data.answer);
  generationBadge.textContent = isGenerated ? "근거 기반 답변" : "검색만 완료";
  generationBadge.dataset.state = isGenerated ? "success" : "warning";
  generationMessage.hidden = isGenerated;

  if (isGenerated) {
    generationMessage.textContent = "";
    renderMarkdown(data.answer, data.sources || []);
    return;
  }

  generationMessage.textContent = data.generation_message ||
    "문서 검색은 완료했지만 AI 답변을 생성하지 못했습니다. 아래 검색 근거에서 원문을 확인할 수 있습니다.";
  const note = document.createElement("p");
  note.className = "answer-unavailable";
  note.textContent = "검색된 문서 원문은 아래에 별도로 표시됩니다. 원문 발췌를 생성 답변으로 대체하지 않았습니다.";
  answerContent.replaceChildren(note);
}

askForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const question = questionInput.value.trim();

  if (question.length < 2) {
    questionInput.focus();
    return;
  }

  askButton.disabled = true;
  askButton.innerHTML = "<span>문서 검색 중</span><span aria-hidden=\"true\">…</span>";
  workspace.hidden = false;
  emptyState.hidden = true;
  retrievalMeta.textContent = "질문 임베딩 · Atlas 벡터 검색 · 키워드 재순위화";
  generationBadge.textContent = "검색 및 생성 중";
  generationBadge.dataset.state = "loading";
  generationMessage.hidden = true;
  answerContent.textContent = "질문과 의미적으로 가까운 공식 문서를 검색하고 있습니다.";
  sourcesList.replaceChildren();
  sourceCount.textContent = "검색 중";

  try {
    const response = await fetch("/api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ question }),
    });
    const data = await readJson(response);
    const candidates = Number(data.retrieval?.candidate_count || 0);
    const resultCount = Number(data.retrieval?.reranked_count || (data.sources || []).length);
    retrievalMeta.textContent = candidates.toLocaleString("ko-KR") + "개 후보 검색 · " +
      resultCount + "개 근거 재순위화";

    showGenerationState(data);
    renderSources(data.sources || []);
    workspace.scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (error) {
    generationBadge.textContent = "검색 실패";
    generationBadge.dataset.state = "error";
    generationMessage.hidden = false;
    generationMessage.textContent = error.message;
    answerContent.replaceChildren();
    sourcesList.replaceChildren();
    sourceCount.textContent = "0개 문서";
    retrievalMeta.textContent = "검색 요청을 완료하지 못했습니다.";
  } finally {
    askButton.disabled = false;
    askButton.innerHTML = "<span>문서 검색하기</span><span aria-hidden=\"true\">↗</span>";
  }
});

ingestButton.addEventListener("click", async () => {
  ingestButton.disabled = true;
  ingestButton.classList.add("is-loading");
  ingestButton.querySelector("span:last-child").textContent = "수집 및 임베딩 중";
  setConnectionState("loading", "공식 문서 수집 및 색인 진행 중");

  try {
    const response = await fetch("/api/ingest", {
      method: "POST",
      headers: { Accept: "application/json" },
    });
    const data = await readJson(response);
    const indexReady = Boolean(data.vector_index?.queryable);
    setConnectionState(
      indexReady ? "ready" : "warning",
      "수집 완료 · " + Number(data.chunks_indexed || 0).toLocaleString("ko-KR") + "개 청크 · 오래된 " + Number(data.stale_chunks_deleted || 0).toLocaleString("ko-KR") + "개 정리",
    );
  } catch (error) {
    setConnectionState("error", error.message);
  } finally {
    ingestButton.disabled = false;
    ingestButton.classList.remove("is-loading");
    ingestButton.querySelector("span:last-child").textContent = "문서 수집 및 색인";
    await refreshHealth();
  }
});

refreshHealth();
