/** 通知信的內容（純函數）。 */
import type { Env } from "./env";
import type { Case } from "./ledger";
import { STATUS_LABEL } from "./report";
import { CONTACT_EMAIL } from "./terms";

const oneLine = (text: string, max: number) => {
  const flat = text.replace(/\s+/g, " ").trim();
  return flat.length > max ? flat.slice(0, max) + "…" : flat;
};

export function caseMail(env: Pick<Env, "BASE_URL">, c: Case) {
  const label = STATUS_LABEL[c.status];
  const next = c.status === "waiting"
    ? "分析員有問題要問你。請回到你的 AI 助理，請它查這個案件的進度並回覆。"
    : c.has_report ? "報告可以在下面的網頁看，或請你的 AI 助理取回。" : "詳情請看下面的網頁。";
  return {
    to: c.email,
    subject: `[問問開租] ${label}：${oneLine(c.question, 40)}`,
    text: [
      `案件 ${c.id}：${label}`, "", `問題：${oneLine(c.question, 300)}`, "", next, "",
      `${env.BASE_URL}/cases/${c.id}`, "",
      `花費 US$${((c.cost_cents ?? 0) / 100).toFixed(2)}（上限 US$${(c.budget_cents / 100).toFixed(2)}）`,
      "報告是 AI 產出的初稿，引用前請查核。", "", `有問題請回信或寫到 ${CONTACT_EMAIL}`,
    ].join("\n"),
  };
}

export function welcomeMail(env: Pick<Env, "BASE_URL">, to: string) {
  return {
    to,
    subject: "[問問開租] 你的帳號已開通",
    text: [
      "你好，", "",
      "「問問開租」是開放台灣民間租屋資料給合作夥伴的分析工具：用自然語言提問，分析員查完整資料、計算、檢查後寫報告。你的帳號已經開通。", "",
      "開始使用：",
      `1. 到 ${env.BASE_URL}/ 用這個信箱的 Google 帳號登入，閱讀並同意合作約定（${env.BASE_URL}/terms）。`,
      `2. 在支援 MCP 的 AI 助理裡新增連接器，網址填 ${env.BASE_URL}/mcp，用同一個 Google 帳號登入。`,
      "3. 直接請助理「用問問開租問⋯⋯」。分析要幾分鐘到半小時，完成或需要你回答時會寄信通知。", "",
      `有問題請回信或寫到 ${CONTACT_EMAIL}`,
    ].join("\n"),
  };
}
