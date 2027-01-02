# 問問開租（ask-twrh）

給合作夥伴的租屋資料分析工具。設計見 [docs/ask-twrh-plan.md](../docs/ask-twrh-plan.md)。

## dataquery：資料查詢

DuckDB 唯讀查工作 bucket，對外是 MCP 端點（給分析員 agent 用，不直接對使用者）。

- `dataquery/catalog.py`：資料表定義與說明。預設的表不帶 `vendor_extra`（內含刊登者姓名、電話）；
  排除名單放在 `<root>/ask-twrh/exclusions.csv`（欄位 `kind,value,added_on,note`；
  kind＝`house_id`／`author_key`／`fb_post_id`／`fb_author_id`），所有表都套用。
- `dataquery/engine.py`：查詢引擎與安全邊界（只收單句 SELECT、只讀得到 root、時間與輸出上限）。
- `dataquery/mcp.py`、`handler.py`：MCP（JSON-RPC）與 Lambda 進入點，要帶密鑰。

```bash
cd ask-twrh
python -m venv .venv && .venv/bin/pip install -r dataquery/requirements.txt
.venv/bin/python -m unittest discover -s tests -t .
```

## 分析員（analyst/）

分析員與盲點檢查員跑在 Anthropic 的 Managed Agents 上，設定的唯一來源是 `analyst/`：

- `analyst.md`、`reviewer.md`：兩個角色的指示。`guide.md`：分析守則（兩邊都附）。
- `deploy.py`：把設定推上去。雲上物件用名字認，內容沒變就不動。

```bash
python ask-twrh/analyst/deploy.py show  --data-url <資料查詢網址>   # 不連線，印出會送出的設定
python ask-twrh/analyst/deploy.py plan  --data-url <資料查詢網址>   # 只比對
python ask-twrh/analyst/deploy.py apply --data-url <資料查詢網址>
# 密鑰庫（維護者做；密鑰只走管線，不進參數也不落檔）：
aws ssm get-parameter --name /twrh/ask-twrh-dataquery-token --with-decryption \
  --query Parameter.Value --output text | python ask-twrh/analyst/deploy.py vault --data-url <資料查詢網址>
```

需要 `anthropic` 套件（twrh-dataset 的 venv 有）與 `ANTHROPIC_API_KEY`（環境變數或 repo 根目錄 `.env`）。

資料查詢有兩個入口：網址本身給分析員；`<網址>/review` 給盲點檢查員，沒有貼文原文、`*_full` 與看照片。
兩個入口的查詢都只能讀 `describe` 列出的表，不能用 `read_parquet` 之類直接讀檔（會繞過排除名單）。

