import type { ConfigResponse, FactorieConfig, FlowEvent, McpServer, Overview, ProjectFile, RuntimeStatus, ShellAction, WebStatus } from "./types";

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, {
    ...init,
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.error ?? `Error ${response.status}`);
  return body as T;
}

const post = <T>(url: string, body: unknown = {}) =>
  request<T>(url, { method: "POST", body: JSON.stringify(body) });

export const api = {
  overview: () => request<Overview>("/api/overview"),
  events: (executionId: string) =>
    request<{ events: FlowEvent[] }>(`/api/executions/${executionId}/events`).then((r) => r.events),
  files: (executionId: string) =>
    request<{ root: string; files: ProjectFile[]; missing?: boolean }>(`/api/executions/${executionId}/files`),
  file: (executionId: string, path: string) =>
    request<{ path: string; content: string }>(
      `/api/executions/${executionId}/file?path=${encodeURIComponent(path)}`,
    ),
  fileUrl: (executionId: string, path: string) =>
    `/api/executions/${executionId}/file?path=${encodeURIComponent(path)}`,
  send: (text: string) => post<WebStatus>("/api/web/message", { text }),
  reply: (body: { interrupt_id: string; text?: string; approved?: boolean; always?: boolean }) =>
    post<WebStatus>("/api/web/reply", body),
  stop: () => post<WebStatus>("/api/web/stop"),
  config: () => request<ConfigResponse>("/api/config"),
  saveConfig: (config: FactorieConfig) =>
    request<{ config: FactorieConfig; api_key_set: boolean }>("/api/config", {
      method: "PUT",
      body: JSON.stringify({ config }),
    }),
  setApiKey: (env: string, value: string) => post<{ ok: boolean }>("/api/config/api-key", { env, value }),
  models: (base_url: string, api_key_env: string) =>
    request<{ models: string[] }>(
      `/api/config/models?base_url=${encodeURIComponent(base_url)}&api_key_env=${encodeURIComponent(api_key_env)}`,
    ),
  testMcp: (server: McpServer) => post<{ tools: { name: string; description: string }[] }>("/api/config/mcp-test", server),
  testRoute: (task: string, config: FactorieConfig) =>
    post<{ score: number; signals: string[]; decision: "team" | "single" | "doubtful" }>("/api/config/route-test", {
      task,
      config,
    }),
  testTerminal: (command: string, config: FactorieConfig) =>
    post<{ action: ShellAction; rule: { pattern: string; note: string } | null }>("/api/config/terminal-test", {
      command,
      config,
    }),
  runtime: (executionId: string) => request<RuntimeStatus>(`/api/executions/${executionId}/runtime`),
  runtimeStats: (executionId: string) =>
    request<{ stats: { cpu: string; memory: string; pids: string } | null }>(`/api/executions/${executionId}/runtime/stats`),
  runtimeRun: (executionId: string, command: string, port: number) =>
    post<RuntimeStatus>(`/api/executions/${executionId}/runtime/run`, { command, port }),
  runtimeAction: (executionId: string, action: "stop-app" | "stop" | "recreate") =>
    post<RuntimeStatus>(`/api/executions/${executionId}/runtime/${action}`),
  allowDomain: (domain: string) => post<{ allowed_domains: string[] }>("/api/config/allow-domain", { domain }),
  reset: () => post<WebStatus>("/api/web/reset"),
  useProject: (name: string) => post<WebStatus>("/api/web/project", { name }),
};
