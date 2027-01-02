/**
 * 直接查詢：合作夥伴的 AI 自己組 SQL，不經過分析員、不花模型的錢。
 *
 * 個資不能從這條路出去，所以一律走資料查詢的 /review 入口（沒有標題、說明、貼文原文、姓名、電話，
 * 也沒有 *_full 表）——這是寫死的，不是設定值。量的上限：每次最多 SQL_MAX_ROWS 列、每人每分鐘與每天的次數。
 * 只收單句 SELECT、唯讀、執行時間上限，由資料查詢那一層把關（ask-twrh/dataquery/engine.py）。
 */
import type { Env } from "./env";
import { now } from "./ledger";

const num = (value: string | undefined, fallback: number) => (Number(value) > 0 ? Number(value) : fallback);
export const limits = (env: Env) => ({
  rows: num(env.SQL_MAX_ROWS, 300), perMinute: num(env.SQL_PER_MINUTE, 10), perDay: num(env.SQL_PER_DAY, 300),
});

/** 還能不能查；不能就回給使用者看的原因。純函數，方便測。 */
export function rateVerdict(lastMinute: number, lastDay: number, l: { perMinute: number; perDay: number }): string | null {
  if (lastDay >= l.perDay) return `今天的直接查詢次數已用完（每 24 小時 ${l.perDay} 次）。需要更多請改用 ask 交給分析員，或明天再查。`;
  if (lastMinute >= l.perMinute) return `查得太快了（每分鐘最多 ${l.perMinute} 次），請等一分鐘再查。`;
  return null;
}

/**
 * 先佔一個名額再查：一句 SQL 同時檢查兩個上限並寫入紀錄，同時送來的請求不會一起通過檢查。
 * 回紀錄的 id；超過上限回給使用者看的原因。
 */
async function reserve(env: Env, email: string, tool: string, sql: string | null): Promise<number | string> {
  const t = Date.now(), l = limits(env);
  const minute = new Date(t - 60_000).toISOString(), day = new Date(t - 86_400_000).toISOString();
  const result = await env.DB.prepare(
    `insert into query_log (email, at, tool, sql, ok)
     select ?1, ?2, ?3, ?4, 0
     where (select count(*) from query_log where email = ?1 and at > ?5) < ?6
       and (select count(*) from query_log where email = ?1 and at > ?7) < ?8`,
  ).bind(email, now(), tool, sql?.slice(0, 8000) ?? null, minute, l.perMinute, day, l.perDay).run();
  if ((result.meta.changes ?? 0) > 0) return result.meta.last_row_id;
  const row = await env.DB.prepare("select sum(at > ?) minute, count(*) day from query_log where email = ? and at > ?")
    .bind(minute, email, day).first<{ minute: number | null; day: number }>();
  return rateVerdict(row?.minute ?? 0, row?.day ?? 0, l) ?? rateVerdict(l.perMinute, 0, l)!;
}

async function finish(env: Env, id: number, nRows: number | null, ms: number, ok: boolean) {
  await env.DB.prepare("update query_log set n_rows = ?, ms = ?, ok = ? where id = ?").bind(nRows, ms, ok ? 1 : 0, id).run();
}

/** 呼叫資料查詢的 /review 入口。回 { text, isError }；連不上也當成錯誤回給使用者，不丟例外。 */
async function callData(env: Env, name: "describe" | "query", args: Record<string, unknown>) {
  if (!env.DATA_URL || !env.DATAQUERY_TOKEN) return { text: "直接查詢還沒設定好，請聯絡維護者。", isError: true };
  try {
    const response = await fetch(env.DATA_URL.replace(/\/+$/, "") + "/review", {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${env.DATAQUERY_TOKEN}` },
      body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name, arguments: args } }),
    });
    if (!response.ok) return { text: `資料查詢暫時連不上（${response.status}）。`, isError: true };
    const body = await response.json<{ result?: { content?: { text?: string }[]; isError?: boolean }; error?: { message?: string } }>();
    if (body.error) return { text: body.error.message ?? "查詢失敗", isError: true };
    return { text: body.result?.content?.[0]?.text ?? "", isError: !!body.result?.isError };
  } catch (error) {
    console.error("dataquery", error);
    return { text: "資料查詢暫時連不上。", isError: true };
  }
}

export async function tables(env: Env, email: string, table?: string) {
  const slot = await reserve(env, email, "tables", table ?? null);
  if (typeof slot === "string") return { text: slot, isError: true };
  const t = Date.now();
  const result = await callData(env, "describe", table ? { table } : {});
  await finish(env, slot, null, Date.now() - t, !result.isError);
  return result;
}

export async function query(env: Env, email: string, sql: string, maxRows?: number) {
  const slot = await reserve(env, email, "query", sql);
  if (typeof slot === "string") return { text: slot, isError: true };
  const cap = limits(env).rows;
  const t = Date.now();
  const result = await callData(env, "query", { sql, max_rows: Math.min(Math.max(1, Math.floor(maxRows ?? cap)), cap) });
  let nRows: number | null = null;
  try { nRows = (JSON.parse(result.text) as { rows?: unknown[] }).rows?.length ?? null; } catch { /* 錯誤訊息不是 JSON */ }
  await finish(env, slot, nRows, Date.now() - t, !result.isError);
  return result;
}

export async function usageToday(env: Env) {
  return (await env.DB.prepare(
    "select email, count(*) n, sum(ok = 0) failed, max(at) last_at from query_log where at > ? group by 1 order by 2 desc",
  ).bind(new Date(Date.now() - 86_400_000).toISOString()).all<{ email: string; n: number; failed: number; last_at: string }>()).results;
}

/** 給對方的 AI 讀的組裝知識：分析守則的前三節（資料是什麼、一定要做的檢查、已知問題）加上這條路的規則。 */
export function guideFor(env: Env, guideMd: string): string {
  const l = limits(env);
  const body = guideMd.split(/^## 四、/m)[0]!.replace(/^# 分析守則\s*/, "").trim();
  return [
    "# 問問開租：自己查資料的指南",
    "",
    "這組工具讓你直接對「開放台灣民間租屋資料」的內部資料下 SQL，結果自己解讀。沒有分析員替你檢查，下面的守則請自己照做；",
    "給使用者數字時，說明這是你自己查的、未經檢查。要檢查過、可以引用的報告，用 ask（mode=report）或 finalize。",
    "",
    "## 這條路的規則",
    "",
    "- `data_tables` 看有哪些表、欄位與資料更新到哪一天；`data_query` 跑一句 SELECT（DuckDB 方言）。",
    `- 每次最多回 ${l.rows} 列，超過會截斷——統計、分組、去重複請在 SQL 裡做完，不要把逐筆資料抓回來算。`,
    `- 每分鐘最多 ${l.perMinute} 次、每 24 小時 ${l.perDay} 次，每次查詢都有紀錄。`,
    "- 這條路沒有文字欄位與個人資料：讀不到標題、說明、貼文原文、姓名、電話，也沒有 `*_full`、`fb_posts` 這些表。",
    "  下面守則裡提到要看原文、說明文字或照片的檢查，這條路做不到，需要時請交給分析員（ask）。",
    "- 下面提到的 repo 檔案你讀不到；已知問題請看公開的資料品質頁 https://rentalhouse.g0v.ddio.io/data-quality/",
    "",
    body,
  ].join("\n");
}
