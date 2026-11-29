import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import type { ThemedToken } from "shiki";
import { filetype, langFromPath, tokenize } from "./highlight";
import type { FileMarks, LineSign } from "./signs";

interface Props {
  code: string;
  path: string;
  marks?: FileMarks | null;
  /** Sin statusline ni tildes, para bloques pequeños del inspector. */
  compact?: boolean;
  maxHeight?: number | string;
  /** Primer número de línea (para fragmentos). */
  startLine?: number;
  modified?: boolean;
}

const PRIORITY: Record<string, number> = { error: 4, warn: 3, change: 2, add: 1 };
const SIGN_TEXT: Record<string, string> = { error: "E", warn: "W", change: "▎", add: "▎" };

function topSign(signs: LineSign[] | undefined): LineSign | null {
  if (!signs?.length) return null;
  return [...signs].sort((a, b) => PRIORITY[b.kind] - PRIORITY[a.kind])[0];
}

function usePref(key: string, initial: boolean): [boolean, (v: boolean) => void] {
  const [value, setValue] = useState(() => {
    const stored = localStorage.getItem(key);
    return stored === null ? initial : stored === "1";
  });
  return [value, (v) => { localStorage.setItem(key, v ? "1" : "0"); setValue(v); }];
}

/** Buffer estilo Neovim: signcolumn, números (relativos), cursorline, diagnósticos y statusline. */
export function CodeView({ code, path, marks, compact = false, maxHeight, startLine = 1, modified }: Props) {
  const lang = langFromPath(path);
  const [tokens, setTokens] = useState<ThemedToken[][] | null>(null);
  const [cursor, setCursor] = useState(1);
  const [relative, setRelative] = usePref("nvim.relativenumber", true);
  const [wrap, setWrap] = usePref("nvim.wrap", false);
  const [pending, setPending] = useState("");
  const scroller = useRef<HTMLDivElement>(null);

  const lines = useMemo(() => code.replace(/\n$/, "").split("\n"), [code]);

  useEffect(() => {
    let alive = true;
    setTokens(null);
    void tokenize(code, lang).then((result) => alive && setTokens(result));
    return () => { alive = false; };
  }, [code, lang]);

  useEffect(() => setCursor(1), [path]);

  const counts = useMemo(() => {
    let errors = 0, warns = 0, changes = 0;
    marks?.signs.forEach((list) => list.forEach((s) => {
      if (s.kind === "error") errors++;
      else if (s.kind === "warn") warns++;
      else changes++;
    }));
    return { errors, warns, changes };
  }, [marks]);

  const moveTo = (line: number) => {
    const target = Math.max(1, Math.min(lines.length, line));
    setCursor(target);
    const row = scroller.current?.querySelector<HTMLElement>(`[data-line="${target}"]`);
    row?.scrollIntoView({ block: "nearest" });
  };

  const jumpDiagnostic = (direction: 1 | -1) => {
    const lineNumbers = [...(marks?.signs.keys() ?? [])].sort((a, b) => a - b);
    const next = direction === 1 ? lineNumbers.find((l) => l > cursor) : [...lineNumbers].reverse().find((l) => l < cursor);
    if (next) moveTo(next);
  };

  // Atajos de nvim: j/k, gg/G, Ctrl-d/u, ]d/[d (diagnósticos), :set rnu → r, wrap → w.
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const half = Math.floor((scroller.current?.clientHeight ?? 400) / 19 / 2);
    const key = e.key;
    let handled = true;
    if (pending === "g" && key === "g") moveTo(1);
    else if (pending === "]" && key === "d") jumpDiagnostic(1);
    else if (pending === "[" && key === "d") jumpDiagnostic(-1);
    else if (key === "j" || key === "ArrowDown") moveTo(cursor + 1);
    else if (key === "k" || key === "ArrowUp") moveTo(cursor - 1);
    else if (key === "G") moveTo(lines.length);
    else if (e.ctrlKey && key === "d") moveTo(cursor + half);
    else if (e.ctrlKey && key === "u") moveTo(cursor - half);
    else if (key === "r") setRelative(!relative);
    else if (key === "w") setWrap(!wrap);
    else if (["g", "[", "]"].includes(key)) {
      setPending(key);
      e.preventDefault();
      return;
    } else handled = false;
    setPending("");
    if (handled) e.preventDefault();
  };

  const width = String(lines.length + startLine).length;
  const percent = lines.length <= 1 ? "Todo" : cursor === 1 ? "Top" : cursor === lines.length ? "Bot" : `${Math.round((cursor / lines.length) * 100)}%`;
  const cursorSign = topSign(marks?.signs.get(cursor));

  return (
    <div className={`nvim ${compact ? "compact" : ""} ${wrap ? "wrap" : ""}`}>
      <div
        className="nvim-buffer"
        ref={scroller}
        tabIndex={0}
        onKeyDown={onKey}
        style={{ maxHeight }}
      >
        {lines.map((text, i) => {
          const n = i + 1;
          const lineSigns = marks?.signs.get(n);
          const sign = topSign(lineSigns);
          const diag = lineSigns?.find((s) => s.kind === "error") ?? lineSigns?.find((s) => s.kind === "warn");
          const number = relative && n !== cursor ? Math.abs(n - cursor) : n + startLine - 1;
          return (
            <div
              key={i}
              data-line={n}
              className={`nvim-line ${n === cursor ? "cursorline" : ""} ${diag ? `diag-${diag.kind}` : ""}`}
              onClick={() => setCursor(n)}
            >
              <span className={`nvim-sign ${sign ? `sign-${sign.kind}` : ""}`} title={lineSigns?.map((s) => s.message ?? s.source).join("\n")}>
                {sign ? SIGN_TEXT[sign.kind] : " "}
              </span>
              <span className={`nvim-nr ${n === cursor ? "cur" : ""}`} style={{ width: `${width + 1}ch` }}>
                {number}
              </span>
              <span className="nvim-code">
                {tokens?.[i]
                  ? tokens[i].map((token, j) => (
                      <span
                        key={j}
                        style={{
                          color: token.color,
                          fontStyle: token.fontStyle && token.fontStyle & 1 ? "italic" : undefined,
                          fontWeight: token.fontStyle && token.fontStyle & 2 ? 600 : undefined,
                        }}
                      >
                        {token.content}
                      </span>
                    ))
                  : text || " "}
                {diag?.message && <span className={`nvim-virt virt-${diag.kind}`}>■ {diag.message}</span>}
              </span>
            </div>
          );
        })}
        {!compact &&
          Array.from({ length: 6 }, (_, i) => (
            <div key={`t${i}`} className="nvim-line nvim-tilde">
              <span className="nvim-sign"> </span>
              <span className="nvim-nr" style={{ width: `${width + 1}ch` }}>~</span>
            </div>
          ))}
      </div>

      {!compact && (
        <div className="nvim-status">
          <span className="st-mode">NORMAL</span>
          <span className="st-file">
            {path}
            {modified && <b className="st-mod"> [+]</b>}
          </span>
          {counts.errors + counts.warns + counts.changes > 0 && (
            <span className="st-diag">
              {counts.errors > 0 && <b className="d-err">E{counts.errors}</b>}
              {counts.warns > 0 && <b className="d-warn">W{counts.warns}</b>}
              {counts.changes > 0 && <b className="d-chg">~{counts.changes}</b>}
            </span>
          )}
          <span className="st-msg">{cursorSign?.message ? `${cursorSign.source ?? ""}: ${cursorSign.message}` : ""}</span>
          <span className="st-right">
            <span className="st-flag" title="r: números relativos · w: ajuste de línea · ]d/[d: diagnósticos">
              {relative ? "rnu" : "nu"}{wrap ? " wrap" : ""}
            </span>
            <span className="st-ft">{filetype(path)}</span>
            <span className="st-enc">utf-8</span>
            <span className="st-pos">{percent}</span>
            <span className="st-ln">{cursor}/{lines.length}</span>
          </span>
        </div>
      )}
    </div>
  );
}
