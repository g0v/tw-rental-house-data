/** 網頁的版面與各頁內容（hono/jsx：插值一律跳脫）。報導式樣式：無圓角、細線、淺色。 */
import type { Child } from "hono/jsx";
import { raw } from "hono/html";
import type { Case, User } from "./ledger";
import { STATUS_LABEL } from "./report";
import { CONTACT_EMAIL, TERMS, TERMS_VERSION } from "./terms";

const CSS = `
:root{color-scheme:light}
*{box-sizing:border-box}
body{margin:0;background:#fff;color:#1a1a1a;font:16px/1.7 "Noto Sans TC","PingFang TC","Microsoft JhengHei",system-ui,sans-serif}
header,main,footer{max-width:860px;margin:0 auto;padding:0 20px}
header{display:flex;justify-content:space-between;align-items:baseline;border-bottom:3px solid #1a1a1a;padding-top:20px;padding-bottom:10px}
header a.brand{font-size:22px;font-weight:700;color:#1a1a1a;text-decoration:none}
header nav a,header nav span{margin-left:14px;font-size:14px}
main{padding-top:24px;padding-bottom:48px}
footer{border-top:1px solid #ccc;padding-top:12px;padding-bottom:32px;font-size:13px;color:#555}
a{color:#0b5cad}
h1{font-size:26px;line-height:1.35;margin:0 0 12px}
h2{font-size:20px;margin:32px 0 8px;border-bottom:1px solid #1a1a1a;padding-bottom:4px}
h3{font-size:17px;margin:24px 0 6px}
table{border-collapse:collapse;width:100%;font-size:14px;margin:12px 0}
th,td{border-bottom:1px solid #ddd;padding:6px 8px;text-align:left;vertical-align:top}
th{border-bottom:2px solid #1a1a1a;white-space:nowrap}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.note{border-left:4px solid #1a1a1a;padding:8px 14px;background:#f5f5f2;margin:16px 0}
.warn{border-left-color:#b3261e}
.meta{color:#555;font-size:14px}
.status{font-weight:700}
button,input[type=submit]{font:inherit;padding:6px 16px;border:1px solid #1a1a1a;background:#1a1a1a;color:#fff;border-radius:0;cursor:pointer}
button.plain{background:#fff;color:#1a1a1a}
input[type=email],select{font:inherit;padding:5px 8px;border:1px solid #1a1a1a;border-radius:0}
pre,code{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:13px}
pre{background:#f5f5f2;padding:12px;overflow-x:auto;white-space:pre-wrap;word-break:break-word}
.report img{max-width:100%;border:1px solid #ddd}
.report table{display:block;overflow-x:auto}
`;

export function Layout(props: { title: string; user?: User | null; children?: Child }) {
  return (
    <html lang="zh-Hant">
      <head>
        <meta charset="utf-8" />
        <meta name="viewport" content="width=device-width,initial-scale=1" />
        <meta name="robots" content="noindex" />
        <title>{props.title}｜問問開租</title>
        <style>{raw(CSS)}</style>
      </head>
      <body>
        <header>
          <a class="brand" href="/">問問開租</a>
          <nav>
            <a href="/terms">合作約定</a>
            {props.user?.role === "admin" ? <a href="/admin">管理</a> : null}
            {props.user ? <span>{props.user.email}　<a href="/logout">登出</a></span> : <a href="/login">登入</a>}
          </nav>
        </header>
        <main>{props.children}</main>
        <footer>
          問問開租是<a href="https://rentalhouse.g0v.ddio.io/">開放台灣民間租屋資料</a>給合作夥伴的分析工具。聯絡與資料刪除請求：{CONTACT_EMAIL}
        </footer>
      </body>
    </html>
  );
}

export function TermsBody() {
  return (
    <>
      <p class="meta">版本 {TERMS_VERSION}</p>
      <ol>
        {TERMS.map((item) => (
          <li>
            <strong>{item.title}</strong>：
            {Array.isArray(item.body) ? <ul>{item.body.map((line) => <li>{line}</li>)}</ul> : item.body}
          </li>
        ))}
      </ol>
    </>
  );
}

export const usd = (cents: number | null) => (cents == null ? "—" : "$" + (cents / 100).toFixed(2));
export const when = (iso: string | null) =>
  iso ? new Date(iso).toLocaleString("zh-TW", { timeZone: "Asia/Taipei", hour12: false, dateStyle: "short", timeStyle: "short" }) : "—";

export function CaseTable(props: { cases: Case[]; showOwner?: boolean }) {
  if (!props.cases.length) return <p class="meta">還沒有案件。</p>;
  return (
    <table>
      <thead>
        <tr>
          <th>送出時間</th>
          {props.showOwner ? <th>提問人</th> : null}
          <th>問題</th>
          <th>狀態</th>
          <th class="num">花費</th>
        </tr>
      </thead>
      <tbody>
        {props.cases.map((c) => (
          <tr>
            <td style="white-space:nowrap">{when(c.created_at)}</td>
            {props.showOwner ? <td>{c.email}</td> : null}
            <td><a href={`/cases/${c.id}`}>{c.question.length > 70 ? c.question.slice(0, 70) + "…" : c.question}</a></td>
            <td class="status">{STATUS_LABEL[c.status]}</td>
            <td class="num">{usd(c.cost_cents)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
