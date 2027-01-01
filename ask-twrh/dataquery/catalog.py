'''資料表目錄：每張表＝一個 DuckDB view，定義在這裡，說明文字也在這裡（給分析員看）。

root 是工作 bucket（s3://…）或它在本機的鏡像目錄，兩邊路徑結構相同。
預設的表不帶 vendor_extra（刊登者姓名、電話在裡面）；要用時查 *_full。
排除名單（當事人要求刪除）在 <root>/ask-twrh/exclusions.csv，所有表都套用。
'''
import os

VENDOR = '591'
EXCLUSIONS_KEY = 'ask-twrh/exclusions.csv'
DATE_RE = r'(\d{4}-\d\d-\d\d)'

# 編碼表檔名 → 表名（檔案在 csv-aggregator/編碼表/，與公開包附的相同）
CODE_TABLES = {
    '縣市': 'code_city',
    '鄉鎮市區': 'code_district',
    '物件類型': 'code_property_type',
    '建物類型': 'code_building_type',
    '交易狀態': 'code_deal_status',
    '刊登者類型': 'code_contact',
    '性別限制': 'code_gender_restriction',
    '押金類型': 'code_deposit_type',
}

_NOT_EXCLUDED_591 = '''
  where vendor_house_id not in (select value from _excluded where kind = 'house_id')
    and (author_key is null
         or author_key not in (select value from _excluded where kind = 'author_key'))'''


def _snapshot_sql(root, full):
    drop = 'filename' if full else 'vendor_extra, filename'
    return f'''select * exclude ({drop}),
       regexp_extract(filename, '{DATE_RE}\\.parquet$', 1) as snapshot_date
  from read_parquet('{root}/snapshot/{VENDOR}/*.parquet', union_by_name = true, filename = true)
{_NOT_EXCLUDED_591}'''


def views(root, latest_file):
    '''[(表名, glob 或檔案——用來判斷資料在不在, SQL, 說明)]。'''
    return [
        ('snapshot', f'{root}/snapshot/{VENDOR}/*.parquet', _snapshot_sql(root, False),
         '591 每日快照：每天每戶一列（snapshot_date＝哪一天）。只含當天在架（deal_status=0）或當天有事件'
         '（關閉、成交）的物件；關閉後隔天就不再出現。跨日分析一定要帶 snapshot_date 條件，'
         '否則同一戶會算很多次。關閉／成交當天那列保留最後已知的租金與格局。不含 vendor_extra。'),
        ('snapshot_full', f'{root}/snapshot/{VENDOR}/*.parquet', _snapshot_sql(root, True),
         '同 snapshot，多一欄 vendor_extra（591 物件頁解析出來的整份原始內容，JSON 字串，很長；'
         '內含刊登者姓名與電話）。只有需要標題、說明全文或原始欄位時才用，而且要先用條件縮小列數。'),
        ('houses', latest_file,
         f"select * from read_parquet('{latest_file}')\n{_NOT_EXCLUDED_591}" if latest_file else None,
         '591 總表：每戶一列＝這戶最後已知的狀態，含已關閉與已成交的物件（2026-09 起看過的全部）。'
         '「date」是最後一次有觀測的日期，first_seen_at／last_seen_at 是首次與最後一次出現在列表的時間。'
         '算「曾經刊登過的物件」用這張，不要拿 snapshot 去重。'),
        ('deal_events', f'{root}/deals/{VENDOR}/*/*.parquet',
         f'''select * from read_parquet('{root}/deals/{VENDOR}/*/*.parquet', union_by_name = true)
  where vendor_house_id not in (select value from _excluded where kind = 'house_id')''',
         '591「已成交」列表的逐次觀測：同一戶會被多天、多輪重複看到（date＝觀測日，run＝哪一輪），'
         '要先依 vendor_house_id 去重。deal_time 是 591 標的成交日，n_day_deal 是 591 寫的「N 天成交」。'),
        ('fb_extract', f'{root}/fbrental/extract/*/posts.jsonl',
         f'''select * exclude (filename),
       regexp_extract(filename, 'extract/{DATE_RE}[^/]*/posts\\.jsonl$', 1) as pack_date
  from read_json('{root}/fbrental/extract/*/posts.jsonl', format = 'newline_delimited',
                 union_by_name = true, filename = true)
  where post_id not in (select value from _excluded where kind = 'fb_post_id')''',
         '臉書租屋社團貼文的抽取結果（2026-12-19 起；語言模型從貼文原文抽的結構化欄位）。'
         '每個日包每則貼文一列（pack_date＝日包日期），同一則貼文會出現在多天的包裡，要依 post_id 去重。'
         'units 是這則貼文裡的房間清單（一文多間），用 unnest(units) 展開。'
         '臉書與 591 不是同一群刊登者，兩邊的數字不能直接相加或當成同一個母體。'),
    ]


def exclusions_path(root):
    return f'{root}/{EXCLUSIONS_KEY}'


def code_files(codes_dir):
    '''[(表名, 路徑)]；檔案不在就略過。'''
    found = []
    for zh, table in CODE_TABLES.items():
        path = os.path.join(codes_dir, f'編碼表.{zh}.csv')
        if os.path.exists(path):
            found.append((table, path, zh))
    return found
