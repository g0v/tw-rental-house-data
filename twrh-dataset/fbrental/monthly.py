'''一個月的臉書日包與抽取結果 → preview.rows() 要的三樣東西（raws、posts、heat）。

月份以日包日期算：貼文屬於它第一次出現的那一包所在的月份。同一天有重出的包（.rN）取最新一版。
來源有兩種，介面相同：DirSource（本機目錄，S3 同名前綴 sync 回來的樣子）、S3Source（bucket）。'''
import json
import os
import tempfile

from fbrental import pack, store

EXTRACT_PREFIX = 'fbrental/extract/'


def pick_archives(names, month):
    '''檔名清單 → [(日期, 包名)]，只留 month（YYYYMM）的包、每天取最新一版，依日期排序。
    包名＝檔名去掉 .zip，也是抽取結果的目錄名。'''
    prefix = '{}-{}-'.format(month[:4], month[4:])
    best = {}
    for name in names:
        parsed = pack.parse_name('fb-rental-' + name)
        if not parsed or not parsed[0].startswith(prefix):
            continue
        date, revision = parsed
        if revision >= best.get(date, (0, None))[0]:
            best[date] = (revision, name[:-4])
    return [(date, best[date][1]) for date in sorted(best)]


class DirSource:
    def __init__(self, packs_dir, extract_dir):
        self.packs_dir = packs_dir
        self.extract_dir = extract_dir

    def archives(self, month):
        return pick_archives(os.listdir(self.packs_dir), month)

    def pack_path(self, name, _tmp):
        return os.path.join(self.packs_dir, name + '.zip')

    def posts_path(self, name, _tmp):
        path = os.path.join(self.extract_dir, name, 'posts.jsonl')
        return path if os.path.exists(path) else None


class S3Source:
    def __init__(self, bucket, client=None):
        self.bucket = bucket
        if client is None:
            import boto3
            client = boto3.client('s3')
        self.s3 = client

    def archives(self, month):
        return pick_archives(store.list_keys(self.s3, self.bucket, store.RAW_PREFIX), month)

    def pack_path(self, name, tmp):
        path = os.path.join(tmp, name + '.zip')
        self.s3.download_file(self.bucket, store.RAW_PREFIX + name + '.zip', path)
        return path

    def posts_path(self, name, tmp):
        # 抽取做完的記號是 summary.json（最後才上傳）；posts.jsonl 在、它不在＝還沒做完
        if not store.exists(self.s3, self.bucket, '{}{}/summary.json'.format(EXTRACT_PREFIX, name)):
            return None
        path = os.path.join(tmp, name + '.posts.jsonl')
        self.s3.download_file(self.bucket, '{}{}/posts.jsonl'.format(EXTRACT_PREFIX, name), path)
        return path


def load(source, month, date_from=None):
    '''回 (raws, posts, heat, info)。info：{'dates': 有收的日期, 'not_extracted': 有包但還沒有抽取結果的日期}。
    還沒抽取的那幾天整天不收（連 raw 都不收：沒有欄位的貼文出不了列）。'''
    raws, posts, heat = {}, [], {}
    info = {'dates': [], 'not_extracted': []}
    with tempfile.TemporaryDirectory() as tmp:
        for date, name in source.archives(month):
            if date_from and date < date_from:
                continue
            posts_path = source.posts_path(name, tmp)
            if posts_path is None:
                info['not_extracted'].append(date)
                continue
            day = pack.Pack(source.pack_path(name, tmp))
            for row in day.raw_rows():
                raws.setdefault(row['post_id'], row)
            for row in day.heat_rows():
                first, last, closed = heat.get(row['post_id']) or (row['snapshot_at'], row['snapshot_at'], False)
                heat[row['post_id']] = (min(first, row['snapshot_at']), max(last, row['snapshot_at']),
                                        closed or row.get('status') == 'closed')
            with open(posts_path, encoding='utf-8') as f:
                posts.extend(json.loads(line) for line in f if line.strip())
            info['dates'].append(date)
    return raws, posts, heat, info
