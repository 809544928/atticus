export interface ForkedFromInfo {
  shareId: string;
  originalUserId: string;
  originalUserName: string;
}

export interface Message {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  timestamp: Date;
  toolCalls?: ToolCall[];
  isStreaming?: boolean;
  /** Trace ID for this request (used for feedback) */
  traceId?: string;
  /** Present when this message was forked from a shared conversation */
  forkedFrom?: ForkedFromInfo;
  /** Uploaded image URLs attached to this user message */
  imageUrls?: string[];
}

export interface ToolCall {
  id: string;
  tool: string;
  status: 'running' | 'completed' | 'error';
  result?: string;
  /** Input summary displayed under the tool name */
  inputSummary?: string;
  /** If this tool runs inside a subagent, parentId = subagent's run_id */
  parentId?: string;
  /** For subagent_start: agent type (e.g. "apm_agent") */
  agent?: string;
  /** For subagent_start: task description */
  summary?: string;
  /** Whether this is a subagent (type: subagent_start/subagent_end) */
  isSubagent?: boolean;
  /** Nested tool calls (children of this subagent) — built by frontend */
  children?: ToolCall[];
}

export interface Session {
  id: string;
  title: string;
  timestamp: Date;
  preview: string;
  agentName?: string | null;
  answered?: boolean;
  isLocal?: boolean;
}

export interface SessionSummary {
  sessionId: string;
  question: string;
  agentName?: string | null;
  startTime?: string | null;
  latestTime?: string | null;
  answered?: boolean;
}

export interface ChatMessageDTO {
  role: 'user' | 'assistant';
  content: string;
  timestamp?: string | null;
  traceId?: string | null;
  feedback?: string | null;
  forkedFrom?: ForkedFromInfo | null;
  imageUrls?: string[] | null;
}

// --- Share types ---

export interface ShareMessageSnapshot {
  role: 'user' | 'assistant';
  content: string;
  timestamp?: string | null;
  imageUrls?: string[] | null;
}

export interface ShareInfo {
  shareId: string;
  title: string;
  createdBy: string;
  createdByName: string;
  shareType: string;
  createdAt?: string | null;
  expiresAt?: string | null;
  allowContinue: boolean;
}

export interface ForkShareResult {
  sessionId: string;
  agentName: string;
}

// --- Pending trace stream types ---

export interface StreamEventDTO {
  type: 'tool_start' | 'tool_end' | 'subagent_start' | 'subagent_end';
  tool?: string;
  run_id?: string;
  parent_id?: string;
  input_summary?: string;
  agent?: string;
  summary?: string;
  result_preview?: string;
}

export interface PendingTraceDTO {
  traceId: string;
  query?: string;
  answer?: string | null;
  answered: boolean;
  timestamp?: string | null;
  /** Real-time tool/subagent events from Redis */
  events?: StreamEventDTO[];
}
