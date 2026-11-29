import type { FlowEvent, Overview, ProjectFile, WebStatus } from "./types";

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
  reply: (text: string) => post<WebStatus>("/api/web/reply", { text }),
  reset: () => post<WebStatus>("/api/web/reset"),
  useProject: (name: string) => post<WebStatus>("/api/web/project", { name }),
};
