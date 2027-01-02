#!/usr/bin/env python
'''把分析員、盲點檢查員與執行環境的設定推到 Anthropic（Managed Agents）。

    python ask-twrh/analyst/deploy.py plan  --data-url <資料查詢網址>   # 只比對，不寫入
    python ask-twrh/analyst/deploy.py apply --data-url <資料查詢網址>
    <輸出密鑰的指令> | python ask-twrh/analyst/deploy.py vault --data-url <資料查詢網址>

設定的唯一來源是這個目錄：analyst.md／reviewer.md／guide.md 與下面的 spec()。
雲上的物件用名字認（ask-twrh-*），內容的雜湊記在 metadata.spec_sha，沒變就不動、不長新版本。
vault 的密鑰只從標準輸入讀，不進參數、不落檔、不印出來。
API key 讀 repo 根目錄 .env 的 ANTHROPIC_API_KEY（或環境變數）。
'''
import argparse
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
IDS_FILE = os.path.join(HERE, '.deployed.json')   # 給開發用的 run.py 讀；不進 git

MODEL = {'id': 'claude-opus-5-6', 'effort': 'high'}
DATA_SERVER = 'twrh-data'
ANALYST = 'ask-twrh-analyst'
REVIEWER = 'ask-twrh-reviewer'
ENVIRONMENT = 'ask-twrh'
VAULT = 'ask-twrh'
ALLOW = {'type': 'always_allow'}   # 沒有人在場按同意；邊界靠工具本身與環境的網路限制


def read(name):
    with open(os.path.join(HERE, name), encoding='utf-8') as f:
        return f.read().strip()


def review_url(data_url):
    return data_url.rstrip('/') + '/review'


def spec(data_url, reviewer_id='<盲點檢查員的 id>'):
    '''想要的樣子。reviewer_id 要等盲點檢查員建好才知道。'''
    guide = read('guide.md')
    reviewer = {
        'name': REVIEWER,
        'description': '問問開租：盲點檢查員（只看算法與數字，看不到自由文字）',
        'model': MODEL,
        'system': read('reviewer.md') + '\n\n---\n\n' + guide,
        'mcp_servers': [{'type': 'url', 'name': DATA_SERVER, 'url': review_url(data_url)}],
        'tools': [
            # 容器與分析員共用：只給讀檔，不給執行與寫入
            {'type': 'agent_toolset_20260401',
             'default_config': {'enabled': False, 'permission_policy': ALLOW},
             'configs': [{'name': n, 'enabled': True} for n in ('read', 'glob', 'grep')]},
            {'type': 'mcp_toolset', 'mcp_server_name': DATA_SERVER,
             'default_config': {'enabled': True, 'permission_policy': ALLOW}},
        ],
    }
    analyst = {
        'name': ANALYST,
        'description': '問問開租：分析員',
        'model': MODEL,
        'system': read('analyst.md') + '\n\n---\n\n' + guide,
        'mcp_servers': [{'type': 'url', 'name': DATA_SERVER, 'url': data_url}],
        'tools': [
            {'type': 'agent_toolset_20260401',
             'default_config': {'enabled': True, 'permission_policy': ALLOW},
             'configs': [{'name': n, 'enabled': False} for n in ('web_fetch', 'web_search')]},
            {'type': 'mcp_toolset', 'mcp_server_name': DATA_SERVER,
             'default_config': {'enabled': True, 'permission_policy': ALLOW}},
        ],
        'multiagent': {
            'type': 'multiagent_20261001',
            'subagents': {'type': 'enabled',
                          'inline_agents': {'type': 'disabled'},   # 只能叫盲點檢查員，不能自己捏別的
                          'predefined_agents': [reviewer_id]},
        },
    }
    environment = {
        'name': ENVIRONMENT,
        'description': '問問開租：分析員的容器（只連得到資料查詢與套件庫）',
        'config': {
            'type': 'cloud',
            'networking': {'type': 'limited', 'allowed_hosts': [],
                           'allow_mcp_servers': True, 'allow_package_managers': True},
            'packages': {'type': 'packages',
                         'pip': ['pandas', 'numpy', 'matplotlib'],
                         'apt': ['fonts-noto-cjk']},   # 圖表的中文字型
        },
    }
    return {'reviewer': reviewer, 'analyst': analyst, 'environment': environment}


def sha(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def api_key():
    if os.environ.get('ANTHROPIC_API_KEY'):
        return os.environ['ANTHROPIC_API_KEY']
    folder = REPO      # 往上找：在 git worktree 裡跑時，.env 在主目錄
    while True:
        path = os.path.join(folder, '.env')
        if os.path.exists(path):
            with open(path, encoding='utf-8') as f:
                for line in f:
                    key, _, value = line.strip().partition('=')
                    if key.strip() == 'ANTHROPIC_API_KEY' and value:
                        return value.strip().strip('"\'')
        parent = os.path.dirname(folder)
        if parent == folder:
            break
        folder = parent
    sys.exit('找不到 ANTHROPIC_API_KEY（環境變數或 repo 根目錄的 .env）。')


def client():
    import anthropic
    return anthropic.Anthropic(api_key=api_key())


def by_name(pages, name, field='name'):
    for item in pages:
        if getattr(item, field) == name and not item.archived_at:
            return item
    return None


def sync_agent(api, want, write):
    '''回 (agent id 或 None, 做了什麼)。'''
    digest = sha(want)
    have = by_name(api.beta.agents.list(), want['name'])
    if have is None:
        if not write:
            return None, '要建立'
        made = api.beta.agents.create(metadata={'spec_sha': digest}, **want)
        return made.id, f'已建立（版本 {made.version}）'
    if have.metadata.get('spec_sha') == digest:
        return have.id, f'沒變（版本 {have.version}）'
    if not write:
        return have.id, f'要更新（現在版本 {have.version}）'
    body = {k: v for k, v in want.items()}
    made = api.beta.agents.update(have.id, version=have.version, metadata={'spec_sha': digest}, **body)
    return made.id, f'已更新（版本 {have.version} → {made.version}）'


def sync_environment(api, want, write):
    digest = sha(want)
    have = by_name(api.beta.environments.list(), want['name'])
    if have is None:
        if not write:
            return None, '要建立'
        made = api.beta.environments.create(metadata={'spec_sha': digest}, **want)
        return made.id, '已建立'
    if have.metadata.get('spec_sha') == digest:
        return have.id, '沒變'
    if not write:
        return have.id, '要更新'
    api.beta.environments.update(have.id, metadata={'spec_sha': digest}, **want)
    return have.id, '已更新'


def sync(data_url, write):
    api = client()
    ids = {'data_url': data_url}
    reviewer_id, did = sync_agent(api, spec(data_url)['reviewer'], write)
    print(f'盲點檢查員 {REVIEWER}：{did}')
    ids['reviewer'] = reviewer_id
    if reviewer_id is None:
        print(f'分析員 {ANALYST}：要建立（等盲點檢查員建好）')
    else:
        analyst_id, did = sync_agent(api, spec(data_url, reviewer_id)['analyst'], write)
        print(f'分析員 {ANALYST}：{did}')
        ids['analyst'] = analyst_id
    env_id, did = sync_environment(api, spec(data_url)['environment'], write)
    print(f'執行環境 {ENVIRONMENT}：{did}')
    ids['environment'] = env_id
    vault = by_name(api.beta.vaults.list(), VAULT, 'display_name')
    ids['vault'] = vault.id if vault else None
    print(f'密鑰庫 {VAULT}：' + ('有' if vault else '還沒有（由維護者跑 vault 指令建立）'))
    if write:
        with open(IDS_FILE, 'w', encoding='utf-8') as f:
            json.dump(ids, f, indent=2)
    return ids


def vault(data_url):
    '''建立（或沿用）密鑰庫，放入資料查詢的密鑰。密鑰從標準輸入讀。'''
    if sys.stdin.isatty():
        sys.exit('密鑰要從標準輸入給，例如：<輸出密鑰的指令> | python deploy.py vault --data-url …')
    token = sys.stdin.read().strip()
    if not token or token == 'CHANGEME':
        sys.exit('沒讀到密鑰。')
    api = client()
    have = by_name(api.beta.vaults.list(), VAULT, 'display_name')
    if have is None:
        have = api.beta.vaults.create(display_name=VAULT)
        print(f'密鑰庫 {VAULT}：已建立')
    existing = {}
    for cred in api.beta.vaults.credentials.list(have.id):
        if not cred.archived_at:
            existing[getattr(cred.auth, 'mcp_server_url', None)] = cred
    # 分析員與盲點檢查員各用一個網址，憑證依網址比對，所以放兩筆（同一把密鑰）
    for url, label in ((data_url, '分析員'), (review_url(data_url), '盲點檢查員')):
        if url in existing:
            api.beta.vaults.credentials.archive(existing[url].id, vault_id=have.id)
        api.beta.vaults.credentials.create(
            have.id, display_name=f'資料查詢（{label}）',
            auth={'type': 'static_bearer', 'mcp_server_url': url, 'token': token})
        print(f'憑證（{label}）：' + ('已換新' if url in existing else '已放入'))
    ids = {}
    if os.path.exists(IDS_FILE):
        with open(IDS_FILE, encoding='utf-8') as f:
            ids = json.load(f)
    ids['vault'] = have.id
    with open(IDS_FILE, 'w', encoding='utf-8') as f:
        json.dump(ids, f, indent=2)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('command', choices=('plan', 'apply', 'vault', 'show'))
    parser.add_argument('--data-url', default=os.environ.get('ASK_TWRH_DATA_URL'),
                        help='資料查詢（Lambda）的網址；也可用環境變數 ASK_TWRH_DATA_URL')
    args = parser.parse_args()
    if not args.data_url:
        parser.error('要給 --data-url')
    data_url = args.data_url.rstrip('/') + '/'
    if args.command == 'show':      # 不連線：印出會送出去的設定（system 只印長度）
        out = spec(data_url)
        for key in ('reviewer', 'analyst'):
            out[key]['system'] = f"<{len(out[key]['system'])} 字>"
        print(json.dumps(out, indent=2, ensure_ascii=False))
    elif args.command == 'vault':
        vault(data_url)
    else:
        sync(data_url, write=args.command == 'apply')


if __name__ == '__main__':
    main()
