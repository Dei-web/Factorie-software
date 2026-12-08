import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { CodeView } from "../code/CodeView";
import { short } from "../format";
import { Markdown } from "./Markdown";
import type { ExecutionSummary, PendingInterrupt, WebStatus } from "../types";

interface Props {
  web: WebStatus | null;
  selected: ExecutionSummary | null;
  /** Pregunta que el agente dejó en su respuesta final: se contesta con un mensaje normal. */
  openQuestion: string | null;
  onStatus: (status: WebStatus) => void;
  onGoToWeb: () => void;
  onNew: () => void;
}

/** Envía tareas a la conversación "web", responde preguntas, aprueba comandos y detiene tareas. */
export function Composer({ web, selected, openQuestion, onStatus, onGoToWeb, onNew }: Props) {
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [menu, setMenu] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  const pending = web?.pending ?? [];
  const current: PendingInterrupt | undefined = pending[0];
  const question = current?.kind === "question" ? current : undefined;
  const approval = current?.kind === "approval" ? current : undefined;
  const busy = !!web?.busy;
  // Un mensaje del agente pausado tiene prioridad; mientras trabaja, la pregunta ya está contestada.
  const asking = question?.message ?? (!current && !busy && openQuestion ? web?.last_response || openQuestion : null);

  useEffect(() => {
    if (!menu) return;
    const close = (e: MouseEvent) => {
      if (!menuRef.current?.contains(e.target as Node)) setMenu(false);
    };
    window.addEventListener("mousedown", close);
    return () => window.removeEventListener("mousedown", close);
  }, [menu]);

  const run = async (action: () => Promise<WebStatus>, clear = true) => {
    setError(null);
    setSending(true);
    setMenu(false);
    try {
      onStatus(await action());
      if (clear) setText("");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSending(false);
    }
  };

  const submit = () => {
    const value = text.trim();
    if (!value || busy || approval) return;
    void run(() => (question ? api.reply({ interrupt_id: question.id, text: value }) : api.send(value)));
  };

  const decide = (approved: boolean, always = false) =>
    approval && void run(() => api.reply({ interrupt_id: approval.id, approved, always }), false);

  return (
    <section className={`composer ${current || asking ? "has-pending" : ""}`}>
      <div className="composer-status">
        {busy && <span className="status-icon dot dot-running" aria-hidden />}
        <span>
          {web?.project ? (
            <>Conversación en <b>{web.project}</b></>
          ) : (
            "Nueva conversación · se creará un proyecto"
          )}
          {busy && (web?.stopping ? " · deteniendo…" : " · el agente está trabajando…")}
          {pending.length > 1 && ` · ${pending.length} pendientes`}
        </span>
        {web?.execution_id && web.execution_id !== selected?.execution_id && (
          <button className="link" onClick={onGoToWeb}>ver su flujo</button>
        )}
      </div>

      {asking && (
        <div className="pending">
          <span className="pending-tag">El agente pregunta</span>
          <div className="pending-body" tabIndex={0}><Markdown text={asking} /></div>
        </div>
      )}

      {approval && (
        <div className="pending approval">
          <span className="pending-tag">Aprobación requerida · {approval.details.tool}</span>
          <p>{approval.message}</p>
          {approval.details.command ? (
            <CodeView code={approval.details.command} path="cmd.sh" compact />
          ) : (
            <pre className="approval-input">{JSON.stringify(approval.details.input, null, 2)}</pre>
          )}
          <div className="approval-actions">
            <button className="btn primary" disabled={sending} onClick={() => decide(true)}>Aprobar</button>
            <button className="btn danger" disabled={sending} onClick={() => decide(false)}>Rechazar</button>
            {approval.details.command && (
              <button className="btn" disabled={sending} onClick={() => decide(true, true)} title="Añade este comando exacto a las reglas de terminal como permitido">
                Aprobar siempre
              </button>
            )}
            <span className="muted small">regla: <code>{approval.details.rule}</code></span>
          </div>
        </div>
      )}

      {web?.last_error && <div className="composer-error">Último error: {short(web.last_error, 220)}</div>}
      {error && <div className="composer-error">{error}</div>}

      {!approval && (
        <form
          className="composer-form"
          onSubmit={(e) => {
            e.preventDefault();
            submit();
          }}
        >
          <label className="composer-input">
            <span className="sr-only">{asking ? "Respuesta" : "Nueva tarea"}</span>
            <textarea
              rows={asking ? 3 : 1}
              value={text}
              disabled={busy}
              placeholder={asking ? "Responde al agente…  (Ctrl+Enter)" : "Describe una tarea para Factorie-IA…  (Ctrl+Enter)"}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) submit();
              }}
            />
          </label>
          {busy ? (
            <button type="button" className="btn danger tall" disabled={web?.stopping} onClick={() => void run(api.stop, false)}>
              {web?.stopping ? "Deteniendo…" : "Detener"}
            </button>
          ) : (
            <button type="submit" className="btn primary tall" disabled={sending || !text.trim()}>
              {asking ? "Responder" : "Enviar"}
            </button>
          )}
          <div className="menu-wrap" ref={menuRef}>
            <button
              type="button"
              className="btn icon tall"
              aria-label="Más opciones"
              aria-expanded={menu}
              onClick={() => setMenu((v) => !v)}
            >
              ⋯
            </button>
            {menu && (
              <div className="menu" role="menu">
                <button role="menuitem" disabled={busy || sending} onClick={() => void run(async () => {
                    const status = await api.reset();
                    onNew();
                    return status;
                  }, false)}>
                  Nueva conversación
                  <small>Empieza de cero en un proyecto nuevo</small>
                </button>
                <button
                  role="menuitem"
                  disabled={busy || sending || !selected}
                  onClick={() => selected && void run(() => api.useProject(selected.project_name), false)}
                >
                  Trabajar en {selected ? selected.project_name : "este proyecto"}
                  <small>La siguiente tarea continúa sobre esa carpeta</small>
                </button>
              </div>
            )}
          </div>
        </form>
      )}
    </section>
  );
}
