'''測試用的假資料：在暫存目錄裡造一份與工作 bucket 同結構的小鏡像。'''
import json
import os

import duckdb

SNAPSHOT_COLS = '''vendor_house_id, date, top_region, sub_region, deal_status, monthly_price,
                   property_type, author_key, vendor_extra'''


def build(root):
    con = duckdb.connect()

    def write(path, sql):
        full = os.path.join(root, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        con.execute(f"copy ({sql}) to '{full}' (format parquet)")

    # 同一間房的鍵要用到的欄位：h2 沒有座標（沒有鍵）
    hardware = """1 as building_type, 3 as floor, 5 as total_floor, 10.25 as floor_ping, 'a1b2' as apt_feature_code,
                  case when vendor_house_id = 'h2' then null else 25.03311 end as rough_lat, 121.56541 as rough_lng"""
    rows_day1 = '''
        select *, @HW@ from (values
            ('h1', '2026-12-30', 17, 1, 0, 20000, 0, 'a1', '{"title":"近捷運","phone":"0900000001"}'),
            ('h2', '2026-12-30', 17, 2, 0, 9000, 2, 'a2', '{"title":"雅房"}'),
            ('h3', '2026-12-30', 16, 5, 1, 15000, 1, 'a3', '{"title":"已關閉"}'),
            ('h4', '2026-12-30', 16, 5, 0, 30000, 0, 'gone', '{"title":"要求刪除的刊登者"}')
        ) t(vendor_house_id, date, top_region, sub_region, deal_status, monthly_price,
            property_type, author_key, vendor_extra)'''
    # 第二天多一欄（schema 演進）、h3 已不在、h5 新上架
    rows_day2 = '''
        select *, @HW@, 1 as n_price_changes from (values
            ('h1', '2026-12-31', 17, 1, 0, 21000, 0, 'a1', '{"title":"近捷運","phone":"0900000001"}'),
            ('h2', '2026-12-31', 17, 2, 2, 9000, 2, 'a2', '{"title":"雅房"}'),
            ('h4', '2026-12-31', 16, 5, 0, 30000, 0, 'gone', '{"title":"要求刪除的刊登者"}'),
            ('h5', '2026-12-31', 16, 6, 0, 12000, 1, 'a3', '{"title":"要求刪除的物件"}')
        ) t(vendor_house_id, date, top_region, sub_region, deal_status, monthly_price,
            property_type, author_key, vendor_extra)'''
    rows_day1 = rows_day1.replace('@HW@', hardware)
    rows_day2 = rows_day2.replace('@HW@', hardware)
    write('snapshot/591/2026-12-30.parquet', rows_day1)
    write('snapshot/591/2026-12-31.parquet', rows_day2)
    imgs = '''case vendor_house_id
        when 'h1' then '["https://img1.591.com.tw/house/a.jpg!1000x.water2.jpg",
                         "https://evil.example.com/x.jpg", "http://img1.591.com.tw/plain-http.jpg",
                         "https://img2.591.com.tw/house/b.jpg"]'
        when 'h2' then '[]' end as imgs, 8 as n_imgs'''
    latest = f'''select * exclude (vendor_extra), {imgs} from ({rows_day2})
                 union all by name
                 select * exclude (vendor_extra), {imgs} from ({rows_day1}) where vendor_house_id = 'h3' '''
    write('latest/591/daily/2026-12-30.parquet', 'select 1 as stale')
    write('latest/591/daily/2026-12-31.parquet', latest)
    write('deals/591/2026-12-31/run.parquet', '''
        select * from (values ('h2', '2026-12-31', 'run', 3), ('h5', '2026-12-31', 'run', 1))
        t(vendor_house_id, date, run, n_day_deal)''')

    fb = os.path.join(root, 'fbrental/extract/2026-12-31')
    os.makedirs(fb)
    with open(os.path.join(fb, 'posts.jsonl'), 'w', encoding='utf-8') as f:
        for post in [
            {'post_id': 'p1', 'region_city': '台北市', 'units': [{'rent': 12000}, {'rent': 13000}]},
            {'post_id': 'p2', 'region_city': '新北市', 'units': [{'rent': 8000}]},
            {'post_id': 'p3', 'region_city': '台中市', 'units': []},
        ]:
            f.write(json.dumps(post, ensure_ascii=False) + '\n')

    write('fbrental/posts/2026-12-31/raw.parquet', '''
        select * from (values
            ('p1', 'u1', '王小明', '近捷運套房 12000 電話 0900000002', '2026-12-31'),
            ('p2', 'u1', '王小明', '雅房 8000', '2026-12-31'),
            ('p3', 'u2', '李小華', '要求刪除的貼文', '2026-12-31'),
            ('p4', 'u9', '要求刪除的人', '整層 30000', '2026-12-31')
        ) t(post_id, author_id, author_name, text, pack)''')
    write('fbrental/posts/2026-12-31/heat.parquet', '''
        select * from (values ('p1', 'initial', 'open'), ('p3', 'initial', 'closed'))
        t(post_id, snapshot_kind, status)''')

    os.makedirs(os.path.join(root, 'ask-twrh'))
    with open(os.path.join(root, 'ask-twrh/exclusions.csv'), 'w', encoding='utf-8') as f:
        f.write('kind,value,added_on,note\nhouse_id,h5,2027-01-02,\nauthor_key,gone,2027-01-02,\n'
                'fb_post_id,p3,2027-01-02,\nfb_author_id,u9,2027-01-02,\n')

    codes = os.path.join(root, '_codes')
    os.makedirs(codes)
    with open(os.path.join(codes, '編碼表.縣市.csv'), 'w', encoding='utf-8') as f:
        f.write('編碼,代表,發行日期\n16,新北市,2018/05/31\n17,台北市,2018/05/31\n')
    return codes
