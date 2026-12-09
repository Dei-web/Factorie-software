import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api";
import type { ComposeService, ExecutionSummary, RuntimeStatus } from "../types";

const POLL_MS = 3000;

function serviceTone(s: ComposeService): string {
  if (s.state === "running") return s.health === "unhealthy" ? "error" : s.health === "starting" ? "active" : "ok";
  if (s.state === "restarting" || s.state === "dead") return "error";
  return "idle";
}

/** Entorno del proyecto en su máquina: su Docker Compose y la app lanzada desde el panel. */
export function RuntimePanel({ execution }: { execution: ExecutionSummary }) {
  const id = execution.execution_id;
  const storageKey = `runtime.run.${execution.project_name}`;
  const [status, setStatus] = useState<RuntimeStatus | null>(null);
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

  if (!status) return offline ? <div className="test-result err">{offline}</div> : <p className="muted small">Consultando…</p>;

  const current = form ?? {
    command: status.suggestion?.command ?? "",
    port: String(status.suggestion?.port ?? 8000),
  };
  const appAlive = app !== null && app.state !== "exited";
  const locked = busy !== null || status.missing_folder;
  const services = status.compose;
  const anyRunning = !!services?.some((s) => s.state === "running");

  const run = () => act("run", async () => {
    localStorage.setItem(storageKey, JSON.stringify(current));
    return api.runtimeRun(id, current.command, Number(current.port));
  });

  return (
    <div className="runtime">
      {offline && <div className="test-result err">{offline}</div>}
      {error && <pre className="test-result err runtime-error" role="alert">{error}</pre>}
      {status.missing_folder && <div className="test-result err">La carpeta del proyecto ya no existe.</div>}

      <section>
        <header>
          <h4>Máquina</h4>
          <span className="state-chip tone-ok">Este equipo</span>
        </header>
        <div className="meta-grid">
          <span>Carpeta</span><span className="mono ellipsis" title={status.workdir}>{status.workdir}</span>
        </div>
      </section>

      {services !== null && (
        <section>
          <header>
            <h4>Docker Compose</h4>
            <span className={`state-chip tone-${anyRunning ? "ok" : "idle"}`}>{anyRunning ? "En marcha" : "Parado"}</span>
          </header>
          {status.compose_error && <p className="err-text small">{status.compose_error}</p>}
          {services.length > 0 ? (
            <ul className="blocked-list">
              {services.map((s) => (
                <li key={s.service}>
                  <span className={`state-chip tone-${serviceTone(s)}`}>{s.service}</span>
                  <span className="muted small ellipsis" title={s.status}>{s.status || s.state}</span>
                  <span className="runtime-ports">
                    {s.ports.map((port) => (
                      <a key={port} className="mono small" href={`http://localhost:${port}`} target="_blank" rel="noopener noreferrer">
                        :{port}
                      </a>
                    ))}
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted small">Sin contenedores creados.</p>
          )}
          {status.agent_busy && <p className="muted small">El agente está trabajando aquí: espera a que termine para levantarlo o pararlo.</p>}
          <div className="runtime-actions">
            <button className="btn primary" disabled={locked || status.agent_busy} onClick={() => void act("up", () => api.runtimeAction(id, "compose-up"))}>
              {busy === "up" ? "Levantando…" : anyRunning ? "Reconstruir y levantar" : "Levantar"}
            </button>
            <button className="btn" disabled={locked || status.agent_busy || !services.length} onClick={() => void act("down", () => api.runtimeAction(id, "compose-down"))}>
              {busy === "down" ? "Parando…" : "Parar"}
            </button>
          </div>
          {busy === "up" && <p className="muted small">Construir puede tardar varios minutos la primera vez.</p>}
          <p className="muted small">Parar conserva los datos (volúmenes) del proyecto.</p>
        </section>
      )}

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
    </div>
  );
}
