#!/usr/bin/env python
'''開發用：開一個案件、送出問題、印出過程、收回報告與花費。正式的提問窗口（Worker）做同樣的事。

    python ask-twrh/analyst/run.py "問題" [--budget 8] [--out <目錄>]
    python ask-twrh/analyst/run.py --session <id> "追問"

要先跑過 deploy.py apply 與 vault（讀它留下的 .deployed.json）。每個案件都會花錢，上限＝--budget（美元）。
'''
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import deploy   # noqa: E402

REPO_URL = 'https://github.com/g0v/tw-rental-house-data'
BETA = 'managed-agents-2026-04-01'   # files.list 的 scope_id 要帶這個


def short(value, n=300):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= n else text[:n] + f'…（共 {len(text)} 字）'


def show(event):
    kind = event.type
    who = '  [子]' if getattr(event, 'session_thread_id', None) else ''
    if kind == 'agent.message':
        for block in event.content:
            if getattr(block, 'text', None):
                print(f'\n【分析員】{who}\n{block.text}\n', flush=True)
    elif kind in ('agent.mcp_tool_use', 'agent.tool_use'):
        print(f'  → {event.name}{who} {short(event.input)}', flush=True)
    elif kind in ('agent.mcp_tool_result', 'agent.tool_result'):
        if getattr(event, 'is_error', False):
            print(f'  ← 錯誤 {short(getattr(event, "content", ""))}', flush=True)
    elif kind.startswith('session.') or kind.startswith('agent.thread'):
        extra = getattr(event, 'stop_reason', None) or getattr(event, 'error', None) or ''
        print(f'  · {kind} {short(str(extra), 200) if extra else ""}', flush=True)


def follow(api, session_id, log, seen):
    '''輪詢事件直到案件停下來；回最後的停止原因。'''
    while True:
        stop = None
        for event in api.beta.sessions.events.list(session_id, order='asc', limit=1000):
            if event.id in seen:
                continue
            seen.add(event.id)
            log.write(event.model_dump_json() + '\n')
            log.flush()
            show(event)
            if event.type == 'session.status_idle':
                stop = getattr(event.stop_reason, 'type', None) or str(event.stop_reason)
            elif event.type == 'session.status_terminated':
                stop = 'terminated'
            elif event.type in ('session.status_running', 'user.message'):
                stop = None
        if stop:
            return stop
        time.sleep(8)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('question', nargs='?', help='省略＋--session＝只接回去看')
    parser.add_argument('--budget', type=float, default=8.0, help='這個案件的花費上限（美元）')
    parser.add_argument('--session', help='追問：沿用既有案件')
    parser.add_argument('--out', default='.', help='事件紀錄與產出檔案放哪裡')
    args = parser.parse_args()

    with open(deploy.IDS_FILE, encoding='utf-8') as f:
        ids = json.load(f)
    api = deploy.client()
    os.makedirs(args.out, exist_ok=True)
    started = time.time()
    text = args.question if args.session else f'【上限 US${args.budget:g}】\n{args.question}'
    message = {'type': 'user.message', 'content': [{'type': 'text', 'text': text}]}
    seen = set()
    if args.session:
        session_id = args.session
        if args.question:
            for event in api.beta.sessions.events.list(session_id, order='asc', limit=1000):
                seen.add(event.id)
            api.beta.sessions.events.send(session_id, events=[message])
    else:
        session = api.beta.sessions.create(
            agent=ids['analyst'], environment_id=ids['environment'], vault_ids=[ids['vault']],
            budget={'type': 'limit',
                    'max_list_cost': {'amount': str(int(round(args.budget * 100))), 'currency': 'USD'}},
            resources=[{'type': 'github_repository', 'url': REPO_URL,
                        'mount_path': '/repo'}],   # 實際落在 /workspace/repo
            title=args.question[:80],
            initial_events=[message])
        session_id = session.id
    print(f'案件 {session_id}', flush=True)
    mode = 'w' if args.session and not args.question else 'a'
    with open(os.path.join(args.out, f'{session_id}.events.jsonl'), mode, encoding='utf-8') as log:
        stop = follow(api, session_id, log, seen)

    session = api.beta.sessions.retrieve(session_id)
    usage = session.usage
    cost = int(usage.list_cost.amount) / 100 if usage.list_cost else None
    print(json.dumps({
        'session': session_id, 'stop': stop, 'status': session.status,
        'cost_usd': cost, 'wall_seconds': round(time.time() - started),
        'active_seconds': usage.active_seconds,
        'input_tokens': usage.input_tokens, 'output_tokens': usage.output_tokens,
        'cache_read_input_tokens': usage.cache_read_input_tokens,
    }, ensure_ascii=False, indent=2))
    files_dir = os.path.join(args.out, session_id)
    for item in api.beta.files.list(scope_id=session_id, betas=[BETA]):
        os.makedirs(files_dir, exist_ok=True)
        path = os.path.join(files_dir, os.path.basename(item.filename))
        api.beta.files.download(item.id).write_to_file(path)
        print('產出', path)


if __name__ == '__main__':
    main()
