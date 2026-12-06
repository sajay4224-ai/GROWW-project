"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import { exampleQuestions, schemes } from "@/lib/schemes";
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
      <path d="M7 3.75h7l4 4v12.5H7a2 2 0 0 1-2-2v-12.5a2 2 0 0 1 2-2Z" />
      <path d="M14 4v4h4" />
      <path d="m8.5 14 2 2 4.5-4.5" />
    </svg>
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
  if (mode === "refusal") return "Advice is out of scope";
  if (mode === "performance") return "Performance information";
  if (mode === "fallback") return "Could not verify this fact";
  if (mode === "clarification") return "A quick clarification";
  return undefined;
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
                    sourceUrl: result.source_url,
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
            <p className="empty-history">Your conversations will appear here.</p>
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
              <div className="welcome-kicker">
                <span className="kicker-line" />
                FACTS, NOT FORECASTS
              </div>
              <h1>
                Your fund questions,
                <br />
                <span>answered clearly.</span>
              </h1>
              <p className="welcome-copy">
                Ask about published scheme facts. Every answer is source-backed
                and kept focused.
              </p>

              <div className="quick-prompts">
                <div className="section-label">
                  <span>EXPLORE A SCHEME</span>
                  <span className="section-rule" />
                </div>
                <div className="scheme-chips">
                  {schemes.map((scheme) => (
                    <button
                      className="scheme-chip"
                      key={scheme.name}
                      disabled={isActiveThreadBusy}
                      onClick={() =>
                        void submitQuestion(
                          `What is the expense ratio of ${scheme.name}?`,
                        )
                      }
                    >
                      <span className="chip-dot" aria-hidden="true" />
                      {scheme.label}
                      <span className="chip-arrow" aria-hidden="true">
                        ↗
                      </span>
                    </button>
                  ))}
                </div>
              </div>

              <div className="examples">
                <div className="section-label">
                  <span>OR TRY A QUESTION</span>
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
              {activeThread.messages.map((message) => {
                const heading = modeLabel(message.mode);
                const messageClass =
                  message.role === "user"
                    ? "message user-message"
                    : `message assistant-message${message.mode ? ` mode-${message.mode}` : ""}`;

                return (
                  <article className={messageClass} key={message.id}>
                    {message.role === "assistant" && (
                      <div className="assistant-avatar" aria-hidden="true">
                        <BrandGlyph />
                      </div>
                    )}
                    <div className="message-content">
                      {heading && <p className="mode-label">{heading}</p>}
                      <div className="message-copy">
                        {message.role === "assistant"
                          ? answerText(message.content)
                          : message.content}
                      </div>
                      {message.role === "assistant" && message.sourceUrl && (
                        <div className="answer-meta">
                          <a
                            className="source-link"
                            href={message.sourceUrl}
                            target="_blank"
                            rel="noopener noreferrer"
                          >
                            <span className="source-icon" aria-hidden="true">
                              ↗
                            </span>
                            View official source
                          </a>
                          {message.lastUpdated && (
                            <span className="updated-badge">
                              <span className="updated-dot" aria-hidden="true" />
                              Last updated from sources:{" "}
                              {formatUpdatedDate(message.lastUpdated)}
                            </span>
                          )}
                        </div>
                      )}
                    </div>
                  </article>
                );
              })}

              {activeThreadId && loadingThreadIds.has(activeThreadId) && (
                <div className="loading-row" role="status" aria-live="polite">
                  <span className="assistant-avatar" aria-hidden="true">
                    <BrandGlyph />
                  </span>
                  <div className="loading-card">
                    <span className="loading-dots" aria-hidden="true">
                      <i />
                      <i />
                      <i />
                    </span>
                    <span>Checking curated sources…</span>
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
