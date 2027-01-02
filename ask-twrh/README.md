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
