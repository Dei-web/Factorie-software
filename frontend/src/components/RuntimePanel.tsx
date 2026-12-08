import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api";
import type { ExecutionSummary, RuntimeStatus } from "../types";

const STATE = {
  running: { label: "En marcha", tone: "ok" },
  stopped: { label: "Parado", tone: "idle" },
  missing: { label: "Sin crear", tone: "idle" },
};
const NETWORK = { controlled: "Dominios permitidos", open: "Abierta", none: "Sin red" };
const POLL_MS = 3000;

/** Contenedor del proyecto: estado, consumo, ejecutar la app, parar, recrear y dominios bloqueados. */
export function RuntimePanel({ execution }: { execution: ExecutionSummary }) {
  const id = execution.execution_id;
  const storageKey = `runtime.run.${execution.project_name}`;
  const [status, setStatus] = useState<RuntimeStatus | null>(null);
  const [stats, setStats] = useState<{ cpu: string; memory: string; pids: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [offline, setOffline] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [form, setForm] = useState<{ command: string; port: string } | null>(() => {
    try {
      return JSON.parse(localStorage.getItem(storageKey) ?? "null");
    } catch {
      return null;
    }
  });
  // Descarta las lecturas que empezaron antes de una acción: llegarían con el estado anterior.
  const version = useRef(0);
  const log = useRef<HTMLPreElement>(null);

  const refresh = useCallback(async () => {
    const started = version.current;
    try {
      const next = await api.runtime(id);
      if (started !== version.current) return;
      setStatus(next);
      setOffline(null);
      const usage = next.state === "running" ? (await api.runtimeStats(id)).stats : null;
      if (started === version.current) setStats(usage);
    } catch (e) {
      if (started === version.current) setOffline(e instanceof Error ? e.message : String(e));
    }
  }, [id]);

  useEffect(() => {
    let timer: number | undefined;
    let closed = false;
    const loop = async () => {
      if (!document.hidden) await refresh();
      if (!closed) timer = window.setTimeout(() => void loop(), POLL_MS);
    };
    void loop();
    return () => {
      closed = true;
      version.current++;
      clearTimeout(timer);
    };
  }, [refresh]);

  const app = status?.app ?? null;
  useEffect(() => {
    if (log.current) log.current.scrollTop = log.current.scrollHeight;
  }, [app?.log]);

  const act = async (name: string, action: () => Promise<RuntimeStatus | void>) => {
    version.current++;
    setBusy(name);
    setError(null);
    try {
      const next = await action();
      version.current++;
      if (next) setStatus(next);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
      void refresh();
    }
  };

  if (!status) return offline ? <div className="test-result err">{offline}</div> : <p className="muted small">Consultando Docker…</p>;
  if (status.mode === "local") {
    return (
      <div className="runtime">
        <div className="test-result err">Modo «Mi máquina»: los proyectos se ejecutan sin aislamiento.</div>
        <p className="muted small">Cámbialo en Configuración → Contenedor para usar contenedores.</p>
      </div>
    );
  }

  const { policy } = status;
  const state = STATE[status.state ?? "missing"];
  const current = form ?? {
    command: status.suggestion?.command ?? "",
    port: String(status.suggestion?.port ?? 8000),
  };
  const appAlive = app !== null && app.state !== "exited";
  const locked = busy !== null || !!status.missing_folder;

  const run = () => act("run", async () => {
    localStorage.setItem(storageKey, JSON.stringify(current));
    return api.runtimeRun(id, current.command, Number(current.port));
  });

  return (
    <div className="runtime">
      {offline && <div className="test-result err">{offline}</div>}
      {error && <div className="test-result err" role="alert">{error}</div>}
      {status.missing_folder && <div className="test-result err">La carpeta del proyecto ya no existe.</div>}

      <section>
        <header>
          <h4>Contenedor</h4>
          <span className={`state-chip tone-${state.tone}`}>{state.label}</span>
        </header>
        <div className="meta-grid">
          <span>Nombre</span><span className="mono ellipsis" title={status.container}>{status.container}</span>
          <span>Red</span><span>{NETWORK[policy.network]}</span>
          <span>CPU</span><span className="mono">{stats ? `${stats.cpu} · ` : ""}límite {policy.cpus} {policy.cpus === 1 ? "núcleo" : "núcleos"}</span>
          <span>Memoria</span><span className="mono">{stats ? stats.memory : `límite ${policy.memory}`}</span>
          <span>Procesos</span><span className="mono">{stats ? `${stats.pids} · ` : ""}límite {policy.pids}</span>
        </div>
        {status.outdated && <p className="warn-text small">Los permisos cambiaron: se recreará en el próximo uso.</p>}
        {status.agent_busy && <p className="muted small">El agente está trabajando aquí: no se puede parar ni recrear.</p>}
        <div className="runtime-actions">
          <button className="btn" disabled={locked || status.agent_busy || status.state !== "running"} onClick={() => void act("stop", () => api.runtimeAction(id, "stop"))}>
            {busy === "stop" ? "Parando…" : "Parar"}
          </button>
          <button
            className="btn danger"
            disabled={locked || status.agent_busy}
            onClick={() => {
              if (confirm("Se creará un contenedor nuevo. Los archivos del proyecto se conservan; se pierde lo instalado fuera de su carpeta.")) {
                void act("recreate", () => api.runtimeAction(id, "recreate"));
              }
            }}
          >
            {busy === "recreate" ? "Recreando…" : "Recrear"}
          </button>
        </div>
      </section>

      <section>
        <header>
          <h4>Aplicación</h4>
          {app && (
            <span className={`state-chip tone-${app.state === "ready" ? "ok" : app.state === "starting" ? "active" : app.exit_code ? "error" : "idle"}`}>
              {app.state === "ready" ? "Lista" : app.state === "starting" ? "Arrancando" : `Terminó (código ${app.exit_code})`}
            </span>
          )}
        </header>
        <label className="field-label-block">
          Comando
          <textarea
            className="input mono"
            rows={2}
            spellCheck={false}
            disabled={appAlive}
            placeholder="npm run dev"
            value={appAlive ? app.command : current.command}
            onChange={(e) => setForm({ ...current, command: e.target.value })}
          />
        </label>
        <div className="runtime-actions">
          <label className="runtime-port">
            Puerto
            <input
              className="input mono"
              type="number"
              min={1}
              max={65535}
              disabled={appAlive}
              value={appAlive ? app.port : current.port}
              onChange={(e) => setForm({ ...current, port: e.target.value })}
            />
          </label>
          {appAlive ? (
            <button className="btn danger" disabled={locked} onClick={() => void act("stop-app", () => api.runtimeAction(id, "stop-app"))}>
              {busy === "stop-app" ? "Deteniendo…" : "Detener"}
            </button>
          ) : (
            <button className="btn primary" disabled={locked || !current.command.trim()} onClick={() => void run()}>
              {busy === "run" ? "Preparando…" : "Ejecutar"}
            </button>
          )}
          {app?.state === "ready" && app.url && (
            <a className="btn primary" href={app.url} target="_blank" rel="noopener noreferrer">Abrir ↗</a>
          )}
        </div>
        {app?.state === "starting" && <p className="muted small">Esperando a que responda en el puerto {app.port}…</p>}
        {app && <pre className="runtime-log" ref={log} tabIndex={0} aria-label="Registro de la aplicación">{app.log || "Sin salida todavía."}</pre>}
      </section>

      {policy.network === "controlled" && (
        <section>
          <header><h4>Dominios bloqueados</h4></header>
          {status.blocked?.length ? (
            <>
              <p className="muted small">Intentos de todos los proyectos desde que arrancó el proxy. Autoriza solo los que reconozcas.</p>
              <ul className="blocked-list">
                {status.blocked.map((b) => (
                  <li key={b.domain}>
                    <span className="mono ellipsis" title={b.domain}>{b.domain}</span>
                    <span className="muted small">×{b.count}</span>
                    <button
                      className="btn"
                      disabled={busy !== null}
                      onClick={() => {
                        if (confirm(`¿Permitir que todos los proyectos se conecten a ${b.domain}?`)) {
                          void act("allow", async () => { await api.allowDomain(b.domain); });
                        }
                      }}
                    >
                      Autorizar
                    </button>
                  </li>
                ))}
              </ul>
            </>
          ) : (
            <p className="muted small">Ninguno.</p>
          )}
        </section>
      )}
    </div>
  );
}
