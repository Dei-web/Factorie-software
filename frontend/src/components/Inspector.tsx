import { useEffect, useState } from "react";
import { api } from "../api";
import { bytes, clock, duration, short, STATUS_LABEL, tokens } from "../format";
import type { FlowModel } from "../model";
import type { ExecutionSummary, FlowEvent, ProjectFile, Selection, Span } from "../types";

export type Tab = "detail" | "errors" | "todos" | "files";

interface Props {
  tab: Tab;
  onTab: (tab: Tab) => void;
  model: FlowModel;
  execution: ExecutionSummary | null;
  selection: Selection | null;
  onSelect: (selection: Selection | null) => void;
  spansByRef: Map<string, Span>;
}

export function Inspector({ tab, onTab, model, execution, selection, onSelect, spansByRef }: Props) {
  const tabs: { id: Tab; label: string; badge?: number }[] = [
    { id: "detail", label: "Detalle" },
    { id: "errors", label: "Fallos", badge: model.errors.length },
    { id: "todos", label: "Tareas", badge: model.todos?.filter((t) => t.status !== "completed").length },
    { id: "files", label: "Archivos" },
  ];

  return (
    <aside className="inspector">
      <nav className="tabs">
        {tabs.map((t) => (
          <button key={t.id} className={`tab ${tab === t.id ? "active" : ""}`} onClick={() => onTab(t.id)}>
            {t.label}
            {!!t.badge && <span className={`badge ${t.id === "errors" ? "err" : ""}`}>{t.badge}</span>}
          </button>
        ))}
      </nav>
      <div className="tab-body">
        {tab === "detail" && <Detail model={model} execution={execution} selection={selection} onSelect={onSelect} />}
        {tab === "errors" && <Errors model={model} spansByRef={spansByRef} onSelect={(s) => { onSelect(s); onTab("detail"); }} />}
        {tab === "todos" && <Todos model={model} />}
        {tab === "files" && execution && <Files execution={execution} version={model.events.length} />}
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
    const lastEnd = [...model.events].reverse().find((e) => e.kind === "run_end" && !e.parent_agent_id);
    return (
      <div className="detail">
        <h4>Resumen de la ejecución</h4>
        {execution && (
          <>
            <Field label="Proyecto">{execution.project_name}</Field>
            <Field label="Carpeta"><code>{execution.workdir}</code></Field>
            <Field label="Execution ID"><code>{execution.execution_id}</code></Field>
          </>
        )}
        {model.pendingQuestion && <Block label="El agente pregunta" text={model.pendingQuestion} />}
        {lastEnd && <Block label="Última respuesta" text={lastEnd.data.response || lastEnd.data.error} tone={lastEnd.status === "error" ? "err" : undefined} />}
        <p className="muted small">Haz clic en un agente, una barra de la línea de tiempo o un evento para ver su detalle.</p>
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
        {span.kind === "tool" && <Block label="Entrada" text={start?.data.input} />}
        {span.kind === "tool" && <Block label="Salida" text={end?.data.output} />}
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
  if (!model.errors.length) return <div className="empty-state ok-state">Sin fallos en este tramo ✓</div>;
  // Agrupa por tool para ver qué falla más.
  const byTool = new Map<string, number>();
  for (const e of model.errors) {
    const key = e.kind === "tool_end" ? e.data.tool : e.kind === "model" ? "modelo" : e.kind;
    byTool.set(key, (byTool.get(key) ?? 0) + 1);
  }
  return (
    <div className="errors">
      <div className="err-summary">
        {[...byTool.entries()].sort((a, b) => b[1] - a[1]).map(([name, count]) => (
          <span key={name} className="tool-chip has-error">{name}<b>{count}</b></span>
        ))}
      </div>
      {[...model.errors].reverse().map((event: FlowEvent) => {
        const span = event.ref ? spansByRef.get(event.ref) : undefined;
        return (
          <button
            key={event.id}
            className="err-card"
            onClick={() => onSelect(span ? { type: "span", span } : { type: "event", event })}
          >
            <div className="err-card-head">
              <b>{event.title}</b>
              <span className="muted small">{event.agent_name} · {clock(event.ts)}</span>
            </div>
            <pre>{short(event.data.error ?? event.data.output ?? event.data.response, 400)}</pre>
          </button>
        );
      })}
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

const IMAGE = /\.(png|jpe?g|gif|webp|svg)$/i;

function Files({ execution, version }: { execution: ExecutionSummary; version: number }) {
  const [files, setFiles] = useState<ProjectFile[]>([]);
  const [missing, setMissing] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [content, setContent] = useState<string | null>(null);

  // Se recarga cuando cambian los eventos (el agente pudo escribir archivos), como mucho cada 3 s.
  useEffect(() => {
    const timer = setTimeout(() => {
      api.files(execution.execution_id).then((r) => {
        setFiles(r.files);
        setMissing(!!r.missing);
      }).catch(() => setFiles([]));
    }, version ? 600 : 0);
    return () => clearTimeout(timer);
  }, [execution.execution_id, Math.floor(version / 10)]);

  useEffect(() => {
    setContent(null);
    if (!open || IMAGE.test(open)) return;
    api.file(execution.execution_id, open).then((r) => setContent(r.content)).catch((e) => setContent(String(e)));
  }, [open, execution.execution_id]);

  if (missing) return <div className="empty-state">La carpeta del proyecto ya no existe.</div>;
  const recent = [...files].sort((a, b) => b.mtime - a.mtime);

  return (
    <div className="files">
      {open && (
        <div className="file-preview">
          <div className="block-head">
            <span>{open}</span>
            <button className="link" onClick={() => setOpen(null)}>cerrar</button>
          </div>
          {IMAGE.test(open) ? (
            <img src={api.fileUrl(execution.execution_id, open)} alt={open} />
          ) : (
            <pre>{content ?? "Cargando…"}</pre>
          )}
        </div>
      )}
      <p className="muted small">{files.length} archivos · más recientes primero</p>
      <ul>
        {recent.map((file) => (
          <li key={file.path}>
            <button className={`file ${open === file.path ? "selected" : ""}`} onClick={() => setOpen(file.path)}>
              <span className="file-path">{file.path}</span>
              <span className="muted small">{bytes(file.size)}</span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
