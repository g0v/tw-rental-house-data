'''唯讀查詢引擎。

安全邊界在這裡，不靠提示詞：
- 只接受單一句 SELECT（或 EXPLAIN）；
- view 建好後關掉外部存取、鎖住設定——之後只讀得到 root 底下的檔案，讀不到本機其他檔案、
  環境變數或別的網址，也不能再載入 extension；
- 每次查詢有時間、列數、輸出大小上限。
'''
import datetime
import decimal
import threading
import json
import re
import time
import zoneinfo

import duckdb

from . import catalog

TAIPEI = zoneinfo.ZoneInfo('Asia/Taipei')
ALLOWED_STATEMENTS = {duckdb.StatementType.SELECT, duckdb.StatementType.EXPLAIN}
TABLE_FUNCTIONS = {'unnest', 'range', 'generate_series'}   # 不讀檔、不跑別的 SQL 的
EXPLAIN_RE = re.compile(r'^\s*explain(\s+analyze)?\s+', re.I)
IDENT_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')   # 表名與 CTE 名只收單純的識別字（檔案路徑一定帶 / 或 .）
# 會把資料位置、設定講出來的函數
BLOCKED_FUNCTIONS = {'current_setting', 'getenv', 'current_database', 'current_schemas', 'version', 'pragma_version'}


class QueryError(Exception):
    '''查詢被拒絕或失敗；訊息會原樣回給分析員。'''


def _plain(value, max_cell):
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, datetime.datetime) and value.tzinfo is not None:
        # DuckDB 轉成 Python 物件時用的是行程的時區（Lambda 是 UTC）；對外一律台北時間
        return value.astimezone(TAIPEI).isoformat()
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return [_plain(v, max_cell) for v in value]
    if isinstance(value, dict):
        return {str(k): _plain(v, max_cell) for k, v in value.items()}
    if isinstance(value, (bytes, bytearray)):
        value = value.hex()
    text = str(value)
    if len(text) > max_cell:
        return text[:max_cell] + f'…（截斷，原長 {len(text)}）'
    return text


class Engine:
    def __init__(self, root, codes_dir, *, s3_region=None, max_rows=200, hard_max_rows=2000,
                 timeout=60, max_cell=4000, max_chars=80000, memory_limit='2GB', threads=2,
                 extension_dir=None, scratch_dir=None, profile='analyst'):
        self.root = root.rstrip('/')
        self.profile = profile
        self.codes_dir = codes_dir
        self.s3_region = s3_region
        self.max_rows = max_rows
        self.hard_max_rows = hard_max_rows
        self.timeout = timeout
        self.max_cell = max_cell
        self.max_chars = max_chars
        self.memory_limit = memory_limit
        self.threads = threads
        self.extension_dir = extension_dir
        self.scratch_dir = scratch_dir
        self.con = None
        self.tables = {}      # 表名 → 說明
        self.missing = {}     # 表名 → 為什麼沒有

    @property
    def is_s3(self):
        return self.root.startswith('s3://')

    def open(self):
        config = {'threads': self.threads, 'memory_limit': self.memory_limit}
        if self.extension_dir:      # Lambda：extension 在 image 裡，不下載
            config['extension_directory'] = self.extension_dir
        if self.scratch_dir:        # Lambda 只有 /tmp 可寫（大查詢的暫存）
            config['temp_directory'] = self.scratch_dir
            config['home_directory'] = self.scratch_dir
        con = duckdb.connect(config=config)
        if self.is_s3:
            con.execute('load httpfs')
            con.execute('load aws')
            region = f", region '{self.s3_region}'" if self.s3_region else ''
            con.execute(f'create secret (type s3, provider credential_chain{region})')
        con.execute(f"set allowed_directories = ['{self.root}/']")

        def has(pattern):
            return bool(pattern) and con.execute(
                'select count(*) from glob(?)', [pattern]).fetchone()[0] > 0

        for table, path, zh in catalog.code_files(self.codes_dir):
            con.execute(f"create table {table} as select * from read_csv('{path}', header = true)")
            self.tables[table] = f'編碼表：{zh}（編碼 → 代表的意思）。'

        con.execute('create table _excluded (kind varchar, value varchar)')
        excl = catalog.exclusions_path(self.root)
        # 名單還沒建立＝沒有人要求排除。S3 上對「不含萬用字元的路徑」做 glob 不會檢查檔案在不在，
        # 所以直接讀、只把「檔案不存在」當成空名單；其他讀取錯誤照樣丟出（寧可開不起來也不要漏套名單）。
        try:
            con.execute(f'''insert into _excluded
                select kind, cast(value as varchar)
                  from read_csv('{excl}', header = true, all_varchar = true)''')
        except duckdb.Error as e:
            if not any(mark in str(e) for mark in ('404', 'No files found', 'does not exist')):
                raise

        latest = con.execute(
            'select max(file) from glob(?)',
            [f'{self.root}/latest/{catalog.VENDOR}/daily/*.parquet']).fetchone()[0]
        self.latest_file = latest
        self.opened_at = time.monotonic()
        for name, pattern, sql, doc in catalog.views(self.root, latest, self.profile):
            if sql is None or not has(pattern):
                self.missing[name] = '資料不存在'
                continue
            con.execute(f'create view {name} as {sql}')
            self.tables[name] = doc
        # 這個連線裡真的存在、但不開放查的東西（_excluded、系統目錄、內部 view）。CTE 不准取這些名字——
        # 檢查資料來源時 CTE 名是放行的，而 CTE 只在自己的範圍內有效，範圍外同名的就是真的那一個。
        self.reserved = {row[0].lower() for row in con.execute(
            'select table_name from duckdb_tables() union select view_name from duckdb_views()').fetchall()
        } - {name.lower() for name in self.tables}

        con.execute("set global TimeZone = 'Asia/Taipei'")   # global：每次查詢開的 cursor 都要吃到
        con.execute('set enable_external_access = false')
        con.execute('set lock_configuration = true')
        self.con = con
        return self

    def _check(self, sql):
        try:
            statements = self.con.extract_statements(sql)
        except duckdb.Error as e:
            raise QueryError(f'SQL 解析失敗：{e}') from e
        if len(statements) != 1:
            raise QueryError('一次只能跑一句 SQL。')
        if statements[0].type not in ALLOWED_STATEMENTS:
            raise QueryError('只能跑 SELECT（或 EXPLAIN）。')
        self._check_sources(sql)
        return statements[0]

    def _check_sources(self, sql):
        '''只能查目錄裡的表。

        資料位置本身在允許的目錄裡（view 要讀），所以光靠鎖目錄擋不住
        read_parquet('…/raw.parquet') 或 from '…parquet' 這種直接讀檔——那會繞過排除名單、
        拿到預設表刻意不給的欄位。這裡把查詢解析成語法樹，逐一核對資料來源。
        '''
        body = EXPLAIN_RE.sub('', sql, count=1)
        tree = json.loads(self.lookup('select json_serialize_sql(?)', [body])[0])
        if tree.get('error'):
            raise QueryError(f"這句 SQL 沒辦法檢查資料來源：{tree.get('error_message', '')}")
        ctes = set()

        def collect(node):
            if isinstance(node, dict):
                for entry in (node.get('cte_map') or {}).get('map') or []:
                    key = str(entry.get('key', ''))
                    if not IDENT_RE.match(key) or key.lower() in self.reserved:
                        raise QueryError(f'WITH 的名字不能用 {key[:40]}：請用單純的英數名字，且不要和系統的表同名。')
                    ctes.add(key.lower())
                for value in node.values():
                    collect(value)
            elif isinstance(node, list):
                for value in node:
                    collect(value)

        def check(node):
            if isinstance(node, dict):
                kind = node.get('type')
                if kind == 'SHOW_REF':
                    raise QueryError('不能用 SHOW／DESCRIBE；請用 describe 工具看資料表。')
                if node.get('class') == 'FUNCTION' and str(node.get('function_name', '')).lower() in BLOCKED_FUNCTIONS:
                    raise QueryError(f"不能用 {node.get('function_name')}()。")
                if kind == 'TABLE_FUNCTION':
                    name = str((node.get('function') or {}).get('function_name', '')).lower()
                    if name not in TABLE_FUNCTIONS:
                        raise QueryError(f'不能用 {name}()：只能查 describe 列出的資料表。')
                elif kind == 'BASE_TABLE':
                    name = str(node.get('table_name', ''))
                    if node.get('schema_name') or node.get('catalog_name') or not IDENT_RE.match(name) or (
                            name.lower() not in ctes and name not in self.tables):
                        raise QueryError(f'沒有這張表：{name}（只能查 describe 列出的資料表）。')
                for value in node.values():
                    check(value)
            elif isinstance(node, list):
                for value in node:
                    check(value)

        collect(tree)
        check(tree)

    def run(self, sql, max_rows=None):
        '''回 {columns, rows, row_count, truncated, elapsed_ms}。'''
        self._check(sql)
        limit = min(int(max_rows or self.max_rows), self.hard_max_rows)
        cur = self.con.cursor()
        timed_out = threading.Event()

        def stop():
            timed_out.set()
            cur.interrupt()

        timer = threading.Timer(self.timeout, stop)
        started = time.time()
        timer.start()
        try:
            cur.execute(sql)
            columns = [d[0] for d in cur.description or []]
            fetched = cur.fetchmany(limit + 1)
        except duckdb.Error as e:
            if timed_out.is_set():
                raise QueryError(f'查詢超過 {self.timeout} 秒被中止。請縮小範圍'
                                 '（例如加 snapshot_date 條件、少選幾欄）。') from e
            raise QueryError(self._scrub(str(e))) from e
        finally:
            timer.cancel()
            cur.close()

        truncated = len(fetched) > limit
        rows, size = [], 0
        for row in fetched[:limit]:
            plain = [_plain(v, self.max_cell) for v in row]
            size += sum(len(str(v)) for v in plain)
            if size > self.max_chars:
                truncated = True
                break
            rows.append(plain)
        return {
            'columns': columns,
            'rows': rows,
            'row_count': len(rows),
            'truncated': truncated,
            'elapsed_ms': int((time.time() - started) * 1000),
        }

    def _scrub(self, message):
        '''錯誤訊息不帶資料位置。'''
        return message.replace(self.root, '…')

    def lookup(self, sql, params):
        '''內部用的帶參數查詢（不對分析員開放）；回第一列或 None。'''
        cur = self.con.cursor()
        try:
            return cur.execute(sql, params).fetchone()
        finally:
            cur.close()

    def _newest(self, pattern, depth):
        '''符合 pattern 的檔案裡最新的日期（檔名或倒數第 depth 層目錄名的前 10 個字）。'''
        row = self.lookup(
            "select max(substr(split_part(file, '/', -?), 1, 10)) from glob(?)", [depth, pattern])
        return row[0] if row else None

    def freshness(self):
        '''各資料現在到哪一天（每次現查，不用開機時的快取）。

        總表(D) 是由 D 的定稿快照摺出來的，所以快照最新日期比總表新＝那一天還是暫定的
        （沒有當天白天補抓的刊登、成交沒補齊，隔天凌晨重做）。
        '''
        v = catalog.VENDOR
        snap = self._newest(f'{self.root}/snapshot/{v}/*.parquet', 1)
        final = self._newest(f'{self.root}/latest/{v}/daily/*.parquet', 1)
        bound = self.latest_file.rsplit('/', 1)[-1][:10] if self.latest_file else None
        out = {
            'snapshot': {
                'newest_date': snap,
                'complete_through': final if snap and final and final <= snap else None,
                'provisional_date': snap if snap and (not final or snap > final) else None,
            },
            'houses': {'through': bound},
            'fb_posts': {'newest_pack': self._newest(f'{self.root}/fbrental/posts/*/heat.parquet', 2)},
            'fb_extract': {'newest_pack': self._newest(f'{self.root}/fbrental/extract/*/posts.jsonl', 2)},
            'note': ('snapshot 的 provisional_date 那一天是暫定的：缺當天白天補抓的新刊登，成交也還沒補齊；'
                     '要完整的一天請用 complete_through。houses 只到 through 那一天。'
                     '報告要寫明資料到哪一天。'),
        }
        return out

    def describe(self, table=None):
        '''不給表名＝列出所有表與說明；給表名＝這張表的欄位與型別。'''
        if table is None:
            return {'tables': [{'name': n, 'about': d} for n, d in self.tables.items()],
                    'unavailable': self.missing, 'freshness': self.freshness()}
        if table not in self.tables:
            raise QueryError(f'沒有這張表：{table}')
        cols = self.con.execute(f'describe {table}').fetchall()
        return {'name': table, 'about': self.tables[table],
                'columns': [{'name': c[0], 'type': c[1]} for c in cols]}
