import { useLayoutEffect, useRef, useState } from "react";
import { duration, toolSummary } from "../format";
import type { FlowModel } from "../model";
import type { FlowEvent, Span } from "../types";

const LABEL_W = 150;
const MODEL_ROW = 10;
const TOOL_ROW = 16;
const LANE_PAD = 10;
const AXIS_H = 24;

interface Props {
  model: FlowModel;
  agentFilter: string | null;
  selectedKey: string | null;
  onSelectSpan: (span: Span) => void;
  onSelectEvent: (event: FlowEvent) => void;
}

interface Hover {
  x: number;
  y: number;
  lines: string[];
}

/** Carriles por agente: llamadas al modelo arriba, tools debajo, y las delegaciones entre carriles. */
export function Timeline({ model, agentFilter, selectedKey, onSelectSpan, onSelectEvent }: Props) {
  const wrapper = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(900);
  const [hover, setHover] = useState<Hover | null>(null);

  useLayoutEffect(() => {
    if (!wrapper.current) return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(480, entry.contentRect.width)));
    observer.observe(wrapper.current);
    return () => observer.disconnect();
  }, []);

  if (!model.events.length) return <div className="timeline empty-state">Sin eventos.</div>;

  const start = model.startTs;
  const end = model.endTs;
  const plotW = width - LABEL_W - 16;
  const x = (ts: number) => LABEL_W + ((ts - start) / (end - start)) * plotW;

  // Reparte las tools de cada agente en filas para que no se solapen (tools en paralelo).
  const lanes = model.agents.map((agent) => {
    const tools = model.spans
      .filter((s) => s.kind === "tool" && s.agentId === agent.id)
      .sort((a, b) => a.start - b.start);
    const rowEnds: number[] = [];
    const placed = tools.map((span) => {
      const spanEnd = span.end ?? end;
      let row = rowEnds.findIndex((rowEnd) => rowEnd <= span.start);
      if (row === -1) {
        row = rowEnds.length;
        rowEnds.push(spanEnd);
      } else rowEnds[row] = spanEnd;
      return { span, row };
    });
    const rows = Math.max(1, rowEnds.length);
    return { agent, placed, rows, height: LANE_PAD * 2 + MODEL_ROW + 6 + rows * TOOL_ROW };
  });

  let cursor = AXIS_H;
  const laneTop = new Map<string, number>();
  for (const lane of lanes) {
    laneTop.set(lane.agent.id, cursor);
    cursor += lane.height;
  }
  const height = cursor + 6;

  const ticks = Array.from({ length: 7 }, (_, i) => start + ((end - start) * i) / 6);
  const markers = model.events.filter(
    (e) => e.kind === "handoff" || e.kind === "exception" || (e.kind === "run_start" && !e.parent_agent_id),
  );

  const show = (event: React.MouseEvent, lines: string[]) => {
    const box = wrapper.current!.getBoundingClientRect();
    setHover({ x: event.clientX - box.left + 12, y: event.clientY - box.top + 12, lines });
  };

  return (
    <div className="timeline" ref={wrapper} onMouseLeave={() => setHover(null)}>
      <svg width={width} height={height}>
        {ticks.map((tick, i) => (
          <g key={i} className="tick">
            <line x1={x(tick)} x2={x(tick)} y1={AXIS_H - 6} y2={height} />
            <text x={x(tick)} y={14} textAnchor={i === 0 ? "start" : i === 6 ? "end" : "middle"}>
              +{duration(tick - start)}
            </text>
          </g>
        ))}

        {lanes.map(({ agent, placed, height: laneH }, index) => {
          const top = laneTop.get(agent.id)!;
          const dim = agentFilter && agentFilter !== agent.id;
          const models = model.spans.filter((s) => s.kind === "model" && s.agentId === agent.id);
          const life = model.spans.filter((s) => s.kind === "agent" && s.agentId === agent.id);
          return (
            <g key={agent.id} className={`lane ${dim ? "dimmed" : ""}`}>
              <rect x={0} y={top} width={width} height={laneH} className={index % 2 ? "lane-bg alt" : "lane-bg"} />
              <text x={10} y={top + 20} className="lane-name">
                {agent.name}
              </text>
              <text x={10} y={top + 35} className="lane-sub">
                {agent.parentId ? "subagente" : "orquestador"} · {agent.toolCalls} tools
              </text>

              {life.map((span) => (
                <rect
                  key={span.key}
                  x={x(span.start)}
                  y={top + 3}
                  width={Math.max(2, x(span.end ?? end) - x(span.start))}
                  height={laneH - 6}
                  rx={6}
                  className={`life st-${span.status}`}
                />
              ))}

              {models.map((span) => (
                <rect
                  key={span.key}
                  x={x(span.start)}
                  y={top + LANE_PAD}
                  width={Math.max(2, x(span.end ?? end) - x(span.start))}
                  height={MODEL_ROW}
                  rx={3}
                  className={`bar model st-${span.status} ${selectedKey === span.key ? "selected" : ""}`}
                  onClick={() => onSelectSpan(span)}
                  onMouseMove={(e) =>
                    show(e, [
                      "Llamada al modelo",
                      `${duration((span.end ?? end) - span.start)} · ${span.endEvent?.data.stop_reason ?? ""}`,
                      span.endEvent?.data.error ?? "",
                    ])
                  }
                />
              ))}

              {placed.map(({ span, row }) => {
                const input = span.startEvent?.data.input;
                const err = span.endEvent?.data.error;
                return (
                  <rect
                    key={span.key}
                    x={x(span.start)}
                    y={top + LANE_PAD + MODEL_ROW + 6 + row * TOOL_ROW}
                    width={Math.max(3, x(span.end ?? end) - x(span.start))}
                    height={TOOL_ROW - 4}
                    rx={3}
                    className={`bar tool ${span.name === "subagent" ? "sub" : ""} st-${span.status} ${
                      selectedKey === span.key ? "selected" : ""
                    }`}
                    onClick={() => onSelectSpan(span)}
                    onMouseMove={(e) =>
                      show(e, [
                        span.name,
                        toolSummary(span.name, input),
                        span.end ? duration(span.end - span.start) : "en curso…",
                        err ? `✕ ${String(err).slice(0, 140)}` : "",
                      ])
                    }
                  />
                );
              })}
            </g>
          );
        })}

        {/* Delegaciones: de la llamada `subagent` del padre al carril del hijo. */}
        {model.delegations.map((delegation) => {
          const fromTop = laneTop.get(delegation.parentId);
          const toTop = delegation.childId ? laneTop.get(delegation.childId) : undefined;
          if (fromTop === undefined || toTop === undefined) return null;
          const dx = x(delegation.ts);
          return (
            <g key={delegation.callId} className={`delegation st-${delegation.status}`}>
              <line x1={dx} x2={dx} y1={fromTop + 20} y2={toTop + 8} />
              <circle cx={dx} cy={fromTop + 20} r={3.5} />
              <circle cx={dx} cy={toTop + 8} r={3.5} />
            </g>
          );
        })}

        {markers.map((event) => {
          const top = laneTop.get(event.agent_id) ?? AXIS_H;
          const mx = x(event.ts);
          const cls = event.kind === "handoff" ? "m-wait" : event.kind === "exception" ? "m-err" : "m-start";
          return (
            <g
              key={event.id}
              className={`marker ${cls}`}
              onClick={() => onSelectEvent(event)}
              onMouseMove={(e) => show(e, [event.title, String(event.data.prompt ?? event.data.reason ?? event.data.error ?? "").slice(0, 160)])}
            >
              <line x1={mx} x2={mx} y1={top} y2={top + 46} />
              <path d={`M${mx - 5},${top} L${mx + 5},${top} L${mx},${top + 7} z`} />
            </g>
          );
        })}
      </svg>
      {hover && (
        <div className="tooltip" style={{ left: hover.x, top: hover.y }}>
          {hover.lines.filter(Boolean).map((line, i) => (
            <div key={i} className={i === 0 ? "tt-title" : line.startsWith("✕") ? "tt-err" : ""}>
              {line}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
