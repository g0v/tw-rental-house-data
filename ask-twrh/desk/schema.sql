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
  mode text not null default 'report',   -- 目前這一輪：explore | report
  round integer not null default 1,      -- 第幾輪（每輪一場新的 session；分析員反問後的回答留在同一輪）
  spent_cents integer not null default 0, -- 前幾輪已花的（cost_cents＝它＋目前這一輪）
  stage text,                        -- 目前階段（給人看的）
  progress text,                     -- JSON：[{t, text}] 分析員沿路寫的進度句
  notified_round integer not null default 0   -- 已寄過通知的回合（第 n 次停下來）；防止排程與查進度同時寄兩封
);
create index if not exists cases_email on cases (email, created_at);
create index if not exists cases_status on cases (status);

-- 每一輪的問與答（答案全文在 R2：cases/<id>/r<n>/answer.md）
create table if not exists rounds (
  case_id text not null,
  n integer not null,
  kind text not null,                -- explore | report
  question text not null,
  session_id text,
  status text,                       -- 這一輪停下來時的狀態
  cost_cents integer,
  created_at text not null,
  finished_at text,
  primary key (case_id, n)
);

-- 直接查詢（不經過分析員）的紀錄：用來算每人每分鐘／每天的次數，也是事後查核的依據
create table if not exists query_log (
  id integer primary key autoincrement,
  email text not null,
  at text not null,
  tool text not null,                -- tables | query
  sql text,
  n_rows integer,
  ms integer,
  ok integer not null
);
create index if not exists query_log_email_at on query_log (email, at);
