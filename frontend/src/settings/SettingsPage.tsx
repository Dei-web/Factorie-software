import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import type { ConfigResponse, FactorieConfig, HookRule, McpServer, ShellAction, SpecialistId } from "../types";
import { FormRow, KeyValueInput, LinesInput, ListActions, move, Section, Segmented, TextEditor, Toggle } from "./controls";

const NAV = [
  { id: "model", label: "Modelo" },
  { id: "team", label: "Equipo" },
  { id: "saving", label: "Ahorro" },
  { id: "prompt", label: "Prompt" },
  { id: "rules", label: "Reglas" },
  { id: "terminal", label: "Terminal" },
  { id: "sandbox", label: "Contenedor" },
  { id: "tools", label: "Tools" },
  { id: "mcp", label: "MCP" },
  { id: "hooks", label: "Hooks" },
];

const ACTIONS: { value: ShellAction; label: string; tone: string }[] = [
  { value: "allow", label: "Permitir", tone: "t-ok" },
  { value: "ask", label: "Preguntar", tone: "t-warn" },
  { value: "deny", label: "Bloquear", tone: "t-err" },
];

const MCP_PRESETS: McpServer[] = [
  { name: "playwright", transport: "stdio", command: "npx", args: ["-y", "@playwright/mcp@latest", "--isolated"], env: {}, url: "", headers: {}, enabled: true, location: "container" },
  { name: "context7", transport: "stdio", command: "npx", args: ["-y", "@upstash/context7-mcp"], env: {}, url: "", headers: {}, enabled: true, location: "container" },
  { name: "fetch", transport: "stdio", command: "uvx", args: ["mcp-server-fetch"], env: {}, url: "", headers: {}, enabled: true, location: "container" },
];

const HOOK_TEMPLATES: HookRule[] = [
  { name: "ruff tras editar Python", enabled: true, event: "after_tool", tool: "*", match: '"path": "[^"]+\\.py"', action: "run_command", message: "", command: "uv run ruff check --quiet . || true", only_on_error: false },
  { name: "Proteger .env", enabled: true, event: "before_tool", tool: "*", match: "\\.env", action: "block", message: "No modifiques ni leas archivos .env; usa variables de ejemplo.", command: "", only_on_error: false },
  { name: "Aprobar escrituras", enabled: true, event: "before_tool", tool: "write", match: "", action: "ask", message: "El agente quiere crear o sobrescribir un archivo", command: "", only_on_error: false },
  { name: "Recordatorio tras fallo", enabled: true, event: "after_tool", tool: "shell", match: "", action: "note", message: "El comando falló: lee el error completo y corrige la causa antes de reintentar.", command: "", only_on_error: true },
];

const emptyHook = (): HookRule => ({ name: "nuevo hook", enabled: true, event: "after_tool", tool: "*", match: "", action: "note", message: "", command: "", only_on_error: false });

export function SettingsPage() {
  const [loaded, setLoaded] = useState<ConfigResponse | null>(null);
  const [draft, setDraft] = useState<FactorieConfig | null>(null);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ tone: "ok" | "err"; text: string } | null>(null);
  const [active, setActive] = useState("model");

  useEffect(() => {
    api.config().then((r) => {
      setLoaded(r);
      setDraft(structuredClone(r.config));
    }).catch((e) => setMessage({ tone: "err", text: String(e) }));
  }, []);

  // Resalta en el menú la sección visible (scroll-spy).
  useEffect(() => {
    const body = document.querySelector(".settings-body");
    if (!body || !draft) return;
    const observer = new IntersectionObserver(
      (entries) => {
        const visible = entries.filter((e) => e.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top)[0];
        if (visible) setActive(visible.target.id.replace("cfg-", ""));
      },
      { root: body, rootMargin: "0px 0px -60% 0px" },
    );
    body.querySelectorAll(".settings-section").forEach((el) => observer.observe(el));
    return () => observer.disconnect();
  }, [!!draft]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (message?.tone !== "ok") return;
    const timer = setTimeout(() => setMessage(null), 4000);
    return () => clearTimeout(timer);
  }, [message]);

  const dirty = useMemo(() => !!loaded && !!draft && JSON.stringify(loaded.config) !== JSON.stringify(draft), [loaded, draft]);

  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => { if (dirty) e.preventDefault(); };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  if (!draft || !loaded) return <div className="settings"><div className="empty-state">{message?.text ?? "Cargando configuración…"}</div></div>;

  const update = (fn: (c: FactorieConfig) => void) => {
    const next = structuredClone(draft);
    fn(next);
    setDraft(next);
  };

  const save = async () => {
    setSaving(true);
    setMessage(null);
    try {
      const result = await api.saveConfig(draft);
      setLoaded({ ...loaded, config: result.config, api_key_set: result.api_key_set });
      setDraft(structuredClone(result.config));
      setMessage({ tone: "ok", text: "Guardado. Se aplica en el siguiente mensaje (el historial se conserva)." });
    } catch (e) {
      setMessage({ tone: "err", text: e instanceof Error ? e.message : String(e) });
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="settings">
      <nav className="settings-nav">
        {NAV.map((n) => (
          <a
            key={n.id}
            href={`#cfg-${n.id}`}
            className={active === n.id ? "active" : ""}
            onClick={(e) => {
              e.preventDefault();
              setActive(n.id);
              document.getElementById(`cfg-${n.id}`)?.scrollIntoView({ behavior: "smooth", block: "start" });
            }}
          >
            {n.label}
          </a>
        ))}
        <p className="muted small">Se guarda en <code>data/factorie_config.json</code> y lo usan la web, la CLI y Telegram.</p>
      </nav>

      <div className="settings-body">
        <ModelSection draft={draft} update={update} loaded={loaded} onKeySaved={() => setLoaded({ ...loaded, api_key_set: true })} />
        <TeamSection draft={draft} update={update} loaded={loaded} />
        <SavingSection draft={draft} update={update} />
        <PromptSection draft={draft} update={update} loaded={loaded} />
        <RulesSection draft={draft} update={update} />
        <TerminalSection draft={draft} update={update} />
        <SandboxSection draft={draft} update={update} loaded={loaded} />
        <ToolsSection draft={draft} update={update} loaded={loaded} />
        <McpSection draft={draft} update={update} />
        <HooksSection draft={draft} update={update} />
      </div>

      <div className={`save-bar ${dirty ? "show" : ""} ${message ? "msg" : ""}`}>
        {message && <span className={message.tone === "ok" ? "ok-text" : "err-text"}>{message.text}</span>}
        {dirty && <span className="muted">Cambios sin guardar</span>}
        <div className="save-actions">
          <button className="btn" disabled={!dirty || saving} onClick={() => { setDraft(structuredClone(loaded.config)); setMessage(null); }}>Descartar</button>
          <button className="btn primary" disabled={!dirty || saving} onClick={() => void save()}>{saving ? "Guardando…" : "Guardar"}</button>
        </div>
      </div>
    </div>
  );
}

type SectionProps = { draft: FactorieConfig; update: (fn: (c: FactorieConfig) => void) => void };

/* ------------------------------------------------------------------ modelo */
function ModelSection({ draft, update, loaded, onKeySaved }: SectionProps & { loaded: ConfigResponse; onKeySaved: () => void }) {
  const m = draft.model;
  const [models, setModels] = useState<string[]>([]);
  const [loadingModels, setLoadingModels] = useState(false);
  const [modelError, setModelError] = useState<string | null>(null);
  const [key, setKey] = useState("");
  const [keyMsg, setKeyMsg] = useState<string | null>(null);
  const [extra, setExtra] = useState(JSON.stringify(m.extra_params, null, 2));
  const [extraError, setExtraError] = useState<string | null>(null);
  const keyChanged = m.api_key_env !== loaded.config.model.api_key_env;

  const loadModels = async () => {
    setLoadingModels(true);
    setModelError(null);
    try {
      setModels((await api.models(m.base_url, m.api_key_env)).models);
    } catch (e) {
      setModelError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoadingModels(false);
    }
  };

  return (
    <Section id="model" title="Modelo" description="Cualquier proveedor compatible con la API de OpenAI.">
      <div className="presets">
        {loaded.catalog.providers.map((p) => (
          <button
            key={p.id}
            className={`chip ${m.base_url === p.base_url ? "active" : ""}`}
            onClick={() => update((c) => { c.model.base_url = p.base_url; c.model.api_key_env = p.api_key_env; })}
          >
            {p.label}
          </button>
        ))}
      </div>
      <div className="form-grid">
        <FormRow label="Base URL">
          <input className="input mono" value={m.base_url} onChange={(e) => update((c) => { c.model.base_url = e.target.value; })} />
        </FormRow>
        <FormRow label="Modelo" hint={models.length ? `${models.length} disponibles` : undefined}>
          <div className="inline">
            <input className="input mono" list="model-list" value={m.model_id} onChange={(e) => update((c) => { c.model.model_id = e.target.value; })} />
            <datalist id="model-list">{models.map((id) => <option key={id} value={id} />)}</datalist>
            <button className="btn" disabled={loadingModels} onClick={() => void loadModels()}>{loadingModels ? "Cargando…" : "Cargar modelos"}</button>
          </div>
          {modelError && <small className="err-text">{modelError}</small>}
        </FormRow>
        <FormRow label="Variable de la API key" hint={!keyChanged && (loaded.api_key_set ? <span className="ok-text">configurada ✓</span> : <span className="err-text">sin definir</span>)}>
          <input className="input mono" value={m.api_key_env} onChange={(e) => update((c) => { c.model.api_key_env = e.target.value.toUpperCase(); })} />
        </FormRow>
        <FormRow label="API key" hint="Se guarda en .env (nunca se muestra)">
          <div className="inline">
            <input className="input mono" type="password" autoComplete="off" placeholder="pega la clave para cambiarla" value={key} onChange={(e) => setKey(e.target.value)} />
            <button
              className="btn"
              disabled={!key.trim()}
              onClick={async () => {
                try {
                  await api.setApiKey(m.api_key_env, key);
                  setKey("");
                  setKeyMsg(`Guardada en ${m.api_key_env}`);
                  onKeySaved();
                } catch (e) {
                  setKeyMsg(String(e));
                }
              }}
            >
              Guardar clave
            </button>
          </div>
          {keyMsg && <small className="muted">{keyMsg}</small>}
        </FormRow>
        <FormRow label={`Temperatura · ${m.temperature.toFixed(2)}`}>
          <input type="range" min={0} max={1.5} step={0.05} value={m.temperature} onChange={(e) => update((c) => { c.model.temperature = Number(e.target.value); })} />
        </FormRow>
        <FormRow label="Razonamiento" hint="reasoning_effort (vacío = no se envía)">
          <select className="input" value={m.reasoning_effort ?? ""} onChange={(e) => update((c) => { c.model.reasoning_effort = e.target.value || null; })}>
            {["", "none", "low", "medium", "high"].map((v) => <option key={v} value={v}>{v || "(no enviar)"}</option>)}
          </select>
        </FormRow>
        <FormRow label="Máx. tokens por respuesta">
          <input className="input mono" type="number" min={256} step={256} value={m.max_tokens} onChange={(e) => update((c) => { c.model.max_tokens = Number(e.target.value); })} />
        </FormRow>
        <FormRow label="Ventana de contexto">
          <input className="input mono" type="number" min={4096} step={1024} value={m.context_window} onChange={(e) => update((c) => { c.model.context_window = Number(e.target.value); })} />
        </FormRow>
      </div>
      <FormRow label="Parámetros extra (JSON)" hint='p. ej. {"frequency_penalty": 0.3, "top_p": 0.9}'>
        <textarea
          className="input mono"
          rows={3}
          value={extra}
          onChange={(e) => {
            setExtra(e.target.value);
            try {
              const parsed = JSON.parse(e.target.value || "{}");
              setExtraError(null);
              update((c) => { c.model.extra_params = parsed; });
            } catch {
              setExtraError("JSON inválido");
            }
          }}
        />
        {extraError && <small className="err-text">{extraError}</small>}
      </FormRow>
    </Section>
  );
}

/* ------------------------------------------------------------------ prompt */
function PromptSection({ draft, update, loaded }: SectionProps & { loaded: ConfigResponse }) {
  const [which, setWhich] = useState<"team" | "single">(draft.team.mode === "single" ? "single" : "team");
  const team = which === "team";
  const compact = draft.optimization.prompt_style === "compact";
  const defaults = team
    ? compact ? loaded.defaults.team_instructions_compact : loaded.defaults.team_instructions
    : loaded.defaults.instructions;
  const current = team ? draft.team.instructions : draft.orchestrator.instructions;
  const set = (value: string | null) =>
    update((c) => {
      if (team) c.team.instructions = value;
      else c.orchestrator.instructions = value;
    });
  const custom = current !== null;
  const value = current ?? defaults;
  const source = team ? (compact ? "prompts/compact.py" : "prompts/prompt_orchester.py") : "prompts/prompt_agent.py";
  return (
    <Section
      id="prompt"
      title="Prompt principal"
      description={
        team
          ? "Orquestador del equipo: coordina y delega. Se le añade un apéndice con los especialistas activos, la carpeta del proyecto y las reglas."
          : "Agente único: hace todo él. Se le añaden la carpeta del proyecto y las reglas activas."
      }
      actions={
        custom ? (
          <button className="btn" onClick={() => set(null)}>Restaurar por defecto</button>
        ) : (
          <button className="btn primary" onClick={() => set(defaults)}>Personalizar</button>
        )
      }
    >
      <Segmented
        value={which}
        options={[
          { value: "team", label: "Orquestador del equipo" },
          { value: "single", label: "Agente único" },
        ]}
        onChange={setWhich}
      />
      {!custom && (
        <p className="muted small">
          Usando el prompt por defecto (<code>{source}</code>{team ? `, estilo ${compact ? "compacto" : "completo"}` : ""}). Pulsa «Personalizar» para editarlo.
        </p>
      )}
      <TextEditor value={value} readOnly={!custom} minRows={18} onChange={(v) => set(v)} />
      <p className="muted small">{value.length.toLocaleString("es")} caracteres · ~{Math.round(value.length / 4).toLocaleString("es")} tokens que se reenvían en cada llamada al modelo</p>
    </Section>
  );
}

/* ------------------------------------------------------------------- ahorro */
const BUDGETS = [0, 500_000, 1_000_000, 2_000_000, 10_000_000];

function SavingSection({ draft, update }: SectionProps) {
  const o = draft.optimization;
  return (
    <Section
      id="saving"
      title="Ahorro de tokens"
      description="Cada llamada al modelo reenvía el prompt, los esquemas de las tools y el historial del agente: lo que se recorta aquí se ahorra en cada turno."
    >
      <div className="saving-grid">
        <div className="saving-card">
          <h4>Estilo de prompts del equipo</h4>
          <Segmented
            value={o.prompt_style}
            options={[{ value: "compact", label: "Compactos" }, { value: "full", label: "Completos" }]}
            onChange={(v) => update((c) => { c.optimization.prompt_style = v; })}
          />
          <p className="muted small">
            Compactos: mismos roles y reglas en ~1/4 del tamaño (orquestador ~1,1k tokens en vez de ~4,9k; Spec Writer ~0,6k en vez de ~5,9k).
            Completos: tus prompts originales de <code>prompts/</code>. Los prompts personalizados no cambian.
          </p>
        </div>
        <div className="saving-card">
          <h4>Gestión del contexto</h4>
          <Segmented
            value={o.context_strategy}
            options={[{ value: "saver", label: "Ahorro" }, { value: "standard", label: "Estándar" }]}
            onChange={(v) => update((c) => { c.optimization.context_strategy = v; })}
          />
          <p className="muted small">
            Ahorro: recorta los resultados de tools grandes a una vista previa y aparta los de hace más de 12 mensajes (el agente
            los recupera con <code>retrieve_context</code> si los necesita); resume lo antiguo al 70 % de la ventana.
            Estándar: solo resume al 85 %, que con ventanas de 128k casi nunca ocurre.
          </p>
        </div>
        <div className="saving-card">
          <h4>Lista de tareas (todo_write)</h4>
          <Segmented
            value={o.todos}
            options={[{ value: "auto", label: "Auto" }, { value: "always", label: "Siempre" }, { value: "never", label: "Nunca" }]}
            onChange={(v) => update((c) => { c.optimization.todos = v; })}
          />
          <p className="muted small">
            Cada actualización de la lista es una llamada al modelo más. Auto: la usan el orquestador del equipo y el agente
            único en tareas de varios pasos; en tareas pequeñas y en los especialistas (que ya reciben una tarea acotada) no.
          </p>
        </div>
        <div className="saving-card">
          <h4>Verificación al terminar</h4>
          <Segmented
            value={draft.verification.enabled ? "on" : "off"}
            options={[{ value: "on", label: "Siempre" }, { value: "off", label: "Desactivada" }]}
            onChange={(v) => update((c) => { c.verification.enabled = v === "on"; })}
          />
          <label className="muted small">
            Rondas de corrección
            <input
              className="input mono"
              type="number"
              min={0}
              max={10}
              value={draft.verification.max_fix_rounds}
              onChange={(e) => update((c) => { c.verification.max_fix_rounds = Math.min(10, Math.max(0, Math.round(Number(e.target.value)))); })}
            />
          </label>
          <p className="muted small">
            Cuando el agente dice que ha terminado y cambió código, el harness instala el proyecto desde cero, pasa sus pruebas,
            arranca sus aplicaciones y revisa Docker Compose. Si algo falla se lo devuelve al equipo; si agota las rondas, la
            tarea se marca como no terminada. Ejecutarla no gasta tokens; las correcciones sí.
          </p>
        </div>
        <div className="saving-card">
          <h4>Presupuesto por petición</h4>
          <div className="presets">
            {BUDGETS.map((b) => (
              <button key={b} className={`chip ${o.token_budget === b ? "active" : ""}`} onClick={() => update((c) => { c.optimization.token_budget = b; })}>
                {b === 0 ? "Sin límite" : b >= 1_000_000 ? `${b / 1_000_000} M` : `${b / 1000}k`}
              </button>
            ))}
          </div>
          <input
            className="input mono"
            type="number"
            min={0}
            step={10000}
            value={o.token_budget}
            onChange={(e) => update((c) => { c.optimization.token_budget = Math.max(0, Number(e.target.value)); })}
          />
          <p className="muted small">
            Tokens de entrada + salida sumando todos los agentes de una petición. Al llegar al límite se detiene la petición y el
            panel lo marca. Cada llamada ya parte de ~4–8k tokens, así que pon cientos de miles; para un proyecto grande, varios millones.
          </p>
        </div>
      </div>
    </Section>
  );
}

/* ------------------------------------------------------------------ equipo */
function TeamSection({ draft, update, loaded }: SectionProps & { loaded: ConfigResponse }) {
  const [openPrompt, setOpenPrompt] = useState<SpecialistId | null>(null);
  const specialistDefault = (id: SpecialistId) =>
    draft.optimization.prompt_style === "compact" ? loaded.defaults.specialists_compact[id] : loaded.defaults.specialists[id];
  const team = draft.team.mode !== "single";
  const enabledCount = Object.values(draft.team.specialists).filter((s) => s.enabled).length;

  return (
    <Section
      id="team"
      title="Equipo de agentes"
      description="En modo equipo el orquestador no escribe código: solo lee, planifica y delega en los especialistas, que trabajan sobre la misma carpeta del proyecto."
    >
      <FormRow label="Modo de trabajo">
        <Segmented
          value={draft.team.mode}
          options={[
            { value: "auto", label: "Auto" },
            { value: "team", label: "Siempre equipo" },
            { value: "single", label: "Siempre agente único" },
          ]}
          onChange={(v) => update((c) => { c.team.mode = v; })}
        />
      </FormRow>
      <p className="muted small">
        {draft.team.mode === "auto"
          ? "Al empezar cada conversación se decide si la tarea lo amerita: productos nuevos con varias piezas → equipo; cambios, arreglos y cosas pequeñas → agente único. La decisión se mantiene en toda la conversación y se ve en el flujo."
          : team
            ? "Más control y separación de roles, pero más llamadas al modelo (cada especialista empieza con su propio contexto)."
            : "Un solo agente con todas las tools: más rápido y barato. Los especialistas no se usan."}
        {team && enabledCount === 0 && <b className="err-text"> Sin especialistas activos se usará el agente único.</b>}
      </p>
      {draft.team.mode === "auto" && <RoutingPanel draft={draft} update={update} />}

      <div className={`team-grid ${team ? "" : "off"}`}>
        {loaded.catalog.specialists.map(({ id, label, description }) => {
          const spec = draft.team.specialists[id];
          const custom = spec.instructions !== null;
          return (
            <div key={id} className={`specialist ${spec.enabled ? "" : "off"}`}>
              <div className="card-editor-head">
                <Toggle checked={spec.enabled} onChange={(v) => update((c) => { c.team.specialists[id].enabled = v; })} />
                <div className="specialist-name">
                  <b>{label}</b>
                  <code>{id}</code>
                </div>
              </div>
              <p className="muted small">{description}</p>
              <FormRow label="Modelo" hint="vacío = el del orquestador">
                <input
                  className="input mono"
                  list="model-list"
                  value={spec.model_id ?? ""}
                  placeholder={`heredado · ${draft.model.model_id}`}
                  onChange={(e) => update((c) => { c.team.specialists[id].model_id = e.target.value.trim() || null; })}
                />
              </FormRow>
              <div className="form-row">
                <span className="form-label">Tools</span>
                <div className="tool-toggles">
                  {loaded.catalog.specialist_tools.map((tool) => {
                    const on = spec.tools.includes(tool.id);
                    return (
                      <button
                        key={tool.id}
                        type="button"
                        className={`tool-toggle ${on ? "on" : ""}`}
                        onClick={() =>
                          update((c) => {
                            const list = c.team.specialists[id].tools;
                            c.team.specialists[id].tools = on ? list.filter((t) => t !== tool.id) : [...list, tool.id];
                          })
                        }
                      >
                        {tool.label}
                      </button>
                    );
                  })}
                </div>
              </div>
              <div className="specialist-prompt">
                <button className="link" onClick={() => setOpenPrompt(openPrompt === id ? null : id)}>
                  {openPrompt === id ? "Ocultar prompt" : custom ? "Editar prompt (personalizado)" : "Ver / personalizar prompt"}
                </button>
                {openPrompt === id && (
                  <>
                    <div className="inline-actions">
                      {custom ? (
                        <button className="btn" onClick={() => update((c) => { c.team.specialists[id].instructions = null; })}>Restaurar por defecto</button>
                      ) : (
                        <button className="btn primary" onClick={() => update((c) => { c.team.specialists[id].instructions = specialistDefault(id); })}>Personalizar</button>
                      )}
                    </div>
                    <TextEditor
                      value={spec.instructions ?? specialistDefault(id)}
                      readOnly={!custom}
                      minRows={14}
                      onChange={(v) => update((c) => { c.team.specialists[id].instructions = v; })}
                    />
                  </>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </Section>
  );
}

function RoutingPanel({ draft, update }: SectionProps) {
  const r = draft.team.routing;
  const [task, setTask] = useState("Créame una tienda online con React, API en FastAPI, PostgreSQL y login con JWT");
  const [result, setResult] = useState<{ score: number; signals: string[]; decision: string } | null>(null);

  useEffect(() => {
    if (!task.trim()) { setResult(null); return; }
    const timer = setTimeout(() => api.testRoute(task, draft).then(setResult).catch(() => setResult(null)), 250);
    return () => clearTimeout(timer);
  }, [task, draft]);

  const label: Record<string, string> = {
    team: "equipo de especialistas",
    single: "agente único",
    doubtful: r.llm_for_doubtful ? "dudoso → decide el modelo" : "dudoso → agente único",
  };

  return (
    <div className="routing-panel">
      <div className="routing-controls">
        <FormRow label="Equipo desde" hint="puntuación ≥">
          <input className="input mono small-input" type="number" value={r.team_threshold} onChange={(e) => update((c) => { c.team.routing.team_threshold = Number(e.target.value); })} />
        </FormRow>
        <FormRow label="Agente único hasta" hint="puntuación ≤">
          <input className="input mono small-input" type="number" value={r.single_threshold} onChange={(e) => update((c) => { c.team.routing.single_threshold = Number(e.target.value); })} />
        </FormRow>
        <Toggle
          checked={r.llm_for_doubtful}
          label="En casos dudosos, que decida el modelo (1 llamada mínima)"
          onChange={(v) => update((c) => { c.team.routing.llm_for_doubtful = v; })}
        />
      </div>
      <div className="probe route-probe">
        <span className="probe-prompt">?</span>
        <input className="input" value={task} onChange={(e) => setTask(e.target.value)} placeholder="Prueba una tarea…" />
        {result && <span className={`probe-result r-${result.decision}`}>{result.score} → {label[result.decision]}</span>}
      </div>
      {result && result.signals.length > 0 && (
        <div className="tool-chips">{result.signals.map((sig) => <span key={sig} className="tool-chip">{sig}</span>)}</div>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ reglas */
function RulesSection({ draft, update }: SectionProps) {
  return (
    <Section
      id="rules"
      title="Reglas"
      description="Instrucciones obligatorias que se añaden al prompt (convenciones, stack preferido, cosas prohibidas…)."
      actions={<button className="btn" onClick={() => update((c) => { c.rules.push({ text: "", enabled: true }); })}>+ Regla</button>}
    >
      {!draft.rules.length && <p className="muted small">Sin reglas. Ejemplos: «Usa siempre TypeScript estricto», «Escribe los commits en español», «No uses jQuery».</p>}
      <div className="list">
        {draft.rules.map((rule, i) => (
          <div key={i} className={`list-item ${rule.enabled ? "" : "off"}`}>
            <Toggle checked={rule.enabled} onChange={(v) => update((c) => { c.rules[i].enabled = v; })} />
            <input className="input" value={rule.text} placeholder="Escribe la regla…" onChange={(e) => update((c) => { c.rules[i].text = e.target.value; })} />
            <ListActions
              onUp={i > 0 ? () => update((c) => { c.rules = move(c.rules, i, -1); }) : undefined}
              onDown={i < draft.rules.length - 1 ? () => update((c) => { c.rules = move(c.rules, i, 1); }) : undefined}
              onRemove={() => update((c) => { c.rules.splice(i, 1); })}
            />
          </div>
        ))}
      </div>
    </Section>
  );
}

/* ---------------------------------------------------------------- terminal */
function TerminalSection({ draft, update }: SectionProps) {
  const [probe, setProbe] = useState("git push origin main");
  const [result, setResult] = useState<{ action: ShellAction; rule: { pattern: string; note: string } | null } | null>(null);

  useEffect(() => {
    if (!probe.trim()) { setResult(null); return; }
    const timer = setTimeout(() => api.testTerminal(probe, draft).then(setResult).catch(() => setResult(null)), 250);
    return () => clearTimeout(timer);
  }, [probe, draft]);

  const label = { allow: "se ejecuta", ask: "pedirá aprobación", deny: "se bloquea" };

  return (
    <Section
      id="terminal"
      title="Permisos de terminal"
      description={<>Se evalúan en orden sobre cada comando de <code>shell</code> y de las tools de comando; gana la primera regla que coincide. Patrones glob: <code>*</code> cualquier cosa, <code>?</code> un carácter.</>}
      actions={<button className="btn" onClick={() => update((c) => { c.terminal.rules.push({ pattern: "", action: "ask", note: "" }); })}>+ Regla</button>}
    >
      <FormRow label="Si ninguna regla coincide">
        <Segmented value={draft.terminal.default_action} options={ACTIONS} onChange={(v) => update((c) => { c.terminal.default_action = v; })} />
      </FormRow>
      <div className="list">
        {draft.terminal.rules.map((rule, i) => (
          <div key={i} className="list-item term-rule">
            <span className="rule-index">{i + 1}</span>
            <input className="input mono" value={rule.pattern} placeholder="*npm publish*" onChange={(e) => update((c) => { c.terminal.rules[i].pattern = e.target.value; })} />
            <Segmented value={rule.action} options={ACTIONS} onChange={(v) => update((c) => { c.terminal.rules[i].action = v; })} />
            <input className="input" value={rule.note} placeholder="motivo (opcional)" onChange={(e) => update((c) => { c.terminal.rules[i].note = e.target.value; })} />
            <ListActions
              onUp={i > 0 ? () => update((c) => { c.terminal.rules = move(c.terminal.rules, i, -1); }) : undefined}
              onDown={i < draft.terminal.rules.length - 1 ? () => update((c) => { c.terminal.rules = move(c.terminal.rules, i, 1); }) : undefined}
              onRemove={() => update((c) => { c.terminal.rules.splice(i, 1); })}
            />
          </div>
        ))}
      </div>
      <div className="probe">
        <span className="probe-prompt">$</span>
        <input className="input mono" value={probe} onChange={(e) => setProbe(e.target.value)} placeholder="Prueba un comando…" />
        {result && (
          <span className={`probe-result a-${result.action}`}>
            {label[result.action]} {result.rule ? <>· regla <code>{result.rule.pattern}</code></> : "· por defecto"}
          </span>
        )}
      </div>
    </Section>
  );
}

/* ------------------------------------------------------------------- tools */
function SandboxSection({ draft, update, loaded }: SectionProps & { loaded: ConfigResponse }) {
  const s = draft.sandbox;
  const docker = s.mode === "docker";
  return (
    <Section
      id="sandbox"
      title="Contenedor"
      description="Dónde se ejecuta el código de los proyectos y qué puede ver. Al guardar, cada contenedor se recrea en su próximo uso; los archivos del proyecto se conservan."
    >
      <FormRow label="Ejecución">
        <Segmented
          value={s.mode}
          options={[{ value: "docker", label: "Docker (aislado)", tone: "t-ok" }, { value: "local", label: "Mi máquina", tone: "t-err" }]}
          onChange={(v) => update((c) => { c.sandbox.mode = v; })}
        />
        {!docker && <small className="err-text">Sin aislamiento: el agente ejecuta comandos en tu máquina con tus permisos.</small>}
      </FormRow>
      {docker && (
        <>
          <FormRow label="Red">
            <Segmented
              value={s.network}
              options={[
                { value: "controlled", label: "Dominios permitidos", tone: "t-ok" },
                { value: "open", label: "Abierta", tone: "t-warn" },
                { value: "none", label: "Sin red" },
              ]}
              onChange={(v) => update((c) => { c.sandbox.network = v; })}
            />
            {s.network === "open" && (
              <small className="warn-text">Alcanza cualquier dirección, incluidos tu red local y los puertos de tu máquina abiertos en 0.0.0.0.</small>
            )}
            {s.network === "none" && <small className="muted">No se podrán instalar dependencias.</small>}
          </FormRow>
          {s.network === "controlled" && (
            <FormRow label="Dominios permitidos" hint="Uno por línea, solo HTTPS. *.ejemplo.com permite sus subdominios">
              <LinesInput value={s.allowed_domains} onChange={(v) => update((c) => { c.sandbox.allowed_domains = v; })} />
              <button
                className="btn self-start"
                disabled={JSON.stringify(s.allowed_domains) === JSON.stringify(loaded.catalog.default_domains)}
                onClick={() => update((c) => { c.sandbox.allowed_domains = [...loaded.catalog.default_domains]; })}
              >
                Restaurar lista inicial
              </button>
            </FormRow>
          )}
          <div className="form-grid">
            <FormRow label="Memoria" hint="p. ej. 512m o 4g">
              <input className="input mono" value={s.memory} onChange={(e) => update((c) => { c.sandbox.memory = e.target.value.trim().toLowerCase(); })} />
            </FormRow>
            <FormRow label="CPU" hint="núcleos">
              <input className="input mono" type="number" min={0.5} step={0.5} value={s.cpus} onChange={(e) => update((c) => { c.sandbox.cpus = Number(e.target.value); })} />
            </FormRow>
            <FormRow label="Procesos" hint="máximo, incluidos hilos">
              <input className="input mono" type="number" min={64} step={64} value={s.pids} onChange={(e) => update((c) => { c.sandbox.pids = Number(e.target.value); })} />
            </FormRow>
          </div>
          <FormRow label="Variables de entorno visibles" hint="Solo nombres, uno por línea. El código del proyecto podrá leer su valor">
            <LinesInput value={s.env_passthrough} placeholder="Ninguna" onChange={(v) => update((c) => { c.sandbox.env_passthrough = v; })} />
          </FormRow>
        </>
      )}
    </Section>
  );
}

function ToolsSection({ draft, update, loaded }: SectionProps & { loaded: ConfigResponse }) {
  const tools = draft.orchestrator.tools;
  return (
    <Section
      id="tools"
      title="Tools"
      description="Qué puede usar el agente. Las tools de comando se definen aquí sin escribir Python."
      actions={
        <button
          className="btn"
          onClick={() => update((c) => { c.command_tools.push({ name: "mi_tool", description: "", command: "echo {texto}", params: [{ name: "texto", description: "", type: "string", required: true }], timeout: 120, enabled: true }); })}
        >
          + Tool de comando
        </button>
      }
    >
      {draft.team.mode === "team" && (
        <p className="muted small">
          En modo equipo estas casillas no se usan: el orquestador solo tiene <code>read</code>, <code>subagent</code> y <code>handoff_to_user</code>, y las tools de cada especialista se eligen en «Equipo».
        </p>
      )}
      <div className={`tool-grid ${draft.team.mode === "team" ? "off" : ""}`}>
        {loaded.catalog.builtin_tools.map((t) => (
          <div key={t.id} className={`tool-card ${tools[t.id] ? "" : "off"}`}>
            <div className="tool-card-head">
              <code>{t.label}</code>
              <Toggle checked={!!tools[t.id]} onChange={(v) => update((c) => { (c.orchestrator.tools as any)[t.id] = v; })} />
            </div>
            <p>{t.description}</p>
            {t.id === "subagent" && tools.subagent && (
              <FormRow label="Profundidad máx.">
                <input className="input mono small-input" type="number" min={1} max={4} value={tools.subagent_max_depth} onChange={(e) => update((c) => { c.orchestrator.tools.subagent_max_depth = Number(e.target.value); })} />
              </FormRow>
            )}
          </div>
        ))}
      </div>

      {draft.command_tools.length > 0 && <h3 className="sub-title">Tools de comando</h3>}
      {draft.command_tools.map((tool, i) => (
        <div key={i} className={`card-editor ${tool.enabled ? "" : "off"}`}>
          <div className="card-editor-head">
            <Toggle checked={tool.enabled} onChange={(v) => update((c) => { c.command_tools[i].enabled = v; })} />
            <input className="input mono name-input" value={tool.name} onChange={(e) => update((c) => { c.command_tools[i].name = e.target.value; })} />
            <ListActions onRemove={() => update((c) => { c.command_tools.splice(i, 1); })} />
          </div>
          <FormRow label="Descripción" hint="El agente la lee para decidir cuándo usarla">
            <input className="input" value={tool.description} onChange={(e) => update((c) => { c.command_tools[i].description = e.target.value; })} />
          </FormRow>
          <FormRow label="Comando" hint={<>Usa <code>{"{param}"}</code>; los valores se escapan</>}>
            <input className="input mono" value={tool.command} onChange={(e) => update((c) => { c.command_tools[i].command = e.target.value; })} />
          </FormRow>
          <div className="params">
            {tool.params.map((param, j) => (
              <div key={j} className="param-row">
                <input className="input mono" value={param.name} placeholder="nombre" onChange={(e) => update((c) => { c.command_tools[i].params[j].name = e.target.value; })} />
                <select className="input" value={param.type} onChange={(e) => update((c) => { c.command_tools[i].params[j].type = e.target.value as any; })}>
                  {["string", "integer", "number", "boolean"].map((t) => <option key={t}>{t}</option>)}
                </select>
                <input className="input" value={param.description} placeholder="descripción" onChange={(e) => update((c) => { c.command_tools[i].params[j].description = e.target.value; })} />
                <Toggle checked={param.required} label="obligatorio" onChange={(v) => update((c) => { c.command_tools[i].params[j].required = v; })} />
                <button className="icon-btn danger" onClick={() => update((c) => { c.command_tools[i].params.splice(j, 1); })}>✕</button>
              </div>
            ))}
            <button className="link" onClick={() => update((c) => { c.command_tools[i].params.push({ name: "", description: "", type: "string", required: true }); })}>+ parámetro</button>
          </div>
          <FormRow label="Timeout (s)">
            <input className="input mono small-input" type="number" min={1} value={tool.timeout} onChange={(e) => update((c) => { c.command_tools[i].timeout = Number(e.target.value); })} />
          </FormRow>
        </div>
      ))}
    </Section>
  );
}

/* --------------------------------------------------------------------- MCP */
function McpSection({ draft, update }: SectionProps) {
  const [tests, setTests] = useState<Record<number, { loading?: boolean; error?: string; tools?: { name: string; description: string }[] }>>({});

  const test = async (i: number) => {
    setTests((t) => ({ ...t, [i]: { loading: true } }));
    try {
      const r = await api.testMcp(draft.mcp_servers[i]);
      setTests((t) => ({ ...t, [i]: { tools: r.tools } }));
    } catch (e) {
      setTests((t) => ({ ...t, [i]: { error: e instanceof Error ? e.message : String(e) } }));
    }
  };

  return (
    <Section
      id="mcp"
      title="Servidores MCP"
      description="Sus tools se añaden al agente con el nombre del servidor como prefijo. Si uno no arranca, el agente sigue sin él."
      actions={
        <>
          {MCP_PRESETS.filter((p) => !draft.mcp_servers.some((s) => s.name === p.name)).map((p) => (
            <button key={p.name} className="chip" onClick={() => update((c) => { c.mcp_servers.push(structuredClone(p)); })}>+ {p.name}</button>
          ))}
          <button className="btn" onClick={() => update((c) => { c.mcp_servers.push({ name: "servidor", transport: "stdio", command: "", args: [], env: {}, url: "", headers: {}, enabled: true, location: "container" }); })}>+ Servidor</button>
        </>
      }
    >
      {!draft.mcp_servers.length && <p className="muted small">Sin servidores MCP.</p>}
      {draft.mcp_servers.map((server, i) => (
        <div key={i} className={`card-editor ${server.enabled ? "" : "off"}`}>
          <div className="card-editor-head">
            <Toggle checked={server.enabled} onChange={(v) => update((c) => { c.mcp_servers[i].enabled = v; })} />
            <input className="input mono name-input" value={server.name} onChange={(e) => update((c) => { c.mcp_servers[i].name = e.target.value; })} />
            <Segmented
              value={server.transport}
              options={[{ value: "stdio", label: "stdio" }, { value: "http", label: "HTTP" }, { value: "sse", label: "SSE" }]}
              onChange={(v) => update((c) => { c.mcp_servers[i].transport = v; })}
            />
            <button className="btn" disabled={tests[i]?.loading} onClick={() => void test(i)}>{tests[i]?.loading ? "Conectando…" : "Probar"}</button>
            <ListActions onRemove={() => update((c) => { c.mcp_servers.splice(i, 1); })} />
          </div>
          {server.transport === "stdio" ? (
            <>
              <FormRow label="Comando">
                <input
                  className="input mono"
                  value={[server.command, ...server.args].join(" ")}
                  placeholder="npx -y @playwright/mcp@latest"
                  onChange={(e) => {
                    const [command = "", ...args] = e.target.value.split(" ");
                    update((c) => { c.mcp_servers[i].command = command; c.mcp_servers[i].args = args; });
                  }}
                />
              </FormRow>
              <FormRow label="Variables de entorno" hint="CLAVE=valor, una por línea">
                <KeyValueInput value={server.env} onChange={(v) => update((c) => { c.mcp_servers[i].env = v; })} />
              </FormRow>
              {draft.sandbox.mode === "docker" && (
                <FormRow
                  label="Dónde se ejecuta"
                  hint={server.location === "host"
                    ? "Sin aislamiento: solo para servidores de confianza"
                    : "El código del proyecto podría leer sus variables de entorno"}
                >
                  <Segmented
                    value={server.location}
                    options={[{ value: "container", label: "Contenedor" }, { value: "host", label: "Mi máquina", tone: "t-err" }]}
                    onChange={(v) => update((c) => { c.mcp_servers[i].location = v; })}
                  />
                </FormRow>
              )}
            </>
          ) : (
            <>
              <FormRow label="URL">
                <input className="input mono" value={server.url} placeholder="https://…/mcp" onChange={(e) => update((c) => { c.mcp_servers[i].url = e.target.value; })} />
              </FormRow>
              <FormRow label="Cabeceras" hint="Nombre: valor, una por línea">
                <KeyValueInput separator=":" value={server.headers} onChange={(v) => update((c) => { c.mcp_servers[i].headers = v; })} />
              </FormRow>
            </>
          )}
          {tests[i]?.error && <div className="test-result err">{tests[i].error}</div>}
          {tests[i]?.tools && (
            <div className="test-result ok">
              <b>{tests[i].tools!.length} tools</b>
              <div className="tool-chips">{tests[i].tools!.map((t) => <span key={t.name} className="tool-chip" title={t.description}>{t.name}</span>)}</div>
            </div>
          )}
        </div>
      ))}
    </Section>
  );
}

/* ------------------------------------------------------------------- hooks */
function HooksSection({ draft, update }: SectionProps) {
  return (
    <Section
      id="hooks"
      title="Hooks"
      description="Se ejecutan alrededor de cada tool (también en los subagentes): bloquear, pedir aprobación, correr un comando o dejarle una nota al agente."
      actions={
        <>
          {HOOK_TEMPLATES.map((t) => (
            <button key={t.name} className="chip" onClick={() => update((c) => { c.hooks.push(structuredClone(t)); })}>+ {t.name}</button>
          ))}
          <button className="btn" onClick={() => update((c) => { c.hooks.push(emptyHook()); })}>+ Hook</button>
        </>
      }
    >
      {!draft.hooks.length && <p className="muted small">Sin hooks. Usa una plantilla para empezar.</p>}
      {draft.hooks.map((hook, i) => (
        <div key={i} className={`card-editor ${hook.enabled ? "" : "off"}`}>
          <div className="card-editor-head">
            <Toggle checked={hook.enabled} onChange={(v) => update((c) => { c.hooks[i].enabled = v; })} />
            <input className="input name-input" value={hook.name} onChange={(e) => update((c) => { c.hooks[i].name = e.target.value; })} />
            <ListActions
              onUp={i > 0 ? () => update((c) => { c.hooks = move(c.hooks, i, -1); }) : undefined}
              onDown={i < draft.hooks.length - 1 ? () => update((c) => { c.hooks = move(c.hooks, i, 1); }) : undefined}
              onRemove={() => update((c) => { c.hooks.splice(i, 1); })}
            />
          </div>
          <div className="hook-sentence">
            <Segmented
              value={hook.event}
              options={[{ value: "before_tool", label: "Antes de" }, { value: "after_tool", label: "Después de" }]}
              onChange={(v) => update((c) => {
                c.hooks[i].event = v;
                if (v === "before_tool" && ["run_command", "note"].includes(c.hooks[i].action)) c.hooks[i].action = "block";
                if (v === "after_tool" && ["block", "ask"].includes(c.hooks[i].action)) c.hooks[i].action = "note";
              })}
            />
            <span>la tool</span>
            <input className="input mono small-input" value={hook.tool} title="glob sobre el nombre: *, shell, mcp_*" onChange={(e) => update((c) => { c.hooks[i].tool = e.target.value; })} />
            <span>si la entrada coincide con</span>
            <input className="input mono" value={hook.match} placeholder="regex opcional" onChange={(e) => update((c) => { c.hooks[i].match = e.target.value; })} />
          </div>
          <div className="hook-sentence">
            <span>→</span>
            <Segmented
              value={hook.action}
              options={
                hook.event === "before_tool"
                  ? [{ value: "block", label: "Bloquear", tone: "t-err" }, { value: "ask", label: "Pedir aprobación", tone: "t-warn" }]
                  : [{ value: "run_command", label: "Ejecutar comando" }, { value: "note", label: "Añadir nota" }]
              }
              onChange={(v) => update((c) => { c.hooks[i].action = v; })}
            />
            {hook.event === "after_tool" && (
              <Toggle checked={hook.only_on_error} label="solo si falla" onChange={(v) => update((c) => { c.hooks[i].only_on_error = v; })} />
            )}
          </div>
          {hook.action === "run_command" ? (
            <FormRow label="Comando" hint="Corre en el proyecto; su salida se añade al resultado de la tool">
              <input className="input mono" value={hook.command} onChange={(e) => update((c) => { c.hooks[i].command = e.target.value; })} />
            </FormRow>
          ) : (
            <FormRow label={hook.action === "block" ? "Mensaje para el agente" : hook.action === "ask" ? "Mensaje de la aprobación" : "Nota"}>
              <input className="input" value={hook.message} onChange={(e) => update((c) => { c.hooks[i].message = e.target.value; })} />
            </FormRow>
          )}
        </div>
      ))}
    </Section>
  );
}
