import { duration, tokens } from "../format";
import type { FlowModel } from "../model";

export function Kpis({ model }: { model: FlowModel }) {
  const t = model.totals;
  const { recovered, open } = t.incidents;
  const incidents = recovered + open;
  const incidentTone = open > 0 ? "bad" : incidents > 0 ? "warn" : "";

  return (
    <section className="kpis">
      <div className="kpi">
        <span className="kpi-label">Duración</span>
        <span className="kpi-value">{duration(t.active)}</span>
        {model.running && <span className="kpi-hint">en curso</span>}
      </div>
      <div className="kpi">
        <span className="kpi-label">Tokens</span>
        <span className="kpi-value">{tokens(t.tokens.total)}</span>
        <span className="kpi-hint">{tokens(t.tokens.input)} in · {tokens(t.tokens.output)} out</span>
      </div>
      <div className="kpi">
        <span className="kpi-label">Llamadas</span>
        <span className="kpi-value">{t.modelCalls}</span>
        <span className="kpi-hint">al modelo</span>
      </div>
      <div className="kpi">
        <span className="kpi-label">Tools</span>
        <span className="kpi-value">{t.toolCalls}</span>
        <span className="kpi-hint">
          {t.toolOk} ok{t.toolErrors ? ` · ${t.toolErrors} ${t.toolErrors === 1 ? "error" : "errores"}` : ""}
        </span>
      </div>
      <div className={`kpi ${incidentTone}`}>
        <span className="kpi-label">Incidencias</span>
        <span className="kpi-value">{incidents}</span>
        <span className="kpi-hint">
          {incidents === 0
            ? "ninguna"
            : open > 0
              ? `${open} sin resolver${recovered ? ` · ${recovered} recuperada${recovered === 1 ? "" : "s"}` : ""}`
              : recovered === 1 ? "recuperada" : "recuperadas"}
          {model.budgetExceeded ? " · presupuesto agotado" : ""}
        </span>
      </div>
    </section>
  );
}

/** Barra de reparto del tiempo del agente principal: modelo / tools / resto. */
export function TimeSplit({ model }: { model: FlowModel }) {
  const t = model.totals;
  const total = Math.max(t.active, 0.001);
  const modelTime = Math.min(t.rootModelTime, total);
  const toolTime = Math.min(t.rootToolTime, total - modelTime);
  const other = Math.max(0, total - modelTime - toolTime);
  const pct = (v: number) => `${(v / total) * 100}%`;
  const requests = t.requests;

  return (
    <div className="time-split">
      <div className="time-split-head">
        <span>Reparto del tiempo</span>
        <span>
          {requests} {requests === 1 ? "petición" : "peticiones"} · {t.subagents}{" "}
          {t.subagents === 1 ? "subagente" : "subagentes"}
        </span>
      </div>
      <div className="time-bar" role="img" aria-label={`Modelo ${duration(modelTime)}, tools ${duration(toolTime)}, otros ${duration(other)}`}>
        <i className="seg-model" style={{ width: pct(modelTime) }} />
        <i className="seg-tool" style={{ width: pct(toolTime) }} />
        <i className="seg-other" style={{ width: pct(other) }} />
      </div>
      <div className="time-legend">
        <span><i className="seg-model" />Modelo {duration(modelTime)}</span>
        <span><i className="seg-tool" />Tools {duration(toolTime)}</span>
        <span><i className="seg-other" />Otros {duration(other)}</span>
      </div>
    </div>
  );
}
