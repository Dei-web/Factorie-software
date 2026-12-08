import { useEffect, useMemo, useState } from "react";
import { Composer } from "./components/Composer";
import { EventLog, FILTERS, type EventFilter } from "./components/EventLog";
import { FlowGraph, FlowLegend } from "./components/FlowGraph";
import { Inspector, type Tab } from "./components/Inspector";
import { Kpis, TimeSplit } from "./components/Kpis";
import { Sidebar } from "./components/Sidebar";
import { Timeline } from "./components/Timeline";
import { ago, short } from "./format";
import type { FlowModel } from "./model";
import type { ExecutionState } from "./types";
import { buildModel, splitRuns } from "./model";
import type { Selection, Span } from "./types";
import { useFlowData } from "./useFlowData";
import { FileExplorer } from "./code/FileExplorer";
import { SettingsPage } from "./settings/SettingsPage";

type View = "flow" | "settings";

function usePanel(key: string): [boolean, () => void] {
  const [open, setOpen] = useState(() => localStorage.getItem(key) !== "0");
  return [open, () => setOpen((v) => { localStorage.setItem(key, v ? "0" : "1"); return !v; })];
}

const LIVE_LABEL = { connecting: "Conectando", live: "En vivo", offline: "Sin conexión" };

function capitalize(text: string | null | undefined): string {
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : "";
}

/** «Completada · 1 incidencia recuperada», «En curso», «Falló · 3 sin resolver»… */
function ExecutionStatusChip({ model, state }: { model: FlowModel; state: ExecutionState }) {
  const { recovered, open } = model.totals.incidents;
  const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
  let tone = "ok";
  let label = "Completada";
  if (state === "running") [tone, label] = ["active", "En curso"];
  else if (state === "waiting") [tone, label] = ["waiting", "Esperando tu respuesta"];
  else if (state === "idle") [tone, label] = ["idle", "Sin eventos"];
  else if (state === "error" || open > 0) {
    tone = "error";
    label = `${state === "error" ? "Falló" : "Completada"} · ${plural(open, "incidencia sin resolver", "incidencias sin resolver")}`;
  } else if (recovered > 0) {
    tone = "warn";
    label = `Completada · ${plural(recovered, "incidencia recuperada", "incidencias recuperadas")}`;
  }
  return <span className={`state-chip tone-${tone}`}>{label}</span>;
}

export default function App() {
  const data = useFlowData();
  const [runIndex, setRunIndex] = useState<number | "all">("all");
  const [filter, setFilter] = useState<EventFilter>("all");
  const [search, setSearch] = useState("");
  const [agentFilter, setAgentFilter] = useState<string | null>(null);
  const [selection, setSelection] = useState<Selection | null>(null);
  const [tab, setTab] = useState<Tab>("detail");
  const [now, setNow] = useState(() => Date.now() / 1000);
  const [view, setView] = useState<View>(() => (location.hash === "#config" ? "settings" : "flow"));
  const [leftOpen, toggleLeft] = usePanel("panel.left");
  const [rightOpen, toggleRight] = usePanel("panel.right");
  const [explorer, setExplorer] = useState<{ path: string | null } | null>(null);

  useEffect(() => {
    history.replaceState(null, "", view === "settings" ? "#config" : "#");
  }, [view]);

  useEffect(() => {
    const onHash = () => setView(location.hash === "#config" ? "settings" : "flow");
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  // Atajos: Alt+1 / Alt+2 abren o cierran los paneles laterales, Alt+E el explorador.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!e.altKey) return;
      if (e.key === "1") { e.preventDefault(); toggleLeft(); }
      if (e.key === "2") { e.preventDefault(); toggleRight(); }
      if (e.key.toLowerCase() === "e" && data.selectedId) { e.preventDefault(); setExplorer({ path: null }); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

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
  // El modo se decide al principio de la conversación: se busca en todos los eventos.
  const fullModel = useMemo(() => buildModel(data.events), [data.events]);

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
          <button className={`panel-toggle ${leftOpen ? "on" : ""}`} onClick={toggleLeft} title="Mostrar/ocultar ejecuciones (Alt+1)" aria-label="Panel de ejecuciones">
            <svg viewBox="0 0 16 16" width="16" height="16"><rect x="1.5" y="2.5" width="13" height="11" rx="2" fill="none" stroke="currentColor" /><rect x="2" y="3" width="4" height="10" fill="currentColor" opacity={leftOpen ? 0.9 : 0.2} /></svg>
          </button>
          <span className="brand-mark" aria-hidden />
          <strong className="brand-name">Factorie-IA</strong>
          <nav className="view-nav">
            <button className={view === "flow" ? "active" : ""} onClick={() => setView("flow")}>Flujo</button>
            <button className={view === "settings" ? "active" : ""} onClick={() => setView("settings")}>Configuración</button>
          </nav>
        </div>
        <div className="topbar-meta">
          {data.overview?.model && <span className="meta-pill">{data.overview.model}</span>}
          <span className={`live live-${data.live}`}>
            <i />
            {LIVE_LABEL[data.live]}
          </span>
          {view === "flow" && (
            <button className={`panel-toggle ${rightOpen ? "on" : ""}`} onClick={toggleRight} title="Mostrar/ocultar inspector (Alt+2)" aria-label="Panel inspector">
              <svg viewBox="0 0 16 16" width="16" height="16"><rect x="1.5" y="2.5" width="13" height="11" rx="2" fill="none" stroke="currentColor" /><rect x="10" y="3" width="4" height="10" fill="currentColor" opacity={rightOpen ? 0.9 : 0.2} /></svg>
            </button>
          )}
        </div>
      </header>

      {view === "settings" ? (
        <SettingsPage />
      ) : (
      <div className={`layout ${leftOpen ? "" : "no-left"} ${rightOpen ? "" : "no-right"}`}>
        {leftOpen && <Sidebar
          executions={data.overview?.executions ?? []}
          selectedId={data.selectedId}
          onSelect={(id) => void data.select(id)}
          follow={data.follow}
          onFollow={data.setFollow}
        />}

        <main className="main">
          <section className="exec-header">
            {execution ? (
              <>
                <div className="exec-chips">
                  <ExecutionStatusChip model={fullModel} state={execution.state} />
                  {fullModel.routing && (
                    <span
                      className="soft-chip"
                      title={[fullModel.routing.reason, ...(fullModel.routing.signals ?? [])].join("\n")}
                    >
                      {fullModel.routing.mode === "team" ? "Equipo de especialistas" : "Agente único"}
                      {fullModel.routing.configured === "auto" ? " · auto" : ""}
                    </span>
                  )}
                  <span className="muted small">{ago(execution.last_ts)}</span>
                  <div className="exec-actions">
                    <button className="btn" onClick={() => setExplorer({ path: null })} title="Explorador de archivos (Alt+E)">
                      Archivos
                    </button>
                  </div>
                </div>
                <h1 className="exec-task">{capitalize(execution.title) || execution.project_name}</h1>
                <div className="exec-slug">{execution.project_name}</div>
                {runs.length > 1 && (
                  <div className="runs" role="tablist" aria-label="Peticiones">
                    <button className={`chip ${runIndex === "all" ? "active" : ""}`} onClick={() => setRunIndex("all")}>
                      Todas
                    </button>
                    {runs.map((run) => (
                      <button
                        key={run.index}
                        className={`chip run-chip ${runIndex === run.index ? "active" : ""}`}
                        onClick={() => {
                          setRunIndex(run.index);
                          setSelection(null);
                        }}
                        title={run.prompt || run.title}
                      >
                        <span className={`state-dot s-${run.status}`} />#{run.index + 1} {short(run.prompt || run.title, 30)}
                      </button>
                    ))}
                  </div>
                )}
              </>
            ) : (
              <h1 className="exec-task">Nueva conversación</h1>
            )}
          </section>

          {data.loading && !data.events.length ? (
            <div className="panel empty-state">Cargando eventos…</div>
          ) : !data.selectedId ? (
            <div className="panel empty-state big">
              <h3>Empieza un proyecto nuevo</h3>
              <p className="muted">Describe la tarea abajo y el flujo aparecerá aquí, o elige un proyecto anterior en la lista.</p>
            </div>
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
              <TimeSplit model={model} />

              <section className="panel">
                <div className="panel-head">
                  <div>
                    <h3>Mapa de interacción</h3>
                    <p className="muted small">Quién delega en quién, qué tools usa cada agente y dónde falla. Clic en un agente para filtrar.</p>
                  </div>
                  <FlowLegend model={model} />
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
            openQuestion={data.overview?.executions.find((e) => e.execution_id === data.web?.execution_id)?.question ?? null}
            onStatus={(status) => {
              data.setWeb(status);
              void data.refreshOverview();
            }}
            onNew={() => {
              data.startNew(data.web?.execution_id ?? null);
              setTab("detail");
            }}
            onGoToWeb={() => data.web?.execution_id && void data.select(data.web.execution_id)}
          />
        </main>

        {rightOpen && <Inspector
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
          onOpenFile={(path) => setExplorer({ path })}
        />}
      </div>
      )}

      {explorer && execution && (
        <FileExplorer
          executionId={execution.execution_id}
          projectName={execution.project_name}
          events={data.events}
          initialPath={explorer.path}
          onClose={() => setExplorer(null)}
        />
      )}
    </div>
  );
}
