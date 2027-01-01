# 資料查詢 Lambda 的 image。build context＝ask-twrh/；
# build 前先把 csv-aggregator/編碼表 複製到 dataquery/codes/（deploy workflow 會做）。
FROM public.ecr.aws/lambda/python:3.12

COPY dataquery/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

# Lambda 的檔案系統唯讀：讀 S3 用的 extension 在 build 時裝好，執行時只載入、不下載
ENV ASK_TWRH_EXTENSION_DIR=/opt/duckdb_extensions
RUN python -c "import duckdb, os; c = duckdb.connect(config={'extension_directory': os.environ['ASK_TWRH_EXTENSION_DIR']}); c.execute('install httpfs'); c.execute('install aws')"

COPY dataquery/ ${LAMBDA_TASK_ROOT}/dataquery/

CMD ["dataquery.handler.handler"]
