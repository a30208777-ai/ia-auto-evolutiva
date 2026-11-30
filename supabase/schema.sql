-- Tabelas da Ahiga. JÁ APLICADO no projeto "Ia ahiga" (tqaeshtsngdagjuwszyz) em 2026-11-29.
-- Para outro projeto: SQL Editor -> cole tudo -> Run.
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

-- Registro de tudo que passa pelo gateway (só o gateway escreve aqui).
create table if not exists ahiga_auditoria (
  id text primary key,
  criado_em double precision not null,
  usuario text,
  ip text,
  acao text,
  tabela text,
  ok boolean,
  detalhe text
);
alter table ahiga_auditoria enable row level security;

-- SEGUNDA TRAVA: ninguém apaga nada, nem com a chave service_role do gateway.
-- (Para apagar de propósito, só você no SQL Editor do painel, que usa outro usuário.)
revoke delete, truncate on ahiga_licoes, ahiga_prompts, ahiga_casos, ahiga_instancias,
  ahiga_visitados, ahiga_auditoria from anon, authenticated, service_role;
-- A auditoria também não pode ser alterada, só receber linhas novas.
revoke update on ahiga_auditoria, ahiga_licoes, ahiga_prompts, ahiga_visitados
  from anon, authenticated, service_role;
-- Só o gateway (service_role) usa o banco: as chaves públicas não acessam nada.
revoke all on ahiga_licoes, ahiga_prompts, ahiga_casos, ahiga_instancias,
  ahiga_visitados, ahiga_auditoria from anon, authenticated;

-- Auto-melhoria por pesquisa: 3 propostas por vez, o usuário escolhe 1.
create table if not exists ahiga_melhorias (
  id text primary key,
  criado_em double precision not null,
  lote text not null,
  numero integer,
  titulo text,
  descricao text,
  tipo text not null,          -- prompt | conhecimento | ajuste
  conteudo text,
  ajustes jsonb default '{}',
  fontes jsonb default '[]',
  status text not null,        -- proposta | aplicada | descartada | expirada | erro
  autor text,
  aplicado_em double precision,
  erro text
);
create index if not exists ahiga_melhorias_status on ahiga_melhorias (status, criado_em);
alter table ahiga_melhorias enable row level security;
revoke all on ahiga_melhorias from anon, authenticated;
revoke delete, truncate on ahiga_melhorias from service_role;

-- Contas (perfil pessoal / comercial), sessões, chats, mensagens e APIs:
-- aplicadas no projeto pelas migrações ahiga_contas_chats_apis e ahiga_contas_tres_tipos
-- (tipo: pessoal | empresa | empresarial; empresarial exige empresa_id; e-mail único por tipo).
