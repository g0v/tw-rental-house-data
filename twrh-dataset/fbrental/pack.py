'''每日資料包（zip）的讀取與驗證。純函數：不碰 S3、不碰模型。

收件只認通過 validate 的包——上游是另一個代理人，格式會漂；不合格的包留在 incoming/ 不歸檔。'''
import hashlib
import json
import re
import zipfile

SCHEMA_VERSION = 2
NAME_RE = re.compile(r'^fb-rental-(\d{4}-\d{2}-\d{2})(?:\.r(\d+))?\.zip$')
RAW_REQUIRED = ('post_id', 'group_id', 'group_name', 'posted_at', 'permalink', 'author_id', 'text')


def parse_name(name):
    '''檔名 → (pack_date, revision)；不合規回 None。重出的包檔名帶 .rN（N>=2）。'''
    m = NAME_RE.match(name)
    if not m:
        return None
    revision = int(m.group(2)) if m.group(2) else 1
    if m.group(2) and revision < 2:
        return None
    return m.group(1), revision


def archive_name(pack_date, revision):
    return '{}.zip'.format(pack_date) if revision == 1 else '{}.r{}.zip'.format(pack_date, revision)


class Pack:
    def __init__(self, path):
        self.path = path
        self._zip = zipfile.ZipFile(path)
        self.names = set(self._zip.namelist())
        self.manifest = json.loads(self._zip.read('manifest.json')) if 'manifest.json' in self.names else None

    def read(self, name):
        return self._zip.read(name)

    def rows(self, name):
        for line in self._zip.read(name).decode('utf-8').splitlines():
            if line.strip():
                yield json.loads(line)

    def raw_rows(self):
        return self.rows('fb-rental-raw/{}.jsonl'.format(self.manifest['pack_date']))

    def heat_rows(self):
        name = 'fb-rental-heat/{}.jsonl'.format(self.manifest['pack_date'])
        return self.rows(name) if name in self.names else iter(())


def validate(path, expect_date=None, expect_revision=None, known_post_ids=()):
    '''回 (report, errors)。errors 為空＝可以歸檔。

    known_post_ids：先前各包已收過的 post_id；同一則貼文不該出現在兩包的 raw。'''
    errors = []
    report = {}
    try:
        pack = Pack(path)
    except zipfile.BadZipFile:
        return report, ['不是合法的 zip']
    manifest = pack.manifest
    if manifest is None:
        return report, ['缺 manifest.json']
    date = manifest.get('pack_date')
    report.update(pack_date=date, revision=manifest.get('revision'),
                  schema_version=manifest.get('schema_version'))
    if manifest.get('schema_version') != SCHEMA_VERSION:
        errors.append('schema_version={!r}，預期 {}'.format(manifest.get('schema_version'), SCHEMA_VERSION))
    if expect_date and date != expect_date:
        errors.append('manifest pack_date={!r} 與檔名 {} 不符'.format(date, expect_date))
    if expect_revision and manifest.get('revision') != expect_revision:
        errors.append('manifest revision={!r} 與檔名 r{} 不符'.format(manifest.get('revision'), expect_revision))
    if errors:
        return report, errors

    raw_name = 'fb-rental-raw/{}.jsonl'.format(date)
    listed = {f.get('path'): f for f in manifest.get('files') or []}
    if raw_name not in listed:
        errors.append('manifest.files 沒有 {}'.format(raw_name))
    for name, meta in listed.items():
        if name not in pack.names:
            errors.append('manifest 列了 {} 但 zip 裡沒有'.format(name))
            continue
        data = pack.read(name)
        if hashlib.sha256(data).hexdigest() != meta.get('sha256'):
            errors.append('{} sha256 與 manifest 不符'.format(name))
        n = sum(1 for line in data.decode('utf-8').splitlines() if line.strip())
        if n != meta.get('rows'):
            errors.append('{} 列數 {} 與 manifest 的 {} 不符'.format(name, n, meta.get('rows')))
    if errors:
        return report, errors

    seen = set()
    no_text = 0
    for i, row in enumerate(pack.raw_rows()):
        missing = [k for k in RAW_REQUIRED if k not in row]
        if missing:
            errors.append('raw 第 {} 列缺欄位 {}'.format(i + 1, missing))
            break
        pid = str(row['post_id'])
        if pid in seen:
            errors.append('raw 的 post_id 重複: {}'.format(pid))
            break
        seen.add(pid)
        if not (row['text'] or '').strip():
            no_text += 1
    overlap = seen & set(known_post_ids)
    if overlap:
        errors.append('{} 則 post_id 已在先前的包出現過（例 {}）'.format(len(overlap), sorted(overlap)[0]))
    report.update(raw_rows=len(seen), raw_no_text=no_text,
                  groups=len(manifest.get('groups') or []),
                  late_posts=(manifest.get('late_posts') or {}).get('count'))
    return report, errors
