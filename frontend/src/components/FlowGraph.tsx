import { duration, short, STATUS_LABEL, tokens } from "../format";
import type { AgentNode, FlowModel } from "../model";

const NODE_W = 220;
const NODE_H = 148;
const USER_W = 120;
const USER_H = 64;
const COL_GAP = 150;
const ROW_GAP = 22;
const PAD = 20;

interface Props {
  model: FlowModel;
  selectedAgent: string | null;
  onSelectAgent: (id: string | null) => void;
}

interface Placed {
  agent: AgentNode;
  x: number;
  y: number;
}

/** Mapa: Usuario → Orquestador → subagentes, con las tools de cada agente y sus fallos. */
export function FlowGraph({ model, selectedAgent, onSelectAgent }: Props) {
  if (!model.agents.length) {
    return <div className="graph empty-state">Aún no hay agentes en esta ejecución.</div>;
  }

  const columns = new Map<number, AgentNode[]>();
  for (const agent of model.agents) {
    const list = columns.get(agent.depth) ?? [];
    list.push(agent);
    columns.set(agent.depth, list);
  }
  const maxRows = Math.max(...[...columns.values()].map((c) => c.length));
  const height = Math.max(NODE_H + PAD * 2, maxRows * NODE_H + (maxRows - 1) * ROW_GAP + PAD * 2);
  const depthCount = Math.max(...columns.keys()) + 1;
  const width = PAD * 2 + USER_W + COL_GAP + depthCount * NODE_W + (depthCount - 1) * COL_GAP;

  const placed = new Map<string, Placed>();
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
  const roots = model.agents.filter((a) => !a.parentId);
  const edges: {
    key: string;
    from: { x: number; y: number };
    to: { x: number; y: number };
    label: string;
    status: string;
    title: string;
    dashed?: boolean;
  }[] = [];

  for (const root of roots) {
    const p = placed.get(root.id)!;
    edges.push({
      key: `user-${root.id}`,
      from: { x: user.x + USER_W, y: user.y + USER_H / 2 - 8 },
      to: { x: p.x, y: p.y + NODE_H / 2 - 8 },
      label: `${model.totals.requests} ${model.totals.requests === 1 ? "petición" : "peticiones"}`,
      status: root.status === "running" ? "running" : "ok",
      title: "Peticiones del usuario al orquestador",
    });
    if (model.pendingQuestion) {
      edges.push({
        key: `ask-${root.id}`,
        from: { x: p.x, y: p.y + NODE_H / 2 + 14 },
        to: { x: user.x + USER_W, y: user.y + USER_H / 2 + 14 },
        label: "pregunta",
        status: "waiting",
        title: model.pendingQuestion,
        dashed: true,
      });
    }
  }

  // Una arista por par padre → hijo (la tool `subagent` que lo lanzó).
  for (const delegation of model.delegations) {
    const parent = placed.get(delegation.parentId);
    const child = delegation.childId ? placed.get(delegation.childId) : undefined;
    if (!parent || !child) continue;
    edges.push({
      key: delegation.callId,
      from: { x: parent.x + NODE_W, y: parent.y + NODE_H / 2 },
      to: { x: child.x, y: child.y + NODE_H / 2 },
      label: short(delegation.task, 26) || "subagent",
      status: delegation.status,
      title: delegation.task,
    });
  }

  return (
    <div className="graph">
      <div className="graph-canvas" style={{ width, height }}>
        <svg width={width} height={height} className="graph-edges">
          <defs>
            {["ok", "running", "error", "waiting", "info"].map((s) => (
              <marker key={s} id={`arrow-${s}`} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto">
                <path d="M0,0 L10,5 L0,10 z" className={`arrow e-${s}`} />
              </marker>
            ))}
          </defs>
          {edges.map((edge) => {
            const mid = (edge.from.x + edge.to.x) / 2;
            const d = `M${edge.from.x},${edge.from.y} C${mid},${edge.from.y} ${mid},${edge.to.y} ${edge.to.x},${edge.to.y}`;
            const lx = mid;
            const ly = (edge.from.y + edge.to.y) / 2;
            return (
              <g key={edge.key} className={`edge e-${edge.status} ${edge.dashed ? "dashed" : ""}`}>
                <title>{edge.title}</title>
                <path d={d} markerEnd={`url(#arrow-${edge.status})`} />
                {edge.status === "running" && <path d={d} className="edge-flow" />}
                <foreignObject x={lx - (COL_GAP - 16) / 2} y={ly - 13} width={COL_GAP - 16} height={26}>
                  <div className="edge-label">{edge.label}</div>
                </foreignObject>
              </g>
            );
          })}
        </svg>

        <div className="node user-node" style={{ left: user.x, top: user.y, width: USER_W, height: USER_H }}>
          <span className="node-kicker">entrada</span>
          <strong>Usuario</strong>
        </div>

        {[...placed.values()].map(({ agent, x, y }) => {
          const tools = [...agent.tools.values()].sort((a, b) => b.count - a.count);
          const isSelected = selectedAgent === agent.id;
          return (
            <button
              key={agent.id}
              className={`node agent-node st-${agent.status} ${isSelected ? "selected" : ""} ${
                selectedAgent && !isSelected ? "dimmed" : ""
              }`}
              style={{ left: x, top: y, width: NODE_W, height: NODE_H }}
              onClick={() => onSelectAgent(isSelected ? null : agent.id)}
              title={agent.task ?? undefined}
            >
              <div className="node-head">
                <span className="node-kicker">{agent.parentId ? "subagente" : "orquestador"}</span>
                <span className={`status-pill p-${agent.status}`}>{STATUS_LABEL[agent.status]}</span>
              </div>
              <strong className="node-name">{agent.name}</strong>
              {agent.task && <span className="node-task">{short(agent.task, 70)}</span>}
              <div className="node-stats">
                <span title="Llamadas al modelo">◆ {agent.modelCalls}</span>
                <span title="Llamadas a tools">⚙ {agent.toolCalls}</span>
                <span title="Tokens">{tokens(agent.tokens.total)} tok</span>
                <span title="Tiempo activo">{duration(agent.lastTs - agent.firstTs)}</span>
              </div>
              <div className="node-tools">
                {tools.slice(0, 6).map((tool) => (
                  <span
                    key={tool.name}
                    className={`tool-chip ${tool.errors ? "has-error" : ""}`}
                    title={`${tool.count} llamadas · ${tool.errors} fallos · ${duration(tool.duration)}`}
                  >
                    {tool.name}
                    <b>{tool.count}</b>
                    {tool.errors > 0 && <em>{tool.errors}✕</em>}
                  </span>
                ))}
                {tools.length > 6 && <span className="tool-chip more">+{tools.length - 6}</span>}
              </div>
            </button>
          );
        })}
      </div>
    </div>
  );
}
