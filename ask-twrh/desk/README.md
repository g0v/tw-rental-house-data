# 提問窗口（ask-twrh.ddio.io）

問問開租三個零件裡面向使用者的那一個（設計見 `docs/ask-twrh-plan.md`）。一個 Cloudflare Worker：

- `/mcp`：給合作夥伴的 AI 助理用的工具——`ask` 提問（預設探索，可指定定稿）、`status` 查進度與探索的回答、
  `reply` 繼續問或回答反問、`finalize` 把探索結果定稿成報告、`cancel` 中止、`list_cases`、`report` 取報告。
  要先用 Google 帳號登入，且 email 在放行名單內。
- 網頁：合作約定（`/terms` 公開）、登入後看自己的案件與報告、管理頁（`/admin`：放行名單、所有案件、花費匯出）。
  提問與追問只走 MCP，網頁唯讀。
- 每分鐘把還在跑的案件同步回帳本：進度、花費、產出檔、完整對話紀錄（存 R2，永久保存）。

## 程式

| 檔案 | 內容 |
|---|---|
| `src/index.ts` | 進入點：OAuth 保護 `/mcp`，其餘交給網頁；排程同步 |
| `src/web.tsx` | 授權與登入流程、各頁面、管理頁 |
| `src/mcp.ts` | MCP 工具 |
| `src/analyst.ts` | 和分析員（Anthropic Managed Agents）往來 |
| `src/ledger.ts` | 帳本（D1）與權限判斷 |
| `src/direct.ts` | 直接查詢：呼叫資料查詢、筆數與次數上限、紀錄 |
| `src/report.ts` | 狀態判讀、報告的連結過濾（安全邊界，改動要跑測試） |
| `src/mailer.ts`、`src/mailtext.ts` | 通知信：案件停下來（完成、等你回答⋯⋯）寄給提問人；帳號開通寄給本人 |
| `src/terms.ts` | 合作約定全文與版本；改內容要改版本，所有人下次使用前重新同意 |
| `schema.sql` | D1 資料表 |

## 探索與定稿

一個案件分很多輪。**探索**一到三分鐘回一個未經檢查的快答；**定稿**走完整檢查與盲點審查、寫報告。
每一輪是一場新的分析員對話，只帶一份分析員自己維護的「案件筆記」過去（定稿另外帶前幾輪的查詢紀錄），
所以 context 不隨案件變長、停下來等人也不用重付整段 context。例外：分析員反問時，回答送回同一場對話。
通知信只在定稿那一輪停下來時寄。

## 直接查詢

`data_guide`／`data_tables`／`data_query`：合作夥伴的 AI 自己組 SQL，不經過分析員、不花模型的錢（`src/direct.ts`）。

- **個資不能從這條路出去**：寫死走資料查詢的 `/review` 入口——沒有標題、說明、貼文原文、姓名、電話，也沒有 `*_full` 表。
- 每次最多 `SQL_MAX_ROWS` 列、每人每分鐘 `SQL_PER_MINUTE` 次、每 24 小時 `SQL_PER_DAY` 次；每次查詢的 SQL 原文記在 `query_log`。
- `data_guide` 的內容取自 `ask-twrh/analyst/guide.md` 的前三節（打包時包進來），不另外維護。
- 只收單句 SELECT、唯讀、執行時間上限，由 `ask-twrh/dataquery/engine.py` 把關。

## 規則

- 權限每次從帳本查：名單外、停用、沒同意現行約定的人，工具與網頁都用不了。`ADMIN_EMAILS` 裡的帳號永遠是管理員。
- 合作夥伴只看得到自己的案件；別人的案件和不存在的案件回一樣的「找不到」。
- 每個案件花費上限 `CASE_BUDGET_USD`（含所有輪次）、每人同時 `MAX_RUNNING_PER_USER` 題、看照片 `MAX_PHOTO_CALLS` 次工具呼叫。
- 報告送出前過濾：外部圖片一律拿掉，連結只留自己的網域、591、臉書、GitHub。
- 產出檔只以圖片或純文字送出，不會被瀏覽器當網頁執行。

## 開發

Node 24。

```bash
npm install
npm run check    # 型別檢查
npm test         # 連結過濾、狀態判讀、cookie、權限
cp .dev.vars.example .dev.vars            # 填入本機用的值
npx wrangler d1 execute ask-twrh --local --file schema.sql
npx wrangler dev
```

## 部署（第一次）

1. 建資源：`npx wrangler kv namespace create OAUTH_KV`、`npx wrangler d1 create ask-twrh`、
   `npx wrangler r2 bucket create ask-twrh`，把 id 填進 `wrangler.jsonc`；
   分析員的三個 id（`ask-twrh/analyst/.deployed.json`）也填進去。
2. `npx wrangler d1 execute ask-twrh --remote --file schema.sql`
3. 密鑰各跑一次 `npx wrangler secret put <名稱>`：`GOOGLE_CLIENT_ID`、`GOOGLE_CLIENT_SECRET`、
   `ANTHROPIC_API_KEY`、`SESSION_SECRET`（隨機長字串，例如 `openssl rand -hex 32`）、
   `BOT_GMAIL_ADDRESS`、`BOT_GMAIL_APP_PASSWORD`（寄通知信的機器人 Gmail；沒設就不寄，只印在 log）、
   `DATA_URL`、`DATAQUERY_TOKEN`（資料查詢的網址與通行碼；沒設就不開放直接查詢）。
4. `npx wrangler deploy`（網域 `ask-twrh.ddio.io` 由設定檔綁定）。

## 還沒做

- 案件花到上限後，窗口不會自動開新案件，會請使用者用 `ask` 重開。
