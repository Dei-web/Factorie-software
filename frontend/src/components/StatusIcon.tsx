import type { ExecutionSummary } from "../types";

export type Tone = "ok" | "warn" | "error" | "running" | "waiting" | "idle";

/** ok: terminó limpia · warn: terminó con incidencias recuperadas · error: falló. */
export function executionTone(execution: ExecutionSummary): Tone {
  if (execution.state === "running") return "running";
  if (execution.state === "waiting") return "waiting";
  if (execution.state === "error") return "error";
  if (execution.state === "idle") return "idle";
  return execution.errors > 0 ? "warn" : "ok";
}

export function StatusIcon({ tone, size = 14 }: { tone: Tone; size?: number }) {
  const common = { width: size, height: size, viewBox: "0 0 16 16", fill: "none", "aria-hidden": true } as const;
  switch (tone) {
    case "ok":
      return (
        <svg {...common} className="status-icon">
          <path d="M3 8.5l3 3 7-7" stroke="var(--ok)" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      );
    case "warn":
      return (
        <svg {...common} className="status-icon">
          <path d="M8 2l6.5 11.5h-13z" stroke="var(--warn)" strokeWidth="2" strokeLinejoin="round" />
        </svg>
      );
    case "error":
      return (
        <svg {...common} className="status-icon">
          <path d="M4 4l8 8M12 4l-8 8" stroke="var(--err)" strokeWidth="2.2" strokeLinecap="round" />
        </svg>
      );
    case "running":
      return <span className="status-icon dot dot-running" aria-hidden />;
    case "waiting":
      return <span className="status-icon dot dot-waiting" aria-hidden />;
    default:
      return <span className="status-icon dot dot-idle" aria-hidden />;
  }
}
