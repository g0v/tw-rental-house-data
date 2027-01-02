# devop/aws — ECS Fargate 部署（docs/aws-deployment-plan.md A2）

> region ✅ 拍板 **us-west-2**（2026-08-28，A3 兩區 probe 全 PASS 後按費用選）。
> state 用 terraform workspace：`oregon`（正式，IAM role 正式名）；`osaka` 為
> A3 探測遺留，destroy 後移除。IAM role 名稱帳號全域，兩區並存要 `-var
> name_suffix=-<region>` 錯開。

## 內容

- `variables.tf` / `main.tf` / `iam.tf` — ECR ×2、ECS cluster、CloudWatch Logs
  （90 天保留）、EFS（IA lifecycle）、crawler/publisher task definitions
  （1 vCPU / 2 GB ARM64）、EventBridge Scheduler（預設關閉，A4 才開）。
- `policies/migrate-dev-profile.json` — 開發機遷移用 IAM user 的最小權限
  policy（人工建 user 時貼上；**不含任何刪除／停機權限**，破壞性操作永遠人工）。

## 用法

```bash
cd twrh-dataset/devop/aws
terraform init
terraform plan  -var region=ap-northeast-3   # 或 us-west-2
terraform apply -var region=ap-northeast-3
```

Apply 後仍需人工做的事：

1. SSM SecureString 填值（terraform 只建佔位）：
   `/twrh/slack-webhook`、`/twrh/sentry-dsn`、`/twrh/github-deploy-key`
   （S6 起無 DB：RDS、`/twrh/db-password` 皆已移除）。
2. Push image：`docker build --target crawler -t <ecr>/twrh-crawler .`（repo 根目錄
   Dockerfile；正式由 GitHub Actions 做，A6）。
3. 排程已預設開啟（A4 上線 2026-08-29；時間等 per-env 參數見 terraform.tfvars，
   不入版控）；要暫停用 `terraform apply -var enable_schedule=false`。

## 一次性指令與 D5／D6 切換 runbook（2026-09-05）

`run-cloud.sh <command...>`：用 crawler image 起一個 task 跑任意指令、等收工、印 log
（一次只起一個；要爬站的指令先 `-var enable_sweep_schedule=false` 暫停 sweep）。

| 步 | 指令 | 綠的判準 |
|---|---|---|
| 對帳補強（D5 前） | `run-cloud.sh poetry run python django/manage.py rawpack --reconcile-only --full --date 2026-09-04`（9/5 同） | `reconcile OK (full)`，mismatch 0；superseded＝之後重爬過、屬正常 |
| flow 雲上驗（D6a 前） | 日跑收工後 `run-cloud.sh poetry run python flow.py run --date <今天> --from rawpack` | `=== flow done`；manifest／日包重出、qualitycheck 綠 |
| D5 停寫＋D6a 切 flow | tfvars：`raw_db_write = "0"`、`crawler_command = ["poetry","run","python","flow.py","run"]` → `terraform apply` | 次日 02:10 `runcheck` 五項綠、rawpack 流程內成功（此時失敗＝硬紅） |
| D5 清空 | 綠後、避開爬蟲時段：`run-cloud.sh ./devop/rawcutover.sh`（dry-run）→ `--commit` | 包上 `raw/591/<YYYY-MM>*.tar.zst`，`house_etc` raw 欄位全 NULL；空間回收另 `VACUUM (FULL) house_etc`（可不做） |
| Phase 4 4a／4b 上線（9/9） | image 先出（model 已無 raw 欄）→ `rds-door.sh` 開門 `manage.py migrate`（0014 drop raw 欄、0006 drop stats）→ 關門；`terraform apply`（S3 policy 加 `list/*`、`parsed/*`、task def 加 `TWRH_ARTIFACT_DIR`、拿掉 `raw_db_write`）——apply 前 artifactpack 上傳會失敗但只 advisory、分區檔留在 EFS，apply 後補 `run-cloud.sh poetry run python django/manage.py artifactpack --tree list --reupload --date <日>`（parsed 同；只上傳 S3 缺的 key） | runcheck 看到 `=== list 591 <日> sweep-HHMM: … rows` 與 `uploaded s3://…/list/…`；隔日 `seedcheck: AGREE` |
| 1 日 export 補跑 | export 排在 latest 之後、爬取之前（2026-10-01 起）：flow 在爬取或之後的 stage 紅，月包已出、不需補。若 log 有 `!!! export skipped`（snapshotfinal 沒成功、1 日拒拿 provisional 出貨）：先 `run-cloud.sh poetry run python -m twrhctl snapshotfold --only final`（同樣要 1 日當天或帶 TWRH_TARGET_DATE），再跑下面那行。若 export 本身紅：`run-cloud.sh poetry run python -m twrhctl export -p`（S6 起走 twrhctl；task 的 TWRH_TARGET_DATE 未設時取真實當天，須在 1 日當天跑；否則加 `env TWRH_TARGET_DATE=YYYY-MM-01`）——**不要**用 `flow.py run --from export`，`--from export` 會重跑後面全部 stage（含 seed／detail 全量）；只補月包用上面那行。log 有 `!!! export：臉書列併不進去`（1.1 起，exit 4、已發 Slack、日跑照常）：修好臉書那一段後同樣重跑 `export -p`；要先出 591 的列就加 `--no-fb` | 07:00 publisher 前 `datas/` 有 `[YYYYMM][CSV][Raw]` zip |
| 回退 | tfvars 翻回 `raw_db_write = "1"` → apply（D6b 後 orchestrate.sh 已刪，排程只能指 flow；flow 出問題用 `--from` 續跑或 run-cloud 跑單一 manage 指令） | image 不需重出 |
| S5 RDS destroy（2026-09-25） | 已完成。RDS、subnet group、SG 已刪，最後 snapshot＝`twrh-final`（120 GiB）；housekeep 排程關（`enable_housekeep_schedule`）；本機 tfvars `enable_rds = false`；`rds-door.sh` 已退役。task def 仍帶 `TWRH_DB_NAME`／`TWRH_DB_USER`、`TWRH_DB_HOST` 為空（＝連不上，S5 前置驗過），S6 去 Django 時一起拿掉。`twrh-agent` 的 `rds-provision` 刻意無 `rds:Delete*`：destroy 當下臨時加 `DeleteDBInstance`／`CreateDBSnapshot`／`DeleteDBSubnetGroup`（IAM 生效約 1 分鐘），完成即還原 | 隔日早驗收 flow 全綠、task 無 DB 連線錯誤 |

## 臉書租屋日包（fb_daily.tf，2026-12-27）

排程 `twrh-fb-daily` 每天 09:30、14:30 起一個 `twrh-fb` task 跑 `twrhctl fbdaily`：收件、抽取、結果上
`fbrental/extract/<包名>/`。log 在 `/twrh/crawler` 的 `fb/` 串流。綠燈不出聲；包驗證不過、抽取失敗、
過中午包還沒到或還沒抽完才發 Slack。

- 模型 API 金鑰在 SSM `/twrh/anthropic-api-key`，人工填，只注入這個 task。
- 批次狀態與跨日快取在 EFS `/data/artifacts/fbrental/`；task 被中斷，下一次同指令接著做、不重送。
- 手動補跑：`aws ecs run-task --task-definition twrh-fb …`（網路設定同排程），或本機 `twrhctl fbextract --date …`。
  自動流程只補最近 3 包，更早的不會自己花錢。
- 一包要送的文字超過 `TWRH_FB_MAX_TEXTS`（預設 8000，平常不到 2000）整包不送並示警。

## 問問開租的資料查詢（ask_twrh.tf，2027-01）

`docs/ask-twrh-plan.md` 的第一塊：Lambda（`twrh-ask-dataquery`）內嵌 DuckDB，唯讀查工作 bucket，
對外是帶密鑰的 MCP 端點。程式在 repo 根目錄的 `ask-twrh/`。

首次上線（Lambda 要 image 先在 ECR 才建得起來，所以分兩次 apply）：

1. `terraform apply`：建 ECR repo、role、SSM 佔位、CI 權限。
2. 合併到 master 後 `ask-twrh-deploy` workflow 推 image（或手動重跑該 workflow）。
3. 維護者填密鑰：`aws ssm put-parameter --name /twrh/ask-twrh-dataquery-token --type SecureString --overwrite --value <隨機字串>`。
   還是 `CHANGEME` 時端點一律回 401。
4. `terraform apply -var enable_ask_twrh_lambda=true`，輸出 `ask_dataquery_url`。
   跑 terraform 的身分要有這個函式的 Lambda 權限：`twrh-agent` 的內嵌政策 `ask-dataquery-lambda`
   （`lambda:*`，只限 `twrh-ask-dataquery` 這一個函式；2027-01-02 手動加的，不在 terraform 裡。剛加完要等幾分鐘才生效）。
   之後日常 apply 都要帶這個 var（或寫進 `terraform.tfvars`），不然會把 Lambda 砍掉。
5. 公開網址要兩條放行，第一條建網址時自動帶上，第二條不在 terraform 裡（要 AWS provider 6）：`AWS_PROFILE=twrh poetry run python devop/aws/ask-twrh-url-permission.py`。
   沒跑這一步，網址一律回 403（還沒進到程式）。函式重建後要重跑。

排除名單（當事人要求刪除）：`s3://twrh-w2/ask-twrh/exclusions.csv`，欄位 `kind,value,added_on,note`，
改完後 Lambda 要等下一次冷啟動才讀到新名單（更新程式碼或改環境變數可強制）。

## 刻意不做（見 aws-deployment-plan「刻意避開的費用陷阱」）

NAT Gateway（task 用 public subnet 直接出網）、常駐 EC2、K8s、Multi-AZ RDS。
