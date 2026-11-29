-- Tabelas da Ahiga. Rode no Supabase: SQL Editor -> cole tudo -> Run.
-- A Ahiga usa a chave service_role (SUPABASE_SERVICE_KEY) no servidor; o RLS fica ligado
-- e sem políticas, então ninguém de fora lê/escreve com a chave pública.

create table if not exists ahiga_licoes (
  id text primary key,
  criado_em double precision not null,
  licao text not null,
  pergunta text,
  melhor_ia text,
  juiz text
);

create table if not exists ahiga_prompts (
  id text primary key,
  criado_em double precision not null,
  versao integer not null unique,
  texto text not null,
  mudancas text,
  autor text
);

create table if not exists ahiga_casos (
  id text primary key,
  criado_em double precision not null,
  dominio text not null,
  email text,
  status text not null,          -- suspeito | avisado | economia | resolvido | sem_email | erro_email
  prova_forte boolean default false,
  marcas jsonb default '[]',
  pago jsonb default '[]',
  paginas jsonb default '[]',
  avisado_em double precision,
  prazo double precision,
  economia_em double precision,
  resolvido_em double precision,
  motivo text,
  via text,
  erro text
);
create index if not exists ahiga_casos_dominio on ahiga_casos (dominio, status);

create table if not exists ahiga_instancias (
  id text primary key,
  criado_em double precision not null,
  dominio text not null unique,
  email text,
  visto_em double precision
);

create table if not exists ahiga_visitados (
  id text primary key,
  criado_em double precision not null,
  dominio text not null,
  marcas integer default 0,
  pago integer default 0
);

alter table ahiga_licoes     enable row level security;
alter table ahiga_prompts    enable row level security;
alter table ahiga_casos      enable row level security;
alter table ahiga_instancias enable row level security;
alter table ahiga_visitados  enable row level security;
