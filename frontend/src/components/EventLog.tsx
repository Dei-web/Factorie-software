import { useMemo } from "react";
import { clock, duration, short, toolSummary } from "../format";
import { taskText } from "../model";
import type { FlowEvent } from "../types";

export type EventFilter = "all" | "error" | "tool" | "thought" | "model" | "flow";

export const FILTERS: { id: EventFilter; label: string }[] = [
  { id: "all", label: "Todo" },
  { id: "error", label: "Fallos" },
  { id: "tool", label: "Tools" },
  { id: "thought", label: "Mensajes" },
  { id: "model", label: "Modelo" },
  { id: "flow", label: "Flujo" },
];

const ICON: Record<string, string> = {
  run_start: "▶",
  run_end: "■",
  handoff: "?",
  agent_start: "↳",
  agent_end: "↲",
  model: "◆",
  thought: "✎",
  tool_start: "⚙",
  tool_end: "⚙",
  exception: "!",
  routing: "⇄",
  budget: "$",
  verification: "✓",
};

function matches(event: FlowEvent, filter: EventFilter) {
  switch (filter) {
    case "error":
      return event.status === "error";
    case "tool":
      return event.kind === "tool_end";
    case "thought":
      return event.kind === "thought";
    case "model":
      return event.kind === "model";
    case "flow":
      return ["run_start", "run_end", "handoff", "agent_start", "agent_end", "exception", "routing", "budget", "verification"].includes(event.kind);
    default:
      return true;
  }
}

function summary(event: FlowEvent): string {
  const d = event.data;
  switch (event.kind) {
    case "run_start":
      return short(taskText(String(d.prompt ?? "")), 140);
    case "run_end":
    case "agent_end":
      return short(d.error ?? d.response, 140);
    case "agent_start":
      return short(d.task, 140);
    case "handoff":
      return short(d.reason, 140);
    case "thought":
      return short(d.text, 160);
    case "model":
      return d.error ? short(d.error, 140) : `motivo: ${d.stop_reason ?? "—"}`;
    case "tool_start":
      return toolSummary(d.tool, d.input);
    case "tool_end":
      return d.error ? short(d.error, 140) : short(d.output, 140);
    case "exception":
      return short(d.error, 140);
    case "routing":
      return short(`${d.reason}${d.signals?.length ? " · " + d.signals.join(", ") : ""}`, 160);
    case "budget":
      return `${Number(d.spent).toLocaleString("es")} de ${Number(d.budget).toLocaleString("es")} tokens`;
    case "verification":
      return short((d.checks ?? []).filter((c: { status: string }) => c.status === "fail").map((c: { name: string }) => c.name).join(" · "), 160);
  }
  return "";
}

interface Props {
  events: FlowEvent[];
  filter: EventFilter;
  search: string;
  agentFilter: string | null;
  selectedId: number | null;
  startTs: number;
  onSelect: (event: FlowEvent) => void;
}

export function EventLog({ events, filter, search, agentFilter, selectedId, startTs, onSelect }: Props) {
  // tool_start → su tool_end, para mostrar la entrada junto al resultado.
  const starts = useMemo(() => {
    const map = new Map<string, FlowEvent>();
    for (const e of events) if (e.kind === "tool_start" && e.ref) map.set(e.ref, e);
    return map;
  }, [events]);
  const ended = useMemo(() => new Set(events.filter((e) => e.kind === "tool_end").map((e) => e.ref)), [events]);

  const visible = useMemo(() => {
    const q = search.trim().toLowerCase();
    return events.filter((event) => {
      if (agentFilter && event.agent_id !== agentFilter) return false;
      if (event.kind === "tool_start") {
        // Solo se lista mientras la tool sigue en curso; al terminar la representa su tool_end.
        if (ended.has(event.ref) || (filter !== "all" && filter !== "tool")) return false;
      } else if (!matches(event, filter)) return false;
      if (!q) return true;
      return `${event.title} ${event.agent_name} ${JSON.stringify(event.data)}`.toLowerCase().includes(q);
    });
  }, [events, filter, search, agentFilter, ended]);

  if (!visible.length) return <div className="events empty-state">Nada que mostrar con este filtro.</div>;

  return (
    <div className="events">
      <table>
        <tbody>
          {visible
            .slice(-600)
            .reverse()
            .map((event) => {
              const start = event.kind === "tool_end" && event.ref ? starts.get(event.ref) : undefined;
              const text = start && event.status !== "error" ? toolSummary(event.data.tool, start.data.input) : summary(event);
              return (
                <tr
                  key={event.id}
                  className={`ev k-${event.kind} st-${event.status} ${selectedId === event.id ? "selected" : ""}`}
                  onClick={() => onSelect(event)}
                >
                  <td className="ev-time" title={clock(event.ts)}>
                    +{duration(event.ts - startTs)}
                  </td>
                  <td className="ev-agent">{event.agent_name}</td>
                  <td className="ev-icon">{ICON[event.kind] ?? "·"}</td>
                  <td className="ev-title">{event.title}</td>
                  <td className="ev-text">{text}</td>
                  <td className="ev-dur">{event.data.duration ? duration(event.data.duration) : ""}</td>
                </tr>
              );
            })}
        </tbody>
      </table>
    </div>
  );
}
