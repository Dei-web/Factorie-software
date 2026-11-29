import { duration, tokens } from "../format";
import type { FlowModel } from "../model";

export function Kpis({ model }: { model: FlowModel }) {
  const t = model.totals;
  const items: { label: string; value: string; hint?: string; tone?: string }[] = [
    { label: "Duración", value: duration(t.duration), hint: model.running ? "en curso" : undefined },
    { label: "Peticiones", value: String(t.requests) },
    { label: "Subagentes", value: String(t.subagents) },
    { label: "Llamadas al modelo", value: String(t.modelCalls), hint: duration(t.modelTime) },
    { label: "Tools", value: String(t.toolCalls), hint: duration(t.toolTime) },
    {
      label: "Tokens",
      value: tokens(t.tokens.total),
      hint: `${tokens(t.tokens.input)} entrada · ${tokens(t.tokens.output)} salida`,
    },
    {
      label: "Fallos",
      value: String(t.errors),
      tone: t.errors ? "bad" : "good",
      hint: model.budgetExceeded ? "presupuesto agotado" : undefined,
    },
  ];
  return (
    <section className="kpis">
      {items.map((item) => (
        <div key={item.label} className={`kpi ${item.tone ?? ""}`}>
          <span className="kpi-label">{item.label}</span>
          <span className="kpi-value">{item.value}</span>
          {item.hint && <span className="kpi-hint">{item.hint}</span>}
        </div>
      ))}
    </section>
  );
}
