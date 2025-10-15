-- Adiciona coluna group ao plano de contas e índices relacionados
alter table if exists public.accounts add column if not exists "group" text;
create index if not exists accounts_group_idx on public.accounts("group");

-- Criação das tabelas (caso ainda não existam)
create table if not exists public.accounts (
  id serial primary key,
  user_id text not null,
  name text not null,
  type text not null check (type in ('vendas','compras','despesa','receita','impostos')),
  "group" text
);
create index if not exists accounts_user_idx on public.accounts(user_id);

create table if not exists public.entries (
  id serial primary key,
  user_id text not null,
  account_id int not null references public.accounts(id) on delete cascade,
  month date not null,
  amount numeric not null check (amount >= 0),
  notes text
);
create index if not exists entries_user_month_idx on public.entries(user_id, month);

create table if not exists public.inventory_monthly (
  id serial primary key,
  user_id text not null,
  month date not null,
  estoque_inicial numeric not null default 0,
  estoque_final numeric not null default 0,
  unique(user_id, month)
);
create index if not exists inventory_user_month_idx on public.inventory_monthly(user_id, month);
