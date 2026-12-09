"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import {
  exampleQuestions,
  quickFacts,
  questionForFact,
  schemes,
} from "@/lib/schemes";
import type {
  ChatMode,
  ChatResponse,
  CorpusHealth,
  Message,
  Thread,
} from "@/lib/types";

function BrandGlyph() {
  return (
    <svg
      className="brand-glyph"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <path d="M12 7.25C9.5 5.9 6.5 5.65 3.5 6.5v12c3-.85 6-.6 8.5.75 2.5-1.35 5.5-1.6 8.5-.75v-12c-3-.85-6-.6-8.5.75Z" />
      <path d="M12 7.25v12M6.5 10c1.3-.2 2.5 0 3.5.5m4 0c1-.5 2.2-.7 3.5-.5M6.5 13c1.3-.2 2.5 0 3.5.5m4 0c1-.5 2.2-.7 3.5-.5" />
      <path
        d="m17 2.5 1 2.1 2.2 1-2.2 1-1 2.1-1-2.1-2.2-1 2.2-1 1-2.1Z"
        fill="#8be0b6"
        stroke="white"
        strokeWidth="0.8"
      />
    </svg>
  );
}

function AnswerPathIllustration() {
  return (
    <aside className="answer-path-card" aria-labelledby="answer-path-title">
      <div className="answer-path-heading">
        <div>
          <p className="answer-path-eyebrow">HOW IT WORKS</p>
          <h2 id="answer-path-title">A clear path to the facts</h2>
        </div>
        <span className="answer-path-badge">
          <span aria-hidden="true" />
          Source-backed
        </span>
      </div>

      <svg
        className="answer-path-graphic"
        viewBox="0 0 480 190"
        role="img"
        aria-labelledby="answer-path-svg-title answer-path-svg-description"
      >
        <title id="answer-path-svg-title">
          How a fund question becomes a cited answer
        </title>
        <desc id="answer-path-svg-description">
          Your question connects to curated HDFC scheme facts, then to an answer
          with a source citation.
        </desc>
        <defs>
          <linearGradient id="answer-path-line" x1="0" x2="1">
            <stop offset="0" stopColor="#b9a8ff" />
            <stop offset="1" stopColor="#6dcca5" />
          </linearGradient>
          <linearGradient id="answer-path-fill" x1="0" x2="1" y1="0" y2="1">
            <stop offset="0" stopColor="#f2edff" />
            <stop offset="1" stopColor="#e9f8f1" />
          </linearGradient>
        </defs>
        <path
          className="answer-path-connector"
          d="M116 88 C145 88 146 55 176 55 H296 C327 55 327 88 358 88"
        />
        <path
          className="answer-path-connector answer-path-connector-lower"
          d="M116 96 C145 96 146 135 176 135 H296 C327 135 327 96 358 96"
        />
        <circle className="answer-path-spark" cx="153" cy="72" r="3" />
        <circle className="answer-path-spark answer-path-spark-two" cx="327" cy="118" r="3" />

        <g className="answer-path-node">
          <rect x="13" y="58" width="104" height="68" rx="17" />
          <circle className="answer-path-icon-disc" cx="36" cy="82" r="12" />
          <path className="answer-path-icon" d="m41 87 7 7m-12-9a5 5 0 1 1 10 0 5 5 0 0 1-10 0Z" />
          <text x="28" y="111">YOUR QUESTION</text>
        </g>

        <g className="answer-path-node answer-path-source">
          <rect x="177" y="24" width="126" height="142" rx="19" />
          <text className="answer-path-node-title" x="195" y="49">SCHEME FACTS</text>
          <rect className="answer-path-fact" x="190" y="62" width="100" height="24" rx="8" />
          <circle className="answer-path-fact-dot" cx="202" cy="74" r="3" />
          <text x="211" y="77">Expense ratio</text>
          <rect className="answer-path-fact" x="190" y="92" width="100" height="24" rx="8" />
          <circle className="answer-path-fact-dot" cx="202" cy="104" r="3" />
          <text x="211" y="107">Exit load</text>
          <rect className="answer-path-fact" x="190" y="122" width="100" height="24" rx="8" />
          <circle className="answer-path-fact-dot" cx="202" cy="134" r="3" />
          <text x="211" y="137">SIP minimum</text>
        </g>

        <g className="answer-path-node">
          <rect x="361" y="58" width="106" height="68" rx="17" />
          <circle className="answer-path-icon-disc answer-path-icon-disc-green" cx="385" cy="82" r="12" />
          <path className="answer-path-check" d="m380 82 4 4 7-8" />
          <text x="376" y="111">CITED ANSWER</text>
        </g>
      </svg>

      <div className="answer-path-footer">
        <span>Curated scheme information</span>
        <span className="answer-path-footer-dot" aria-hidden="true" />
        <span>One clear, traceable reply</span>
      </div>
    </aside>
  );
}

function createThread(): Thread {
  return {
    id: crypto.randomUUID(),
    title: "New conversation",
    messages: [],
    updatedAt: new Date().toISOString(),
  };
}

function formatUpdatedDate(value: string): string {
  const date = new Date(`${value}T00:00:00Z`);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return new Intl.DateTimeFormat("en-IN", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  }).format(date);
}

function answerText(answer: string): string {
  return answer
    .replace(
      /\n*Last updated from sources:\s*\d{4}-\d{2}-\d{2}\s*$/i,
      "",
    )
    .replace(/\[[^\]]+\]\(https?:\/\/[^)\s]+\)/g, "")
    .trim();
}

function modeLabel(mode: ChatMode | undefined): string | undefined {
  if (mode === "refusal") return "Facts-only scope";
  if (mode === "performance") return "Performance information";
  if (mode === "fallback") return "Could not verify this fact";
  if (mode === "clarification") return "A quick clarification";
  return undefined;
}

function answerMetrics(answer: string): string[] {
  const text = answerText(answer);
  const matches = text.match(
    /₹\s?[\d,]+(?:\.\d+)?|(?:INR|Rs\.?)\s?[\d,]+(?:\.\d+)?|\d+(?:\.\d+)?\s?%|\d+(?:\.\d+)?\s?(?:years?|months?|days?)|\bNifty\s+\d+\b/gi,
  );
  return [...new Set(matches?.map((metric) => metric.trim()) ?? [])];
}

function schemeForQuestion(question: string, fallback: (typeof schemes)[number]) {
  const normalizedQuestion = question.toLowerCase().replace(/[^a-z0-9]/g, "");
  return (
    schemes.find((scheme) => {
      const normalizedName = scheme.name
        .toLowerCase()
        .replace(/[^a-z0-9]/g, "");
      const normalizedLabel = scheme.label
        .toLowerCase()
        .replace(/[^a-z0-9]/g, "");
      return (
        normalizedQuestion.includes(normalizedName) ||
        normalizedQuestion.includes(normalizedLabel)
      );
    }) ?? fallback
  );
}

function schemeSelectorLabel(scheme: (typeof schemes)[number]): string {
  if (scheme.label === "Silver ETF FoF") return "HDFC Silver ETF FoF";
  return `HDFC ${scheme.label.replace("-", " ")}`;
}

function newMessage(
  role: Message["role"],
  content: string,
  extra: Partial<Message> = {},
): Message {
  return {
    id: crypto.randomUUID(),
    role,
    content,
    ...extra,
  };
}

export function ChatExperience() {
  const [threads, setThreads] = useState<Thread[]>([]);
  const [activeThreadId, setActiveThreadId] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [selectedScheme, setSelectedScheme] =
    useState<(typeof schemes)[number]>(schemes[0]);
  const [copyStatus, setCopyStatus] = useState<
    Record<string, "copied" | "failed">
  >({});
  const [loadingThreadIds, setLoadingThreadIds] = useState<Set<string>>(
    new Set(),
  );
  const [failedQuestions, setFailedQuestions] = useState<
    Record<string, string>
  >({});
  const [corpusHealth, setCorpusHealth] = useState<CorpusHealth | null>(null);
  const [corpusUnavailable, setCorpusUnavailable] = useState(false);
  const messageEndRef = useRef<HTMLDivElement>(null);

  const activeThread =
    threads.find((thread) => thread.id === activeThreadId) ?? null;
  const isActiveThreadBusy =
    activeThreadId !== null && loadingThreadIds.has(activeThreadId);

  useEffect(() => {
    let active = true;
    fetch("/api/health/corpus", { cache: "no-store" })
      .then(async (response) => {
        if (!response.ok) throw new Error("Corpus status unavailable");
        return (await response.json()) as CorpusHealth;
      })
      .then((health) => {
        if (active) {
          setCorpusHealth(health);
          setCorpusUnavailable(false);
        }
      })
      .catch(() => {
        if (active) setCorpusUnavailable(true);
      });

    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    messageEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [activeThread?.messages.length, activeThreadId]);

  function startNewThread() {
    const thread = createThread();
    setThreads((current) => [thread, ...current]);
    setActiveThreadId(thread.id);
    setDraft("");
  }

  function renameThread(threadId: string) {
    const thread = threads.find((item) => item.id === threadId);
    if (!thread) return;
    const title = window.prompt("Rename conversation", thread.title)?.trim();
    if (!title) return;
    setThreads((current) =>
      current.map((item) =>
        item.id === threadId ? { ...item, title: title.slice(0, 60) } : item,
      ),
    );
  }

  function deleteThread(threadId: string) {
    const thread = threads.find((item) => item.id === threadId);
    if (!thread || !window.confirm(`Delete “${thread.title}”?`)) return;
    setThreads((current) => current.filter((item) => item.id !== threadId));
    setFailedQuestions((current) => {
      const next = { ...current };
      delete next[threadId];
      return next;
    });
    setLoadingThreadIds((current) => {
      const next = new Set(current);
      next.delete(threadId);
      return next;
    });
    if (activeThreadId === threadId) setActiveThreadId(null);
  }

  async function submitQuestion(
    question: string,
    threadId = activeThreadId,
    isRetry = false,
  ) {
    const normalizedQuestion = question.trim();
    if (!normalizedQuestion) return;

    let thread = threadId
      ? threads.find((item) => item.id === threadId)
      : undefined;
    if (!thread) {
      thread = createThread();
      setThreads((current) => [thread!, ...current]);
      setActiveThreadId(thread.id);
    }

    const targetThreadId = thread.id;
    if (loadingThreadIds.has(targetThreadId)) return;

    if (!isRetry) {
      const userMessage = newMessage("user", normalizedQuestion);
      setThreads((current) =>
        current.map((item) => {
          if (item.id !== targetThreadId) return item;
          const title =
            item.messages.length === 0
              ? normalizedQuestion.slice(0, 60)
              : item.title;
          return {
            ...item,
            title,
            updatedAt: new Date().toISOString(),
            messages: [...item.messages, userMessage],
          };
        }),
      );
    }

    setFailedQuestions((current) => {
      const next = { ...current };
      delete next[targetThreadId];
      return next;
    });
    setLoadingThreadIds((current) => new Set(current).add(targetThreadId));
    setDraft("");

    try {
      const response = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          thread_id: targetThreadId,
          question: normalizedQuestion,
        }),
      });
      if (!response.ok) {
        const result = (await response.json().catch(() => null)) as
          | { detail?: string }
          | null;
        throw new Error(result?.detail ?? "Unable to get an answer right now.");
      }

      const result = (await response.json()) as ChatResponse;
      if (result.thread_id !== targetThreadId) {
        throw new Error("The response did not match this conversation.");
      }
      setThreads((current) =>
        current.map((item) =>
          item.id === targetThreadId
            ? {
                ...item,
                updatedAt: new Date().toISOString(),
                messages: [
                  ...item.messages,
                  newMessage("assistant", result.answer, {
                    sourceUrl: result.source_url ?? undefined,
                    lastUpdated: result.last_updated,
                    mode: result.mode,
                  }),
                ],
              }
            : item,
        ),
      );
    } catch (error) {
      const message =
        error instanceof Error
          ? error.message
          : "Unable to get an answer right now.";
      setFailedQuestions((current) => ({
        ...current,
        [targetThreadId]: normalizedQuestion,
      }));
      setThreads((current) =>
        current.map((item) =>
          item.id === targetThreadId
            ? {
                ...item,
                messages: [
                  ...item.messages,
                  newMessage("assistant", message, { mode: "fallback" }),
                ],
              }
            : item,
        ),
      );
    } finally {
      setLoadingThreadIds((current) => {
        const next = new Set(current);
        next.delete(targetThreadId);
        return next;
      });
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void submitQuestion(draft);
  }

  async function copyAnswer(message: Message) {
    try {
      await navigator.clipboard.writeText(message.content);
      setCopyStatus((current) => ({ ...current, [message.id]: "copied" }));
    } catch {
      setCopyStatus((current) => ({ ...current, [message.id]: "failed" }));
    }
  }

  const staleSources = corpusHealth?.stale_or_failed_source_count ?? 0;
  const showStaleNotice =
    corpusUnavailable ||
    corpusHealth?.status === "unavailable" ||
    staleSources > 0;

  return (
    <main className="app-shell">
      <aside className="sidebar" aria-label="Conversation history">
        <div className="brand-lockup">
          <div className="brand-mark" aria-hidden="true">
            <BrandGlyph />
          </div>
          <div>
            <p className="brand-name">Fund Facts</p>
            <p className="brand-caption">HDFC scheme guide</p>
          </div>
        </div>

        <button className="new-chat-button" onClick={startNewThread}>
          <span aria-hidden="true">+</span> New conversation
        </button>

        <div className="thread-heading">
          <span>YOUR CHATS</span>
          <span className="thread-count">{threads.length}</span>
        </div>
        <nav className="thread-list">
          {threads.length === 0 ? (
            <p className="empty-history">
              <span aria-hidden="true">💬</span> Your conversations will appear
              here.
            </p>
          ) : (
            threads.map((thread) => (
              <div
                className={`thread-row${thread.id === activeThreadId ? " is-active" : ""}`}
                key={thread.id}
              >
                <button
                  className="thread-select"
                  aria-current={thread.id === activeThreadId ? "page" : undefined}
                  onClick={() => setActiveThreadId(thread.id)}
                  title={thread.title}
                >
                  {thread.title}
                </button>
                <button
                  className="thread-action"
                  aria-label={`Rename ${thread.title}`}
                  title="Rename conversation"
                  onClick={() => renameThread(thread.id)}
                >
                  Rename
                </button>
                <button
                  className="thread-action delete-action"
                  aria-label={`Delete ${thread.title}`}
                  title="Delete conversation"
                  onClick={() => deleteThread(thread.id)}
                >
                  Delete
                </button>
              </div>
            ))
          )}
        </nav>

        <div className="sidebar-note">
          <span className="note-dot" aria-hidden="true" />
          <p>Answers are grounded in curated source documents.</p>
        </div>
      </aside>

      <section className="main-panel">
        <header className="topbar">
          <div className="topbar-identity">
            <div className="topbar-heading">
              <h2 className="topbar-title">HDFC Fund Facts</h2>
              <p className="topbar-subtitle">
                Clear answers, grounded in official scheme sources.
              </p>
            </div>
            <svg
              className="header-sparkline"
              viewBox="0 0 200 36"
              aria-hidden="true"
              focusable="false"
            >
              <defs>
                <linearGradient id="header-sparkline-gradient" x1="0" x2="1">
                  <stop offset="0" stopColor="#8066dc" />
                  <stop offset=".34" stopColor="#d675a7" />
                  <stop offset=".68" stopColor="#56aa82" />
                  <stop offset="1" stopColor="#538fd0" />
                </linearGradient>
              </defs>
              <path
                className="header-wave header-wave-track"
                d="M1 18 H18 L23 18 28 8 33 29 39 3 45 18 H66 L71 18 76 8 81 29 87 3 93 18 H114 L119 18 124 8 129 29 135 3 141 18 H162 L167 18 172 8 177 29 183 3 189 18 H199"
              />
              <path
                className="header-wave header-wave-run"
                d="M1 18 H18 L23 18 28 8 33 29 39 3 45 18 H66 L71 18 76 8 81 29 87 3 93 18 H114 L119 18 124 8 129 29 135 3 141 18 H162 L167 18 172 8 177 29 183 3 189 18 H199"
              />
            </svg>
          </div>
          <div className="mobile-brand">
            <span className="brand-mark" aria-hidden="true">
              <BrandGlyph />
            </span>
            <span>Fund Facts</span>
          </div>
          <div className="disclaimer">
            <span className="disclaimer-dot" aria-hidden="true" />
            Facts-only. No investment advice.
          </div>
          <div className="privacy-label">
            <span aria-hidden="true">●</span> Private to this browser
          </div>
        </header>

        {showStaleNotice && (
          <div className="status-banner" role="status">
            <span className="status-icon" aria-hidden="true">
              !
            </span>
            <div>
              <strong>Source freshness needs attention</strong>
              <p>
                {corpusUnavailable
                  ? "We could not check the source index right now."
                  : staleSources > 0
                    ? `${staleSources} source${staleSources === 1 ? "" : "s"} may be out of date.`
                    : "The source index is currently unavailable."}{" "}
                Answers may not reflect the latest published information.
              </p>
            </div>
          </div>
        )}

        <div className="conversation-area">
          {!activeThread || activeThread.messages.length === 0 ? (
            <section className="welcome-panel">
              <div className="welcome-intro">
                <div className="welcome-copy-column">
                  <div className="welcome-kicker">
                    <span aria-hidden="true">✦</span>
                    <span className="kicker-line" />
                    FACTS, NOT FORECASTS
                  </div>
                  <h1>
                    Know the facts.
                    <br />
                    <span>Ask with confidence.</span>
                  </h1>
                  <p className="welcome-copy">
                    Get clear answers about HDFC mutual fund schemes, grounded
                    in curated sources—not guesswork.
                  </p>
                  <div className="welcome-trust-note">
                    <span className="welcome-trust-icon" aria-hidden="true">
                      ✓
                    </span>
                    Built for facts. Never investment advice.
                  </div>
                </div>
                <AnswerPathIllustration />
              </div>

              <div className="examples">
                <div className="section-label">
                  <span>💡 OR TRY A QUESTION</span>
                  <span className="section-rule" />
                </div>
                {exampleQuestions.map((question) => (
                  <button
                    className="example-question"
                    key={question}
                    disabled={isActiveThreadBusy}
                    onClick={() => void submitQuestion(question)}
                  >
                    <span>{question}</span>
                    <span aria-hidden="true">→</span>
                  </button>
                ))}
              </div>
            </section>
          ) : (
            <section className="messages" aria-label="Conversation messages">
              {activeThread.messages.map((message, index) => {
                const heading = modeLabel(message.mode);
                const metrics =
                  message.role === "assistant" && message.mode === "answer"
                    ? answerMetrics(message.content)
                    : [];
                const precedingQuestion =
                  activeThread.messages[index - 1]?.content ?? "";
                const followupScheme = schemeForQuestion(
                  precedingQuestion,
                  selectedScheme,
                );
                const messageClass =
                  message.role === "user"
                    ? "message user-message"
                    : `message assistant-message${message.mode ? ` mode-${message.mode}` : ""}`;

                return (
                  <article className={messageClass} key={message.id}>
                    {message.role === "assistant" && (
                      <div className="assistant-avatar" aria-hidden="true">
                        ✨
                      </div>
                    )}
                    <div className="message-content">
                      {heading && <p className="mode-label">{heading}</p>}
                      <div className="message-copy">
                        {message.role === "assistant"
                          ? answerText(message.content)
                          : message.content}
                      </div>
                      {message.role === "assistant" &&
                        metrics.length > 0 && (
                          <div className="key-metrics" aria-label="Key metrics">
                            {metrics.map((metric) => (
                              <span className="metric-pill" key={metric}>
                                {metric}
                              </span>
                            ))}
                          </div>
                        )}
                      {message.role === "assistant" &&
                        (message.mode === "refusal" ||
                          message.mode === "performance") && (
                          <div className="factual-followups">
                            <span className="followups-label">
                              Try a factual question instead
                            </span>
                            <div className="followup-chips">
                              {quickFacts.map((fact) => {
                                return (
                                  <button
                                    className="followup-chip"
                                    key={fact}
                                    type="button"
                                    aria-label={`Ask about ${fact}`}
                                    disabled={isActiveThreadBusy}
                                    onClick={() =>
                                      void submitQuestion(
                                        questionForFact(followupScheme.name, fact),
                                      )
                                    }
                                  >
                                    {fact}
                                  </button>
                                );
                              })}
                            </div>
                          </div>
                        )}
                      {message.role === "assistant" &&
                        (message.sourceUrl || message.lastUpdated) && (
                          <div className="answer-meta">
                            {message.sourceUrl && (
                              <a
                                className="source-link"
                                href={message.sourceUrl}
                                target="_blank"
                                rel="noopener noreferrer"
                              >
                                <span
                                  className="source-icon"
                                  aria-hidden="true"
                                >
                                  ↗
                                </span>
                                View official source
                              </a>
                            )}
                            {message.lastUpdated && (
                              <span className="updated-badge">
                                <span
                                  className="updated-dot"
                                  aria-hidden="true"
                                />
                                Last updated from sources:{" "}
                                {formatUpdatedDate(message.lastUpdated)}
                              </span>
                            )}
                          </div>
                        )}
                      {message.role === "assistant" && (
                        <button
                          className="copy-answer-button"
                          type="button"
                          onClick={() => void copyAnswer(message)}
                          aria-label={
                            copyStatus[message.id] === "copied"
                              ? "Answer copied"
                              : copyStatus[message.id] === "failed"
                                ? "Copy failed"
                                : "Copy answer"
                          }
                        >
                          <span aria-hidden="true">
                            {copyStatus[message.id] === "copied"
                              ? "✓"
                              : "▢"}
                          </span>
                          {copyStatus[message.id] === "copied"
                            ? "Copied"
                            : copyStatus[message.id] === "failed"
                              ? "Copy failed"
                              : "Copy answer"}
                        </button>
                      )}
                    </div>
                  </article>
                );
              })}

              {activeThreadId && loadingThreadIds.has(activeThreadId) && (
                <div className="loading-row" role="status" aria-live="polite">
                  <span className="assistant-avatar" aria-hidden="true">
                    ✨
                  </span>
                  <div className="loading-card">
                    <div className="loading-skeleton" aria-hidden="true">
                      <span />
                      <span />
                      <span />
                    </div>
                    <span className="loading-label">
                      Checking curated sources…
                    </span>
                  </div>
                </div>
              )}
              {activeThreadId && failedQuestions[activeThreadId] && (
                <div className="retry-row" role="status">
                  <span>We couldn’t complete that request.</span>
                  <button
                    onClick={() =>
                      void submitQuestion(
                        failedQuestions[activeThreadId],
                        activeThreadId,
                        true,
                      )
                    }
                    disabled={loadingThreadIds.has(activeThreadId)}
                  >
                    Try again
                  </button>
                </div>
              )}
              <div ref={messageEndRef} />
            </section>
          )}
        </div>

        <footer className="composer-wrap">
          <div className="quick-fact-picker" aria-label="Quick fact questions">
            <div className="scheme-selector">
              <span className="picker-label">SCHEME</span>
              <div className="scheme-selector-options">
                {schemes.map((scheme) => (
                  <button
                    className={`scheme-option${selectedScheme.name === scheme.name ? " is-selected" : ""}`}
                    key={scheme.name}
                    type="button"
                    aria-pressed={selectedScheme.name === scheme.name}
                    disabled={isActiveThreadBusy}
                    onClick={() => setSelectedScheme(scheme)}
                  >
                    {schemeSelectorLabel(scheme)}
                  </button>
                ))}
              </div>
            </div>
            <div className="fact-selector">
              <span className="picker-label">QUICK FACTS</span>
              <div className="fact-selector-options">
                {quickFacts.map((fact) => (
                  <button
                    className="fact-option"
                    key={fact}
                    type="button"
                    disabled={isActiveThreadBusy}
                    onClick={() =>
                      void submitQuestion(
                        questionForFact(selectedScheme.name, fact),
                      )
                    }
                  >
                    {fact}
                  </button>
                ))}
              </div>
            </div>
          </div>
          <form className="composer" onSubmit={handleSubmit}>
            <label className="visually-hidden" htmlFor="question">
              Ask a mutual fund question
            </label>
            <textarea
              id="question"
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              placeholder="Ask about an HDFC scheme fact…"
              maxLength={2000}
              rows={1}
              onKeyDown={(event) => {
                if (event.key === "Enter" && !event.shiftKey) {
                  event.preventDefault();
                  event.currentTarget.form?.requestSubmit();
                }
              }}
            />
            <button
              className="send-button"
              type="submit"
              aria-label="Send question"
              disabled={isActiveThreadBusy || draft.trim().length === 0}
            >
              <span aria-hidden="true">↑</span>
            </button>
          </form>
          <p className="composer-footnote">
            Verify important details with the official scheme documents.
          </p>
        </footer>
      </section>
    </main>
  );
}
