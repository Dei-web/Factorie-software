import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";
import type { FlowEvent, Overview, WebStatus } from "./types";

export type LiveState = "connecting" | "live" | "offline";

/**
 * Datos del panel: resumen de ejecuciones, eventos de la ejecución seleccionada y
 * stream SSE en vivo (los eventos llegan aunque el agente corra en la CLI u otro proceso).
 */
export function useFlowData() {
  const [overview, setOverview] = useState<Overview | null>(null);
  const [web, setWeb] = useState<WebStatus | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [events, setEvents] = useState<FlowEvent[]>([]);
  const [loading, setLoading] = useState(false);
  const [live, setLive] = useState<LiveState>("connecting");
  const [follow, setFollow] = useState(true);

  const selectedRef = useRef<string | null>(null);
  const followRef = useRef(follow);
  // Tras «Nueva conversación»: ejecución que se dejó atrás, hasta que empiece la siguiente.
  const startingFrom = useRef<{ previous: string | null } | null>(null);
  const buffer = useRef<FlowEvent[]>([]);
  const overviewTimer = useRef<number | null>(null);
  followRef.current = follow;

  const refreshOverview = useCallback(async () => {
    try {
      const data = await api.overview();
      setOverview(data);
      setWeb(data.web);
      return data;
    } catch {
      return null;
    }
  }, []);

  const scheduleOverview = useCallback(() => {
    if (overviewTimer.current !== null) return;
    overviewTimer.current = window.setTimeout(() => {
      overviewTimer.current = null;
      void refreshOverview();
    }, 1200);
  }, [refreshOverview]);

  const select = useCallback(async (executionId: string | null) => {
    startingFrom.current = null;
    selectedRef.current = executionId;
    setSelectedId(executionId);
    buffer.current = [];
    if (!executionId) {
      setEvents([]);
      return;
    }
    setLoading(true);
    try {
      const loaded = await api.events(executionId);
      if (selectedRef.current === executionId) setEvents(loaded);
    } finally {
      setLoading(false);
    }
  }, []);

  /** Limpia la pantalla para una conversación nueva; al crearse su ejecución, se muestra sola. */
  const startNew = useCallback((previous: string | null) => {
    void select(null);
    startingFrom.current = { previous };
  }, [select]);

  useEffect(() => {
    const starting = startingFrom.current;
    if (starting && web?.execution_id && web.execution_id !== starting.previous) {
      void select(web.execution_id);
      void refreshOverview();
    }
  }, [web, select, refreshOverview]);

  // Carga inicial: selecciona la ejecución con actividad más reciente.
  useEffect(() => {
    void refreshOverview().then((data) => {
      if (!data || selectedRef.current) return;
      const first = data.executions.find((e) => e.events > 0) ?? data.executions[0];
      if (first) void select(first.execution_id);
    });
  }, [refreshOverview, select]);

  // Stream en vivo. Los eventos se agrupan por frame para no re-renderizar en cada uno.
  useEffect(() => {
    let source: EventSource | null = null;
    let frame = 0;
    let closed = false;
    let retry: number | undefined;

    const flush = () => {
      frame = 0;
      const batch = buffer.current;
      buffer.current = [];
      if (!batch.length) return;
      setEvents((previous) => {
        const lastId = previous.length ? previous[previous.length - 1].id : 0;
        const fresh = batch.filter((e) => e.id > lastId);
        return fresh.length ? [...previous, ...fresh] : previous;
      });
    };

    const connect = () => {
      source = new EventSource("/api/stream");
      source.onopen = () => setLive("live");
      source.onerror = () => {
        setLive("offline");
        source?.close();
        if (!closed) retry = window.setTimeout(connect, 2500);
      };
      source.addEventListener("flow", (message) => {
        const event = JSON.parse((message as MessageEvent).data) as FlowEvent;
        scheduleOverview();
        if (event.execution_id !== selectedRef.current) {
          if (followRef.current && event.kind === "run_start") void select(event.execution_id);
          return;
        }
        buffer.current.push(event);
        if (!frame) frame = requestAnimationFrame(flush);
      });
      source.addEventListener("web", (message) => {
        setWeb(JSON.parse((message as MessageEvent).data) as WebStatus);
      });
    };

    connect();
    return () => {
      closed = true;
      source?.close();
      if (retry) clearTimeout(retry);
      if (frame) cancelAnimationFrame(frame);
    };
  }, [scheduleOverview, select]);

  return {
    overview,
    web,
    setWeb,
    selectedId,
    select,
    startNew,
    events,
    loading,
    live,
    follow,
    setFollow,
    refreshOverview,
  };
}
