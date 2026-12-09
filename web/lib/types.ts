export type ChatMode =
  | "answer"
  | "refusal"
  | "clarification"
  | "fallback"
  | "performance";

export type ChatResponse = {
  thread_id: string;
  answer: string;
  mode: ChatMode;
  source_url: string | null;
  last_updated: string;
};

export type CorpusHealth = {
  status: "ready" | "unavailable";
  last_refresh_time: string | null;
  stale_or_failed_source_count: number;
};

export type Message = {
  id: string;
  role: "user" | "assistant";
  content: string;
  sourceUrl?: string;
  lastUpdated?: string;
  mode?: ChatMode;
};

export type Thread = {
  id: string;
  title: string;
  messages: Message[];
  updatedAt: string;
};
