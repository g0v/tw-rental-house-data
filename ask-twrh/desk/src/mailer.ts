/**
 * 通知信：機器人 Gmail 的 SMTP（worker-mailer → smtp.gmail.com:465）。
 * 沒設定 BOT_GMAIL_APP_PASSWORD 時（本機開發）改印在 console。寄信失敗只記錄，不影響案件。
 * 信裡只放狀態與連結，不放報告內容（報告可能含個資，要登入才看得到）。
 */
import { WorkerMailer } from "worker-mailer";
import type { Env } from "./env";
import { CONTACT_EMAIL } from "./terms";

export async function sendMail(env: Env, mail: { to: string; subject: string; text: string }): Promise<boolean> {
  if (!env.BOT_GMAIL_APP_PASSWORD || !env.BOT_GMAIL_ADDRESS) {
    console.log(`[mail:dev] to=${mail.to}\nsubject=${mail.subject}\n${mail.text}\n[/mail:dev]`);
    return true;
  }
  try {
    await WorkerMailer.send(
      {
        host: "smtp.gmail.com", port: 465, secure: true, authType: "plain",
        credentials: { username: env.BOT_GMAIL_ADDRESS, password: env.BOT_GMAIL_APP_PASSWORD },
      },
      {
        from: { name: env.MAIL_FROM_NAME || "問問開租", email: env.BOT_GMAIL_ADDRESS },
        to: mail.to, reply: CONTACT_EMAIL, subject: mail.subject, text: mail.text,
      },
    );
    return true;
  } catch (error) {
    console.error("mail", mail.to, mail.subject, error);
    return false;
  }
}
