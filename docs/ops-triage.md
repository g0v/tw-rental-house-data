# 維運分診：日跑紅燈怎麼查

> 建立於 2026-12-19。給兩種讀者共用：GitHub Actions 的 `quality-watch`（紅燈時由 Claude 照這份查）
> 與在本機查的人。全程唯讀；補救動作（重放、重摺、重跑、改 parser）由維護者決定後另外做。

## 告警怎麼到人手上

| 管道 | 什麼時候出現 | 會不會消失 |
|---|---|---|
| Slack 紅燈 | 雲上 `qualitycheck` 有硬失敗時（每次都發） | 會被洗掉 |
| Slack 週摘要 | 每週一綠燈時一則：近 7 天哪幾天紅、一週的量 | — |
| GitHub issue（`quality-red` 標籤） | `quality-watch` 每天 08:10（台北）從 S3 的 manifest 重跑斷言，有硬失敗就開；已有開著的就留言 | 不會，到人關為止 |

綠燈平日不發 Slack——頻道平常安靜，紅燈才顯眼（2026-12 刊登者欄連紅四天的訊息埋在每天的綠燈日報裡，
第四天才被處理）。issue 內文帶每條斷言「連續紅第幾天」。當日 manifest 不存在（日跑沒跑完）也算紅。

`quality-watch` 之外，維護者替任何 issue 貼上 `ops-triage` 標籤，也會觸發同一套分診。

## 分診步驟

以下 `<日>` 是紅燈那天（台北時間）。本機需 `AWS_PROFILE=twrh`；Actions 裡已換好唯讀角色。

1. **重現斷言**，確認紅的是哪幾條、連續第幾天：
   ```bash
   aws s3 sync s3://twrh-w2/manifests/ /tmp/manifests --only-show-errors
   python twrh-dataset/tools/quality_watch.py --date <日> --manifest-dir /tmp/manifests
   ```
2. **日跑有沒有走完**：
   ```bash
   python twrh-dataset/devop/runcheck.py <日>
   ```
   看 stage 時間軸是否到 `quality`／`logs`、queue 是否收斂（`seeds == terminals`）、有無 `!!!`、
   `Traceback`、`CommandError`、`[mem]` 是否逼近 task 記憶體上限。分診用的唯讀角色讀不到 raw 日包，
   摘要裡日包大小顯示 None 是正常的。
3. **依紅的斷言類型往下查**：
   - `manifest 不存在`：日跑斷在該 stage 之前。從 runcheck 的時間軸找最後一個完成的 stage，
     再用 `aws logs filter-log-events --log-group-name /twrh/crawler` 看那個 task 的結尾
     （OOM、被擋、排程沒起來——沒有任何當日 log stream 就是排程沒起）。
   - `*.queue.*`：queue 沒收斂或零種子。看 `queuefinalize` 那幾行與 list／detail 的進度行。
   - `drift.shape`／`drift.values`（站方改版偵測，`manifests/<日>/drift.json`）：訊息直接列出哪些項目
     新出現、消失或大幅移動。`drift.shape` 是原始頁面的變化（例：設備清單的「N陽台」消失、「桌椅」出現），
     代表 591 改了版面或用字；`drift.values` 是解析後的值變了（例：`n_balcony=0` 從三成變成九成八）。
     只有 shape 亮＝站方改了但我們的欄位還沒壞，查那個項目餵給哪個欄位、要不要跟著改；兩個一起亮＝
     欄位已經讀錯，要修 parser 並評估已落地的資料（2026-12-28 陽台事件的處理可參考 `rental/balconyfix.py`）。
     只有 values 亮、而且剛部署過新版套件，先懷疑是我們自己改的。亮燈後約 4 天會自己熄（基準是前 7 天的中位數）。
   - `detail.fill.*`（某欄填充率掉）：最常見的原因是站方改版、parser 的選擇器抓不到。
     從 `manifests/<日>/detail.json` 與前幾天的同一欄比，找出第一個掉的日子；填充率在一天內
     從正常直接掉到接近 0、其他欄不動，幾乎可以確定是版面改動而不是資料變化。
     對照 `git log -- scrapy-tw-rental-house/` 與 `crawler-deploy` 的部署時間，排除「是我們自己改壞的」。
     部署時間用 `gh run list --workflow crawler-deploy.yml` 查；若修正已合併且已部署，紅燈只是 manifest
     還停在修正前（重放不會重算 manifest），結論要寫明「已修、等下一次日跑轉綠」，不要再列成待查。
   - `detail.dist.*`（分佈漂移）、`list.capture.ratio`：先看樣本數與是否連假（週末與連假刊登量偏低），
     再看是否與某次部署同日。
   - `deals.*`：成交列表的版式或頁距變了，看 `[deal]` 進度行。
4. **寫結論**（留言在 issue，一則）：
   - 哪幾條紅、從哪一天開始、連續第幾天
   - 日跑本身是否正常走完
   - 最可能的原因與證據（引用關鍵 log 行或 manifest 欄位，不整段貼）
   - 影響範圍：哪些欄位、從哪天起的資料受影響、公開資料集是否已出貨受影響的月份
   - 建議的補救（例：修 parser → 發版 → 用 `tools/rerun_from_raws.py` 重放受影響的日子 → 重摺 snapshot），
     標明哪些步驟需要維護者授權（發版、S3 寫入、雲上跑 task）
   - 查不出來就寫查了什麼、排除了什麼

## 公開 repo 的留言守則

issue 是公開的。留言不放 proxy／IP／User-Agent／環境變數值／任何憑證，不整段貼 log。

## 設定（一次性）

- AWS：`devop/aws/ci.tf` 的 `twrh-ci-ops-readonly` 角色（OIDC，trust 鎖本 repo 的 master）。
  只讀 `manifests/`、`logs/` 兩個前綴與兩個 log group、看 ECS task 狀態；無寫入、無 run-task。
- GitHub：repo secret `CLAUDE_CODE_OAUTH_TOKEN`（維護者在本機跑 `claude setup-token` 產生，用量計入訂閱）。
  沒設這個 secret 時 `quality-watch` 照常開 issue，只是略過自動分診。
- 雲上 Slack 的綠燈頻率：`TWRH_QUALITY_GREEN_SLACK`＝`weekly`（預設）／`daily`／`never`。

## 還沒做的

- 日跑／sweep／月度出貨的心跳（healthchecks.io）：`quality-watch` 用「當日 manifest 不存在」
  補上了日跑這一條，sweep 與出貨沒有。
- 自動修復（`docs/ai-triage.md` 的 A2）。
