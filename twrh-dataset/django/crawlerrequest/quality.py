'''斷言引擎（architecture-roadmap 1-2）：quality/assertions.yaml × manifest。

單一告警格式：`[stage] 斷言 id 觀測值 vs 門檻`。
動態基準＝疊窗即算（2026-09-03 拍板）：rolling 檢查當場掃近 window 份
manifest 取中位數，不物化第二種 baseline artifact；history 不足
min_history 份自動降 advisory（bootstrap 期）。
'''
import os
import statistics
from dataclasses import dataclass

import yaml

# 只依賴檔案層（無 Django）——引擎因此可離線跑（tools/quality_offline.py）
from crawlerrequest import manifest_files as manifests

DEFAULT_ASSERTIONS = os.path.join(
    os.path.dirname(os.path.realpath(__file__)),
    '..', '..', 'quality', 'assertions.yaml')


@dataclass
class Result:
    check_id: str
    stage: str
    ok: bool
    advisory: bool
    message: str        # 「觀測值 vs 門檻」的人話版

    def line(self):
        flag = 'OK' if self.ok else ('ADVISORY' if self.advisory else 'FAIL')
        return '[{}] {} {} — {}'.format(
            self.stage, self.check_id, flag, self.message)


def load_assertions(path=None):
    with open(path or DEFAULT_ASSERTIONS) as f:
        spec = yaml.safe_load(f)
    assert spec.get('version') == 1, 'unknown assertions version'
    return spec


def history_dates(date_str, window, base_dir=None):
    '''manifest 目錄下、早於 date_str 的日期，新到舊、最多 window 份。'''
    base = base_dir or manifests.manifest_dir()
    try:
        names = os.listdir(base)
    except OSError:
        return []
    dates = sorted(
        (n for n in names if n < date_str and len(n) == 10), reverse=True)
    return dates[:window]


def rolling_values(stage, metric, date_str, window, base_dir=None):
    values = []
    for prev in history_dates(date_str, window, base_dir):
        manifest = manifests.load_manifest(prev, stage, base_dir)
        if not manifest:
            continue
        value = manifests.get_metric(manifest, metric)
        if isinstance(value, (int, float)):
            values.append(value)
    return values


def run_check(check, manifest, date_str, defaults, base_dir=None):
    check_id = check['id']
    stage = check['stage']
    metric = check['metric']
    advisory = bool(check.get('advisory'))

    def result(ok, message, force_advisory=False):
        return Result(check_id, stage, ok, advisory or force_advisory, message)

    # since：這條斷言上線的日子；往回重算更早的日子（連續紅天數、週摘要）時不算
    if check.get('since') and date_str < str(check['since']):
        return result(True, '{} 起才有這條斷言'.format(check['since']))

    if manifest is None:
        return result(False, 'manifest 不存在（pipeline 斷在 {} 之前?）'.format(stage))

    value = manifests.get_metric(manifest, metric)
    if value is None:
        # backfill manifest 的 queue 節等缺席項：降 advisory 並註記
        return result(
            False, 'metric {} 缺席（source={}）'.format(
                metric, manifest.get('source')),
            force_advisory=True)

    # 樣本門檻：低於 min_samples 不做硬斷言（小樣本噪音）
    if 'sample_n' in check:
        n = manifests.get_metric(manifest, check['sample_n'])
        min_samples = check.get('min_samples', defaults.get('min_samples', 0))
        if not n or n < min_samples:
            return result(
                True, '樣本 {} < {}，跳過'.format(n, min_samples))

    if 'min' in check and value < check['min']:
        return result(False, '{} = {} < min {}'.format(
            metric, value, check['min']))
    if 'max' in check and value > check['max']:
        return result(False, '{} = {} > max {}'.format(
            metric, value, check['max']))

    if 'near' in check:
        tolerance = check.get('tolerance', 0)
        if abs(value - check['near']) > tolerance:
            return result(False, '{} = {} vs 基準 {} (±{})'.format(
                metric, value, check['near'], tolerance))

    if 'share_drift' in check:
        return _share_drift(check, value, stage, metric, date_str, defaults, base_dir, result)

    rolling_key = None
    if 'rolling_median_within' in check:
        rolling_key = 'rolling_median_within'
    elif 'rolling_median_within_abs' in check:
        rolling_key = 'rolling_median_within_abs'
    if rolling_key:
        window = check.get('window', defaults.get('window', 30))
        min_history = check.get(
            'min_history', defaults.get('min_history', 14))
        values = rolling_values(stage, metric, date_str, window, base_dir)
        if len(values) < min_history:
            return result(
                True, 'history {}/{} 份，rolling 斷言暫緩（bootstrap）'.format(
                    len(values), min_history))
        ref = statistics.median(values)
        tolerance = check[rolling_key]
        if rolling_key == 'rolling_median_within':
            diff = abs(value - ref) / ref if ref else 0.0
            desc = '相對差 {:.1%}'.format(diff)
        else:
            diff = abs(value - ref)
            desc = '絕對差 {:.3f}'.format(diff)
        if diff > tolerance:
            if check.get('direction') == 'down' and value > ref:
                # 只看往下掉：往上不是壞掉的訊號（稀疏欄位基數小，波動大），記下來不亮燈
                return result(True, '{} = {} 高於近 {} 份中位數 {}（{}；只看往下掉，不亮燈）'.format(
                    metric, value, len(values), ref, desc))
            return result(False, '{} = {} vs 近 {} 份中位數 {}（{} > {}）'.format(
                metric, value, len(values), ref, desc, tolerance))

    return result(True, '{} = {}'.format(metric, value))


def _share_drift(check, value, stage, metric, date_str, defaults, base_dir, result):
    '''比例表（{項目: 比例}）對前幾天的同一張表：新出現／消失／大幅移動（rental/drift.py）。'''
    from rental import drift
    opts = check['share_drift'] or {}
    window = check.get('window', defaults.get('window', 30))
    min_history = check.get('min_history', defaults.get('min_history', 14))
    history = []
    for prev in history_dates(date_str, window, base_dir):
        table = manifests.get_metric(manifests.load_manifest(prev, stage, base_dir) or {}, metric)
        if isinstance(table, dict):
            history.append(table)
    if len(history) < min_history:
        return result(True, 'history {}/{} 份，比例表比對暫緩（bootstrap）'.format(len(history), min_history))
    found = drift.compare(value, history, **opts)
    if not found:
        return result(True, '{} {} 項，無變化'.format(metric, len(value)))
    shown = '；'.join('{} {} {:.1%}（前 {} 天 {:.1%}）'.format(
        d['kind'], d['item'], d['today'], len(history), d['ref']) for d in found[:6])
    more = '…等 {} 項'.format(len(found)) if len(found) > 6 else ''
    return result(False, '{} 有 {} 項變化：{}{}'.format(metric, len(found), shown, more))


def evaluate(date_str, assertions_path=None, base_dir=None):
    spec = load_assertions(assertions_path)
    defaults = spec.get('defaults', {})
    loaded = {
        stage: manifests.load_manifest(date_str, stage, base_dir)
        for stage in manifests.STAGES
    }
    return [
        run_check(check, loaded.get(check['stage']), date_str,
                  defaults, base_dir)
        for check in spec.get('checks', [])
    ]


def hard_failures(results):
    return [r for r in results if not r.ok and not r.advisory]


def red_streaks(date_str, assertions_path=None, base_dir=None, limit=30):
    '''今日每條硬失敗已連續紅幾天（含今日）：往回逐日重算同一份斷言，遇到該條不紅即停。

    給巡檢（tools/quality_watch.py）的 issue 用——2026-12 刊登者欄空了四天才被處理，
    「第幾天」比「紅了」更難被略過。沒有 manifest 的日子（未跑／未同步）不算紅、streak 到此為止。
    '''
    from datetime import date, timedelta
    today = hard_failures(evaluate(date_str, assertions_path, base_dir))
    streaks = {r.check_id: 1 for r in today}
    open_ids = set(streaks)
    day = date.fromisoformat(date_str)
    base = base_dir or manifests.manifest_dir()
    for _ in range(limit - 1):
        if not open_ids:
            break
        day -= timedelta(days=1)
        prev = day.isoformat()
        if not os.path.isdir(os.path.join(base, prev)):
            break
        failed = {r.check_id for r in hard_failures(
            evaluate(prev, assertions_path, base_dir))}
        open_ids &= failed
        for check_id in open_ids:
            streaks[check_id] += 1
    return streaks


def week_overview(date_str, assertions_path=None, base_dir=None, days=7):
    '''近 days 天（含 date_str）逐日的硬失敗 id 與 detail 計數——週摘要的材料。
    回 [(日期, [失敗 id] 或 None（當日無 manifest）, counts dict)]，舊到新。'''
    from datetime import date, timedelta
    end = date.fromisoformat(date_str)
    base = base_dir or manifests.manifest_dir()
    out = []
    for back in range(days - 1, -1, -1):
        day = (end - timedelta(days=back)).isoformat()
        if not os.path.isdir(os.path.join(base, day)):
            out.append((day, None, {}))
            continue
        failed = [r.check_id for r in hard_failures(
            evaluate(day, assertions_path, base_dir))]
        detail = manifests.load_manifest(day, 'detail', base_dir) or {}
        out.append((day, failed, detail.get('counts', {})))
    return out
