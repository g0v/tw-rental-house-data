/** 給合作夥伴（與他們的 AI）用的 MCP 工具。每個工具先查帳本：名單內、沒停用、已同意現行約定。 */
import { McpServer } from "@modelcontextprotocol/server";
import { createMcpHandler, getMcpAuthContext } from "agents/mcp/server";
import { z } from "zod";
import * as analyst from "./analyst";
import type { Env, Props } from "./env";
import * as ledger from "./ledger";
import { STATUS_LABEL, sanitizeReport } from "./report";

const text = (value: string) => ({ content: [{ type: "text" as const, text: value }] });
const fail = (value: string) => ({ ...text(value), isError: true });

function summary(c: ledger.Case, base: string) {
  return {
    案件編號: c.id,
    狀態: STATUS_LABEL[c.status],
    進度: c.status_line ?? "",
    問題: c.question,
    送出時間: c.created_at,
    花費美元: c.cost_cents == null ? null : c.cost_cents / 100,
    上限美元: c.budget_cents / 100,
    階段: c.status === "running" ? c.stage ?? "已送出" : undefined,
    已進行分鐘: c.status === "running" && !c.n_followups ? Math.round((Date.now() - Date.parse(c.created_at)) / 60000) : undefined,
    查詢次數: c.n_queries ?? 0,
    有報告: !!c.has_report,
    網頁: `${base}/cases/${c.id}`,
  };
}

const HOW = "分析要幾分鐘到半小時。"
  + "【先做】開始等之前，先把「網頁」那個連結給使用者，告訴他那一頁會即時顯示進度紀錄、每 30 秒自動更新，完成時也會寄信通知。"
  + "【等的時候】每 60 到 90 秒用 status 查一次；「進度紀錄」裡新出現的每一句，連同時間照原文列給使用者看（不要濃縮成一句，也不要只說還在跑）。"
  + "不要一次等好幾分鐘不出聲。"
  + "【結果】狀態是「等你回答」時，把分析員的問題原文轉給使用者，拿到回答後用 reply；「完成」後用 report 取報告。";

/** 進度紀錄：每句帶台北時間。since 之後的才回（讓重複查詢只看到新的）。 */
export function progressOf(c: ledger.Case): { 時間: string; 進度: string }[] {
  let notes: { t: string; text: string }[] = [];
  try { notes = JSON.parse(c.progress ?? "[]"); } catch { /* 沒有紀錄 */ }
  return notes.map((n) => ({
    時間: n.t ? new Date(n.t).toLocaleTimeString("zh-TW", { timeZone: "Asia/Taipei", hour12: false, hour: "2-digit", minute: "2-digit" }) : "",
    進度: n.text,
  }));
}

export function createServer(env: Env) {
  return () => {
    const props = getMcpAuthContext()?.props as Props | undefined;
    const server = new McpServer({ name: "問問開租", version: "0.1.0" });

    /** 名單內且已同意約定的使用者；否則丟出給使用者看的說明。 */
    async function me(): Promise<ledger.User> {
      const user = props?.email ? await ledger.getUser(env, props.email) : null;
      if (!user) throw new Error("這個帳號不在放行名單內，或已停用。");
      if (!ledger.hasAgreed(user)) throw new Error(`請先到 ${env.BASE_URL}/ 登入並同意合作約定，再回來使用。`);
      return user;
    }
    async function mine(user: ledger.User, id: string): Promise<ledger.Case> {
      const c = await ledger.getCase(env, id.trim());
      // 別人的案件和不存在的案件回一樣的話，不透露編號存不存在
      if (!c || !ledger.canSee(user, c)) throw new Error("找不到這個案件。");
      return c;
    }
    const guard = <A>(fn: (args: A) => Promise<ReturnType<typeof text>>) => async (args: A) => {
      try { return await fn(args); } catch (error) { return fail(error instanceof Error ? error.message : String(error)); }
    };

    server.registerTool("ask", {
      description: "向「開放台灣民間租屋資料」的分析員提出一個問題（只回答租屋資料集與本專案程式架構的問題）。"
        + "分析員會查完整資料、計算、做盲點檢查後寫報告。問題請寫清楚想知道什麼、要拿來做什麼、範圍（時間、地區、物件類型）。"
        + HOW + "每題有花費上限，每人同時最多兩題在跑。",
      inputSchema: z.object({ question: z.string().min(4).max(4000).describe("要問的問題，用自然語言寫") }),
    }, guard(async ({ question }: { question: string }) => {
      const user = await me();
      const max = Number(env.MAX_RUNNING_PER_USER || "2");
      if (await ledger.countRunning(env, user.email) >= max) return fail(`你已經有 ${max} 題在分析中，等其中一題結束或取消後再送。`);
      const c = await analyst.openCase(env, user.email, question.trim());
      return text(JSON.stringify({ ...summary(c, env.BASE_URL), 說明: HOW }, null, 1));
    }));

    server.registerTool("status", {
      description: "查一個案件的進度：目前階段（事前評估、查資料與計算、盲點檢查、寫報告）、分析員沿路寫的進度紀錄、已花的時間與費用；"
        + "或結果：等你回答（附分析員的問題）、完成、做不出來、範圍外、已中止、超過上限。"
        + "分析中請每 60 到 90 秒查一次，把新出現的進度句連同時間照原文列給使用者。",
      inputSchema: z.object({ case_id: z.string().describe("ask 回傳的案件編號") }),
    }, guard(async ({ case_id }: { case_id: string }) => {
      const user = await me();
      let c = await mine(user, case_id);
      if (c.status === "running") c = await analyst.sync(env, c);
      const out: Record<string, unknown> = summary(c, env.BASE_URL);
      out["進度紀錄"] = progressOf(c);
      if (c.status === "running") out["說明"] = "還在分析。把「進度紀錄」裡上次之後新出現的每一句，連同時間照原文列給使用者，60 到 90 秒後再查一次。使用者也可以開「網頁」的連結看即時進度。";
      if (c.status === "waiting") out["分析員的問題"] = await lastMessage(env, c) ?? c.status_line;
      return text(JSON.stringify(out, null, 1));
    }));

    server.registerTool("reply", {
      description: "回答分析員的反問，或在報告完成後追問。同一個案件的花費上限含追問；用完就要用 ask 開新案件。",
      inputSchema: z.object({ case_id: z.string(), text: z.string().min(1).max(4000).describe("你的回答或追問") }),
    }, guard(async ({ case_id, text: body }: { case_id: string; text: string }) => {
      const user = await me();
      const c = await mine(user, case_id);
      if (c.status === "running") return fail("分析員還在跑，等它停下來再回覆；或先用 cancel 中止。");
      if (c.status === "over_budget") return fail("這個案件的花費已到上限，請用 ask 開新案件，並把前一份報告的結論寫進問題裡。");
      if (c.status === "cancelled" || c.status === "error" || !c.session_id) return fail("這個案件已結束，不能再追問，請用 ask 開新案件。");
      const max = Number(env.MAX_RUNNING_PER_USER || "2");
      if (await ledger.countRunning(env, c.email) >= max) return fail(`已經有 ${max} 題在分析中，等其中一題結束後再追問。`);
      await analyst.followUp(env, c, body.trim());
      return text(JSON.stringify(summary((await ledger.getCase(env, c.id))!, env.BASE_URL), null, 1));
    }));

    server.registerTool("cancel", {
      description: "中止一個還在分析的案件。已經花掉的費用不會退回。",
      inputSchema: z.object({ case_id: z.string() }),
    }, guard(async ({ case_id }: { case_id: string }) => {
      const user = await me();
      const c = await mine(user, case_id);
      if (analyst.isFinal(c.status)) return text("這個案件已經結束了。");
      await analyst.cancel(env, c);
      return text("已中止。");
    }));

    server.registerTool("list_cases", {
      description: "列出我問過的案件（新的在前）。",
      inputSchema: z.object({ limit: z.number().int().min(1).max(50).optional() }),
    }, guard(async ({ limit }: { limit?: number }) => {
      const user = await me();
      const cases = await ledger.listCases(env, user, false, limit ?? 20);
      return text(JSON.stringify(cases.map((c) => summary(c, env.BASE_URL)), null, 1));
    }));

    server.registerTool("report", {
      description: "取一個案件的報告（markdown）。圖是連結，要用同一個 Google 帳號登入網頁才看得到；每張圖下面附畫圖用的數字表。"
        + "報告是 AI 產出的初稿，引用前請查核。",
      inputSchema: z.object({ case_id: z.string() }),
    }, guard(async ({ case_id }: { case_id: string }) => {
      const user = await me();
      let c = await mine(user, case_id);
      if (c.status === "running") c = await analyst.sync(env, c);
      const body = await reportOf(env, c);
      if (body == null) {
        return fail(c.status === "running" ? "還在分析中，還沒有報告。" : `這個案件沒有報告（狀態：${STATUS_LABEL[c.status]}）。${c.status_line ?? ""}`);
      }
      return text(body);
    }));

    return server;
  };
}

export async function reportOf(env: Env, c: ledger.Case): Promise<string | null> {
  if (!c.has_report) return null;
  const file = await analyst.readFile(env, c.id, "report.md");
  if (!file) return null;
  return sanitizeReport(await file.text(), c.id, env.BASE_URL, analyst.filesOf(c));
}

/** 分析員停下來時的最後一段話（它的反問）。從我們留存的紀錄讀。 */
export async function lastMessage(env: Env, c: ledger.Case): Promise<string | null> {
  const stored = await env.FILES.get(`cases/${c.id}/events.json`);
  if (!stored) return null;
  const events = await stored.json<{ type: string; content?: { type?: string; text?: string }[] }[]>();
  const last = events.filter((e) => e.type === "agent.message").pop();
  const body = (last?.content ?? []).filter((b) => b.type === "text").map((b) => b.text ?? "").join("\n");
  return body ? sanitizeReport(body, c.id, env.BASE_URL, analyst.filesOf(c)) : null;
}

export function mcpHandler(env: Env) {
  const host = new URL(env.BASE_URL).hostname;
  return createMcpHandler(createServer(env), { route: "/mcp", allowedHostnames: [host, "localhost", "127.0.0.1"] });
}
