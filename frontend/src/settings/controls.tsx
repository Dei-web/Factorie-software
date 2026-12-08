import { useRef, type ReactNode } from "react";

export function Toggle({ checked, onChange, label }: { checked: boolean; onChange: (v: boolean) => void; label?: string }) {
  return (
    <button type="button" role="switch" aria-checked={checked} className={`toggle ${checked ? "on" : ""}`} onClick={() => onChange(!checked)}>
      <i />
      {label && <span>{label}</span>}
    </button>
  );
}

export function Segmented<T extends string>({
  value,
  options,
  onChange,
}: {
  value: T;
  options: { value: T; label: string; tone?: string }[];
  onChange: (v: T) => void;
}) {
  return (
    <div className="segmented">
      {options.map((o) => (
        <button key={o.value} type="button" className={`${value === o.value ? "active" : ""} ${o.tone ?? ""}`} onClick={() => onChange(o.value)}>
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function FormRow({ label, hint, children }: { label: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <div className="form-row">
      <span className="form-label">
        {label}
        {hint && <small>{hint}</small>}
      </span>
      <div className="form-control">{children}</div>
    </div>
  );
}

export function Section({ id, title, description, actions, children }: { id: string; title: string; description?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  return (
    <section className="settings-section" id={`cfg-${id}`}>
      <header>
        <div>
          <h2>{title}</h2>
          {description && <p className="muted">{description}</p>}
        </div>
        {actions && <div className="section-actions">{actions}</div>}
      </header>
      {children}
    </section>
  );
}

/** Editor de texto con números de línea, al estilo de un buffer de nvim. */
export function TextEditor({
  value,
  onChange,
  readOnly,
  minRows = 12,
  placeholder,
}: {
  value: string;
  onChange?: (v: string) => void;
  readOnly?: boolean;
  minRows?: number;
  placeholder?: string;
}) {
  const gutter = useRef<HTMLDivElement>(null);
  const lines = Math.max(value.split("\n").length, minRows);
  return (
    <div className={`text-editor ${readOnly ? "ro" : ""}`}>
      <div className="te-gutter" ref={gutter} aria-hidden>
        {Array.from({ length: lines }, (_, i) => (
          <div key={i}>{i < value.split("\n").length ? i + 1 : "~"}</div>
        ))}
      </div>
      <textarea
        value={value}
        readOnly={readOnly}
        spellCheck={false}
        placeholder={placeholder}
        rows={minRows}
        onChange={(e) => onChange?.(e.target.value)}
        onScroll={(e) => {
          if (gutter.current) gutter.current.scrollTop = e.currentTarget.scrollTop;
        }}
        onKeyDown={(e) => {
          if (e.key === "Tab" && !readOnly) {
            e.preventDefault();
            const el = e.currentTarget;
            const { selectionStart: s, selectionEnd: end } = el;
            const next = value.slice(0, s) + "  " + value.slice(end);
            onChange?.(next);
            requestAnimationFrame(() => el.setSelectionRange(s + 2, s + 2));
          }
        }}
      />
    </div>
  );
}

/** Edita un diccionario como líneas `CLAVE=valor` (o `Clave: valor` para cabeceras). */
export function KeyValueInput({
  value,
  onChange,
  separator = "=",
  placeholder,
}: {
  value: Record<string, string>;
  onChange: (v: Record<string, string>) => void;
  separator?: string;
  placeholder?: string;
}) {
  const text = Object.entries(value).map(([k, v]) => `${k}${separator}${v}`).join("\n");
  return (
    <textarea
      className="input mono"
      rows={Math.max(2, Object.keys(value).length + 1)}
      defaultValue={text}
      placeholder={placeholder}
      spellCheck={false}
      onBlur={(e) => {
        const result: Record<string, string> = {};
        for (const line of e.target.value.split("\n")) {
          const index = line.indexOf(separator);
          if (index > 0) result[line.slice(0, index).trim()] = line.slice(index + separator.length).trim();
        }
        onChange(result);
      }}
    />
  );
}

/** Edita una lista de textos, uno por línea. */
export function LinesInput({ value, onChange, placeholder }: { value: string[]; onChange: (v: string[]) => void; placeholder?: string }) {
  const text = value.join("\n");
  return (
    <textarea
      key={text} // se vuelve a montar si el valor cambia desde fuera (descartar, restaurar)
      className="input mono"
      rows={Math.min(16, Math.max(2, value.length + 1))}
      defaultValue={text}
      placeholder={placeholder}
      spellCheck={false}
      onBlur={(e) => {
        const next = e.target.value.split("\n").map((line) => line.trim()).filter(Boolean);
        if (next.join("\n") !== text) onChange(next);
      }}
    />
  );
}

export function ListActions({ onUp, onDown, onRemove }: { onUp?: () => void; onDown?: () => void; onRemove: () => void }) {
  return (
    <div className="list-actions">
      {onUp && <button type="button" className="icon-btn" onClick={onUp} title="Subir">↑</button>}
      {onDown && <button type="button" className="icon-btn" onClick={onDown} title="Bajar">↓</button>}
      <button type="button" className="icon-btn danger" onClick={onRemove} title="Eliminar">✕</button>
    </div>
  );
}

export function move<T>(list: T[], index: number, delta: number): T[] {
  const next = [...list];
  const target = index + delta;
  if (target < 0 || target >= next.length) return next;
  [next[index], next[target]] = [next[target], next[index]];
  return next;
}
