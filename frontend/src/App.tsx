import { useEffect, useMemo, useState } from "react";
import { Composer } from "./components/Composer";
import { EventLog, FILTERS, type EventFilter } from "./components/EventLog";
import { FlowGraph } from "./components/FlowGraph";
import { Inspector, type Tab } from "./components/Inspector";
import { Kpis } from "./components/Kpis";
import { Sidebar } from "./components/Sidebar";
import { Timeline } from "./components/Timeline";
import { ago, short, STATUS_LABEL } from "./format";
import { buildModel, splitRuns } from "./model";
import type { Selection, Span } from "./types";
import { useFlowData } from "./useFlowData";

const LIVE_LABEL = { connecting: "conectando", live: "en vivo", offline: "sin conexión" };

export default function App() {
  const data = useFlowData();
  const [runIndex, setRunIndex] = useState<number | "all">("all");
  const [filter, setFilter] = useState<EventFilter>("all");
  const [search, setSearch] = useState("");
  const [agentFilter, setAgentFilter] = useState<string | null>(null);
  const [selection, setSelection] = useState<Selection | null>(null);
  const [tab, setTab] = useState<Tab>("detail");
  const [now, setNow] = useState(() => Date.now() / 1000);

  const runs = useMemo(() => splitRuns(data.events), [data.events]);

  // Al cambiar de ejecución: se limpia la selección y se muestra la última petición.
  useEffect(() => {
    setSelection(null);
    setAgentFilter(null);
    setRunIndex("all");
  }, [data.selectedId]);

  // Si llega una petición nueva mientras se mira la última, se sigue a la nueva.
  useEffect(() => {
    if (runs.length > 1 && typeof runIndex === "number" && runIndex === runs.length - 2) {
      const last = runs[runs.length - 1];
      if (last.status === "running") setRunIndex(runs.length - 1);
    }
  }, [runs.length]); // eslint-disable-line react-hooks/exhaustive-deps

  const scoped = runIndex === "all" ? data.events : runs[runIndex]?.events ?? data.events;
  const model = useMemo(() => buildModel(scoped, now), [scoped, now]);

  // Reloj para que las barras "en curso" crezcan mientras el agente trabaja.
  useEffect(() => {
    if (!model.running) return;
    const timer = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => clearInterval(timer);
  }, [model.running]);

  const spansByRef = useMemo(() => {
    const map = new Map<string, Span>();
    for (const span of model.spans) {
      const ref = span.startEvent?.ref ?? span.endEvent?.ref;
      if (ref && span.kind === "tool") map.set(ref, span);
    }
    return map;
  }, [model.spans]);

  const execution = data.overview?.executions.find((e) => e.execution_id === data.selectedId) ?? null;

  const selectAgent = (id: string | null) => {
    setAgentFilter(id);
    setSelection(id ? { type: "agent", agentId: id } : null);
    setTab("detail");
  };

  const selectedKey = selection?.type === "span" ? selection.span.key : null;
  const selectedEventId =
    selection?.type === "event"
      ? selection.event.id
      : selection?.type === "span"
        ? (selection.span.endEvent ?? selection.span.startEvent)?.id ?? null
        : null;

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark" aria-hidden />
          <strong>Factorie-IA</strong>
          <span className="brand-sub">flujo de agentes</span>
        </div>
        <div className="topbar-meta">
          {data.overview?.model && <span className="meta-pill">{data.overview.model}</span>}
          <span className={`live live-${data.live}`}>
            <i />
            {LIVE_LABEL[data.live]}
          </span>
        </div>
      </header>

      <div className="layout">
        <Sidebar
          executions={data.overview?.executions ?? []}
          selectedId={data.selectedId}
          onSelect={(id) => void data.select(id)}
          follow={data.follow}
          onFollow={data.setFollow}
        />

        <main className="main">
          <section className="exec-header">
            <div className="exec-title">
              <h1>{execution?.project_name ?? "Selecciona una ejecución"}</h1>
              {execution && (
                <p className="muted">
                  <span className={`status-pill p-${execution.state}`}>{STATUS_LABEL[execution.state]}</span>
                  {" "}{runs.length} {runs.length === 1 ? "petición" : "peticiones"} · última actividad {ago(execution.last_ts)}
                </p>
              )}
            </div>
            {runs.length > 0 && (
              <div className="runs" role="tablist" aria-label="Peticiones">
                <button className={`chip ${runIndex === "all" ? "active" : ""}`} onClick={() => setRunIndex("all")}>
                  Todas
                </button>
                {runs.map((run) => (
                  <button
                    key={run.index}
                    className={`chip run-chip st-${run.status} ${runIndex === run.index ? "active" : ""}`}
                    onClick={() => {
                      setRunIndex(run.index);
                      setSelection(null);
                    }}
                    title={run.prompt || run.title}
                  >
                    <span className={`state-dot s-${run.status}`} />#{run.index + 1} {short(run.prompt || run.title, 26)}
                  </button>
                ))}
              </div>
            )}
          </section>

          {data.loading && !data.events.length ? (
            <div className="panel empty-state">Cargando eventos…</div>
          ) : !data.events.length ? (
            <div className="panel empty-state big">
              <h3>Esta ejecución no tiene eventos registrados</h3>
              <p className="muted">
                El flujo se registra desde que existe el panel. Envía una tarea abajo, o lanza una desde la CLI
                (<code>uv run harness</code>) y aparecerá aquí en vivo.
              </p>
            </div>
          ) : (
            <>
              <Kpis model={model} />

              <section className="panel">
                <div className="panel-head">
                  <h3>Mapa de interacción</h3>
                  <span className="muted small">Quién delega en quién, qué tools usa cada agente y dónde falla. Clic en un agente para filtrar.</span>
                </div>
                <FlowGraph model={model} selectedAgent={agentFilter} onSelectAgent={selectAgent} />
              </section>

              <section className="panel">
                <div className="panel-head">
                  <h3>Línea de tiempo</h3>
                  <div className="legend">
                    <span><i className="lg lg-model" />modelo</span>
                    <span><i className="lg lg-tool" />tool</span>
                    <span><i className="lg lg-sub" />subagent</span>
                    <span><i className="lg lg-err" />fallo</span>
                    <span><i className="lg lg-wait" />espera usuario</span>
                  </div>
                </div>
                <Timeline
                  model={model}
                  agentFilter={agentFilter}
                  selectedKey={selectedKey}
                  onSelectSpan={(span) => {
                    setSelection({ type: "span", span });
                    setTab("detail");
                  }}
                  onSelectEvent={(event) => {
                    setSelection({ type: "event", event });
                    setTab("detail");
                  }}
                />
              </section>

              <section className="panel">
                <div className="panel-head">
                  <h3>Eventos</h3>
                  <div className="filters">
                    {FILTERS.map((f) => (
                      <button key={f.id} className={`chip ${filter === f.id ? "active" : ""}`} onClick={() => setFilter(f.id)}>
                        {f.label}
                        {f.id === "error" && model.errors.length > 0 && <span className="badge err">{model.errors.length}</span>}
                      </button>
                    ))}
                  </div>
                  {agentFilter && (
                    <button className="chip agent-chip" onClick={() => selectAgent(null)}>
                      {model.agents.find((a) => a.id === agentFilter)?.name} ✕
                    </button>
                  )}
                  <input
                    className="search small-search"
                    type="search"
                    placeholder="Filtrar texto…"
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                  />
                </div>
                <EventLog
                  events={scoped}
                  filter={filter}
                  search={search}
                  agentFilter={agentFilter}
                  selectedId={selectedEventId}
                  startTs={model.startTs}
                  onSelect={(event) => {
                    const span = event.ref ? spansByRef.get(event.ref) : undefined;
                    setSelection(span ? { type: "span", span } : { type: "event", event });
                    setTab("detail");
                  }}
                />
              </section>
            </>
          )}

          <Composer
            web={data.web}
            selected={execution}
            onStatus={(status) => {
              data.setWeb(status);
              void data.refreshOverview();
            }}
            onGoToWeb={() => data.web?.execution_id && void data.select(data.web.execution_id)}
          />
        </main>

        <Inspector
          tab={tab}
          onTab={setTab}
          model={model}
          execution={execution}
          selection={selection}
          onSelect={(s) => {
            setSelection(s);
            if (s?.type === "agent") setAgentFilter(s.agentId);
          }}
          spansByRef={spansByRef}
        />
      </div>
    </div>
  );
}
