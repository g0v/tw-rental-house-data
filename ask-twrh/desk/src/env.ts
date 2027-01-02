import type { OAuthHelpers } from "@cloudflare/workers-oauth-provider";

export interface Env {
  OAUTH_KV: KVNamespace;
  OAUTH_PROVIDER: OAuthHelpers;
  DB: D1Database;
  FILES: R2Bucket;
  OPEN_LIMITER?: RateLimit;
  BASE_URL: string;
  ADMIN_EMAILS: string;
  CASE_BUDGET_USD: string;
  MAX_RUNNING_PER_USER: string;
  MAX_PHOTO_CALLS: string;
  USER_DAILY_USD?: string;
  TOTAL_DAILY_USD?: string;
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
  DATA_URL?: string;
  DATAQUERY_TOKEN?: string;
  SQL_MAX_ROWS?: string;
  SQL_PER_MINUTE?: string;
  SQL_PER_DAY?: string;
}

/** 登入後帶在 token 裡的資料（加密存放）：只有 email。權限每次從帳本查，不信 token 裡的舊狀態。 */
export type Props = { email: string };
