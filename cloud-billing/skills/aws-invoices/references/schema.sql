-- aws-invoices: private schema for AWS account and invoice tracking in Supabase.
-- Idempotent: safe to apply to a project that already has it.
-- Apply with the Supabase MCP `apply_migration` (name: create_aws_account_tracking).

create schema if not exists aws;
revoke all on schema aws from public, anon, authenticated;
comment on schema aws is 'Private: AWS account and invoice tracking. Not exposed to the Data API.';

create table if not exists aws.accounts (
  account_id   text primary key check (account_id ~ '^[0-9]{12}$'),
  label        text,
  invoice_to   text,
  invoice_cc   text,
  status       text not null default 'active'
               check (status in ('active','inactive','closed','unknown')),
  notes        text,
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now()
);

-- One row per AWS invoice. An account can have more than one invoice in a month
-- (Marketplace, upfront reservations, corrections), so invoice_id is the only key.
create table if not exists aws.invoices (
  invoice_id     text primary key,
  account_id     text not null references aws.accounts(account_id) on update cascade,
  billing_month  date not null check (extract(day from billing_month) = 1),
  invoice_date   date not null,
  amount_usd     numeric(12,2) not null,
  amount_source  text check (amount_source in ('email_body','pdf_invoice','console','other')),
  sender         text,
  created_at     timestamptz not null default now()
);
create index if not exists invoices_account_month_idx on aws.invoices (account_id, billing_month);

create or replace function aws.touch_updated_at() returns trigger
language plpgsql security invoker set search_path = '' as $$
begin new.updated_at := now(); return new; end; $$;

drop trigger if exists accounts_touch on aws.accounts;
create trigger accounts_touch before update on aws.accounts
for each row execute function aws.touch_updated_at();

-- RLS on with no policies: only the SQL editor and the service role read or write.
alter table aws.accounts enable row level security;
alter table aws.invoices enable row level security;

create or replace view aws.account_totals with (security_invoker = true) as
select a.account_id, a.label, a.invoice_to, a.invoice_cc, a.status,
       count(i.invoice_id)            as invoice_count,
       coalesce(sum(i.amount_usd), 0) as total_usd,
       min(i.billing_month)           as first_month,
       max(i.billing_month)           as last_month
from aws.accounts a
left join aws.invoices i using (account_id)
group by a.account_id;
