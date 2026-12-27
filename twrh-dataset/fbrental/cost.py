'''抽取花費的估算：由每包 summary.json 的 token 用量換算，不是帳單數字。

定價寫死在這裡（美元／百萬 token），換模型或調價時加一列；summary.json 記下當時算出的金額，
之後改這張表不會改寫舊紀錄。批次 API 半價；讀快取是輸入價的 0.1 倍、寫快取 1.25 倍。'''
PRICES = {'claude-haiku-5-5': (0.10, 0.50)}      # (輸入, 輸出)
BATCH_DISCOUNT = 0.5


def estimate(model, usage):
    '''回美元（四捨五入到 0.0001）；沒有這個模型的定價回 None。'''
    if model not in PRICES:
        return None
    price_in, price_out = PRICES[model]
    tokens_in = (usage.get('input_tokens', 0) + 0.1 * usage.get('cache_read_input_tokens', 0)
                 + 1.25 * usage.get('cache_creation_input_tokens', 0))
    usd = (tokens_in * price_in + usage.get('output_tokens', 0) * price_out) / 1e6 * BATCH_DISCOUNT
    return round(usd, 4)


def rollup(summaries):
    '''summaries：(包名, summary dict)。回 {'daily': [...], 'weekly': [...], 'monthly': [...]}，
    每列 (期間, 包數, 相異文字, 送出的文字, 美元)。週以 ISO 週計（週一起）。'''
    import datetime
    buckets = {'daily': {}, 'weekly': {}, 'monthly': {}}
    for name, summary in summaries:
        day = datetime.date.fromisoformat(name[:10])
        usd = summary.get('cost_usd')
        if usd is None:
            usd = estimate(summary.get('model'), summary.get('usage') or {}) or 0
        iso = day.isocalendar()
        keys = {'daily': name[:10], 'weekly': '{}-W{:02d}'.format(iso[0], iso[1]), 'monthly': name[:7]}
        sent = summary.get('distinct_texts', 0) - summary.get('cache_hits', 0)
        for kind, key in keys.items():
            row = buckets[kind].setdefault(key, [0, 0, 0, 0.0])
            row[0] += 1
            row[1] += summary.get('distinct_texts', 0)
            row[2] += sent
            row[3] += usd
    return {kind: [(key, *row[:3], round(row[3], 4)) for key, row in sorted(rows.items())]
            for kind, rows in buckets.items()}
