/**
 * Marcas para el visor de código, calculadas a partir de los eventos del agente:
 * - "~" líneas que el agente cambió con `edit` (como gitsigns)
 * - "+" archivo creado/sobrescrito con `write`
 * - "E"/"W" diagnósticos sacados de las salidas de tools (tracebacks, pytest, tsc, ruff, eslint…),
 *   solo los posteriores a la última modificación del archivo
 */
import type { FlowEvent } from "../types";

export type SignKind = "change" | "add" | "error" | "warn";

export interface LineSign {
  kind: SignKind;
  message?: string;
  source?: string;
  eventId?: number;
}

export interface FileMarks {
  signs: Map<number, LineSign[]>; // línea (1-based) → marcas
  writtenBy: FlowEvent | null; // último `write` del archivo
  edits: number;
}

function samePath(candidate: string, path: string): boolean {
  const a = candidate.replace(/^\.\//, "");
  return a === path || a.endsWith("/" + path) || path.endsWith("/" + a);
}

function add(map: Map<number, LineSign[]>, line: number, sign: LineSign) {
  const list = map.get(line) ?? [];
  if (!list.some((s) => s.kind === sign.kind && s.message === sign.message)) list.push(sign);
  map.set(line, list);
}

/** Eventos antiguos guardaron la salida de `shell` como JSON {output, error, exit_code}. */
export function decodeShell(text: string): string {
  if (!text.trimStart().startsWith("{")) return text;
  try {
    const parsed = JSON.parse(text);
    if (parsed && typeof parsed === "object" && "exit_code" in parsed) {
      return `${parsed.output ?? ""}${parsed.error ? `\n${parsed.error}` : ""}`;
    }
  } catch {
    /* no era JSON */
  }
  return text;
}

const PY_FRAME = /File "([^"]+)", line (\d+)/g;
const LOCATION = /(^|[\s"'(])((?:[\w.@\-]+\/)*[\w.@\-]+\.[A-Za-z]{1,6}):(\d+)(?::(\d+))?:?\s*(.*)$/gm;
const TSC = /([\w./@\-]+\.[A-Za-z]{1,6})\((\d+),(\d+)\):\s*(.*)$/gm;

export function computeMarks(events: FlowEvent[], path: string, content: string): FileMarks {
  const signs = new Map<number, LineSign[]>();
  let writtenBy: FlowEvent | null = null;
  let edits = 0;
  const lines = content.split("\n");

  const starts = new Map<string, FlowEvent>();
  for (const event of events) if (event.kind === "tool_start" && event.ref) starts.set(event.ref, event);

  let lastModified = 0;
  for (const event of events) {
    const target = event.kind === "tool_start" ? String(event.data.input?.path ?? "") : "";
    if (target && ["write", "edit"].includes(event.data.tool) && samePath(target, path)) lastModified = event.id;
  }

  for (const event of events) {
    if (event.kind === "tool_start") {
      const input = event.data.input ?? {};
      const target = String(input.path ?? "");
      if (!target || !samePath(target, path)) continue;
      if (event.data.tool === "write") writtenBy = event;
      if (event.data.tool === "edit" && typeof input.new_str === "string" && input.new_str.trim()) {
        edits += 1;
        const index = content.indexOf(input.new_str);
        if (index >= 0) {
          const first = content.slice(0, index).split("\n").length;
          const count = input.new_str.split("\n").length;
          for (let l = first; l < first + count; l++) add(signs, l, { kind: "change", source: "edit", eventId: event.id });
        }
      }
      continue;
    }

    if (event.kind !== "tool_end") continue;
    // Como en nvim: los diagnósticos anteriores a la última modificación del archivo ya no valen.
    if (event.id < lastModified) continue;
    const output = `${event.data.error ?? ""}\n${decodeShell(String(event.data.output ?? ""))}`;
    if (!output.trim()) continue;
    const severity: SignKind = event.status === "error" ? "error" : "warn";
    const source = String(event.data.tool ?? "");
    // El mensaje más útil: la línea de la excepción (AssertionError: …) o, si no, la última.
    const exceptionLine = output.match(/^(?:E\s+)?([A-Za-z_.]*(?:Error|Exception|Failure)\b.*)$/m)?.[1];
    const lastLine = exceptionLine ?? output.trim().split("\n").filter(Boolean).pop() ?? "";

    for (const m of output.matchAll(PY_FRAME)) {
      if (samePath(m[1], path)) add(signs, Number(m[2]), { kind: "error", message: lastLine.slice(0, 160), source, eventId: event.id });
    }
    for (const m of output.matchAll(TSC)) {
      if (samePath(m[1], path)) add(signs, Number(m[2]), { kind: severity, message: m[4].slice(0, 160), source, eventId: event.id });
    }
    for (const m of output.matchAll(LOCATION)) {
      if (!samePath(m[2], path)) continue;
      const message = m[5]?.trim() || lastLine;
      // Las salidas exitosas (p. ej. un grep) no son diagnósticos salvo que lo parezcan.
      if (severity === "warn" && !/(error|warning|warn|fail|E\d{3}|W\d{3}|F\d{3})/i.test(message)) continue;
      const kind: SignKind = /error|fail|E\d{3}|F\d{3}/i.test(message) || severity === "error" ? "error" : "warn";
      add(signs, Number(m[3]), { kind, message: message.slice(0, 160), source, eventId: event.id });
    }
  }

  // Descarta líneas fuera del archivo actual.
  for (const line of [...signs.keys()]) if (line < 1 || line > lines.length) signs.delete(line);
  return { signs, writtenBy, edits };
}
