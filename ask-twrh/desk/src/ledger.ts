/** 帳本（D1）：誰可以用、每個案件的狀態與花費。權限判斷集中在這裡。 */
import type { Env } from "./env";
import type { CaseStatus } from "./report";
import { TERMS_VERSION } from "./terms";

export interface User {
  email: string;
  role: "partner" | "admin";
  active: number;
  added_at: string;
  added_by: string | null;
  agreed_version: string | null;
  agreed_at: string | null;
}

export interface Case {
  id: string;
  email: string;
  question: string;
  session_id: string | null;
  status: CaseStatus;
  status_line: string | null;
  stop_reason: string | null;
  created_at: string;
  updated_at: string;
  finished_at: string | null;
  agent_version: string | null;
  budget_cents: number;
  cost_cents: number | null;
  active_seconds: number | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cache_read_tokens: number | null;
  cache_write_tokens: number | null;
  n_queries: number | null;
  n_photos: number | null;
  has_report: number;
  files: string | null;
  human_confirmed: number;
  n_followups: number;
  notified_round: number;
  stage: string | null;
  progress: string | null;
  mode: "explore" | "report";
  round: number;
  spent_cents: number;
}

export interface Round {
  case_id: string;
  n: number;
  kind: "explore" | "report";
  question: string;
  session_id: string | null;
  status: CaseStatus | null;
  cost_cents: number | null;
  created_at: string;
  finished_at: string | null;
}

export async function listRounds(env: Env, caseId: string): Promise<Round[]> {
  return (await env.DB.prepare("select * from rounds where case_id = ? order by n").bind(caseId).all<Round>()).results;
}

export async function insertRound(env: Env, r: Pick<Round, "case_id" | "n" | "kind" | "question">) {
  await env.DB.prepare("insert into rounds (case_id, n, kind, question, created_at) values (?, ?, ?, ?, ?)")
    .bind(r.case_id, r.n, r.kind, r.question, now()).run();
}

export async function updateRound(env: Env, caseId: string, n: number, fields: Partial<Round>) {
  const entries = Object.entries(fields);
  if (!entries.length) return;
  await env.DB.prepare(`update rounds set ${entries.map(([k]) => `${k} = ?`).join(", ")} where case_id = ? and n = ?`)
    .bind(...entries.map(([, v]) => v ?? null), caseId, n).run();
}

export const normEmail = (email: string) => email.trim().toLowerCase();
export const now = () => new Date().toISOString();

export function adminEmails(env: Pick<Env, "ADMIN_EMAILS">): string[] {
  return (env.ADMIN_EMAILS ?? "").split(",").map(normEmail).filter(Boolean);
}

/** 放行名單裡的人；ADMIN_EMAILS 裡的帳號永遠是管理員（第一次出現時自動建列）。名單外或停用回 null。 */
export async function getUser(env: Env, rawEmail: string): Promise<User | null> {
  const email = normEmail(rawEmail);
  if (!email) return null;
  let user = await env.DB.prepare("select * from users where email = ?").bind(email).first<User>();
  if (adminEmails(env).includes(email)) {
    if (!user) {
      await env.DB.prepare("insert into users (email, role, active, added_at, added_by) values (?, 'admin', 1, ?, 'config')")
        .bind(email, now()).run();
      user = await env.DB.prepare("select * from users where email = ?").bind(email).first<User>();
    }
    return user ? { ...user, role: "admin", active: 1 } : null;
  }
  return user && user.active ? user : null;
}

export const hasAgreed = (user: User) => user.agreed_version === TERMS_VERSION;
export const isAdmin = (user: User) => user.role === "admin";

/** 看得到這個案件嗎：自己的，或管理員。 */
export const canSee = (user: User, c: Pick<Case, "email">) => isAdmin(user) || normEmail(c.email) === user.email;

export async function agree(env: Env, email: string): Promise<void> {
  await env.DB.prepare("update users set agreed_version = ?, agreed_at = ? where email = ?")
    .bind(TERMS_VERSION, now(), normEmail(email)).run();
}

export async function listUsers(env: Env): Promise<User[]> {
  return (await env.DB.prepare("select * from users order by added_at").all<User>()).results;
}

/** 搶這一回合的通知權：同一回合只有第一個呼叫拿到 true。 */
export async function claimNotify(env: Env, c: Pick<Case, "id" | "n_followups">): Promise<boolean> {
  const round = c.n_followups + 1;
  const result = await env.DB.prepare("update cases set notified_round = ? where id = ? and notified_round < ?")
    .bind(round, c.id, round).run();
  return (result.meta.changes ?? 0) > 0;
}

/** 回傳 true＝這次是開通（新加入，或從停用改回啟用），要寄開通信。 */
export async function upsertUser(env: Env, rawEmail: string, role: "partner" | "admin", active: boolean, by: string): Promise<boolean> {
  const email = normEmail(rawEmail);
  if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) throw new Error("email 格式不對");
  const before = await env.DB.prepare("select active from users where email = ?").bind(email).first<{ active: number }>();
  await env.DB.prepare(
    `insert into users (email, role, active, added_at, added_by) values (?, ?, ?, ?, ?)
     on conflict(email) do update set role = excluded.role, active = excluded.active`,
  ).bind(email, role, active ? 1 : 0, now(), by).run();
  return active && !before?.active;
}

export function newCaseId(): string {
  const alphabet = "abcdefghjkmnpqrstuvwxyz23456789";
  const bytes = crypto.getRandomValues(new Uint8Array(10));
  return "q-" + [...bytes].map((b) => alphabet[b % alphabet.length]).join("");
}

export async function getCase(env: Env, id: string): Promise<Case | null> {
  return env.DB.prepare("select * from cases where id = ?").bind(id).first<Case>();
}

export async function listCases(env: Env, user: User, all = false, limit = 100): Promise<Case[]> {
  const stmt = all && isAdmin(user)
    ? env.DB.prepare("select * from cases order by created_at desc limit ?").bind(limit)
    : env.DB.prepare("select * from cases where email = ? order by created_at desc limit ?").bind(user.email, limit);
  return (await stmt.all<Case>()).results;
}

export async function countRunning(env: Env, email: string): Promise<number> {
  const row = await env.DB.prepare("select count(*) n from cases where email = ? and status = 'running'")
    .bind(normEmail(email)).first<{ n: number }>();
  return row?.n ?? 0;
}

export async function runningCases(env: Env, limit = 20): Promise<Case[]> {
  return (await env.DB.prepare("select * from cases where status = 'running' order by updated_at limit ?")
    .bind(limit).all<Case>()).results;
}

/** 開案件；同時在跑的已達上限就不開（回 false）。檢查與寫入是同一句，同時送來的請求不會一起通過。 */
export async function insertCase(
  env: Env, c: Pick<Case, "id" | "email" | "question" | "budget_cents" | "mode">, maxRunning: number,
): Promise<boolean> {
  const t = now(), email = normEmail(c.email);
  const result = await env.DB.prepare(
    `insert into cases (id, email, question, status, status_line, created_at, updated_at, budget_cents, mode)
     select ?1, ?2, ?3, 'running', '已送出', ?4, ?4, ?5, ?6
     where (select count(*) from cases where email = ?2 and status = 'running') < ?7`,
  ).bind(c.id, email, c.question, t, c.budget_cents, c.mode, maxRunning).run();
  return (result.meta.changes ?? 0) > 0;
}

/** 把停著的案件改成執行中；同時在跑的已達上限、或它已經不是原本那個狀態（別的請求搶先了）就不改。 */
export async function claimRunning(env: Env, c: Pick<Case, "id" | "email" | "status">, maxRunning: number): Promise<boolean> {
  const result = await env.DB.prepare(
    `update cases set status = 'running', status_line = '已送出', updated_at = ?1
     where id = ?2 and status = ?3 and (select count(*) from cases where email = ?4 and status = 'running') < ?5`,
  ).bind(now(), c.id, c.status, normEmail(c.email), maxRunning).run();
  return (result.meta.changes ?? 0) > 0;
}

export async function updateCase(env: Env, id: string, fields: Partial<Case>) {
  const entries = Object.entries({ ...fields, updated_at: now() });
  const sql = `update cases set ${entries.map(([k]) => `${k} = ?`).join(", ")} where id = ?`;
  await env.DB.prepare(sql).bind(...entries.map(([, v]) => v ?? null), id).run();
}

/** 每人每月花費（管理頁與匯出用）。金額是牌價，月底要和帳單對一次。 */
export async function monthlyCost(env: Env) {
  return (await env.DB.prepare(
    `select substr(created_at, 1, 7) month, email, count(*) n_cases, coalesce(sum(cost_cents), 0) cost_cents
     from cases group by 1, 2 order by 1 desc, 4 desc`,
  ).all<{ month: string; email: string; n_cases: number; cost_cents: number }>()).results;
}

/** 最近 24 小時開的案件花了多少（美分）：這個人的，與所有人的。 */
export async function spentLastDay(env: Env, email: string): Promise<{ mine: number; all: number }> {
  const since = new Date(Date.now() - 86_400_000).toISOString();
  const row = await env.DB.prepare(
    "select coalesce(sum(case when email = ? then cost_cents end), 0) mine, coalesce(sum(cost_cents), 0) total from cases where updated_at > ?",
  ).bind(normEmail(email), since).first<{ mine: number; total: number }>();
  return { mine: row?.mine ?? 0, all: row?.total ?? 0 };
}
