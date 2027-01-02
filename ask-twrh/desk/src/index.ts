/**
 * 問問開租的提問窗口（docs/ask-twrh-plan.md「提問窗口」）。一個 Worker 三件事：
 * - /mcp：給合作夥伴的 AI 用的工具（OAuth 保護；登入交給 Google，再比對放行名單）
 * - 其餘路徑：授權與登入流程、合作約定、我的案件、管理頁
 * - 每分鐘：把還在跑的案件同步回帳本（進度、花費、產出檔、對話紀錄）
 */
import { OAuthProvider } from "@cloudflare/workers-oauth-provider";
import * as analyst from "./analyst";
import type { Env } from "./env";
import * as ledger from "./ledger";
import { mcpHandler } from "./mcp";
import web from "./web";

let cached: { base: string; provider: OAuthProvider<Env> } | undefined;

/** 設定要用到 BASE_URL（正式與本機不同），所以第一個請求進來才建，之後沿用。 */
function provider(env: Env): OAuthProvider<Env> {
  if (cached?.base !== env.BASE_URL) {
    cached = {
      base: env.BASE_URL,
      provider: new OAuthProvider<Env>({
        apiRoute: "/mcp",
        apiHandler: { fetch: (request: Request, e: Env, ctx: ExecutionContext) => mcpHandler(e)(request, e, ctx) },
        defaultHandler: { fetch: (request: Request, e: Env, ctx: ExecutionContext) => web.fetch(request, e, ctx) },
        authorizeEndpoint: "/authorize",
        tokenEndpoint: "/oauth/token",
        clientRegistrationEndpoint: "/oauth/register",
        clientIdMetadataDocumentEnabled: true,
        scopesSupported: ["ask"],
        requiredScopes: ["ask"],
        // 這個服務發的 token 只給自己的 /mcp 用
        resourceMetadata: { resource: `${env.BASE_URL}/mcp`, authorization_servers: [env.BASE_URL] },
      }),
    };
  }
  return cached.provider;
}

export default {
  async fetch(request: Request, env: Env, ctx: ExecutionContext) {
    // 用戶端註冊不用登入、每次寫一筆儲存；換 token 同樣不用登入。限速擋灌爆。
    const path = new URL(request.url).pathname;
    if (request.method === "POST" && (path === "/oauth/register" || path === "/oauth/token") && env.OPEN_LIMITER) {
      const key = path + "|" + (request.headers.get("CF-Connecting-IP") ?? "unknown");
      if (!(await env.OPEN_LIMITER.limit({ key })).success) {
        return new Response(JSON.stringify({ error: "rate_limited" }), {
          status: 429, headers: { "Content-Type": "application/json", "Retry-After": "60" },
        });
      }
    }
    return provider(env).fetch(request, env, ctx);
  },

  async scheduled(_controller: ScheduledController, env: Env, ctx: ExecutionContext) {
    for (const c of await ledger.runningCases(env)) {
      ctx.waitUntil(analyst.sync(env, c).catch((error) => console.error("sync", c.id, error)));
    }
  },
} satisfies ExportedHandler<Env>;
