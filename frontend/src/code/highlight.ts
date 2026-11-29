/** Resaltado con Shiki (tema Tokyo Night). Los lenguajes se cargan bajo demanda. */
import type { HighlighterGeneric, ThemedToken } from "shiki";

export const THEME = "tokyo-night";

const EXT_LANG: Record<string, string> = {
  py: "python", pyi: "python", ts: "typescript", tsx: "tsx", js: "javascript", mjs: "javascript", cjs: "javascript",
  jsx: "jsx", json: "json", jsonc: "jsonc", html: "html", htm: "html", css: "css", scss: "scss", md: "markdown",
  toml: "toml", yaml: "yaml", yml: "yaml", sh: "bash", bash: "bash", zsh: "bash", sql: "sql", rs: "rust",
  go: "go", java: "java", kt: "kotlin", rb: "ruby", php: "php", c: "c", h: "c", cpp: "cpp", hpp: "cpp",
  cs: "csharp", vue: "vue", svelte: "svelte", xml: "xml", svg: "xml", ini: "ini", cfg: "ini", env: "dotenv",
  dockerfile: "dockerfile", lua: "lua", txt: "text", lock: "text", log: "log", diff: "diff",
};

const NAME_LANG: Record<string, string> = {
  dockerfile: "dockerfile", makefile: "make", ".env": "dotenv", ".gitignore": "text", "readme": "markdown",
};

export function langFromPath(path: string): string {
  const name = path.split("/").pop()?.toLowerCase() ?? "";
  if (NAME_LANG[name]) return NAME_LANG[name];
  if (name.startsWith(".env")) return "dotenv";
  const ext = name.includes(".") ? name.split(".").pop()! : "";
  return EXT_LANG[ext] ?? "text";
}

/** Nombre corto para la statusline (como `filetype` de nvim). */
export function filetype(path: string): string {
  const lang = langFromPath(path);
  return lang === "text" ? "text" : lang;
}

let highlighter: Promise<HighlighterGeneric<any, any>> | null = null;
const loaded = new Set<string>(["text"]);

async function getHighlighter() {
  if (!highlighter) {
    highlighter = import("shiki").then(({ createHighlighter }) =>
      createHighlighter({ themes: [THEME], langs: [] }),
    ) as Promise<HighlighterGeneric<any, any>>;
  }
  return highlighter;
}

export async function tokenize(code: string, lang: string): Promise<ThemedToken[][] | null> {
  if (lang === "text" || code.length > 400_000) return null;
  try {
    const hl = await getHighlighter();
    if (!loaded.has(lang)) {
      await hl.loadLanguage(lang as any);
      loaded.add(lang);
    }
    return hl.codeToTokens(code, { lang, theme: THEME }).tokens;
  } catch {
    return null;
  }
}
