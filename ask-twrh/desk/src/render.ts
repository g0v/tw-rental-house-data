/** 分析員寫的 markdown → 可以放進頁面的 HTML。安全邊界的一部分，改動要跑測試。 */
import { Marked } from "marked";
import { linkVerdict, sanitizeReport } from "./report";

const escapeHtml = (text: string) => text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

/**
 * 把分析員寫的 markdown 轉成可以放進頁面的 HTML。兩層：先過 sanitizeReport（字串層），
 * 再在解析後逐個節點檢查——連結與圖片的目標不合格就只留文字，原始 HTML 一律跳脫。
 * 字串層漏掉的寫法（巢狀括號、參照式連結⋯⋯）到這一層都是同一種節點，擋得住。
 */
export function renderMarkdown(md: string, caseId: string, base: string, files: string[]): string {
  const parser = new Marked({
    renderer: {
      html({ text }) { return escapeHtml(text); },
      link({ href, text }) {
        const v = linkVerdict(href ?? "", caseId, base, files);
        const label = escapeHtml(text ?? "");
        return v.keep ? `<a href="${escapeHtml(v.href)}" rel="noopener noreferrer">${label}</a>` : label;
      },
      image({ href, text }) {
        const v = linkVerdict(href ?? "", caseId, base, files);
        const own = v.keep && v.href.startsWith(`${base}/files/${caseId}/`);
        return own ? `<img src="${escapeHtml(v.href)}" alt="${escapeHtml(text ?? "")}">` : `（圖已移除）`;
      },
    },
  });
  return parser.parse(sanitizeReport(md, caseId, base, files), { async: false }) as string;
}
