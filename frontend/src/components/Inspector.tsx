import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { CodeView } from "../code/CodeView";
import { DiffView } from "../code/DiffView";
import { decodeShell } from "../code/signs";
import { Markdown } from "./Markdown";
import { RuntimePanel } from "./RuntimePanel";
import { bytes, clock, duration, short, STATUS_LABEL, tokens } from "../format";
import type { FlowModel } from "../model";
import type { ExecutionSummary, FlowEvent, ProjectFile, Selection, Span } from "../types";

export type Tab = "detail" | "errors" | "todos" | "files" | "runtime";

interface Props {
  tab: Tab;
  onTab: (tab: Tab) => void;
  model: FlowModel;
  execution: ExecutionSummary | null;
  selection: Selection | null;
  onSelect: (selection: Selection | null) => void;
  spansByRef: Map<string, Span>;
  onOpenFile: (path: string | null) => void;
}

export function Inspector({ tab, onTab, model, execution, selection, onSelect, spansByRef, onOpenFile }: Props) {
  const tabs: { id: Tab; label: string; badge?: number }[] = [
    { id: "detail", label: "Detalle" },
    { id: "errors", label: "Incidencias", badge: model.errors.filter((e) => e.kind !== "run_end").length },
    { id: "todos", label: "Tareas", badge: model.todos?.filter((t) => t.status !== "completed").length },
    { id: "files", label: "Archivos" },
    { id: "runtime", label: "Entorno" },
  ];

  return (
    <aside className="inspector">
      <nav className="tabs">
        {tabs.map((t) => (
          <button key={t.id} className={`tab ${tab === t.id ? "active" : ""}`} onClick={() => onTab(t.id)}>
            {t.label}
            {!!t.badge && (
              <span className={`badge ${t.id === "errors" ? (model.errors.some((e) => e.kind !== "run_end" && !model.recovered.has(e.id)) ? "err" : "warn") : ""}`}>
                {t.badge}
              </span>
            )}
          </button>
        ))}
      </nav>
      <div className="tab-body">
        {tab === "detail" && <Detail model={model} execution={execution} selection={selection} onSelect={onSelect} />}
        {tab === "errors" && <Errors model={model} spansByRef={spansByRef} onSelect={(s) => { onSelect(s); onTab("detail"); }} />}
        {tab === "todos" && <Todos model={model} />}
        {tab === "files" && execution && <Files execution={execution} version={model.events.length} events={model.events} onOpen={onOpenFile} />}
        {tab === "runtime" && execution && <RuntimePanel key={execution.execution_id} execution={execution} />}
      </div>
    </aside>
  );
}

/* ----------------------------------------------------------------- Detalle */

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="field">
      <span className="field-label">{label}</span>
      <div className="field-value">{children}</div>
    </div>
  );
}

function Block({ label, text, tone }: { label: string; text: unknown; tone?: "err" | "ok" }) {
  if (text === null || text === undefined || text === "") return null;
  const value = typeof text === "string" ? text : JSON.stringify(text, null, 2);
  return (
    <div className={`block ${tone ?? ""}`}>
      <div className="block-head">
        <span>{label}</span>
        <button className="link" onClick={() => navigator.clipboard?.writeText(value)}>copiar</button>
      </div>
      <pre>{value}</pre>
    </div>
  );
}

function Detail({
  model,
  execution,
  selection,
  onSelect,
}: {
  model: FlowModel;
  execution: ExecutionSummary | null;
  selection: Selection | null;
  onSelect: (selection: Selection | null) => void;
}) {
  if (!selection) {
    // La verificación del harness, si la hubo, lleva la respuesta definitiva con su veredicto.
    const lastEnd = [...model.events].reverse().find(
      (e) => !e.parent_agent_id && (e.kind === "run_end" || (e.kind === "verification" && e.data.response)),
    );
    const response = String(lastEnd?.data.response || lastEnd?.data.error || "");
    const id = execution?.execution_id ?? "";
    const folder = execution?.workdir ?? "";
    return (
      <div className="detail">
        {execution && (
          <div className="meta-grid">
            <span>Carpeta</span>
            <span className="mono ellipsis" title={folder}>
              {folder.includes("/generated_projects/") ? `…/generated_projects/${folder.split("/generated_projects/")[1]}` : folder}
            </span>
            <span>Execution</span>
            <span className="mono id-line">
              {id.length > 16 ? `${id.slice(0, 8)}…${id.slice(-6)}` : id}
              <button className="mini-btn" onClick={() => navigator.clipboard?.writeText(id)}>copiar</button>
            </span>
          </div>
        )}
        {model.pendingQuestion && <Block label="Pendiente del usuario" text={model.pendingQuestion} />}
        {response ? (
          <div className={`answer ${lastEnd?.status === "error" ? "err" : ""}`}>
            <div className="answer-head">
              <span>{lastEnd?.status === "error" ? "ÚLTIMO ERROR" : "ÚLTIMA RESPUESTA"}</span>
              <button className="link" onClick={() => navigator.clipboard?.writeText(response)}>copiar</button>
            </div>
            <div className="answer-body">
              <Markdown text={response} />
            </div>
          </div>
        ) : (
          <p className="muted small">Aún no hay respuesta. Haz clic en un agente, una barra de la línea de tiempo o un evento para ver su detalle.</p>
        )}
      </div>
    );
  }

  if (selection.type === "agent") {
    const agent = model.agents.find((a) => a.id === selection.agentId);
    if (!agent) return null;
    const errors = model.errors.filter((e) => e.agent_id === agent.id);
    return (
      <div className="detail">
        <Header title={agent.name} status={agent.status} onClose={() => onSelect(null)} />
        <Field label="Rol">{agent.parentId ? `subagente de ${model.agents.find((a) => a.id === agent.parentId)?.name}` : "orquestador"}</Field>
        <Field label="Tokens">{tokens(agent.tokens.total)} ({tokens(agent.tokens.input)} entrada · {tokens(agent.tokens.output)} salida)</Field>
        <Field label="Activo">{duration(agent.lastTs - agent.firstTs)}</Field>
        <Block label="Tarea recibida" text={agent.task} />
        <table className="mini-table">
          <thead><tr><th>Tool</th><th>Usos</th><th>Fallos</th><th>Tiempo</th></tr></thead>
          <tbody>
            {[...agent.tools.values()].sort((a, b) => b.count - a.count).map((t) => (
              <tr key={t.name} className={t.errors ? "row-err" : ""}>
                <td>{t.name}</td><td>{t.count}</td><td>{t.errors || ""}</td><td>{duration(t.duration)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {errors.length > 0 && <h5>Fallos de este agente</h5>}
        {errors.map((e) => (
          <button key={e.id} className="err-item" onClick={() => onSelect({ type: "event", event: e })}>
            <b>{e.title}</b> <span>{short(e.data.error ?? e.data.output, 120)}</span>
          </button>
        ))}
      </div>
    );
  }

  if (selection.type === "span") {
    const { span } = selection;
    const start = span.startEvent;
    const end = span.endEvent;
    const spanDuration = span.end !== null ? span.end - span.start : null;
    return (
      <div className="detail">
        <Header title={span.kind === "model" ? "Llamada al modelo" : span.name} status={span.status} onClose={() => onSelect(null)} />
        <Field label="Agente">{(start ?? end)?.agent_name}</Field>
        <Field label="Inicio">{clock(span.start)}</Field>
        <Field label="Duración">{spanDuration !== null ? duration(spanDuration) : "en curso…"}</Field>
        {end?.data.stop_reason && <Field label="Motivo de parada">{end.data.stop_reason}</Field>}
        {span.kind === "agent" && end?.data.usage && <Field label="Tokens">{tokens(end.data.usage.total)}</Field>}
        <Block label="Error" text={end?.data.error} tone="err" />
        {span.kind === "tool" && <ToolIO name={span.name} input={start?.data.input} output={end?.data.output} />}
        {span.kind === "agent" && <Block label="Tarea" text={start?.data.task} />}
        {span.kind === "agent" && <Block label="Resultado" text={end?.data.response} />}
        {span.name === "subagent" && span.startEvent?.ref && (
          <SubagentLink model={model} callId={span.startEvent.ref} onSelect={onSelect} />
        )}
      </div>
    );
  }

  const event = selection.event;
  const d = event.data;
  return (
    <div className="detail">
      <Header title={event.title} status={event.status} onClose={() => onSelect(null)} />
      <Field label="Agente">{event.agent_name}</Field>
      <Field label="Tipo">{event.kind}</Field>
      <Field label="Hora">{clock(event.ts)}</Field>
      {d.duration !== undefined && <Field label="Duración">{duration(d.duration)}</Field>}
      {d.usage && <Field label="Tokens">{tokens(d.usage.total)} ({tokens(d.usage.input)} / {tokens(d.usage.output)})</Field>}
      {d.stop_reason && <Field label="Motivo de parada">{d.stop_reason}</Field>}
      <Block label="Error" text={d.error} tone="err" />
      <Block label="Petición" text={d.prompt} />
      <Block label="Tarea" text={d.task} />
      <Block label="Pregunta al usuario" text={d.reason} />
      <Block label="Texto" text={d.text} />
      <Block label="Entrada" text={d.input} />
      <Block label="Salida" text={d.output} />
      <Block label="Respuesta" text={d.response} />
    </div>
  );
}

function SubagentLink({ model, callId, onSelect }: { model: FlowModel; callId: string; onSelect: (s: Selection) => void }) {
  const delegation = model.delegations.find((d) => d.callId === callId);
  if (!delegation?.childId) return null;
  return (
    <button className="btn small-btn" onClick={() => onSelect({ type: "agent", agentId: delegation.childId! })}>
      Ver el subagente →
    </button>
  );
}

function Header({ title, status, onClose }: { title: string; status: string; onClose: () => void }) {
  return (
    <div className="detail-head">
      <h4>{title}</h4>
      <span className={`status-pill p-${status}`}>{STATUS_LABEL[status] ?? status}</span>
      <button className="link" onClick={onClose} aria-label="Cerrar">✕</button>
    </div>
  );
}

/* ------------------------------------------------------------------ Fallos */

function Errors({ model, spansByRef, onSelect }: { model: FlowModel; spansByRef: Map<string, Span>; onSelect: (s: Selection) => void }) {
  const incidents = model.errors.filter((e) => e.kind !== "run_end");
  if (!incidents.length) return <div className="empty-state ok-state">Sin incidencias en este tramo ✓</div>;
  const open = incidents.filter((e) => !model.recovered.has(e.id));
  const recovered = incidents.filter((e) => model.recovered.has(e.id));

  const card = (event: FlowEvent, tone: "err" | "warn") => {
    const span = event.ref ? spansByRef.get(event.ref) : undefined;
    return (
      <button
        key={event.id}
        className={`err-card ${tone}`}
        onClick={() => onSelect(span ? { type: "span", span } : { type: "event", event })}
      >
        <div className="err-card-head">
          <b>{event.title}</b>
          <span className="muted small">{event.agent_name} · {clock(event.ts)}</span>
        </div>
        <pre>{short(decodeShell(String(event.data.error ?? event.data.output ?? event.data.response ?? "")), 400)}</pre>
      </button>
    );
  };

  return (
    <div className="errors">
      {open.length > 0 && (
        <>
          <h5 className="inc-title err-text">Sin resolver · {open.length}</h5>
          {[...open].reverse().map((e) => card(e, "err"))}
        </>
      )}
      {recovered.length > 0 && (
        <>
          <h5 className="inc-title warn-text">Recuperadas · {recovered.length}</h5>
          <p className="muted small">El agente falló aquí pero siguió y la petición terminó bien.</p>
          {[...recovered].reverse().map((e) => card(e, "warn"))}
        </>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ Tareas */

function Todos({ model }: { model: FlowModel }) {
  if (!model.todos?.length) {
    return <div className="empty-state">El agente no ha registrado tareas con <code>todo_write</code> en este tramo.</div>;
  }
  const done = model.todos.filter((t) => t.status === "completed").length;
  return (
    <div className="todos">
      <div className="progress"><i style={{ width: `${(done / model.todos.length) * 100}%` }} /></div>
      <p className="muted small">{done} de {model.todos.length} completadas</p>
      <ul>
        {model.todos.map((todo, i) => (
          <li key={i} className={`todo t-${todo.status}`}>
            <span className="todo-mark">{todo.status === "completed" ? "✓" : todo.status === "in_progress" ? "◐" : "○"}</span>
            {todo.status === "in_progress" && todo.activeForm ? todo.activeForm : todo.content}
          </li>
        ))}
      </ul>
    </div>
  );
}

/* ---------------------------------------------------------------- Archivos */

function relativePath(path: string, execution: ExecutionSummary | null): string {
  if (execution && path.startsWith(execution.workdir + "/")) return path.slice(execution.workdir.length + 1);
  return path;
}

/** Salida de `read` con números ("   12\tcódigo") → código limpio + primera línea. */
function parseRead(output: string): { code: string; start: number } | null {
  const lines = output.split("\n");
  const numbered = lines.filter((l) => /^\s*\d+\t/.test(l));
  if (numbered.length < Math.max(1, lines.length * 0.6)) return null;
  const start = Number(numbered[0].match(/^\s*(\d+)/)![1]);
  return { code: numbered.map((l) => l.replace(/^\s*\d+\t/, "")).join("\n"), start };
}

function ToolIO({ name, input, output }: { name: string; input: any; output?: string }) {
  const path = String(input?.path ?? "");
  if (name === "edit" && typeof input?.old_str === "string") {
    return (
      <>
        <DiffView before={input.old_str} after={input.new_str ?? ""} path={path} />
        <Block label="Salida" text={output} />
      </>
    );
  }
  if (name === "write" && typeof input?.content === "string") {
    return (
      <>
        <div className="code-label">{path}</div>
        <CodeView code={input.content} path={path} compact maxHeight={420} />
        <Block label="Salida" text={output} />
      </>
    );
  }
  if (name === "read" && output) {
    const parsed = parseRead(output);
    if (parsed) {
      return (
        <>
          <div className="code-label">{path}</div>
          <CodeView code={parsed.code} path={path} startLine={parsed.start} compact maxHeight={420} />
        </>
      );
    }
  }
  if ((name === "shell" || name === "server_check") && typeof input?.command === "string") {
    const text = decodeShell(output ?? "");
    return (
      <>
        <CodeView code={input.command} path="cmd.sh" compact />
        <Block label="Salida" text={text} />
      </>
    );
  }
  return (
    <>
      <Block label="Entrada" text={input} />
      <Block label="Salida" text={output} />
    </>
  );
}

function Files({
  execution,
  version,
  events,
  onOpen,
}: {
  execution: ExecutionSummary;
  version: number;
  events: FlowEvent[];
  onOpen: (path: string | null) => void;
}) {
  const [files, setFiles] = useState<ProjectFile[]>([]);
  const [missing, setMissing] = useState(false);

  useEffect(() => {
    const timer = setTimeout(() => {
      api.files(execution.execution_id).then((r) => {
        setFiles(r.files);
        setMissing(!!r.missing);
      }).catch(() => setFiles([]));
    }, version ? 600 : 0);
    return () => clearTimeout(timer);
  }, [execution.execution_id, Math.floor(version / 10)]); // eslint-disable-line react-hooks/exhaustive-deps

  const touched = useMemo(() => {
    const map = new Map<string, number>();
    for (const e of events) {
      if (e.kind === "tool_start" && ["write", "edit"].includes(e.data.tool) && e.data.input?.path) {
        const path = relativePath(String(e.data.input.path), execution);
        map.set(path, (map.get(path) ?? 0) + 1);
      }
    }
    return map;
  }, [events, execution]);

  if (missing) return <div className="empty-state">La carpeta del proyecto ya no existe.</div>;
  const recent = [...files].sort((a, b) => b.mtime - a.mtime);

  return (
    <div className="files">
      <button className="btn primary full" onClick={() => onOpen(null)}>Abrir explorador (estilo nvim)</button>
      <p className="muted small">{files.length} archivos · más recientes primero · ● modificado por el agente</p>
      <ul>
        {recent.map((file) => (
          <li key={file.path}>
            <button className="file" onClick={() => onOpen(file.path)}>
              <span className="file-path">
                {touched.has(file.path) && <b className="tree-mark">● </b>}
                {file.path}
              </span>
              <span className="muted small">{bytes(file.size)}</span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
