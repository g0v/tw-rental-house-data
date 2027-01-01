'''貼文文字 → 結構化欄位（語言模型抽取）。

省錢的三件事，量測過才留下來：
- 同一段文字只抽一次：跨社團重貼（同日約三成）共用一筆結果。
- 跨日快取：隔天重貼的同一段文字（約三成）直接沿用。命中條件＝社團組合相同，或當初的地區是
  文中「明寫」的（不靠社團名推定）；提示詞或抽取強度變了就是另一個快取檔。
- Message Batches API：半價、非即時，一批送完等結果；缺漏的再送一輪，最多三輪。

兩道保險（雲上無人看著跑）：要送的相異文字超過 max_texts 就整包不送（平常一天不到兩千；擋的是
上游出包或格式漂移造成的帳單）；等批次超過 wait_seconds 丟 Pending，下次同指令續跑。

續跑：每輪批次的 id 記在 state 檔，中斷後重跑不重送。state 記了當時的快取命中集合，
命中集合變了就拒絕續跑（否則批次裡的序號會對到別的貼文）。

刊出後被改過的貼文（heat 的 text_if_changed，2026-12-27 包起）和當天新貼文一起抽，輸出列帶
edited=true；它們的 post_id 屬於先前的包，下游以最後一次抽取為準。

臉書在刊登者把物件標成不再提供時，會在標題前加「（無法提供）」。這幾個字不是貼文內容：抽取前
拿掉（否則同一段文字會被當成新文字再抽一次），並記在輸出列的 listing_unavailable。'''
import hashlib
import json
import os
import re
import time

from fbrental import cost, schema

MODEL = 'claude-haiku-5-5'
DEFAULT_EFFORT = 'medium'
PROMPT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'prompts', 'extract_v10.md')
POSTS_PER_REQUEST = 10
MAX_ROUNDS = 3
POLL_SECONDS = 30
DEFAULT_MAX_TEXTS = 8000


class Pending(Exception):
    '''批次還沒跑完就到等待上限；已送出的批次記在 state，下次續跑不重送。'''


def text_key(text):
    return hashlib.sha1(text.encode('utf-8')).hexdigest()[:16]


UNAVAILABLE_MARK = re.compile(r'^\s*[（(]\s*無法提供\s*[）)]\s*')


def strip_unavailable(text):
    '''回 (去掉臉書「（無法提供）」前綴的文字, 有沒有這個前綴)。'''
    text = (text or '').strip()
    stripped = UNAVAILABLE_MARK.sub('', text, count=1)
    return stripped, stripped != text


def edited_rows(heat_rows):
    '''heat 列裡文字被改過的貼文 → 與 raw 同形的列（post_id、group_name、text）。'''
    for row in heat_rows:
        if row.get('text_if_changed'):
            yield {'post_id': row['post_id'], 'group_name': row['group_name'], 'text': row['text_if_changed']}


def group_texts(raw_rows, edited=()):
    '''raw 列（與改過的貼文）→ (items, post_index, post_flags)。items：相異文字各一筆（帶出現過的
    社團名，依出現順序）；post_index：post_id → 文字鍵，沒有文字的貼文不在裡面；post_flags：
    post_id → {'edited', 'listing_unavailable'}。'''
    items = {}
    post_index = {}
    post_flags = {}
    for is_edit, rows in ((False, raw_rows), (True, edited)):
        for row in rows:
            text, unavailable = strip_unavailable(row.get('text'))
            if not text:
                continue
            key = text_key(text)
            item = items.setdefault(key, {'tk': key, 'text': text, 'groups': []})
            if row['group_name'] not in item['groups']:
                item['groups'].append(row['group_name'])
            pid = str(row['post_id'])
            if is_edit and pid in post_index:
                continue        # 不該發生（raw 與 heat 的改動不同包）；以當天 raw 為準
            post_index[pid] = key
            post_flags[pid] = {'edited': is_edit, 'listing_unavailable': unavailable}
    return list(items.values()), post_index, post_flags


def cache_path(cache_dir, prompt, effort):
    return os.path.join(cache_dir, '{}-{}.jsonl'.format(
        hashlib.sha1(prompt.encode('utf-8')).hexdigest()[:8], effort))


def load_cache(path, source):
    '''回 (cached, mine)。同一個 source（同一天的同一次抽取）自己寫的不算命中，續跑才對得上批次。'''
    cached, mine = {}, set()
    if path and os.path.exists(path):
        with open(path, encoding='utf-8') as f:
            for line in f:
                entry = json.loads(line)
                if entry['src'] == source:
                    mine.add(entry['tk'])
                else:
                    cached[entry['tk']] = entry      # 後寫的蓋前面
    return cached, mine


def cache_hits(items, cached):
    hits = {}
    for item in items:
        entry = cached.get(item['tk'])
        if entry and (set(entry['groups']) == set(item['groups'])
                      or entry['d'].get('region_basis') == '明寫'):
            hits[item['tk']] = entry['d']
    return hits


def request_params(prompt, effort, chunk):
    params = {
        'model': MODEL, 'max_tokens': 16000,
        'system': [{'type': 'text', 'text': prompt, 'cache_control': {'type': 'ephemeral'}}],
        'messages': [{'role': 'user', 'content': json.dumps(
            [{'n': i, 'group': '、'.join(x['groups']), 'text': x['text']} for i, x in enumerate(chunk)],
            ensure_ascii=False)}],
        'output_config': {'format': {'type': 'json_schema', 'schema': schema.OUTPUT_SCHEMA},
                          'effort': effort},
        'thinking': {'type': 'adaptive'},
    }
    return params


def absorb(message_text, chunk, got, retry_empty=False):
    '''把一個請求的回覆併進 got；回這個請求裡格式不對的列的說明。

    retry_empty：出租貼文卻一間都沒抽出來、也沒標「還有其他房間沒列」的，當成沒回（下一輪重送）。
    實測約兩千則有一則，重送通常就對；最後一輪照收，不讓一則貼文擋住整天。'''
    bad = []
    rows = json.loads(message_text)['p']
    for row in rows:
        tk = row_text_key(row, chunk)
        try:
            decoded = schema.decode(row)
            n = decoded.pop('n')
            if not isinstance(n, int) or isinstance(n, bool) or not 0 <= n < len(chunk):
                raise ValueError('n={!r}'.format(n))
            if chunk[n]['tk'] in got:
                raise ValueError('dup n={}'.format(n))
            if (retry_empty and decoded['post_kind'] == '出租' and not decoded['units']
                    and not decoded['more_units_unlisted']):
                raise ValueError('出租但沒有單位 n={}'.format(n))
            got[chunk[n]['tk']] = decoded
        except (ValueError, TypeError, KeyError) as e:
            bad.append(str(e)[:120] + (' tk={}'.format(tk) if tk else ''))
    return bad


def row_text_key(row, chunk):
    '''格式不對的列是哪段文字：只用來在 bad 裡留線索，序號寫成字串（"0"）也認。認不出回 None。'''
    try:
        n = int(row[0])
    except (ValueError, TypeError, IndexError, KeyError):
        return None
    return chunk[n]['tk'] if 0 <= n < len(chunk) else None


def bad_posts(bad, post_index):
    '''bad 裡提到的文字鍵 → 用到那段文字的貼文編號（summary.json 的 bad_posts）。'''
    keys = {entry.rsplit(' tk=', 1)[1] for entry in bad if ' tk=' in entry}
    return {key: sorted(pid for pid, k in post_index.items() if k == key) for key in sorted(keys)}


def run(raw_rows, out_dir, source, cache_dir=None, effort=DEFAULT_EFFORT, client=None, log=print,
        sleep=time.sleep, edited=(), max_texts=DEFAULT_MAX_TEXTS, wait_seconds=None, clock=time.time):
    '''抽取一個資料包。回 summary；結果寫 <out_dir>/posts.jsonl（一則貼文一行）與 summary.json。

    source：這次抽取的名字（通常是 pack 日期），快取用它分辨「自己寫的」。
    edited：刊出後文字被改過的貼文（edited_rows 的輸出），和 raw 一起抽。
    max_texts：扣掉快取後要送的相異文字上限，超過丟 RuntimeError（一則都不送）。
    wait_seconds：等批次的上限（整次 run 合計），超過丟 Pending；None＝一直等。'''
    started = clock()
    with open(PROMPT_PATH, encoding='utf-8') as f:
        prompt = f.read()
    os.makedirs(out_dir, exist_ok=True)
    items, post_index, post_flags = group_texts(raw_rows, edited)
    n_edited = sum(1 for f in post_flags.values() if f['edited'])
    n_unavailable = sum(1 for f in post_flags.values() if f['listing_unavailable'])
    log('貼文 {} 則有文字（其中改過的 {}、標成不再提供的 {}），相異文字 {}'.format(
        len(post_index), n_edited, n_unavailable, len(items)))

    cpath = cache_path(cache_dir, prompt, effort) if cache_dir else None
    cached, mine = load_cache(cpath, source)
    hits = cache_hits(items, cached)
    log('跨日快取命中 {} / {}'.format(len(hits), len(items)))

    state_path = os.path.join(out_dir, 'batches.json')
    state = {'rounds': []}
    if os.path.exists(state_path):
        with open(state_path, encoding='utf-8') as f:
            state = json.load(f)
    hit_sig = hashlib.sha1(''.join(sorted(hits)).encode()).hexdigest()[:12]
    if state['rounds'] and state.get('hit_sig') != hit_sig:
        raise RuntimeError('這個輸出目錄已送過批次，但當時的快取命中集合和現在不同，續跑會對錯貼文；'
                           '請換一個輸出目錄重跑')
    state['hit_sig'] = hit_sig

    def save_state():
        with open(state_path, 'w', encoding='utf-8') as f:
            json.dump(state, f)

    got = dict(hits)
    if not state['rounds'] and len(items) - len(hits) > max_texts:
        raise RuntimeError('要送 {} 段文字，超過上限 {}：先確認這包是不是正常的量'.format(
            len(items) - len(hits), max_texts))
    usage, bad = [], []
    for rnd in range(MAX_ROUNDS):
        todo = [x for x in items if x['tk'] not in got]
        if not todo:
            break
        chunks = [todo[i:i + POSTS_PER_REQUEST] for i in range(0, len(todo), POSTS_PER_REQUEST)]
        if rnd < len(state['rounds']):
            batch_id = state['rounds'][rnd]['id']       # 續跑：不重送
        else:
            if client is None:
                import anthropic
                client = anthropic.Anthropic(max_retries=6)
            batch = client.messages.batches.create(requests=[
                {'custom_id': 'r{}-{:04d}'.format(rnd, ci), 'params': request_params(prompt, effort, c)}
                for ci, c in enumerate(chunks)])
            batch_id = batch.id
            state['rounds'].append({'id': batch_id, 'requests': len(chunks), 'submitted': time.time()})
            save_state()
        if client is None:
            import anthropic
            client = anthropic.Anthropic(max_retries=6)
        log('第 {} 輪 batch {} 請求 {}'.format(rnd + 1, batch_id, len(chunks)))
        while True:
            batch = client.messages.batches.retrieve(batch_id)
            if batch.processing_status == 'ended':
                break
            if wait_seconds is not None and clock() - started > wait_seconds:
                raise Pending('batch {} 等了 {} 秒還沒跑完'.format(batch_id, int(clock() - started)))
            sleep(POLL_SECONDS)
        state['rounds'][rnd]['ended'] = time.time()
        save_state()
        for result in client.messages.batches.results(batch_id):
            chunk = chunks[int(result.custom_id.split('-')[1])]
            if result.result.type != 'succeeded':
                bad.append('{}: {}'.format(result.custom_id, result.result.type))
                continue
            message = result.result.message
            usage.append(message.usage.to_dict())
            if message.stop_reason != 'end_turn':
                bad.append('{}: stop_reason={}'.format(result.custom_id, message.stop_reason))
                continue
            try:
                text = next(c.text for c in message.content if c.type == 'text')
                bad.extend(absorb(text, chunk, got, retry_empty=rnd < MAX_ROUNDS - 1))
            except (StopIteration, ValueError, KeyError, TypeError) as e:
                bad.append('{}: {}'.format(result.custom_id, str(e)[:80]))
        if rnd == 0 and len(got) < 0.5 * len(items):
            log('!!! 第一輪解出不到一半，停止重送（先查 summary.json 的 bad）')
            break

    if cpath:
        os.makedirs(os.path.dirname(cpath), exist_ok=True)
        with open(cpath, 'a', encoding='utf-8') as f:
            for item in items:
                key = item['tk']
                if key in got and key not in hits and key not in mine:
                    f.write(json.dumps({'tk': key, 'groups': item['groups'], 'src': source, 'd': got[key]},
                                       ensure_ascii=False) + '\n')

    missing = sorted(pid for pid, key in post_index.items() if key not in got)
    with open(os.path.join(out_dir, 'posts.jsonl'), 'w', encoding='utf-8') as f:
        for pid, key in post_index.items():
            if key in got:
                f.write(json.dumps({'post_id': pid, 'tk': key, **post_flags[pid], **got[key]},
                                   ensure_ascii=False) + '\n')
    totals = {}
    for u in usage:
        for name, value in u.items():
            if isinstance(value, int) and not isinstance(value, bool):
                totals[name] = totals.get(name, 0) + value
    summary = {
        'source': source, 'model': MODEL, 'effort': effort,
        'prompt_sha1': hashlib.sha1(prompt.encode('utf-8')).hexdigest()[:8],
        'posts_with_text': len(post_index), 'edited_posts': n_edited, 'listing_unavailable': n_unavailable,
        'distinct_texts': len(items), 'cache_hits': len(hits),
        'extracted_texts': len(got), 'missing_posts': missing, 'bad': bad,
        'bad_posts': bad_posts(bad, post_index),
        'requests': len(usage), 'usage': totals, 'cost_usd': cost.estimate(MODEL, totals),
        'rounds': state['rounds'],
    }
    with open(os.path.join(out_dir, 'summary.json'), 'w', encoding='utf-8') as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    log('文字 {}/{} 快取 {} 缺 {} 則 格式錯 {} 請求 {} 估計花費 US${}'.format(
        len(got), len(items), len(hits), len(missing), len(bad), len(usage), summary['cost_usd']))
    return summary
