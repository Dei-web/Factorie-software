export type EventStatus = "info" | "running" | "ok" | "error" | "waiting";

export type EventKind =
  | "run_start"
  | "run_end"
  | "handoff"
  | "agent_start"
  | "agent_end"
  | "model"
  | "thought"
  | "tool_start"
  | "tool_end"
  | "exception";

export interface FlowEvent {
  id: number;
  execution_id: string;
  ts: number;
  agent_id: string;
  parent_agent_id: string | null;
  agent_name: string;
  kind: EventKind;
  status: EventStatus;
  title: string;
  ref: string | null;
  data: Record<string, any>;
}

export type ExecutionState = "idle" | "running" | "waiting" | "done" | "error";

export interface ExecutionSummary {
  execution_id: string;
  project_name: string;
  workdir: string;
  updated_at: string;
  conversation_key: string | null;
  events: number;
  errors: number;
  agents: number;
  first_ts: number | null;
  last_ts: number | null;
  state: ExecutionState;
}

export interface WebStatus {
  conversation_key: string;
  busy: boolean;
  execution_id: string | null;
  project: string | null;
  pending: { interrupt_id: string; question: string } | null;
  last_response: string | null;
  last_error: string | null;
}

export interface Overview {
  executions: ExecutionSummary[];
  model: string;
  last_event_id: number;
  web: WebStatus;
}

export interface ProjectFile {
  path: string;
  size: number;
  mtime: number;
}

/** Selección del inspector: un evento suelto o un tramo (tool / modelo) con inicio y fin. */
export type Selection =
  | { type: "event"; event: FlowEvent }
  | { type: "span"; span: Span }
  | { type: "agent"; agentId: string };

export interface Span {
  key: string;
  kind: "tool" | "model" | "agent";
  agentId: string;
  name: string;
  start: number;
  end: number | null;
  status: EventStatus;
  startEvent: FlowEvent | null;
  endEvent: FlowEvent | null;
}
