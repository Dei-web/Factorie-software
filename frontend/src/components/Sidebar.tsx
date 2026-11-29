import { useMemo, useState } from "react";
import { ago } from "../format";
import type { ExecutionSummary } from "../types";
import { StatusIcon, executionTone } from "./StatusIcon";

interface Props {
  executions: ExecutionSummary[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  follow: boolean;
  onFollow: (value: boolean) => void;
}

interface ProjectGroup {
  name: string;
  executions: ExecutionSummary[]; // más reciente primero
  lastTs: number;
}

function dayLabel(ts: number): string {
  const date = new Date(ts * 1000);
  const today = new Date();
  const yesterday = new Date();
  yesterday.setDate(today.getDate() - 1);
  if (date.toDateString() === today.toDateString()) return "HOY";
  if (date.toDateString() === yesterday.toDateString()) return "AYER";
  return date.toLocaleDateString("es", { day: "numeric", month: "long" }).toUpperCase();
}

/** Resumen de una línea para la tarjeta del proyecto. */
function summaryLine(execution: ExecutionSummary): string {
  const when = ago(execution.last_ts);
  if (execution.state === "running") return `Trabajando · ${when}`;
  if (execution.state === "waiting") return `Espera tu respuesta · ${when}`;
  if (execution.state === "idle") return "Sin eventos registrados";
  if (execution.state === "error") return `Falló (${execution.errors} errores) · ${when}`;
  if (execution.subagents > 0) return `${execution.subagents} subagentes · ${execution.tools} tools · ${when}`;
  if (execution.errors > 0) {
    return `Completada con ${execution.errors} ${execution.errors === 1 ? "incidencia" : "incidencias"} · ${when}`;
  }
  if (execution.runs > 1) return `${execution.runs} peticiones · ${when}`;
  return `Completada · ${when}`;
}

export function Sidebar({ executions, selectedId, onSelect, follow, onFollow }: Props) {
  const [query, setQuery] = useState("");

  // Agrupa por día (de la última actividad) y, dentro, por proyecto.
  const grouped = useMemo(() => {
    const q = query.trim().toLowerCase();
    const filtered = q
      ? executions.filter((e) => `${e.project_name} ${e.title ?? ""}`.toLowerCase().includes(q))
      : executions;
    const projects = new Map<string, ProjectGroup>();
    for (const execution of filtered) {
      const group = projects.get(execution.project_name) ?? { name: execution.project_name, executions: [], lastTs: 0 };
      group.executions.push(execution);
      group.lastTs = Math.max(group.lastTs, execution.last_ts ?? 0);
      projects.set(execution.project_name, group);
    }
    const byDay = new Map<string, ProjectGroup[]>();
    const idle: ProjectGroup[] = [];
    for (const group of [...projects.values()].sort((a, b) => b.lastTs - a.lastTs)) {
      group.executions.sort((a, b) => (b.last_ts ?? 0) - (a.last_ts ?? 0));
      // Proyectos sin ningún evento (anteriores al panel): aparte y plegados.
      if (!group.lastTs) {
        idle.push(group);
        continue;
      }
      const label = dayLabel(group.lastTs);
      byDay.set(label, [...(byDay.get(label) ?? []), group]);
    }
    return { days: [...byDay.entries()], idle };
  }, [executions, query]);
  const [showIdle, setShowIdle] = useState(false);
  const { days, idle } = grouped;

  const renderGroup = (group: ProjectGroup) => {
    // Dentro de un proyecto, las ejecuciones sin eventos se resumen en una línea.
    const withEvents = group.executions.filter((e) => e.state !== "idle");
    const hiddenIdle = group.executions.length - withEvents.length;
    const visible = withEvents.length ? withEvents : group.executions.slice(0, 1);
    const latest = visible[0];
    const selected = group.executions.some((e) => e.execution_id === selectedId);
    const multiple = visible.length > 1;
    return (
      <div key={group.name} className={`project-card ${selected ? "selected" : ""}`}>
        <button className="project-main" onClick={() => onSelect(latest.execution_id)} title={latest.title ?? undefined}>
          <StatusIcon tone={executionTone(latest)} />
          <span className="project-name">{group.name}</span>
        </button>
        {multiple ? (
          <div className="project-runs">
            {visible.map((execution, index) => (
              <button
                key={execution.execution_id}
                className={`run-line tone-${executionTone(execution)} ${execution.execution_id === selectedId ? "active" : ""}`}
                onClick={() => onSelect(execution.execution_id)}
                title={execution.title ?? undefined}
              >
                #{group.executions.length - index} {summaryLine(execution)}
              </button>
            ))}
          </div>
        ) : (
          <button className="project-sub" onClick={() => onSelect(latest.execution_id)}>
            {summaryLine(latest)}
          </button>
        )}
        {hiddenIdle > 0 && withEvents.length > 0 && (
          <span className="run-line more">+{hiddenIdle} anteriores sin eventos</span>
        )}
      </div>
    );
  };

  return (
    <aside className="sidebar">
      <label className="field-label-block">
        Buscar proyecto
        <input
          className="search"
          type="search"
          placeholder="red-neuronal, api-go…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
      </label>
      <label className="follow" title="Saltar automáticamente a la ejecución que empiece a trabajar">
        <input type="checkbox" checked={follow} onChange={(e) => onFollow(e.target.checked)} />
        Seguir la ejecución activa
      </label>

      <div className="project-list">
        {days.map(([day, groups]) => (
          <section key={day} className="day-group">
            <h2 className="day-label">PROYECTOS · {day}</h2>
            {groups.map(renderGroup)}
          </section>
        ))}
        {idle.length > 0 && (
          <section className="day-group">
            <button className="idle-toggle" onClick={() => setShowIdle((v) => !v)} aria-expanded={showIdle}>
              {showIdle ? "▾" : "▸"} SIN EVENTOS · {idle.length} {idle.length === 1 ? "PROYECTO" : "PROYECTOS"}
            </button>
            {showIdle && idle.map(renderGroup)}
          </section>
        )}
        {!days.length && !idle.length && <p className="empty">No hay ejecuciones todavía.</p>}
      </div>
      <p className="sidebar-foot">Las ejecuciones previas al panel no tienen eventos.</p>
    </aside>
  );
}
