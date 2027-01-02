/** Google 登入（只拿 email）。授權碼流程＋PKCE；email 要是 Google 驗證過的才算數。 */
import type { Env } from "./env";
import { sha256url } from "./session";

export const callbackUrl = (env: Env) => `${env.BASE_URL}/callback`;

export async function googleAuthorizeUrl(env: Env, state: string, verifier: string): Promise<string> {
  const url = new URL("https://accounts.google.com/o/oauth2/v2/auth");
  url.searchParams.set("client_id", env.GOOGLE_CLIENT_ID);
  url.searchParams.set("redirect_uri", callbackUrl(env));
  url.searchParams.set("response_type", "code");
  url.searchParams.set("scope", "openid email");
  url.searchParams.set("state", state);
  url.searchParams.set("code_challenge", await sha256url(verifier));
  url.searchParams.set("code_challenge_method", "S256");
  url.searchParams.set("prompt", "select_account");
  return url.toString();
}

/** 用授權碼換身分，回驗證過的 email（小寫）；失敗回 null。 */
export async function googleEmail(env: Env, code: string, verifier: string): Promise<string | null> {
  const token = await fetch("https://oauth2.googleapis.com/token", {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      client_id: env.GOOGLE_CLIENT_ID, client_secret: env.GOOGLE_CLIENT_SECRET, code,
      code_verifier: verifier, grant_type: "authorization_code", redirect_uri: callbackUrl(env),
    }),
  });
  if (!token.ok) return null;
  const { access_token } = await token.json<{ access_token?: string }>();
  if (!access_token) return null;
  // 直接向 Google 問這把 token 是誰的（TLS 保證來源），不自己驗 id_token 簽章
  const info = await fetch("https://openidconnect.googleapis.com/v1/userinfo", { headers: { Authorization: `Bearer ${access_token}` } });
  if (!info.ok) return null;
  const user = await info.json<{ email?: string; email_verified?: boolean }>();
  return user.email && user.email_verified ? user.email.toLowerCase() : null;
}
