import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api";
import { bytes } from "../format";
import type { FlowEvent, ProjectFile } from "../types";
import { CodeView } from "./CodeView";
import { computeMarks } from "./signs";

const IMAGE = /\.(png|jpe?g|gif|webp|svg|ico)$/i;

const ICONS: Record<string, [string, string]> = {
  py: ["py", "#ffd43b"], ts: ["ts", "#3178c6"], tsx: ["tsx", "#61dafb"], js: ["js", "#f7df1e"], jsx: ["jsx", "#61dafb"],
  json: ["{}", "#cbcb41"], md: ["md", "#7aa2f7"], html: ["<>", "#e44d26"], css: ["#", "#42a5f5"], toml: ["tm", "#9c4221"],
  yml: ["ym", "#cb171e"], yaml: ["ym", "#cb171e"], sh: ["$", "#9ece6a"], lock: ["🔒", "#565f89"], sql: ["db", "#dad8d8"],
  png: ["img", "#a074c4"], jpg: ["img", "#a074c4"], svg: ["svg", "#ffb13b"], env: ["env", "#faf743"], txt: ["txt", "#89e051"],
};

function icon(name: string): [string, string] {
  const ext = name.includes(".") ? name.split(".").pop()!.toLowerCase() : "";
  if (name.startsWith(".env")) return ICONS.env;
  return ICONS[ext] ?? ["·", "#565f89"];
}

interface TreeNode {
  name: string;
  path: string;
  dir: boolean;
  children: TreeNode[];
  file?: ProjectFile;
}

function buildTree(files: ProjectFile[]): TreeNode {
  const root: TreeNode = { name: "", path: "", dir: true, children: [] };
  for (const file of files) {
    const parts = file.path.split("/");
    let node = root;
    parts.forEach((part, i) => {
      const path = parts.slice(0, i + 1).join("/");
      let child = node.children.find((c) => c.name === part);
      if (!child) {
        child = { name: part, path, dir: i < parts.length - 1, children: [], file: i === parts.length - 1 ? file : undefined };
        node.children.push(child);
      }
      node = child;
    });
  }
  const sort = (n: TreeNode) => {
    n.children.sort((a, b) => (a.dir === b.dir ? a.name.localeCompare(b.name) : a.dir ? -1 : 1));
    n.children.forEach(sort);
  };
  sort(root);
  return root;
}

interface Props {
  executionId: string;
  projectName: string;
  events: FlowEvent[];
  initialPath?: string | null;
  onClose: () => void;
}

/** Ventana flotante tipo nvim: neo-tree a la izquierda, buffer a la derecha, buscador estilo Telescope. */
export function FileExplorer({ executionId, projectName, events, initialPath, onClose }: Props) {
  const [files, setFiles] = useState<ProjectFile[]>([]);
  const [open, setOpen] = useState<string | null>(initialPath ?? null);
  const [content, setContent] = useState<string | null>(null);
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [query, setQuery] = useState("");
  const [buffers, setBuffers] = useState<string[]>(initialPath ? [initialPath] : []);
  const finder = useRef<HTMLInputElement>(null);

  const touched = useMemo(() => {
    // Archivos que el agente tocó (write/edit) → marca en el árbol.
    const set = new Set<string>();
    for (const e of events) {
      if (e.kind === "tool_start" && ["write", "edit"].includes(e.data.tool) && e.data.input?.path) set.add(String(e.data.input.path));
    }
    return set;
  }, [events]);

  useEffect(() => {
    api.files(executionId).then((r) => {
      setFiles(r.files);
      if (!initialPath && r.files.length) {
        const readme = r.files.find((f) => /^readme/i.test(f.path)) ?? [...r.files].sort((a, b) => b.mtime - a.mtime)[0];
        setOpen(readme.path);
        setBuffers([readme.path]);
      }
    });
  }, [executionId, initialPath]);

  useEffect(() => {
    setContent(null);
    if (!open || IMAGE.test(open)) return;
    api.file(executionId, open).then((r) => setContent(r.content)).catch((e) => setContent(`Error: ${e}`));
  }, [open, executionId]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      if ((e.ctrlKey || e.metaKey) && e.key === "p") {
        e.preventDefault();
        finder.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const openFile = (path: string) => {
    setOpen(path);
    setBuffers((b) => (b.includes(path) ? b : [...b.slice(-7), path]));
  };

  const tree = useMemo(() => buildTree(files), [files]);
  const matches = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return [];
    // Coincidencia difusa: las letras de la búsqueda en orden.
    return files
      .map((f) => {
        let score = 0, pos = 0;
        for (const ch of q) {
          const found = f.path.toLowerCase().indexOf(ch, pos);
          if (found < 0) return null;
          score += found - pos;
          pos = found + 1;
        }
        return { file: f, score };
      })
      .filter((x): x is { file: ProjectFile; score: number } => !!x)
      .sort((a, b) => a.score - b.score)
      .slice(0, 30);
  }, [files, query]);

  const marks = useMemo(() => (open && content !== null ? computeMarks(events, open, content) : null), [events, open, content]);
  const isTouched = (path: string) => [...touched].some((t) => t === path || t.endsWith("/" + path));

  const renderNode = (node: TreeNode, depth: number): React.ReactNode =>
    node.children.map((child) => {
      const [glyph, color] = child.dir ? ["", "#7aa2f7"] : icon(child.name);
      return (
        <div key={child.path}>
          <button
            className={`tree-row ${open === child.path ? "active" : ""}`}
            style={{ paddingLeft: 8 + depth * 14 }}
            onClick={() => {
              if (child.dir) {
                setCollapsed((c) => {
                  const next = new Set(c);
                  next.has(child.path) ? next.delete(child.path) : next.add(child.path);
                  return next;
                });
              } else openFile(child.path);
            }}
          >
            <span className="tree-icon" style={{ color }}>{child.dir ? (collapsed.has(child.path) ? "▸" : "▾") : glyph}</span>
            <span className={child.dir ? "tree-dir" : "tree-file"}>{child.name}</span>
            {!child.dir && isTouched(child.path) && <span className="tree-mark" title="El agente lo modificó">●</span>}
          </button>
          {child.dir && !collapsed.has(child.path) && renderNode(child, depth + 1)}
        </div>
      );
    });

  const current = files.find((f) => f.path === open);

  return (
    <div className="float-backdrop" onClick={onClose}>
      <div className="float-win" onClick={(e) => e.stopPropagation()} role="dialog" aria-label="Archivos del proyecto">
        <div className="float-title">
          <span className="float-name">{projectName}</span>
          <span className="muted small">Ctrl+P buscar · j/k mover · ]d diagnóstico · r números relativos · Esc cerrar</span>
          <button className="link" onClick={onClose}>✕</button>
        </div>
        <div className="float-body">
          <div className="neo-tree">
            <input
              ref={finder}
              className="telescope"
              placeholder="❯ Buscar archivo…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && matches[0]) {
                  openFile(matches[0].file.path);
                  setQuery("");
                }
              }}
            />
            <div className="tree-scroll">
              {query
                ? matches.map(({ file }) => {
                    const [glyph, color] = icon(file.path);
                    return (
                      <button key={file.path} className="tree-row" onClick={() => { openFile(file.path); setQuery(""); }}>
                        <span className="tree-icon" style={{ color }}>{glyph}</span>
                        <span className="tree-file">{file.path}</span>
                      </button>
                    );
                  })
                : renderNode(tree, 0)}
              {!files.length && <p className="muted small" style={{ padding: 10 }}>Proyecto vacío.</p>}
            </div>
          </div>
          <div className="buffer-pane">
            <div className="bufferline">
              {buffers.map((b) => {
                const [glyph, color] = icon(b);
                return (
                  <button key={b} className={`buf ${b === open ? "active" : ""}`} onClick={() => setOpen(b)}>
                    <span style={{ color }}>{glyph}</span> {b.split("/").pop()}
                    <span
                      className="buf-close"
                      onClick={(e) => {
                        e.stopPropagation();
                        setBuffers((list) => {
                          const next = list.filter((x) => x !== b);
                          if (open === b) setOpen(next[next.length - 1] ?? null);
                          return next;
                        });
                      }}
                    >
                      ✕
                    </span>
                  </button>
                );
              })}
              {current && <span className="buf-meta">{bytes(current.size)}</span>}
            </div>
            {!open ? (
              <div className="empty-state">Elige un archivo.</div>
            ) : IMAGE.test(open) ? (
              <div className="image-view"><img src={api.fileUrl(executionId, open)} alt={open} /></div>
            ) : content === null ? (
              <div className="empty-state">Cargando…</div>
            ) : (
              <CodeView code={content} path={open} marks={marks} modified={!!marks?.edits || !!marks?.writtenBy} maxHeight="100%" />
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
