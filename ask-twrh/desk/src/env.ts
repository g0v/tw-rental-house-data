import type { OAuthHelpers } from "@cloudflare/workers-oauth-provider";

export interface Env {
  OAUTH_KV: KVNamespace;
  OAUTH_PROVIDER: OAuthHelpers;
  DB: D1Database;
  FILES: R2Bucket;
  BASE_URL: string;
  ADMIN_EMAILS: string;
  CASE_BUDGET_USD: string;
  MAX_RUNNING_PER_USER: string;
  MAX_PHOTO_CALLS: string;
  REPO_URL: string;
  ANALYST_AGENT_ID: string;
  ENVIRONMENT_ID: string;
  VAULT_ID: string;
  GOOGLE_CLIENT_ID: string;
  GOOGLE_CLIENT_SECRET: string;
  ANTHROPIC_API_KEY: string;
  SESSION_SECRET: string;
  BOT_GMAIL_ADDRESS?: string;
  BOT_GMAIL_APP_PASSWORD?: string;
  MAIL_FROM_NAME?: string;
}

/** 登入後帶在 token 裡的資料（加密存放）：只有 email。權限每次從帳本查，不信 token 裡的舊狀態。 */
export type Props = { email: string };
