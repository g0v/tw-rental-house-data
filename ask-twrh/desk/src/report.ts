/** 報告與狀態的純函數：狀態標記判讀、外部連結過濾。安全邊界的一部分，改動要跑測試。 */

export type CaseStatus =
  | "running" | "explored" | "waiting" | "done" | "cannot" | "out_of_scope" | "aborted"
  | "over_budget" | "cancelled" | "error";

export const STATUS_LABEL: Record<CaseStatus, string> = {
  running: "分析中", explored: "探索完成，等你下一步", waiting: "等你回答", done: "完成", cannot: "做不出來", out_of_scope: "範圍外",
  aborted: "已中止", over_budget: "超過上限", cancelled: "已取消", error: "出錯",
};

const MARKERS: [string, CaseStatus][] = [
  ["【探索】", "explored"], ["【等你回答】", "waiting"], ["【完成】", "done"], ["【做不出來】", "cannot"],
  ["【範圍外】", "out_of_scope"], ["【中止】", "aborted"],
];

/** 分析員停下來時，最後一則訊息第一行的標記 → 案件狀態。沒有標記當成等你回答（它停下來了，球在使用者手上）。 */
export function statusFromMessage(text: string | null, stopReason: string | null): CaseStatus {
  if (stopReason === "budget_reached") return "over_budget";
  const head = (text ?? "").trimStart().slice(0, 40);
  for (const [marker, status] of MARKERS) if (head.startsWith(marker)) return status;
  return text ? "waiting" : "error";
}

export function firstLine(text: string | null, max = 160): string {
  const line = (text ?? "").trim().split("\n")[0] ?? "";
  return line.length > max ? line.slice(0, max) + "…" : line;
}

const ALLOWED_HOSTS = [/(^|\.)591\.com\.tw$/, /^(www|m)\.facebook\.com$/, /^rentalhouse\.g0v\.ddio\.io$/];

/** 外部連結只留 591、臉書（不含它的轉址頁）、本專案的公開網站與 GitHub repo，以及提問窗口自己。 */
function allowed(url: string, base: string): boolean {
  try {
    const u = new URL(url);
    if (u.protocol !== "https:") return false;
    if (u.username || u.password) return false;
    if (u.host === new URL(base).host) return true;
    if (u.hostname === "github.com") return u.pathname.startsWith("/g0v/tw-rental-house-data");
    if (u.hostname.endsWith("facebook.com") && /^\/(l|flx)\b/.test(u.pathname)) return false;   // l.php 之類的轉址
    return ALLOWED_HOSTS.some((re) => re.test(u.hostname));
  } catch {
    return false;
  }
}

const SAFE_NAME = /^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$/;
export const safeFileName = (name: string) => SAFE_NAME.test(name) && !name.includes("..");

/** 這個網址可以留嗎：自己案件的檔案、頁內錨點、允許名單上的網域。其餘（含 javascript:、data:、//host、相對路徑）都不行。 */
export function linkVerdict(href: string, caseId: string, base: string, files: string[]): { keep: boolean; href: string } {
  const target = href.trim().replace(/^<|>$/g, "");
  const name = target.replace(/^\.\//, "");
  const own = `${base}/files/${caseId}/`;
  if (safeFileName(name) && files.includes(name)) return { keep: true, href: own + name };
  if (target.startsWith(own) && safeFileName(target.slice(own.length)) && files.includes(target.slice(own.length))) return { keep: true, href: target };
  if (/^#[\w\u4e00-\u9fff-]*$/.test(target)) return { keep: true, href: target };
  return { keep: allowed(target, base), href: target };
}

/**
 * 報告的連結過濾（plan §七：就算分析員被資料裡的惡意文字騙了，也帶不出東西）。給 MCP 回傳的 markdown 用；
 * 網頁另外在 markdown 解析後逐個節點再擋一次（web.tsx），兩層都要過。
 * - 圖片：只留這個案件自己的產出檔（相對檔名 → /files/<案件>/<檔名>），其餘整個拿掉。
 * - 連結：只留自己案件的檔案、頁內錨點、允許名單上的網域；其餘留文字、拿掉網址。
 * - 收尾：任何還留著的 `](目標)`（巢狀括號、單引號標題等寫法）目標不合格就拆掉；裸網址不在名單就移除；HTML 角括號跳脫。
 */
export function sanitizeReport(markdown: string, caseId: string, base: string, files: string[]): string {
  const verdict = (href: string) => linkVerdict(href, caseId, base, files);
  const first = (inner: string) => inner.trim().split(/\s+/)[0] ?? "";
  let out = markdown.replace(/!\[([^\]]*)\]\(([^)]*)\)/g, (_m, alt: string, inner: string) => {
    const v = verdict(first(inner));
    const ownFile = v.keep && v.href.startsWith(`${base}/files/${caseId}/`);
    return ownFile ? `![${alt}](${v.href})` : alt ? `（圖已移除：${alt}）` : "（圖已移除）";
  });
  out = out.replace(/\[([^\]]*)\]\(([^)]*)\)/g, (m, text: string, inner: string, offset: number, whole: string) => {
    if (whole[offset - 1] === "!") return m;   // 上一步留下的自家圖片
    const v = verdict(first(inner));
    return v.keep ? `[${text}](${v.href})` : text;
  });
  // 參照式連結的定義行
  out = out.replace(/^\s{0,3}\[[^\]]+\]:\s*<?(\S+?)>?(\s+.*)?$/gm, (m, href: string) => (verdict(href).keep ? m : ""));
  // 收尾一：還留著的連結語法，目標不合格就在 ]( 中間塞空白，讓它不再是連結
  out = out.replace(/\]\(([^)\s]*)/g, (m, target: string) => (verdict(target).keep ? m : `] (${target}`));
  // 收尾二：不在名單上的 http(s) 網址一律拿掉（含上一步拆開的）
  out = out.replace(/\bhttps?:\/\/[^\s)>\]"']+/gi, (url) => (verdict(url).keep ? url : "（連結已移除）"));
  return out.replace(/<(?=[a-zA-Z/!?])/g, "&lt;");
}

export interface ProgressNote { t: string; text: string }
type Ev = { type: string; name?: string; processed_at?: string; content?: { type?: string; text?: string }[]; input?: unknown };

/** 分析員沿路寫的進度句（每則訊息的第一行），最多留最後 40 句。 */
export function progressNotes(events: Ev[]): ProgressNote[] {
  const notes: ProgressNote[] = [];
  for (const e of events) {
    if (e.type !== "agent.message") continue;
    const text = firstLine((e.content ?? []).filter((b) => b.type === "text").map((b) => b.text ?? "").join("\n"), 200);
    if (text) notes.push({ t: e.processed_at ?? "", text });
  }
  return notes.slice(-40);
}

/** 去掉開頭的狀態標記那一行，剩下的才是給人看的內容。 */
export function stripMarker(text: string): string {
  const trimmed = text.trimStart();
  for (const [marker] of MARKERS) if (trimmed.startsWith(marker)) return trimmed.slice(marker.length).trimStart();
  return trimmed;
}

export type RoundKind = "explore" | "report";

/** 每一輪開場給分析員的訊息（格式與 analyst.md「每一輪是一場新的對話」對應）。 */
export function seedMessage(o: { budgetCents: number; kind: RoundKind; notes?: string | null; methods?: string | null; question: string }): string {
  const parts = [`【上限 US$${(o.budgetCents / 100).toFixed(2)}】`, `【模式：${o.kind === "explore" ? "探索" : "定稿"}】`];
  if (o.notes?.trim()) parts.push(`【案件筆記】\n${o.notes.trim()}\n【案件筆記結束】`);
  if (o.kind === "report" && o.methods?.trim()) parts.push(`【前幾輪的工作紀錄】\n${o.methods.trim()}\n【工作紀錄結束】`);
  parts.push(`【這一輪的問題】\n${o.question.trim()}`);
  return parts.join("\n\n");
}

/** 從事件推目前階段：事前評估 → 查資料與計算 → 盲點檢查 → 寫報告。只看最後一次提問之後的事件。 */
export function stageOf(events: Ev[], kind: RoundKind = "report"): string {
  if (kind === "explore") return "探索中";
  let start = 0;
  events.forEach((e, i) => { if (e.type === "user.message") start = i; });
  const turn = events.slice(start);
  const wroteReport = turn.some((e) => e.type === "agent.tool_use" && JSON.stringify(e.input ?? "").includes("report.md"));
  if (wroteReport) return "寫報告";
  if (turn.some((e) => e.type === "session.thread_created")) return "盲點檢查";
  const queries = turn.filter((e) => e.type === "agent.mcp_tool_use" && (e.name === "query" || e.name === "photos")).length;
  return queries >= 3 ? "查資料與計算" : "事前評估";
}
