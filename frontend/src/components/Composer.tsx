import { useState } from "react";
import { api } from "../api";
import { CodeView } from "../code/CodeView";
import { short } from "../format";
import type { ExecutionSummary, PendingInterrupt, WebStatus } from "../types";

interface Props {
  web: WebStatus | null;
  selected: ExecutionSummary | null;
  onStatus: (status: WebStatus) => void;
  onGoToWeb: () => void;
}

/** Envía tareas a la conversación "web", responde preguntas, aprueba comandos y detiene tareas. */
export function Composer({ web, selected, onStatus, onGoToWeb }: Props) {
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);

  const pending = web?.pending ?? [];
  const current: PendingInterrupt | undefined = pending[0];
  const question = current?.kind === "question" ? current : undefined;
  const approval = current?.kind === "approval" ? current : undefined;
  const busy = !!web?.busy;

  const run = async (action: () => Promise<WebStatus>, clear = true) => {
    setError(null);
    setSending(true);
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
    <section className={`composer ${current ? "has-pending" : ""}`}>
      <div className="composer-status">
        <span className={`state-dot ${busy ? "s-running" : current ? "s-waiting" : "s-done"}`} />
        <span>
          Conversación web
          {web?.project ? <> · proyecto <b>{web.project}</b></> : " · proyecto nuevo"}
          {busy && (web?.stopping ? " · deteniendo…" : " · el agente está trabajando…")}
          {pending.length > 1 && ` · ${pending.length} pendientes`}
        </span>
        {web?.execution_id && web.execution_id !== selected?.execution_id && (
          <button className="link" onClick={onGoToWeb}>ver su flujo</button>
        )}
      </div>

      {question && (
        <div className="pending">
          <span className="pending-tag">El agente pregunta</span>
          <p>{question.message}</p>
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
          <textarea
            rows={2}
            value={text}
            disabled={busy}
            placeholder={question ? "Responde al agente…" : "Describe una tarea para Factorie-IA…  (Ctrl+Enter para enviar)"}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) submit();
            }}
          />
          <div className="composer-actions">
            {busy ? (
              <button type="button" className="btn danger" disabled={web?.stopping} onClick={() => void run(api.stop, false)}>
                {web?.stopping ? "Deteniendo…" : "Detener"}
              </button>
            ) : (
              <button type="submit" className="btn primary" disabled={sending || !text.trim()}>
                {question ? "Responder" : "Enviar"}
              </button>
            )}
            <button
              type="button"
              className="btn"
              disabled={busy || sending}
              title="Empieza una conversación y un proyecto nuevos"
              onClick={() => void run(api.reset, false)}
            >
              Nueva
            </button>
            <button
              type="button"
              className="btn"
              disabled={busy || sending || !selected}
              title="La siguiente tarea trabajará sobre el proyecto seleccionado"
              onClick={() => selected && void run(() => api.useProject(selected.project_name), false)}
            >
              Usar este proyecto
            </button>
          </div>
        </form>
      )}
    </section>
  );
}
