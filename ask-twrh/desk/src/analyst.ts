/** 和分析員（Anthropic Managed Agents）往來：開案件、送追問、中止、把進度與產出同步回帳本與 R2。 */
import Anthropic from "@anthropic-ai/sdk";
import type { Env } from "./env";
import { type Case, claimNotify, getCase, insertCase, newCaseId, updateCase, now } from "./ledger";
import { sendMail } from "./mailer";
import { caseMail } from "./mailtext";
import { type CaseStatus, firstLine, progressNotes, safeFileName, stageOf, statusFromMessage } from "./report";

const BETA = "managed-agents-2026-04-01";
const FINAL: CaseStatus[] = ["done", "cannot", "out_of_scope", "aborted", "over_budget", "cancelled", "error"];
export const isFinal = (status: CaseStatus) => FINAL.includes(status);

const client = (env: Env) => new Anthropic({ apiKey: env.ANTHROPIC_API_KEY });
const userMessage = (text: string) => ({ type: "user.message" as const, content: [{ type: "text" as const, text }] });

export const budgetCents = (env: Env) => Math.round(Number(env.CASE_BUDGET_USD || "8") * 100);

export async function openCase(env: Env, email: string, question: string): Promise<Case> {
  const id = newCaseId();
  const cents = budgetCents(env);
  await insertCase(env, { id, email, question, budget_cents: cents });
  try {
    const session = await client(env).beta.sessions.create({
      agent: env.ANALYST_AGENT_ID,
      environment_id: env.ENVIRONMENT_ID,
      vault_ids: [env.VAULT_ID],
      // 金額單位是美分
      budget: { type: "limit", max_list_cost: { amount: String(cents), currency: "USD" } },
      resources: [{ type: "github_repository", url: env.REPO_URL, mount_path: "/repo" }],   // 實際落在 /workspace/repo
      title: question.slice(0, 80),
      metadata: { case_id: id },
      initial_events: [userMessage(`【上限 US$${cents / 100}】\n${question}`)],
    } as Anthropic.Beta.SessionCreateParams);
    await updateCase(env, id, { session_id: session.id, agent_version: String((session.agent as { version?: unknown }).version ?? "") });
  } catch (error) {
    await updateCase(env, id, { status: "error", status_line: "開案件失敗：" + firstLine(String(error), 120), finished_at: now() });
  }
  return (await getCase(env, id))!;
}

export async function followUp(env: Env, c: Case, text: string): Promise<void> {
  await client(env).beta.sessions.events.send(c.session_id!, { events: [userMessage(text)] });
  await updateCase(env, c.id, { status: "running", status_line: "收到回覆，分析中", finished_at: null, n_followups: c.n_followups + 1 });
}

export async function cancel(env: Env, c: Case): Promise<void> {
  if (c.session_id) {
    try {
      await client(env).beta.sessions.events.send(c.session_id, { events: [{ type: "user.interrupt" }] });
    } catch { /* 已經停了 */ }
  }
  await updateCase(env, c.id, { status: "cancelled", status_line: "使用者取消", finished_at: now() });
  await sync(env, (await getCase(env, c.id))!, true);
}

type AnyEvent = { id: string; type: string; [key: string]: unknown };

function textOf(event: AnyEvent): string {
  const content = event.content as { type?: string; text?: string }[] | undefined;
  return (content ?? []).filter((b) => b.type === "text").map((b) => b.text ?? "").join("\n");
}

/**
 * 讀 session 的現況寫回帳本。執行中：更新進度句與花費；停下來：判定狀態，並把對話紀錄與產出檔複製到 R2
 * （Anthropic 那邊的案件會刪，我們這份永久保存）。keepStatus＝已取消的案件只收紀錄、不改狀態。
 */
export async function sync(env: Env, c: Case, keepStatus = false): Promise<Case> {
  if (!c.session_id) return c;
  const api = client(env);
  const session = await api.beta.sessions.retrieve(c.session_id);
  const events: AnyEvent[] = [];
  for await (const event of api.beta.sessions.events.list(c.session_id, { order: "asc", limit: 1000 } as Anthropic.Beta.Sessions.EventListParams)) {
    events.push(event as unknown as AnyEvent);
    if (events.length >= 5000) break;
  }
  const messages = events.filter((e) => e.type === "agent.message");
  const last = messages.length ? textOf(messages[messages.length - 1]!) : null;
  const idle = [...events].reverse().find((e) => e.type === "session.status_idle" || e.type === "session.status_running");
  const stopped = session.status !== "running" && session.status !== "rescheduling" && idle?.type === "session.status_idle";
  const stopReason = stopped ? ((idle?.stop_reason as { type?: string } | undefined)?.type ?? null) : null;
  const usage = session.usage ?? {};
  const photos = events.filter((e) => e.type === "agent.mcp_tool_use" && e.name === "photos").length;

  const fields: Partial<Case> = {
    cost_cents: usage.list_cost ? Number(usage.list_cost.amount) : c.cost_cents,
    active_seconds: usage.active_seconds ?? null,
    input_tokens: usage.input_tokens ?? null,
    output_tokens: usage.output_tokens ?? null,
    cache_read_tokens: usage.cache_read_input_tokens ?? null,
    cache_write_tokens: (usage.cache_creation?.ephemeral_5m_input_tokens ?? 0) + (usage.cache_creation?.ephemeral_1h_input_tokens ?? 0),
    n_queries: events.filter((e) => e.type === "agent.mcp_tool_use" && e.name === "query").length,
    n_photos: photos,
    stage: stageOf(events as never),
    progress: JSON.stringify(progressNotes(events as never)),
  };

  // 看照片的上限由窗口數工具呼叫次數來管（資料查詢不知道案件）：超過就叫停
  if (!stopped && !keepStatus && photos > Number(env.MAX_PHOTO_CALLS || "17")) {
    await api.beta.sessions.events.send(c.session_id, { events: [{ type: "user.interrupt" }] });
    fields.status_line = "看照片次數超過上限，已叫停";
  } else if (!stopped && !keepStatus) {
    fields.status = "running";
    if (last) fields.status_line = firstLine(last);
  }

  if (stopped || keepStatus || session.status === "terminated") {
    if (!keepStatus) {
      fields.status = session.status === "terminated" && !last ? "error" : statusFromMessage(last, stopReason);
      fields.status_line = firstLine(last) || (stopReason === "budget_reached" ? "花費到達上限，分析員被停下來" : "");
      fields.stop_reason = stopReason;
      fields.finished_at = now();
    }
    await env.FILES.put(`cases/${c.id}/events.json`, JSON.stringify(events), { httpMetadata: { contentType: "application/json" } });
    const names: string[] = [];
    for await (const file of api.beta.files.list({ scope_id: c.session_id, betas: [BETA] })) {
      const name = (file.filename ?? "").split("/").pop() ?? "";
      if (!safeFileName(name) || names.includes(name) || names.length >= 60) continue;
      const response = await api.beta.files.download(file.id, { betas: [BETA] });
      await env.FILES.put(`cases/${c.id}/files/${name}`, await response.arrayBuffer());
      names.push(name);
    }
    fields.files = JSON.stringify(names);
    fields.has_report = names.includes("report.md") ? 1 : 0;
  }
  await updateCase(env, c.id, fields);
  const after = (await getCase(env, c.id))!;
  // 停下來（完成、等你回答、做不出來⋯⋯）就寄通知；使用者自己取消的不寄
  if (fields.finished_at && !keepStatus && (await claimNotify(env, after))) await sendMail(env, caseMail(env, after));
  return after;
}

export async function readFile(env: Env, caseId: string, name: string): Promise<R2ObjectBody | null> {
  if (!safeFileName(name)) return null;
  return env.FILES.get(`cases/${caseId}/files/${name}`);
}

export const filesOf = (c: Case): string[] => {
  try { return JSON.parse(c.files ?? "[]") as string[]; } catch { return []; }
};
