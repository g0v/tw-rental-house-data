-- 問問開租的帳本（D1）。改表請加新的 migration 檔，不要改這份已套用的內容。
create table if not exists users (
  email text primary key,            -- 小寫
  role text not null default 'partner',   -- partner | admin
  active integer not null default 1,
  added_at text not null,
  added_by text,
  agreed_version text,               -- 同意的合作約定版本；約定改版後要重新同意
  agreed_at text
);

create table if not exists cases (
  id text primary key,               -- 案件編號（給使用者看的）
  email text not null,
  question text not null,
  session_id text,                   -- Anthropic 的 session
  status text not null,              -- running | waiting | done | cannot | out_of_scope | aborted | over_budget | cancelled | error
  status_line text,                  -- 最近一句進度或結果的第一行
  stop_reason text,
  created_at text not null,
  updated_at text not null,
  finished_at text,
  agent_version text,                -- 守則版本（分析員 agent 的版號）
  budget_cents integer not null,
  cost_cents integer,                -- 牌價換算，含盲點檢查員
  active_seconds real,
  input_tokens integer, output_tokens integer, cache_read_tokens integer, cache_write_tokens integer,
  n_queries integer, n_photos integer,
  has_report integer not null default 0,
  files text,                        -- JSON：產出檔名清單
  human_confirmed integer not null default 0,
  n_followups integer not null default 0,
  stage text,                        -- 目前階段（給人看的）
  progress text,                     -- JSON：[{t, text}] 分析員沿路寫的進度句
  notified_round integer not null default 0   -- 已寄過通知的回合（第 n 次停下來）；防止排程與查進度同時寄兩封
);
create index if not exists cases_email on cases (email, created_at);
create index if not exists cases_status on cases (status);
