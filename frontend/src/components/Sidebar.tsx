import { useMemo, useState } from "react";
import { ago, STATUS_LABEL } from "../format";
import type { ExecutionSummary } from "../types";

interface Props {
  executions: ExecutionSummary[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  follow: boolean;
  onFollow: (value: boolean) => void;
}

export function Sidebar({ executions, selectedId, onSelect, follow, onFollow }: Props) {
  const [query, setQuery] = useState("");
  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return q ? executions.filter((e) => e.project_name.toLowerCase().includes(q)) : executions;
  }, [executions, query]);

  return (
    <aside className="sidebar">
      <div className="sidebar-head">
        <h2>Ejecuciones</h2>
        <label className="follow" title="Saltar automáticamente a la ejecución que empiece a trabajar">
          <input type="checkbox" checked={follow} onChange={(e) => onFollow(e.target.checked)} />
          seguir activa
        </label>
      </div>
      <input
        className="search"
        type="search"
        placeholder="Buscar proyecto…"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
      />
      <ul className="exec-list">
        {filtered.map((execution) => (
          <li key={execution.execution_id}>
            <button
              className={`exec-card ${execution.execution_id === selectedId ? "selected" : ""}`}
              onClick={() => onSelect(execution.execution_id)}
            >
              <span className={`state-dot s-${execution.state}`} aria-hidden />
              <span className="exec-main">
                <span className="exec-name">{execution.project_name}</span>
                <span className="exec-meta">
                  {STATUS_LABEL[execution.state] ?? execution.state} · {ago(execution.last_ts)}
                  {execution.conversation_key ? ` · ${execution.conversation_key}` : ""}
                </span>
              </span>
              <span className="exec-badges">
                {execution.agents > 1 && <span className="mini" title="Agentes">{execution.agents}◇</span>}
                {execution.errors > 0 && (
                  <span className="mini err" title="Fallos">
                    {execution.errors}
                  </span>
                )}
              </span>
            </button>
          </li>
        ))}
        {!filtered.length && <li className="empty">No hay ejecuciones todavía.</li>}
      </ul>
      <p className="sidebar-foot">
        Las ejecuciones anteriores al panel no tienen eventos: solo se registran las nuevas.
      </p>
    </aside>
  );
}
