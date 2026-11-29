import { useEffect, useMemo, useState } from "react";
import type { ThemedToken } from "shiki";
import { langFromPath, tokenize } from "./highlight";

type Op = { type: "same" | "del" | "add"; text: string; a?: number; b?: number };

/** Diff por líneas (LCS). Las entradas de `edit` son fragmentos pequeños, así que basta. */
function diffLines(before: string[], after: string[]): Op[] {
  if (before.length * after.length > 250_000) {
    return [...before.map((text) => ({ type: "del" as const, text })), ...after.map((text) => ({ type: "add" as const, text }))];
  }
  const n = before.length, m = after.length;
  const dp = Array.from({ length: n + 1 }, () => new Uint32Array(m + 1));
  for (let i = n - 1; i >= 0; i--)
    for (let j = m - 1; j >= 0; j--)
      dp[i][j] = before[i] === after[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
  const ops: Op[] = [];
  let i = 0, j = 0;
  while (i < n && j < m) {
    if (before[i] === after[j]) { ops.push({ type: "same", text: before[i], a: i, b: j }); i++; j++; }
    else if (dp[i + 1][j] >= dp[i][j + 1]) { ops.push({ type: "del", text: before[i], a: i }); i++; }
    else { ops.push({ type: "add", text: after[j], b: j }); j++; }
  }
  while (i < n) { ops.push({ type: "del", text: before[i], a: i }); i++; }
  while (j < m) { ops.push({ type: "add", text: after[j], b: j }); j++; }
  return ops;
}

function Tokens({ tokens, text }: { tokens?: ThemedToken[]; text: string }) {
  if (!tokens) return <>{text || " "}</>;
  return <>{tokens.map((t, k) => <span key={k} style={{ color: t.color }}>{t.content}</span>)}</>;
}

/** Diff unificado al estilo de `:Gdiffsplit`/diffview.nvim para las llamadas a `edit`. */
export function DiffView({ before, after, path }: { before: string; after: string; path: string }) {
  const lang = langFromPath(path);
  const a = useMemo(() => before.split("\n"), [before]);
  const b = useMemo(() => after.split("\n"), [after]);
  const ops = useMemo(() => diffLines(a, b), [a, b]);
  const [ta, setTa] = useState<ThemedToken[][] | null>(null);
  const [tb, setTb] = useState<ThemedToken[][] | null>(null);

  useEffect(() => {
    let alive = true;
    void tokenize(before, lang).then((t) => alive && setTa(t));
    void tokenize(after, lang).then((t) => alive && setTb(t));
    return () => { alive = false; };
  }, [before, after, lang]);

  const removed = ops.filter((o) => o.type === "del").length;
  const added = ops.filter((o) => o.type === "add").length;

  return (
    <div className="nvim compact diff">
      <div className="diff-head">
        <span className="d-add">+{added}</span> <span className="d-del">-{removed}</span> <span className="muted">{path}</span>
      </div>
      <div className="nvim-buffer" style={{ maxHeight: 360 }}>
        {ops.map((op, k) => (
          <div key={k} className={`nvim-line diff-${op.type}`}>
            <span className="nvim-sign">{op.type === "add" ? "+" : op.type === "del" ? "-" : " "}</span>
            <span className="nvim-code">
              <Tokens
                tokens={op.type === "add" ? tb?.[op.b!] : op.type === "del" ? ta?.[op.a!] : tb?.[op.b!]}
                text={op.text}
              />
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}
