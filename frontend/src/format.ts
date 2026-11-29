export function duration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || Number.isNaN(seconds)) return "—";
  if (seconds < 1) return `${Math.round(seconds * 1000)} ms`;
  if (seconds < 60) return `${seconds.toFixed(seconds < 10 ? 1 : 0)} s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} min ${Math.round(seconds % 60)} s`;
  return `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
}

export function tokens(value: number): string {
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(1)} M`;
  if (value >= 1000) return `${(value / 1000).toFixed(1)} k`;
  return String(value);
}

export function clock(ts: number): string {
  return new Date(ts * 1000).toLocaleTimeString("es", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export function ago(ts: number | null | undefined): string {
  if (!ts) return "sin actividad";
  const diff = Date.now() / 1000 - ts;
  if (diff < 60) return "hace un momento";
  if (diff < 3600) return `hace ${Math.floor(diff / 60)} min`;
  if (diff < 86400) return `hace ${Math.floor(diff / 3600)} h`;
  return new Date(ts * 1000).toLocaleDateString("es", { day: "numeric", month: "short" });
}

export function short(text: string | null | undefined, max = 90): string {
  if (!text) return "";
  const flat = text.replace(/\s+/g, " ").trim();
  return flat.length > max ? `${flat.slice(0, max - 1)}…` : flat;
}

export function bytes(size: number): string {
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / 1024 / 1024).toFixed(1)} MB`;
}

export const STATUS_LABEL: Record<string, string> = {
  running: "en curso",
  waiting: "esperando",
  ok: "ok",
  done: "terminada",
  error: "fallo",
  idle: "sin eventos",
  info: "—",
};

/** Resumen corto de la entrada de una tool, para listas y tooltips. */
export function toolSummary(tool: string, input: any): string {
  if (!input || typeof input !== "object") return "";
  if (tool === "shell") return short(input.command ?? input.cmd ?? "", 80);
  if (["read", "write", "edit"].includes(tool)) return short(input.path ?? input.file_path ?? "", 80);
  if (tool === "subagent") return short(input.task ?? "", 80);
  if (tool === "screenshot") return short(input.url ?? input.path ?? "", 80);
  if (tool === "server_check") return short(input.command ?? input.url ?? "", 80);
  if (tool === "todo_write") return `${(input.todos ?? []).length} tareas`;
  if (tool === "handoff_to_user") return short(input.message ?? input.reason ?? "", 80);
  const first = Object.values(input)[0];
  return typeof first === "string" ? short(first, 80) : "";
}
