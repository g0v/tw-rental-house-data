/** 登入流程與網頁：MCP 用戶端的授權（/authorize、/callback）、網頁登入、合作約定、我的案件、檔案、管理頁。 */
import { AuthorizationError } from "@cloudflare/workers-oauth-provider";
import { Hono } from "hono";
import type { Context } from "hono";
import { raw } from "hono/html";
import * as analyst from "./analyst";
import type { Env, Props } from "./env";
import { usageToday } from "./direct";
import { googleAuthorizeUrl, googleEmail } from "./google";
import * as ledger from "./ledger";
import { sendMail } from "./mailer";
import { welcomeMail } from "./mailtext";
import { progressOf, reportOf } from "./mcp";
import { CaseTable, Layout, TermsBody, usd, when } from "./pages";
import { renderMarkdown } from "./render";
import { STATUS_LABEL, safeFileName } from "./report";
import { cookie, randomToken, sign, verify } from "./session";
import { TERMS_VERSION } from "./terms";

type App = { Bindings: Env; Variables: { user: ledger.User | null; email: string | null } };
type C = Context<App>;
const app = new Hono<App>();

const SESSION = "__Host-desk";
const LOGIN = "__Host-desk-login";
const DAY = 86400_000;
const setCookie = (name: string, value: string, maxAge: number) =>
  `${name}=${value}; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=${maxAge}`;

// 頁面不跑任何 script、不載外部資源：就算報告裡混進惡意內容，也執行不了、帶不出去
const CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; form-action 'self' https://accounts.google.com; "
  + "base-uri 'none'; frame-ancestors 'none'";
const page = (c: C, title: string, body: unknown, status = 200, refresh?: number) =>
  c.html(<Layout title={title} user={c.get("user")}>{body as never}</Layout>, status as 200, {
    "Cache-Control": "no-store", "X-Frame-Options": "DENY", "Content-Security-Policy": CSP,
    "Referrer-Policy": "same-origin", "X-Content-Type-Options": "nosniff",
    ...(refresh ? { Refresh: String(refresh) } : {}),
  });

/** 首頁的使用說明（登入前後共用）。 */
const HowTo = (props: { base: string }) => <>
  <table>
    <thead><tr><th>做法</th><th>適合</th><th>要等多久</th><th>怎麼說</th></tr></thead>
    <tbody>
      <tr><td>探索</td><td>來回問、邊看邊調整方向。分析員直接回答，附算法，不做完整審查</td><td>幾分鐘</td><td>「用問問開租問⋯⋯」</td></tr>
      <tr><td>定稿報告</td><td>要引用或對外使用的數字。分析員重算一遍，經盲點檢查與審查後寫成報告</td><td>十分鐘以上</td><td>「把這一題定稿」或「用問問開租寫一份報告⋯⋯」</td></tr>
      <tr><td>自己查</td><td>你或你的助理會寫 SQL，想直接看資料。不經過分析員，沒有文字欄位與聯絡資訊</td><td>幾秒</td><td>「用問問開租自己查⋯⋯」</td></tr>
    </tbody>
  </table>
  <p>同一個案件可以一直追問，探索夠了再定稿。每個案件有花費上限，自己查每次最多回 300 筆。</p>
  <p>連線方式：在支援 MCP 的 AI 助理裡新增連接器，網址填 <code>{props.base}/mcp</code>，用放行名單上的 Google 帳號登入。這個網頁可以看你問過的題目、進度、報告與每一輪的問答紀錄。</p>
</>;

// 每個請求先認人：cookie → email → 帳本。user 是 null＝沒登入或不在名單內。
app.use("*", async (c, next) => {
  const session = await verify<{ email: string; exp: number }>(cookie(c.req.raw, SESSION), c.env.SESSION_SECRET);
  c.set("email", session?.email ?? null);
  c.set("user", session ? await ledger.getUser(c.env, session.email) : null);
  // 寫入類請求只收自己網域送出的表單
  if (c.req.method === "POST" && c.req.path !== "/authorize") {
    const origin = c.req.header("Origin");
    // 本機 wrangler dev 會把 Origin 與請求網址一起改寫成正式網域，所以兩個都認
    const hosts = [new URL(c.env.BASE_URL).host, new URL(c.req.url).host];
    let from = "";
    try { from = new URL(origin ?? "").host; } catch { /* 沒帶或不是網址 */ }
    // 瀏覽器自己標的 Sec-Fetch-Site 偽造不了；有些情況（例如 Referrer-Policy: no-referrer）Origin 會是 null
    const sameSite = c.req.header("Sec-Fetch-Site") === "same-origin";
    if (!sameSite && (!from || !hosts.includes(from))) return c.text("來源不對", 403);
  }
  await next();
});

/** 要登入、在名單內、已同意約定；不符合就導去該去的地方。 */
function ready(c: C): ledger.User | Response {
  const user = c.get("user");
  if (!user) return c.redirect(c.get("email") ? "/" : "/login");
  if (!ledger.hasAgreed(user)) return c.redirect("/");
  return user;
}

// ---- MCP 用戶端授權：先問要不要讓這個用戶端代表你，再去 Google 登入 ----------------------------

app.get("/authorize", async (c) => {
  const oauth = c.env.OAUTH_PROVIDER;
  const request = await oauth.parseAuthRequest(c.req.raw);
  const details = await oauth.describeConsent(request);
  const consent = await oauth.beginConsent(request);
  consent.headers.set("Content-Type", "text/html; charset=utf-8");
  const body = (
    <Layout title="授權">
      <h1>要讓「{details.clientName}」使用問問開租嗎？</h1>
      <p>同意後，這個程式可以用你的帳號提問、查看你的案件與報告。授權結果會送到 <strong>{details.redirectHost}</strong>。</p>
      <p class="meta">不認得這個程式，或不是你自己啟動的連線，請按拒絕。</p>
      <form method="post">
        <input type="hidden" name="handle" value={consent.handle} />
        <button name="decision" value="approve">同意，用 Google 登入</button>{" "}
        <button class="plain" name="decision" value="deny">拒絕</button>
      </form>
    </Layout>
  );
  return new Response("<!doctype html>" + (await body.toString()), { headers: consent.headers });
});

app.post("/authorize", async (c) => {
  const oauth = c.env.OAUTH_PROVIDER;
  const form = await c.req.formData();
  const handle = String(form.get("handle"));
  if (form.get("decision") !== "approve") {
    const denied = await oauth.denyConsent(c.req.raw, handle);
    return new Response(null, { status: 302, headers: denied.headers });
  }
  const approved = await oauth.approveConsent(c.req.raw, handle);
  const verifier = randomToken() + randomToken();
  const { state, headers } = await oauth.beginUpstream(approved.request, { data: { verifier }, headers: approved.headers });
  headers.set("Location", await googleAuthorizeUrl(c.env, state, verifier));
  return new Response(null, { status: 302, headers });
});

// ---- 網頁登入 ------------------------------------------------------------------------------

app.get("/login", async (c) => {
  const state = "w." + randomToken();
  const verifier = randomToken() + randomToken();
  const pending = await sign({ state, verifier, exp: Date.now() + 600_000 }, c.env.SESSION_SECRET);
  return new Response(null, {
    status: 302,
    headers: { Location: await googleAuthorizeUrl(c.env, state, verifier), "Set-Cookie": setCookie(LOGIN, pending, 600) },
  });
});

app.get("/logout", (c) =>
  new Response(null, { status: 302, headers: { Location: "/", "Set-Cookie": setCookie(SESSION, "", 0) } }));

app.get("/callback", async (c) => {
  const url = new URL(c.req.url);
  const state = url.searchParams.get("state") ?? "";
  const code = url.searchParams.get("code");

  if (state.startsWith("w.")) {
    const pending = await verify<{ state: string; verifier: string; exp: number }>(cookie(c.req.raw, LOGIN), c.env.SESSION_SECRET);
    if (!pending || pending.state !== state || !code) return page(c, "登入失敗", <p>登入逾時或被取消，請<a href="/login">再試一次</a>。</p>, 400);
    const email = await googleEmail(c.env, code, pending.verifier);
    if (!email) return page(c, "登入失敗", <p>Google 沒有回傳驗證過的 email。</p>, 400);
    const session = await sign({ email, exp: Date.now() + 7 * DAY }, c.env.SESSION_SECRET);
    const headers = new Headers({ Location: "/" });
    headers.append("Set-Cookie", setCookie(SESSION, session, 7 * 86400));
    headers.append("Set-Cookie", setCookie(LOGIN, "", 0));
    return new Response(null, { status: 302, headers });
  }

  // MCP 用戶端的授權：回到 /authorize 開始的那一筆
  const oauth = c.env.OAUTH_PROVIDER;
  const { request: original, data, headers } = await oauth.finishUpstream<{ verifier: string }>(c.req.raw);
  const deny = (text: string) => {
    headers.set("Content-Type", "text/html; charset=utf-8");
    return new Response(`<!doctype html><meta charset="utf-8"><title>無法授權</title><p>${text}</p>`, { status: 403, headers });
  };
  if (!code) return deny("Google 登入被取消或失敗，請回到原本的程式重新連線。");
  const email = await googleEmail(c.env, code, data.verifier);
  const user = email ? await ledger.getUser(c.env, email) : null;
  // 名單外的人拿不到 token；約定還沒同意的可以連上，但工具會請他先到網頁同意
  if (!user) return deny("這個 Google 帳號不在問問開租的放行名單內。需要使用請聯絡維護者。");
  const { redirectTo } = await oauth.completeAuthorization({
    request: original, userId: user.email, metadata: {}, scope: original.scope, props: { email: user.email } satisfies Props,
  });
  headers.set("Location", redirectTo);
  return new Response(null, { status: 302, headers });
});

// ---- 公開頁 --------------------------------------------------------------------------------

app.get("/terms", (c) => page(c, "合作約定", <><h1>問問開租使用約定</h1><TermsBody /></>));

app.get("/", async (c) => {
  const user = c.get("user");
  const email = c.get("email");
  if (!email) {
    return page(c, "首頁", <>
      <h1>問問開租</h1>
      <p>給合作夥伴的租屋資料分析工具。從你的 AI 助理連進來，用三種方式使用完整的租屋資料：</p>
      <HowTo base={c.env.BASE_URL} />
      <p><a href="/login">用 Google 帳號登入</a>　<a href="/terms">閱讀合作約定</a></p>
    </>);
  }
  if (!user) {
    return page(c, "沒有權限", <div class="note warn"><strong>{email}</strong> 不在放行名單內。需要使用請聯絡維護者；換帳號請先<a href="/logout">登出</a>。</div>, 403);
  }
  if (!ledger.hasAgreed(user)) {
    return page(c, "合作約定", <>
      <h1>使用前請先同意合作約定</h1>
      {user.agreed_version ? <p class="note">約定內容有更新（你上次同意的是 {user.agreed_version} 版），請重新確認。</p> : null}
      <TermsBody />
      <form method="post" action="/agree">
        <p><label><input type="checkbox" name="agree" value={TERMS_VERSION} required /> 我已閱讀並同意以上約定</label></p>
        <button>同意並開始使用</button>
      </form>
    </>);
  }
  const all = c.req.query("all") === "1" && ledger.isAdmin(user);
  const cases = await ledger.listCases(c.env, user, all);
  return page(c, "我的案件", <>
    <h1>{all ? "所有案件" : "我的案件"}</h1>
    {ledger.isAdmin(user) ? <p class="meta">{all ? <a href="/">只看我的</a> : <a href="/?all=1">看所有人的</a>}</p> : null}
    <CaseTable cases={cases} showOwner={all} />
    <h2>怎麼用</h2>
    <HowTo base={c.env.BASE_URL} />
  </>);
});

app.post("/agree", async (c) => {
  const user = c.get("user");
  if (!user) return c.redirect("/login");
  const form = await c.req.formData();
  if (form.get("agree") === TERMS_VERSION) await ledger.agree(c.env, user.email);
  return c.redirect("/");
});

// ---- 案件與檔案（要登入、只看得到自己的）------------------------------------------------------

async function caseFor(c: C, user: ledger.User): Promise<ledger.Case | null> {
  const found = await ledger.getCase(c.env, c.req.param("id") ?? "");
  return found && ledger.canSee(user, found) ? found : null;
}

app.get("/cases/:id", async (c) => {
  const user = ready(c);
  if (user instanceof Response) return user;
  let found = await caseFor(c, user);
  if (!found) return page(c, "找不到", <p>找不到這個案件。</p>, 404);
  if (found.status === "running") {
    try { found = await analyst.sync(c.env, found); } catch { /* 顯示上次同步的狀態 */ }
  }
  const report = await reportOf(c.env, found);
  const files = analyst.filesOf(found);
  const current = found;
  const clean = (md: string) => raw(renderMarkdown(md, current.id, c.env.BASE_URL, files));
  const rounds = await analyst.transcript(c.env, found);
  return page(c, "案件 " + found.id, <>
    <p class="meta">案件 {found.id}　{when(found.created_at)} 送出{ledger.isAdmin(user) ? `　提問人 ${found.email}` : ""}</p>
    <h1>{found.question}</h1>
    <p><span class="status">{STATUS_LABEL[found.status]}</span>　{found.status_line}</p>
    <p class="meta">花費 {usd(found.cost_cents)}（上限 {usd(found.budget_cents)}）{found.finished_at ? `　${when(found.finished_at)} 結束` : ""}
      {found.human_confirmed ? "　已由維護者確認" : ""}</p>
    {found.status === "running" ? (found.mode === "explore"
      ? <p class="note">第 {found.round} 輪探索中，約一到三分鐘。這一頁每 30 秒自動更新。</p>
      : <p class="note">定稿中，目前階段：<strong>{found.stage ?? "已送出"}</strong>（事前評估 → 查資料與計算 → 盲點檢查 → 寫報告）。
        已查詢 {found.n_queries ?? 0} 次。定稿要十分鐘到半小時，這一頁每 30 秒自動更新。</p>) : null}
    {found.status === "waiting" ? <p class="note">分析員有問題要問你（見下方最後一輪）。請回到你的 AI 助理回答。</p> : null}
    {found.status === "explored" ? <p class="note">探索的回答還沒經過檢查。要繼續看別的切法，或要一份檢查過的報告（定稿），請回到你的 AI 助理。</p> : null}
    {progressOf(found).length ? <><h2>進度紀錄</h2>
      <table><tbody>{progressOf(found).map((n) => <tr><td style="white-space:nowrap">{n.時間}</td><td>{n.進度}</td></tr>)}</tbody></table></> : null}
    {report ? <><h2>報告</h2><div class="report">{clean(report)}</div></> : null}
    {rounds.length ? <><h2>問答紀錄</h2>
      {rounds.map((r) => <>
        <h3>第 {r.n} 輪・{r.kind === "explore" ? "探索" : "定稿"}　<span class="meta">{when(r.created_at)}
          {r.status ? `　${STATUS_LABEL[r.status]}` : "　進行中"}{r.cost_cents != null ? `　${usd(r.cost_cents)}` : ""}</span></h3>
        <p><strong>問：</strong>{r.question}</p>
        {r.answer && r.status !== "done"
          ? <div class="report">{r.kind === "explore" ? <p class="meta">探索結果，未經檢查</p> : null}{clean(r.answer)}</div>
          : r.status === "done" ? <p class="meta">報告見上方。</p> : null}
      </>)}</> : null}
    {files.length ? <><h2>檔案</h2><ul>{files.map((name) => <li><a href={`/files/${found!.id}/${name}`}>{name}</a></li>)}</ul></> : null}
    {ledger.isAdmin(user) ? <>
      <h2>管理</h2>
      <p class="meta">查詢 {found.n_queries ?? "—"} 次、看照片 {found.n_photos ?? "—"} 次、執行 {Math.round(found.active_seconds ?? 0)} 秒、
        守則版本 {found.agent_version || "—"}、追問 {found.n_followups} 次、session {found.session_id ?? "—"}</p>
      <form method="post" action={`/admin/cases/${found.id}/confirm`}>
        <button class="plain" name="confirmed" value={found.human_confirmed ? "0" : "1"}>
          {found.human_confirmed ? "取消「已確認」" : "標成「已由維護者確認」"}</button>{" "}
        <a href={`/admin/cases/${found.id}/events.json`}>對話紀錄（JSON）</a>
      </form>
    </> : null}
  </>, 200, found.status === "running" ? 30 : undefined);
});

app.get("/files/:id/:name", async (c) => {
  const user = ready(c);
  if (user instanceof Response) return user;
  const found = await caseFor(c, user);
  const name = c.req.param("name");
  if (!found || !safeFileName(name) || !analyst.filesOf(found).includes(name)) return c.text("找不到", 404);
  const file = await analyst.readFile(c.env, found.id, name);
  if (!file) return c.text("找不到", 404);
  const image = /\.(png|jpe?g|webp)$/i.exec(name)?.[1]?.toLowerCase();
  // 圖片照圖片給；其餘一律當純文字下載，不讓瀏覽器把產出檔當網頁執行
  const type = image ? `image/${image === "jpg" ? "jpeg" : image}` : "text/plain; charset=utf-8";
  return new Response(file.body, {
    headers: {
      "Content-Type": type, "X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=300",
      "Content-Security-Policy": "default-src 'none'; sandbox",
      ...(image ? {} : { "Content-Disposition": `inline; filename="${name}"` }),
    },
  });
});

// ---- 管理頁 --------------------------------------------------------------------------------

function admin(c: C): ledger.User | Response {
  const user = ready(c);
  if (user instanceof Response) return user;
  return ledger.isAdmin(user) ? user : c.text("沒有權限", 403);
}

app.get("/admin", async (c) => {
  const user = admin(c);
  if (user instanceof Response) return user;
  const [users, cost, queries] = await Promise.all([ledger.listUsers(c.env), ledger.monthlyCost(c.env), usageToday(c.env)]);
  return page(c, "管理", <>
    <h1>管理</h1>
    <p><a href="/?all=1">所有案件</a>　<a href="/admin/cost.csv">花費匯出（CSV）</a></p>
    <h2>放行名單</h2>
    <table>
      <thead><tr><th>email</th><th>身分</th><th>狀態</th><th>約定</th><th>加入</th><th></th></tr></thead>
      <tbody>{users.map((u) => (
        <tr>
          <td>{u.email}</td><td>{u.role === "admin" ? "管理員" : "合作夥伴"}</td><td>{u.active ? "啟用" : "停用"}</td>
          <td>{u.agreed_version ? `${u.agreed_version}（${when(u.agreed_at)}）` : "未同意"}</td><td>{when(u.added_at)}</td>
          <td><form method="post" action="/admin/users">
            <input type="hidden" name="email" value={u.email} /><input type="hidden" name="role" value={u.role} />
            <button class="plain" name="active" value={u.active ? "0" : "1"}>{u.active ? "停用" : "啟用"}</button>
          </form></td>
        </tr>))}</tbody>
    </table>
    <form method="post" action="/admin/users">
      <input type="email" name="email" placeholder="email" required />{" "}
      <select name="role"><option value="partner">合作夥伴</option><option value="admin">管理員</option></select>{" "}
      <input type="hidden" name="active" value="1" /><button>加入名單</button>
    </form>
    <p class="meta">停用後，這個帳號的工具呼叫與網頁立刻失效。設定檔 ADMIN_EMAILS 裡的帳號永遠是管理員，這裡停不掉。</p>
    <h2>每月花費（牌價，美元）</h2>
    <table>
      <thead><tr><th>月份</th><th>提問人</th><th class="num">案件數</th><th class="num">花費</th></tr></thead>
      <tbody>{cost.map((row) => <tr><td>{row.month}</td><td>{row.email}</td><td class="num">{row.n_cases}</td><td class="num">{usd(row.cost_cents)}</td></tr>)}</tbody>
    </table>
    <h2>直接查詢（最近 24 小時）</h2>
    {queries.length ? <table>
      <thead><tr><th>使用者</th><th class="num">次數</th><th class="num">失敗</th><th>最後一次</th></tr></thead>
      <tbody>{queries.map((q) => <tr><td>{q.email}</td><td class="num">{q.n}</td><td class="num">{q.failed}</td><td>{when(q.last_at)}</td></tr>)}</tbody>
    </table> : <p class="meta">沒有人用。</p>}
    <p class="meta">每次查詢的 SQL 原文記在帳本的 query_log。</p>
    <p class="meta">金額是 Anthropic 回報的牌價換算，含盲點檢查員；月底請和帳單對一次。</p>
  </>);
});

app.post("/admin/users", async (c) => {
  const user = admin(c);
  if (user instanceof Response) return user;
  const form = await c.req.formData();
  try {
    const email = ledger.normEmail(String(form.get("email") ?? ""));
    const opened = await ledger.upsertUser(c.env, email, form.get("role") === "admin" ? "admin" : "partner",
      form.get("active") !== "0", user.email);
    if (opened) c.executionCtx.waitUntil(sendMail(c.env, welcomeMail(c.env, email)));
  } catch (error) {
    return page(c, "管理", <p class="note warn">{String(error instanceof Error ? error.message : error)}　<a href="/admin">回管理頁</a></p>, 400);
  }
  return c.redirect("/admin");
});

app.post("/admin/cases/:id/confirm", async (c) => {
  const user = admin(c);
  if (user instanceof Response) return user;
  const form = await c.req.formData();
  await ledger.updateCase(c.env, c.req.param("id"), { human_confirmed: form.get("confirmed") === "1" ? 1 : 0 });
  return c.redirect(`/cases/${c.req.param("id")}`);
});

app.get("/admin/cases/:id/events.json", async (c) => {
  const user = admin(c);
  if (user instanceof Response) return user;
  const stored = await c.env.FILES.get(`cases/${c.req.param("id")}/events.json`);
  if (!stored) return c.text("還沒有紀錄（案件停下來才會存）", 404);
  return new Response(stored.body, { headers: { "Content-Type": "application/json", "Content-Disposition": "attachment" } });
});

app.get("/admin/cost.csv", async (c) => {
  const user = admin(c);
  if (user instanceof Response) return user;
  const cases = await ledger.listCases(c.env, user, true, 5000);
  const cell = (v: unknown) => `"${String(v ?? "").replace(/"/g, '""').replace(/^(\s*[=+\-@])/, "'$1")}"`;
  const head = ["案件編號", "提問人", "送出時間", "結束時間", "狀態", "花費美元", "上限美元", "執行秒數", "查詢次數", "看照片次數", "追問次數", "守則版本", "已確認", "問題"];
  const rows = cases.map((k) => [k.id, k.email, k.created_at, k.finished_at, STATUS_LABEL[k.status], k.cost_cents == null ? "" : k.cost_cents / 100,
    k.budget_cents / 100, k.active_seconds, k.n_queries, k.n_photos, k.n_followups, k.agent_version, k.human_confirmed, k.question].map(cell).join(","));
  return new Response("\ufeff" + [head.map(cell).join(","), ...rows].join("\n"), {
    headers: { "Content-Type": "text/csv; charset=utf-8", "Content-Disposition": 'attachment; filename="ask-twrh-cost.csv"' },
  });
});

app.onError((error, c) => {
  if (error instanceof AuthorizationError) {
    if (error.redirectTo) return Response.redirect(error.redirectTo, 302);
    return c.text(error.description ?? "授權請求有問題", 400);
  }
  console.error(error);
  return c.text("出錯了，請稍後再試。", 500);
});

export default app;
