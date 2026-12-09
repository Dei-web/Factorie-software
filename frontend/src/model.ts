/**
 * Convierte la lista plana de eventos de una ejecución en lo que pinta el panel:
 * peticiones (runs), agentes, tramos de tiempo (tools / modelo / subagentes),
 * delegaciones, fallos y la última lista de tareas (todo_write).
 */
import type { EventStatus, FlowEvent, Span } from "./types";

export interface ToolStat {
  name: string;
  count: number;
  errors: number;
  duration: number;
}

export interface AgentNode {
  id: string;
  name: string;
  parentId: string | null;
  status: EventStatus;
  task: string | null;
  callId: string | null;
  tools: Map<string, ToolStat>;
  toolCalls: number;
  modelCalls: number;
  errors: number;
  tokens: { input: number; output: number; total: number };
  firstTs: number;
  lastTs: number;
  depth: number;
}

export interface Run {
  index: number;
  startTs: number;
  endTs: number | null;
  prompt: string;
  title: string;
  status: EventStatus;
  events: FlowEvent[];
}

export interface Delegation {
  callId: string;
  parentId: string;
  childId: string | null;
  task: string;
  role: string | null;
  ts: number;
  status: EventStatus;
}

export interface Todo {
  content: string;
  activeForm?: string;
  status: "pending" | "in_progress" | "completed";
}

export interface RoutingInfo {
  mode: "single" | "team";
  configured: string;
  reason: string;
  score?: number;
  signals?: string[];
  usedLlm?: boolean;
}

export interface FlowModel {
  events: FlowEvent[];
  routing: RoutingInfo | null;
  budgetExceeded: { spent: number; budget: number } | null;
  agents: AgentNode[];
  spans: Span[];
  delegations: Delegation[];
  errors: FlowEvent[];
  /** Ids de errores de los que el agente se recuperó (la petición terminó bien después). */
  recovered: Set<number>;
  todos: Todo[] | null;
  pendingQuestion: string | null;
  startTs: number;
  endTs: number;
  running: boolean;
  totals: {
    duration: number;
    /** Tiempo trabajando (suma de peticiones), sin las pausas entre una y otra. */
    active: number;
    rootModelTime: number;
    rootToolTime: number;
    toolOk: number;
    toolErrors: number;
    incidents: { recovered: number; open: number };
    requests: number;
    modelCalls: number;
    toolCalls: number;
    subagents: number;
    errors: number;
    tokens: { input: number; output: number; total: number };
    modelTime: number;
    toolTime: number;
  };
}

/** El primer mensaje lleva cabeceras (EXECUTION_ID, WORKDIR); interesa solo la tarea. */
export function taskText(prompt: string): string {
  const index = prompt.indexOf("TAREA:");
  return index >= 0 ? prompt.slice(index + 6).trim() : prompt;
}

export function splitRuns(events: FlowEvent[]): Run[] {
  const runs: Run[] = [];
  let current: Run | null = null;
  // La decisión de modo se registra justo antes de la primera petición: va con ella.
  let carried: FlowEvent[] = [];
  for (const event of events) {
    if (!current && event.kind === "routing") {
      carried.push(event);
      continue;
    }
    const isRootStart = event.kind === "run_start" && !event.parent_agent_id;
    if (isRootStart || !current) {
      current = {
        index: runs.length,
        startTs: event.ts,
        endTs: null,
        prompt: event.kind === "run_start" ? taskText(String(event.data.prompt ?? "")) : "",
        title: event.kind === "run_start" ? event.title : "Eventos",
        status: "running",
        events: carried,
      };
      carried = [];
      runs.push(current);
    }
    current.events.push(event);
    if (!event.parent_agent_id && ["run_end", "handoff", "exception", "verification"].includes(event.kind)) {
      current.endTs = event.ts;
      current.status = event.kind === "handoff" ? "waiting" : event.status;
    }
  }
  if (carried.length && !runs.length) {
    runs.push({ index: 0, startTs: carried[0].ts, endTs: null, prompt: "", title: "Eventos", status: "info", events: carried });
  }
  return runs;
}

const emptyTokens = () => ({ input: 0, output: 0, total: 0 });

export function buildModel(events: FlowEvent[], now = Date.now() / 1000): FlowModel {
  const agents = new Map<string, AgentNode>();
  const spans: Span[] = [];
  const openTools = new Map<string, Span>();
  const delegations = new Map<string, Delegation>();
  const errors: FlowEvent[] = [];
  let todos: Todo[] | null = null;
  let pendingQuestion: string | null = null;
  let running = false;
  let requests = 0;
  let routing: RoutingInfo | null = null;
  const recovered = new Set<number>();
  let runErrors: number[] = [];
  let runStart: number | null = null;
  let active = 0;
  let rootId: string | null = null;
  let budgetExceeded: { spent: number; budget: number } | null = null;

  const agentFor = (event: FlowEvent): AgentNode => {
    let agent = agents.get(event.agent_id);
    if (!agent) {
      agent = {
        id: event.agent_id,
        name: event.agent_name,
        parentId: event.parent_agent_id,
        status: "info",
        task: null,
        callId: null,
        tools: new Map(),
        toolCalls: 0,
        modelCalls: 0,
        errors: 0,
        tokens: emptyTokens(),
        firstTs: event.ts,
        lastTs: event.ts,
        depth: 0,
      };
      agents.set(event.agent_id, agent);
    }
    agent.lastTs = event.ts;
    return agent;
  };

  for (const event of events) {
    const agent = agentFor(event);
    const data = event.data ?? {};
    if (event.status === "error") {
      errors.push(event);
      agent.errors += 1;
      if (event.kind !== "run_end" && event.kind !== "exception") runErrors.push(event.id);
    }
    const isRoot = !event.parent_agent_id;
    if (isRoot && !rootId) rootId = event.agent_id;
    if (isRoot && event.kind === "run_start") {
      runErrors = [];
      runStart = event.ts;
    }
    if (isRoot && ["run_end", "handoff", "exception"].includes(event.kind) && runStart !== null) {
      active += event.ts - runStart;
      runStart = null;
      // La petición terminó bien: lo que falló por el camino fue una incidencia recuperada.
      if (event.kind === "run_end" && event.status !== "error") runErrors.forEach((id) => recovered.add(id));
      if (event.kind !== "handoff") runErrors = [];
    }

    switch (event.kind) {
      case "routing":
        routing = {
          mode: data.mode,
          configured: data.configured,
          reason: String(data.reason ?? ""),
          score: data.score,
          signals: data.signals,
          usedLlm: data.used_llm,
        };
        break;
      case "budget":
        budgetExceeded = { spent: Number(data.spent ?? 0), budget: Number(data.budget ?? 0) };
        break;
      case "run_start":
        requests += 1;
        running = true;
        pendingQuestion = null;
        agent.status = "running";
        break;
      case "run_end":
      case "exception":
        running = false;
        agent.status = event.status === "error" ? "error" : "ok";
        addTokens(agent, data.usage);
        break;
      case "verification":
        // La hace el harness después de que el agente termine: la petición sigue en marcha.
        running = event.status === "running";
        agent.status = event.status === "info" ? "ok" : event.status;
        break;
      case "handoff":
        running = false;
        agent.status = "waiting";
        pendingQuestion = String(data.reason ?? "");
        addTokens(agent, data.usage);
        break;
      case "agent_start": {
        agent.status = "running";
        agent.task = String(data.task ?? "");
        agent.callId = event.ref;
        spans.push({
          key: `agent-${event.agent_id}-${event.id}`,
          kind: "agent",
          agentId: event.agent_id,
          name: agent.name,
          start: event.ts,
          end: null,
          status: "running",
          startEvent: event,
          endEvent: null,
        });
        const delegation = event.ref ? delegations.get(event.ref) : undefined;
        if (delegation) delegation.childId = event.agent_id;
        break;
      }
      case "agent_end": {
        agent.status = event.status;
        addTokens(agent, data.usage);
        const span = [...spans].reverse().find((s) => s.kind === "agent" && s.agentId === event.agent_id && s.end === null);
        if (span) {
          span.end = event.ts;
          span.status = event.status;
          span.endEvent = event;
        }
        break;
      }
      case "model": {
        agent.modelCalls += 1;
        const duration = Number(data.duration ?? 0);
        spans.push({
          key: `model-${event.id}`,
          kind: "model",
          agentId: event.agent_id,
          name: "modelo",
          start: event.ts - duration,
          end: event.ts,
          status: event.status,
          startEvent: null,
          endEvent: event,
        });
        break;
      }
      case "tool_start": {
        const name = String(data.tool ?? event.title);
        const span: Span = {
          key: `tool-${event.ref ?? event.id}`,
          kind: "tool",
          agentId: event.agent_id,
          name,
          start: event.ts,
          end: null,
          status: "running",
          startEvent: event,
          endEvent: null,
        };
        // La misma llamada vuelve a empezar tras un interrupt (aprobación/pregunta): el tramo
        // anterior se cierra donde se pausó.
        const previous = event.ref ? openTools.get(event.ref) : undefined;
        if (previous) {
          previous.end = event.ts;
          previous.status = "waiting";
        }
        spans.push(span);
        if (event.ref) openTools.set(event.ref, span);
        if (name === "subagent" && event.ref) {
          delegations.set(event.ref, {
            callId: event.ref,
            parentId: event.agent_id,
            childId: null,
            task: String(data.input?.task ?? ""),
            role: data.input?.agent_type ? String(data.input.agent_type) : null,
            ts: event.ts,
            status: "running",
          });
        }
        if (name === "todo_write" && Array.isArray(data.input?.todos)) {
          todos = data.input.todos as Todo[];
        }
        break;
      }
      case "tool_end": {
        const name = String(data.tool ?? event.title);
        const span = event.ref ? openTools.get(event.ref) : undefined;
        if (span) {
          span.end = event.ts;
          span.status = event.status;
          span.endEvent = event;
          openTools.delete(event.ref!);
        } else {
          spans.push({
            key: `tool-${event.id}`,
            kind: "tool",
            agentId: event.agent_id,
            name,
            start: event.ts - Number(data.duration ?? 0),
            end: event.ts,
            status: event.status,
            startEvent: null,
            endEvent: event,
          });
        }
        agent.toolCalls += 1;
        const stat = agent.tools.get(name) ?? { name, count: 0, errors: 0, duration: 0 };
        stat.count += 1;
        stat.duration += Number(data.duration ?? 0);
        if (event.status === "error") stat.errors += 1;
        agent.tools.set(name, stat);
        const delegation = event.ref ? delegations.get(event.ref) : undefined;
        if (delegation) delegation.status = event.status;
        break;
      }
    }
  }

  // Lo que quedó abierto cuando la petición ya terminó, se cerró sin evento de fin.
  for (const span of spans) {
    if (span.end === null && !running) span.status = span.status === "running" ? "info" : span.status;
  }

  const list = [...agents.values()];
  for (const agent of list) {
    let depth = 0;
    let parent = agent.parentId;
    while (parent && depth < 8) {
      depth += 1;
      parent = agents.get(parent)?.parentId ?? null;
    }
    agent.depth = depth;
  }

  const startTs = events[0]?.ts ?? now;
  const lastTs = events[events.length - 1]?.ts ?? now;
  const endTs = running ? Math.max(now, lastTs) : lastTs;
  const tokens = emptyTokens();
  // Los tokens del orquestador ya incluyen solo su propio uso; se suman los de cada agente.
  for (const agent of list) {
    tokens.input += agent.tokens.input;
    tokens.output += agent.tokens.output;
    tokens.total += agent.tokens.total;
  }

  const sum = (kind: Span["kind"], agentId?: string | null) =>
    spans
      .filter((s) => s.kind === kind && s.end !== null && (agentId === undefined || s.agentId === agentId))
      .reduce((acc, s) => acc + (s.end! - s.start), 0);
  if (runStart !== null) active += Math.max(now, lastTs) - runStart;
  const toolEnds = events.filter((e) => e.kind === "tool_end");
  const toolErrors = toolEnds.filter((e) => e.status === "error").length;
  const incidentErrors = errors.filter((e) => e.kind !== "run_end" && e.kind !== "exception");
  const recoveredCount = incidentErrors.filter((e) => recovered.has(e.id)).length;

  return {
    events,
    routing,
    budgetExceeded,
    agents: list,
    spans,
    delegations: [...delegations.values()],
    errors,
    recovered,
    todos,
    pendingQuestion,
    startTs,
    endTs: Math.max(endTs, startTs + 0.001),
    running,
    totals: {
      duration: Math.max(0, endTs - startTs),
      active,
      rootModelTime: sum("model", rootId),
      rootToolTime: sum("tool", rootId),
      toolOk: toolEnds.length - toolErrors,
      toolErrors,
      incidents: { recovered: recoveredCount, open: incidentErrors.length - recoveredCount },
      requests,
      modelCalls: list.reduce((a, g) => a + g.modelCalls, 0),
      toolCalls: list.reduce((a, g) => a + g.toolCalls, 0),
      subagents: list.filter((a) => a.parentId).length,
      errors: errors.length,
      tokens,
      modelTime: sum("model"),
      toolTime: sum("tool"),
    },
  };
}

function addTokens(agent: AgentNode, usage: any) {
  if (!usage) return;
  agent.tokens.input += Number(usage.input ?? 0);
  agent.tokens.output += Number(usage.output ?? 0);
  agent.tokens.total += Number(usage.total ?? 0);
}
