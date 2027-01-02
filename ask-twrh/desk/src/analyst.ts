/**
 * 和分析員（Anthropic Managed Agents）往來。一個案件分很多輪，每一輪是一場新的 session，只帶「案件筆記」過去
 * （context 不隨案件變長；停下來等人超過五分鐘也不用重付整段 context）。例外：分析員反問（等你回答）時，
 * 使用者的回答送回同一場 session。
 *
 * R2 佈局：cases/<id>/notes.md（最新的筆記）、cases/<id>/files/<檔名>（產出檔，後面的輪蓋前面的）、
 * cases/<id>/r<n>/{events.json, answer.md, method.md}（每一輪的對話紀錄、最後的回答、工作紀錄）。
 */
import Anthropic from "@anthropic-ai/sdk";
import type { Env } from "./env";
import {
  type Case, claimNotify, claimRunning, getCase, insertCase, insertRound, listRounds, newCaseId, now, updateCase, updateRound,
} from "./ledger";
import { sendMail } from "./mailer";
import { caseMail } from "./mailtext";
import {
  type CaseStatus, type RoundKind, firstLine, progressNotes, safeFileName, seedMessage, stageOf, statusFromMessage, stripMarker,
} from "./report";

const BETA = "managed-agents-2026-04-01";
/** 只存在各輪自己的位置、不當成案件產出檔給使用者的檔名。 */
const INTERNAL = new Set(["notes.md", "method.md"]);
/** 剩下的額度低於這個數字就不再開新的一輪。 */
export const MIN_ROUND_CENTS = 50;
const MAX_METHOD_CHARS = 200_000;
const MAX_FILE_BYTES = 8 * 1024 * 1024;

const client = (env: Env) => new Anthropic({ apiKey: env.ANTHROPIC_API_KEY });
const userMessage = (text: string) => ({ type: "user.message" as const, content: [{ type: "text" as const, text }] });

export const budgetCents = (env: Env) => Math.round(Number(env.CASE_BUDGET_USD || "8") * 100);
export const remainingCents = (c: Case) => c.budget_cents - (c.cost_cents ?? c.spent_cents ?? 0);

async function r2Text(env: Env, key: string): Promise<string | null> {
  const object = await env.FILES.get(key);
  return object ? object.text() : null;
}

/** 開這個案件的下一輪（c.round 已經是新的輪次）。失敗時把案件標成出錯。 */
async function startRound(env: Env, c: Case, kind: RoundKind, question: string): Promise<void> {
  const left = c.budget_cents - c.spent_cents;
  try {
    const notes = await r2Text(env, `cases/${c.id}/notes.md`);
    let methods = "";
    if (kind === "report") {
      for (let n = 1; n < c.round; n++) {
        const method = await r2Text(env, `cases/${c.id}/r${n}/method.md`);
        if (method) methods += `\n\n### 第 ${n} 輪\n${method}`;
      }
      if (methods.length > MAX_METHOD_CHARS) methods = "（較早的紀錄因長度省略）\n" + methods.slice(-MAX_METHOD_CHARS);
    }
    const session = await client(env).beta.sessions.create({
      agent: env.ANALYST_AGENT_ID,
      environment_id: env.ENVIRONMENT_ID,
      vault_ids: [env.VAULT_ID],
      // 金額單位是美分
      budget: { type: "limit", max_list_cost: { amount: String(left), currency: "USD" } },
      resources: [{ type: "github_repository", url: env.REPO_URL, mount_path: "/repo" }],   // 實際落在 /workspace/repo
      title: `${c.id} r${c.round} ${question.slice(0, 60)}`,
      metadata: { case_id: c.id, round: String(c.round), kind },
      initial_events: [userMessage(seedMessage({ budgetCents: left, kind, notes, methods, question }))],
    } as Anthropic.Beta.SessionCreateParams);
    await updateCase(env, c.id, { session_id: session.id, agent_version: String((session.agent as { version?: unknown }).version ?? "") });
    await updateRound(env, c.id, c.round, { session_id: session.id });
  } catch (error) {
    console.error("startRound", c.id, error);   // 細節只進 log，不給使用者
    const line = "開始分析失敗，請稍後再試或聯絡維護者。";
    await updateCase(env, c.id, { status: "error", status_line: line, finished_at: now() });
    await updateRound(env, c.id, c.round, { status: "error", finished_at: now() });
  }
}

const maxRunning = (env: Env) => Number(env.MAX_RUNNING_PER_USER || "2");
export const TOO_MANY = "同時在分析的題數已達上限，等其中一題結束或取消後再送。";

/** 開新案件；同時在跑的已達上限回 null。 */
export async function openCase(env: Env, email: string, question: string, kind: RoundKind): Promise<Case | null> {
  const id = newCaseId();
  if (!(await insertCase(env, { id, email, question, budget_cents: budgetCents(env), mode: kind }, maxRunning(env)))) return null;
  await insertRound(env, { case_id: id, n: 1, kind, question });
  await startRound(env, (await getCase(env, id))!, kind, question);
  return (await getCase(env, id))!;
}

/** 案件停著的時候使用者說了話：分析員在等回答 → 送回同一場；其餘 → 開新的一輪。 */
export async function nextRound(env: Env, c: Case, text: string, kind: RoundKind): Promise<Case | null> {
  if (!(await claimRunning(env, c, maxRunning(env)))) return null;
  if (c.status === "waiting" && c.session_id) {
    try {
      await client(env).beta.sessions.events.send(c.session_id, { events: [userMessage(text)] });
    } catch (error) {
      await updateCase(env, c.id, { status: "waiting" });   // 沒送出去：退回原狀，讓使用者再試
      throw error;
    }
    await updateCase(env, c.id, { status: "running", status_line: "收到回覆，分析中", finished_at: null, n_followups: c.n_followups + 1 });
    return (await getCase(env, c.id))!;
  }
  const round = c.round + 1;
  await updateCase(env, c.id, {
    status: "running", status_line: "已送出", finished_at: null, stop_reason: null, session_id: null,
    mode: kind, round, spent_cents: c.cost_cents ?? c.spent_cents, n_followups: c.n_followups + 1, stage: null, progress: null,
  });
  await insertRound(env, { case_id: c.id, n: round, kind, question: text });
  await startRound(env, (await getCase(env, c.id))!, kind, text);
  return (await getCase(env, c.id))!;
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
 * 讀目前這一輪 session 的現況寫回帳本。執行中：更新進度與花費；停下來：判定狀態，把對話紀錄、回答、筆記與產出檔
 * 複製到 R2（Anthropic 那邊的會刪，我們這份永久保存）。keepStatus＝已取消的案件只收紀錄、不改狀態。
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
  const roundCost = usage.list_cost ? Number(usage.list_cost.amount) : 0;

  // 花費是整個案件累計；token 與次數只記目前這一輪（各輪的完整紀錄在 R2）
  const fields: Partial<Case> = {
    cost_cents: c.spent_cents + roundCost,
    active_seconds: usage.active_seconds ?? null,
    input_tokens: usage.input_tokens ?? null,
    output_tokens: usage.output_tokens ?? null,
    cache_read_tokens: usage.cache_read_input_tokens ?? null,
    cache_write_tokens: (usage.cache_creation?.ephemeral_5m_input_tokens ?? 0) + (usage.cache_creation?.ephemeral_1h_input_tokens ?? 0),
    n_queries: events.filter((e) => e.type === "agent.mcp_tool_use" && e.name === "query").length,
    n_photos: photos,
    stage: stageOf(events as never, c.mode),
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
    let status: CaseStatus = c.status;
    if (!keepStatus) {
      status = session.status === "terminated" && !last ? "error" : statusFromMessage(last, stopReason);
      fields.status = status;
      fields.status_line = firstLine(stripMarker(last ?? "")) || (stopReason === "budget_reached" ? "花費到達上限，分析員被停下來" : "");
      fields.stop_reason = stopReason;
      fields.finished_at = now();
    }
    const base = `cases/${c.id}/r${c.round}`;
    await env.FILES.put(`${base}/events.json`, JSON.stringify(events), { httpMetadata: { contentType: "application/json" } });
    if (last) await env.FILES.put(`${base}/answer.md`, stripMarker(last));
    const names = new Set(filesOf(c));
    let seen = 0;
    for await (const file of api.beta.files.list({ scope_id: c.session_id, betas: [BETA] })) {
      const name = (file.filename ?? "").split("/").pop() ?? "";
      if (!safeFileName(name) || ++seen > 60) continue;
      // 產出檔是報告、圖、小表；大得不合理的不收（避免同步每分鐘被撐爆而卡在執行中）
      if (((file as { size_bytes?: number }).size_bytes ?? 0) > MAX_FILE_BYTES) continue;
      const body = await (await api.beta.files.download(file.id, { betas: [BETA] })).arrayBuffer();
      if (body.byteLength > MAX_FILE_BYTES) continue;
      if (name === "notes.md") await env.FILES.put(`cases/${c.id}/notes.md`, body);
      else if (name === "method.md") await env.FILES.put(`${base}/method.md`, body);
      if (INTERNAL.has(name) && name !== "method.md") continue;
      // method.md 也放一份在案件產出檔（最新一輪的），報告會連到它
      await env.FILES.put(`cases/${c.id}/files/${name}`, body);
      names.add(name);
    }
    fields.files = JSON.stringify([...names]);
    fields.has_report = names.has("report.md") ? 1 : 0;
    await updateRound(env, c.id, c.round, { status, cost_cents: roundCost, finished_at: now() });
  }
  await updateCase(env, c.id, fields);
  const after = (await getCase(env, c.id))!;
  // 定稿那一輪停下來（完成、等你回答、做不出來⋯⋯）才寄通知；探索一兩分鐘一輪，不寄；使用者自己取消的不寄
  if (fields.finished_at && !keepStatus && after.mode === "report" && (await claimNotify(env, after))) {
    await sendMail(env, caseMail(env, after));
  }
  return after;
}

export async function readFile(env: Env, caseId: string, name: string): Promise<R2ObjectBody | null> {
  if (!safeFileName(name)) return null;
  return env.FILES.get(`cases/${caseId}/files/${name}`);
}

export const filesOf = (c: Case): string[] => {
  try { return JSON.parse(c.files ?? "[]") as string[]; } catch { return []; }
};

/** 每一輪的問與答（答案已去掉狀態標記，還沒過濾連結）。 */
export async function transcript(env: Env, c: Case) {
  const rounds = await listRounds(env, c.id);
  return Promise.all(rounds.map(async (r) => ({ ...r, answer: await r2Text(env, `cases/${c.id}/r${r.n}/answer.md`) })));
}
