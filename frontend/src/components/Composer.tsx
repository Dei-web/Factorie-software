import { useState } from "react";
import { api } from "../api";
import { short } from "../format";
import type { ExecutionSummary, WebStatus } from "../types";

interface Props {
  web: WebStatus | null;
  selected: ExecutionSummary | null;
  onStatus: (status: WebStatus) => void;
  onGoToWeb: () => void;
}

/** Envía tareas a la conversación "web" y responde cuando el agente pregunta (handoff). */
export function Composer({ web, selected, onStatus, onGoToWeb }: Props) {
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);

  const pending = web?.pending;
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
    if (!value || busy) return;
    void run(() => (pending ? api.reply(value) : api.send(value)));
  };

  return (
    <section className={`composer ${pending ? "has-pending" : ""}`}>
      <div className="composer-status">
        <span className={`state-dot ${busy ? "s-running" : pending ? "s-waiting" : "s-done"}`} />
        <span>
          Conversación web
          {web?.project ? <> · proyecto <b>{web.project}</b></> : " · proyecto nuevo"}
          {busy && " · el agente está trabajando…"}
        </span>
        {web?.execution_id && web.execution_id !== selected?.execution_id && (
          <button className="link" onClick={onGoToWeb}>ver su flujo</button>
        )}
      </div>

      {pending && (
        <div className="pending">
          <span className="pending-tag">El agente pregunta</span>
          <p>{pending.question}</p>
        </div>
      )}
      {web?.last_error && <div className="composer-error">Último error: {short(web.last_error, 220)}</div>}
      {error && <div className="composer-error">{error}</div>}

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
          placeholder={pending ? "Responde al agente…" : "Describe una tarea para Factorie-IA…  (Ctrl+Enter para enviar)"}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) submit();
          }}
        />
        <div className="composer-actions">
          <button type="submit" className="btn primary" disabled={busy || sending || !text.trim()}>
            {pending ? "Responder" : "Enviar"}
          </button>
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
    </section>
  );
}
