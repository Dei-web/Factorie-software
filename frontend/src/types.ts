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
  | "exception"
  | "routing"
  | "budget"
  | "verification";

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
  subagents: number;
  tools: number;
  runs: number;
  title: string | null;
  first_ts: number | null;
  last_ts: number | null;
  state: ExecutionState;
  // Terminó preguntando algo en el texto de su respuesta (sin pausar la tarea).
  question: string | null;
}

export interface PendingInterrupt {
  id: string;
  kind: "question" | "approval";
  message: string;
  details: {
    tool?: string;
    command?: string;
    rule?: string;
    input?: unknown;
    message?: string;
  };
}

export interface WebStatus {
  conversation_key: string;
  busy: boolean;
  stopping: boolean;
  execution_id: string | null;
  project: string | null;
  pending: PendingInterrupt[];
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

/* ------------------------------------------------------------ configuración */

export type ShellAction = "allow" | "ask" | "deny";

export interface ModelConfig {
  base_url: string;
  model_id: string;
  api_key_env: string;
  temperature: number;
  max_tokens: number;
  context_window: number;
  reasoning_effort: string | null;
  extra_params: Record<string, unknown>;
}

export interface BuiltinTools {
  shell: boolean;
  read: boolean;
  write: boolean;
  edit: boolean;
  subagent: boolean;
  web_fetch: boolean;
  handoff_to_user: boolean;
  screenshot: boolean;
  server_check: boolean;
  subagent_max_depth: number;
}

export interface ToolParam {
  name: string;
  description: string;
  type: "string" | "integer" | "number" | "boolean";
  required: boolean;
}

export interface CommandTool {
  name: string;
  description: string;
  command: string;
  params: ToolParam[];
  timeout: number;
  enabled: boolean;
}

export interface McpServer {
  name: string;
  transport: "stdio" | "http" | "sse";
  command: string;
  args: string[];
  env: Record<string, string>;
  url: string;
  headers: Record<string, string>;
  enabled: boolean;
  location: "container" | "host";
}

export interface RuntimePolicy {
  mode: "docker" | "local";
  network: "controlled" | "open" | "none";
  allowed_domains: string[];
  memory: string;
  cpus: number;
  pids: number;
  env_passthrough: string[];
}

export interface RuntimeStatus {
  mode: "docker" | "local";
  policy: RuntimePolicy;
  // Solo en modo docker:
  state?: "missing" | "stopped" | "running";
  outdated?: boolean;
  started_at?: string | null;
  container?: string;
  missing_folder?: boolean;
  agent_busy?: boolean;
  blocked?: { domain: string; count: number }[];
  suggestion?: { command: string; port: number } | null;
  app?: {
    command: string;
    port: number;
    state: "starting" | "ready" | "exited";
    exit_code: number | null;
    url: string | null;
    started_at: number;
    log: string;
  } | null;
}

export interface HookRule {
  name: string;
  enabled: boolean;
  event: "before_tool" | "after_tool";
  tool: string;
  match: string;
  action: "block" | "ask" | "run_command" | "note";
  message: string;
  command: string;
  only_on_error: boolean;
}

export type SpecialistId = "spec_writer" | "ux_ui_agent" | "coding_agent" | "testing_agent";

export interface SpecialistConfig {
  enabled: boolean;
  instructions: string | null;
  tools: string[];
  model_id: string | null;
}

export interface FactorieConfig {
  model: ModelConfig;
  team: {
    mode: "single" | "team" | "auto";
    routing: { team_threshold: number; single_threshold: number; llm_for_doubtful: boolean };
    instructions: string | null;
    specialists: Record<SpecialistId, SpecialistConfig>;
  };
  optimization: {
    prompt_style: "compact" | "full";
    context_strategy: "saver" | "standard";
    token_budget: number;
    todos: "auto" | "always" | "never";
  };
  verification: { enabled: boolean; max_fix_rounds: number };
  orchestrator: { instructions: string | null; tools: BuiltinTools };
  rules: { text: string; enabled: boolean }[];
  terminal: { default_action: ShellAction; rules: { pattern: string; action: ShellAction; note: string }[] };
  sandbox: RuntimePolicy;
  command_tools: CommandTool[];
  mcp_servers: McpServer[];
  hooks: HookRule[];
}

export interface ConfigResponse {
  config: FactorieConfig;
  defaults: {
    instructions: string;
    team_instructions: string;
    specialists: Record<SpecialistId, string>;
    team_instructions_compact: string;
    specialists_compact: Record<SpecialistId, string>;
  };
  catalog: {
    default_domains: string[];
    specialist_tools: { id: string; label: string }[];
    specialists: { id: SpecialistId; label: string; description: string }[];
    builtin_tools: { id: keyof BuiltinTools; label: string; description: string }[];
    providers: { id: string; label: string; base_url: string; api_key_env: string }[];
  };
  api_key_set: boolean;
}
