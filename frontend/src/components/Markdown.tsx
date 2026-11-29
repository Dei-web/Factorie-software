import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { CodeView } from "../code/CodeView";

const EXT: Record<string, string> = {
  python: "py", py: "py", rust: "rs", rs: "rs", go: "go", javascript: "js", js: "js", typescript: "ts", ts: "ts",
  tsx: "tsx", jsx: "jsx", bash: "sh", sh: "sh", shell: "sh", zsh: "sh", json: "json", html: "html", css: "css",
  c: "c", cpp: "cpp", java: "java", sql: "sql", toml: "toml", yaml: "yaml", yml: "yaml", md: "md",
};

/** Respuesta del agente en markdown (tablas, listas, código). Sin HTML crudo: react-markdown lo ignora. */
export function Markdown({ text }: { text: string }) {
  return (
    <div className="markdown">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          code({ className, children }) {
            const content = String(children ?? "");
            const lang = /language-(\w+)/.exec(className ?? "")?.[1];
            // Bloque (``` … ```): visor de código; en línea: `code`.
            if (lang || content.includes("\n")) {
              const ext = (lang && EXT[lang.toLowerCase()]) || "txt";
              return <CodeView code={content.replace(/\n$/, "")} path={`fragmento.${ext}`} compact maxHeight={320} />;
            }
            return <code className="inline-code">{children}</code>;
          },
          pre({ children }) {
            return <>{children}</>;
          },
          a({ href, children }) {
            return (
              <a href={href} target="_blank" rel="noreferrer noopener">
                {children}
              </a>
            );
          },
          table({ children }) {
            return (
              <div className="md-table">
                <table>{children}</table>
              </div>
            );
          },
        }}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
}
