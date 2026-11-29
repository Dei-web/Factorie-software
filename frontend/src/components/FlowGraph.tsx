import { useLayoutEffect, useRef, useState } from "react";
import { duration, short, tokens } from "../format";
import type { AgentNode, FlowModel } from "../model";

const NODE_W = 280;
const NODE_H = 236;
const USER_W = 150;
const USER_H = 64;
const COL_GAP = 120;
const ROW_GAP = 18;
const PAD = 20;

// Etiqueta corta de cada delegación según el rol del especialista.
const ROLE_LABEL: Record<string, string> = {
  spec_writer: "Especificación",
  ux_ui_agent: "Diseño",
  coding_agent: "Implementación",
  testing_agent: "Verificación",
};

type EdgeTone = "done" | "active" | "error" | "waiting";

interface Props {
  model: FlowModel;
  selectedAgent: string | null;
  onSelectAgent: (id: string | null) => void;
}

function nodeStatus(agent: AgentNode, model: FlowModel): { label: string; tone: string } {
  if (agent.status === "running") return { label: "EN CURSO", tone: "active" };
  if (agent.status === "waiting") return { label: "ESPERANDO", tone: "waiting" };
  if (agent.status === "error") return { label: "FALLO", tone: "error" };
  const own = model.errors.filter((e) => e.agent_id === agent.id && e.kind !== "run_end");
  if (own.length) {
    const open = own.some((e) => !model.recovered.has(e.id));
    return {
      label: `OK · ${own.length} ${own.length === 1 ? "incidencia" : "incidencias"}`,
      tone: open ? "error" : "warn",
    };
  }
  return { label: "OK", tone: "ok" };
}

/** Mapa: Usuario → Orquestador → especialistas, con estado, métricas y tools de cada uno. */
export function FlowGraph({ model, selectedAgent, onSelectAgent }: Props) {
  // El mapa se escala para caber en el ancho disponible (sin barras de desplazamiento).
  const box = useRef<HTMLDivElement>(null);
  const [available, setAvailable] = useState(0);
  useLayoutEffect(() => {
    if (!box.current) return;
    const observer = new ResizeObserver(([entry]) => setAvailable(entry.contentRect.width));
    observer.observe(box.current);
    return () => observer.disconnect();
  }, []);

  if (!model.agents.length) {
    return <div className="graph empty-state" ref={box}>Aún no hay agentes en esta ejecución.</div>;
  }

  const columns = new Map<number, AgentNode[]>();
  for (const agent of model.agents) {
    columns.set(agent.depth, [...(columns.get(agent.depth) ?? []), agent]);
  }
  const maxRows = Math.max(...[...columns.values()].map((c) => c.length));
  const height = Math.max(USER_H + PAD * 2 + 120, maxRows * NODE_H + (maxRows - 1) * ROW_GAP + PAD * 2);
  const depthCount = Math.max(...columns.keys()) + 1;
  const width = PAD * 2 + USER_W + COL_GAP + depthCount * NODE_W + (depthCount - 1) * COL_GAP;

  const placed = new Map<string, { agent: AgentNode; x: number; y: number }>();
  for (const [depth, list] of columns) {
    const total = list.length * NODE_H + (list.length - 1) * ROW_GAP;
    const top = (height - total) / 2;
    list.forEach((agent, i) => {
      placed.set(agent.id, {
        agent,
        x: PAD + USER_W + COL_GAP + depth * (NODE_W + COL_GAP),
        y: top + i * (NODE_H + ROW_GAP),
      });
    });
  }

  const user = { x: PAD, y: height / 2 - USER_H / 2 };
  const edges: { key: string; from: [number, number]; to: [number, number]; label: string; tone: EdgeTone; title: string }[] = [];

  for (const root of model.agents.filter((a) => !a.parentId)) {
    const p = placed.get(root.id)!;
    edges.push({
      key: `user-${root.id}`,
      from: [user.x + USER_W, user.y + USER_H / 2],
      to: [p.x, p.y + NODE_H / 2],
      label: `${model.totals.requests} ${model.totals.requests === 1 ? "petición" : "peticiones"}`,
      tone: model.pendingQuestion ? "waiting" : root.status === "running" ? "active" : root.status === "error" ? "error" : "done",
      title: model.pendingQuestion ?? "Peticiones del usuario",
    });
  }
  for (const delegation of model.delegations) {
    const parent = placed.get(delegation.parentId);
    const child = delegation.childId ? placed.get(delegation.childId) : undefined;
    if (!parent || !child) continue;
    const tone: EdgeTone =
      delegation.status === "running" ? "active" : delegation.status === "error" ? "error" : delegation.status === "waiting" ? "waiting" : "done";
    edges.push({
      key: delegation.callId,
      from: [parent.x + NODE_W, parent.y + NODE_H / 2],
      to: [child.x, child.y + NODE_H / 2],
      label: (delegation.role && ROLE_LABEL[delegation.role]) || short(delegation.task, 22) || "subagente",
      tone,
      title: delegation.task,
    });
  }

  const scale = available ? Math.max(0.55, Math.min(1, (available - 8) / width)) : 1;

  return (
    <div className="graph" ref={box}>
      <div className="graph-fit" style={{ width: width * scale, height: height * scale }}>
      <div className="graph-canvas" style={{ width, height, transform: `scale(${scale})`, transformOrigin: "0 0" }}>
        <svg width={width} height={height} className="graph-edges" aria-hidden>
          {edges.map((edge) => {
            const [x1, y1] = edge.from;
            const [x2, y2] = edge.to;
            const mid = x1 + (x2 - x1) * 0.55;
            const d = `M${x1},${y1} C${mid},${y1} ${mid},${y2} ${x2 - 2},${y2}`;
            return (
              <g key={edge.key} className={`edge edge-${edge.tone}`}>
                <path d={d} />
                <path d={`M${x2 - 10},${y2 - 6} l9 6 -9 6`} className="edge-head" />
              </g>
            );
          })}
        </svg>
        {edges.map((edge) => {
          const [x1, y1] = edge.from;
          const [x2, y2] = edge.to;
          // Etiqueta cerca del destino, sobre la curva, para que no se pisen entre ramas.
          const lx = x1 + (x2 - x1) * 0.5;
          const ly = y1 + (y2 - y1) * 0.62;
          return (
            <span key={`l-${edge.key}`} className={`edge-label tone-${edge.tone}`} style={{ left: lx, top: ly }} title={edge.title}>
              {edge.label}
            </span>
          );
        })}

        <div className="node user-node" style={{ left: user.x, top: user.y, width: USER_W, height: USER_H }}>
          <span className="node-kicker">ENTRADA</span>
          <strong>Usuario</strong>
        </div>

        {[...placed.values()].map(({ agent, x, y }) => {
          const tools = [...agent.tools.values()].sort((a, b) => b.count - a.count);
          const status = nodeStatus(agent, model);
          const isSelected = selectedAgent === agent.id;
          const agentErrors = model.errors.filter((e) => e.agent_id === agent.id);
          return (
            <button
              key={agent.id}
              className={`node agent-node tone-${status.tone} ${isSelected ? "selected" : ""} ${selectedAgent && !isSelected ? "dimmed" : ""}`}
              style={{ left: x, top: y, width: NODE_W, height: NODE_H }}
              onClick={() => onSelectAgent(isSelected ? null : agent.id)}
              title={agent.task ?? undefined}
            >
              <div className="node-head">
                <span className="node-kicker">{agent.parentId ? "SUBAGENTE" : "ORQUESTADOR"}</span>
                <span className={`node-pill tone-${status.tone}`}>{status.label}</span>
              </div>
              <strong className="node-name">{agent.name}</strong>
              {agent.task && <span className="node-task">{short(agent.task, 90)}</span>}
              <div className="node-stats">
                <div><span>Llamadas</span><b>{agent.modelCalls}</b></div>
                <div><span>Tools</span><b>{agent.toolCalls}</b></div>
                <div><span>Tokens</span><b>{agent.tokens.total ? tokens(agent.tokens.total) : "—"}</b></div>
                <div><span>Tiempo</span><b>{duration(agent.lastTs - agent.firstTs)}</b></div>
              </div>
              <div className="node-tools">
                {tools.slice(0, 5).map((tool) => {
                  const toolErrors = agentErrors.filter((e) => e.kind === "tool_end" && e.data.tool === tool.name);
                  const open = toolErrors.some((e) => !model.recovered.has(e.id));
                  const tone = tool.errors ? (open ? "error" : "warn") : "";
                  return (
                    <span key={tool.name} className={`tool-chip ${tone}`} title={`${tool.count} llamadas · ${tool.errors} errores · ${duration(tool.duration)}`}>
                      {tool.name} {tool.count}
                      {tool.errors > 0 && ` · ${tool.errors} err`}
                    </span>
                  );
                })}
                {tools.length > 5 && <span className="tool-chip more">+{tools.length - 5}</span>}
              </div>
            </button>
          );
        })}
      </div>
      </div>
    </div>
  );
}

/** Leyenda y estado global para la cabecera del mapa. */
export function FlowLegend({ model }: { model: FlowModel }) {
  return (
    <div className="flow-legend">
      <span><i className="ln ln-done" />completada</span>
      <span><i className="ln ln-active" />activa</span>
      <span><i className="ln ln-error" />con errores</span>
      {model.running && <span className="flow-running">En curso · {duration(model.totals.active)}</span>}
    </div>
  );
}
