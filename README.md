# Ahiga — IA auto-evolutiva

A **Ahiga** é uma IA que aprende consultando outras IAs:

1. Cada pergunta vai para várias IAs ao mesmo tempo (Cohere, GLM, Mistral, Aion, Groq, OpenRouter — as que tiverem chave).
2. Uma IA "juíza" compara as respostas, escreve a melhor como Ahiga e tira uma **lição**.
3. As lições entram nas próximas conversas.
4. A cada 6 h (ou `POST /evoluir`) ela pede às outras IAs para reescrever o próprio prompt com as lições e salva uma **nova versão**. Identidade e termos de uso nunca são reescritos.

## Ligar

```bash
cp .env.exemplo .env      # preencha pelo menos uma chave de IA e o AHIGA_ADMIN_TOKEN
pip install -r requirements.txt
python main.py            # ou: bash ligar.sh   (Termux)
```
No Render: o `render.yaml` já está pronto (`gunicorn main:app --workers 1`).

## Rota laranja — está rodando?

`GET /laranja` → `{"rodando": true, "nome_da_ia": "ahiga", ...}` com tempo online, banco, IAs consultadas, versão do prompt, lições, estado da rota vermelha e do agendador.

## Rota vermelha — uso pago da Ahiga

A **própria Ahiga abre a rota vermelha** (agendador, a cada 24 h; também `POST /vermelho/iniciar` com o token de admin). Ela:

1. Começa pelos `AHIGA_SITES_INICIAIS` + domínios das instâncias registradas e vai de site em site pelos links.
2. Reconhece a Ahiga pelo cabeçalho `X-Ahiga`/`X-Powered-By: ahiga` (toda Ahiga manda), `<meta name="generator" content="ahiga">`, scripts/iframes com "ahiga" no endereço.
3. Reconhece cobrança: preços, planos, assinatura, "R$", "/mês", links de pagamento (Stripe, Hotmart, Mercado Pago…).
4. Se achar os dois, abre um **caso** com as provas e o e-mail de contato do site.
5. Manda o e-mail:
   > ISSO É UM AVISO DE AHIGA — Notice. We found data from the AI (ahiga) on their servers, which is a paid service, and the terms of use state: "companies/individuals cannot use the AI to make money." You have up to 1 week to resolve this. Signature: onemapasofficeal-ia
6. Depois de **7 dias** ela visita o site de novo. Se parou → `resolvido`. Se continua → **modo economia**: a Ahiga daquele servidor responde só 1 frase curta e todo chat começa com:
   > Esta empresa está usando a ahiga de uma forma paga e isso é proibido pelos termos de uso. Demos 1 semana para a empresa arrumar e ela não arrumou, então a IA está no modo economia.

Por padrão (`AHIGA_ENVIO_AUTOMATICO=0`) o e-mail espera você confirmar: `POST /vermelho/confirmar/<id>`. Com `1`, ela envia sozinha quando a prova é forte (marca técnica no próprio site). Respeita `robots.txt`, espera 1 s entre páginas e não visita rede interna.

| Rota | O que faz |
|---|---|
| `GET /vermelho` | casos (com token de admin mostra as provas) |
| `POST /vermelho/iniciar` | abre a rota agora — `{"sites": ["https://..."]}` opcional |
| `POST /vermelho/confirmar/<id>` | envia o aviso — `{"email": "..."}` opcional para corrigir o e-mail |
| `POST /vermelho/resolver/<id>` | tira do modo economia |
| `GET /licenca?dominio=x` | o domínio está em modo economia? |

Rotas de admin precisam de `Authorization: Bearer <AHIGA_ADMIN_TOKEN>`.

### Como o modo economia chega no servidor da empresa
Uma Ahiga instalada em outro servidor usa `AHIGA_CENTRAL_URL` (a sua) e `AHIGA_DOMINIO`. Ela avisa a central de hora em hora (`/instancias/heartbeat`) e pergunta `/licenca` a cada 10 min. Quem usa a sua Ahiga direto pela API também é pego pelo `Origin` do pedido.

## Banco: Ahiga → Gateway (Render) → Supabase

A Ahiga **não tem a chave do Supabase**. Ela fala com o **gateway** (`gateway/app.py`, serviço `ahiga-gateway` no Render), que é o único com a chave.

```
Ahiga ──(usuário + token + IP + texto)──> Gateway no Render ──> Supabase
```

Todo pedido vai em `POST /executar` com `Authorization: Bearer <token>`:
```json
{"usuario": "ahiga", "ip": "1.2.3.4", "texto": {"acao": "listar", "tabela": "ahiga_casos"}}
{"usuario": "dono",  "ip": "1.2.3.4", "mensagem": "pergunta para as IAs"}
```
O gateway confere:
1. o usuário e o token (ele guarda só o hash SHA-256);
2. se o IP real está na lista do usuário e é igual ao `ip` enviado (`GET /meu-ip` mostra o seu);
3. a permissão para a ação;
4. a operação.

Só existem `listar`, `inserir`, `atualizar` (1 linha por id, só em casos/instâncias) e `contar`. **Apagar não existe**, SQL livre não é aceito, e tabelas e colunas passam por uma lista branca. Depois de 10 tokens errados, o IP fica bloqueado por 15 min. Toda escrita, e tudo que é recusado, vai para `ahiga_auditoria`.

**Segunda trava no próprio Supabase:** o `schema.sql` revoga `DELETE`/`TRUNCATE`. Nem a chave do gateway consegue apagar.

### Como ligar
1. ✅ Já feito: as tabelas e as travas estão no projeto Supabase **Ia ahiga** (`https://tqaeshtsngdagjuwszyz.supabase.co`).
2. No Render, no serviço **ahiga-gateway**, crie `AHIGA_GATEWAY_TOKEN` com o botão **Generate**.
3. Copie esse mesmo valor para `AHIGA_GATEWAY_TOKEN` no serviço **ahiga**.

O Render muda o IP de saída da Ahiga, então para ela use `"ips": ["*"]` (o token protege). Para você (ex.: celular), use o seu IP.

## No Render (já criado)

| Serviço | URL |
|---|---|
| ahiga | https://ahiga.onrender.com (rota laranja: `/laranja`) |
| ahiga-gateway | https://ahiga-gateway.onrender.com |

O timer interno roda as tarefas a cada 5 min: revisão de arquivos, prazos da rota vermelha e checagem de backup. No plano grátis o Render dorme depois de 15 min sem visitas, e aí o timer para até alguém acessar. Se quiser que ele nunca pare, dá para ligar o `tick.py` como Cron Job (pago) ou numa GitHub Action.

**Segredos que você coloca no painel do Render** (Environment):

| Serviço | Variável | De onde vem |
|---|---|---|
| ahiga-gateway | `SUPABASE_SERVICE_KEY` | Supabase → Settings → API Keys → secret key |
| ahiga-gateway | `AHIGA_GATEWAY_TOKEN` | botão **Generate** no Render |
| ahiga-gateway | `GATEWAY_GITHUB_TOKEN` | GitHub → token fine-grained só do Ahiga-ia, Contents: Read and write |
| ahiga-gateway | `GATEWAY_BACKUP_CHAVE` | botão **Generate** no Render, ou uma senha sua com 16+ caracteres (guarde uma cópia!) |
| ahiga | `AHIGA_GATEWAY_TOKEN` | o MESMO valor do gateway |
| ahiga | `AHIGA_ADMIN_TOKEN` | uma senha grande sua |
| ahiga | `COHERE_API_KEY`, `GLM_API_KEY`… | chaves das IAs |

## Revisão de arquivos (bucket `ahiga-revisao`, até 50 MB)
`POST /arquivos` (campo `arquivo`) ou `/arquivo caminho` no `cliente.py`. Cada Ahiga, de todos os usuários, faz cada IA dela votar **aprender / ignorar / perigoso**. O gateway garante 1 voto por arquivo + usuário + IA. Com 3 votos (`AHIGA_VOTOS_MINIMOS`), ou depois de 24 h com pelo menos 1, o juiz conta: **vence o mais marcado** (no empate, o mais cauteloso). Se vencer "aprender", viram até 3 lições. As IAs revisam texto, código, PDF e DOCX; os outros tipos ficam guardados como `sem_texto`.

## Backup para o GitHub (Ahiga-ia)
Todo dia às 23:30 (Brasília), e quando o Supabase passa de 80% do limite (500 MB de banco / 1 GB de arquivos), o gateway manda para `a30208777-ai/Ahiga-ia` as linhas novas, as tabelas que mudam e os arquivos novos do bucket. O repositório é **público**, então tudo vai **criptografado** (AES-256-GCM). Para abrir: `python -m gateway.restaurar <clone do Ahiga-ia>`.

## Cliente (Termux agora, APK depois)
`AHIGA_URL=https://ahiga.onrender.com python cliente.py`. Comandos: `/arquivo`, `/arquivos`, `/bom`, `/ruim correção`, `/status`. A Ahiga aprende com cada conversa, com os 👍/👎 e com os arquivos aprovados. A cada 6 h ela reescreve o próprio prompt usando essas lições.

## Contas: perfil pessoal e perfil comercial
Na página (`/`) você cria a conta e escolhe o perfil:

| Conta | Perfil | O que vê |
|---|---|---|
| **Pessoal** | pessoal | só os próprios chats; nenhuma empresa vê |
| **Empresa** | comercial | os próprios chats **e todas as conversas** dos usuários pessoal-empresarial dela (só leitura). Tem o código de convite e pode desativar usuários |
| **Pessoal-empresarial** | comercial | conta criada **dentro do perfil comercial** de uma empresa, com o código dela. A empresa vê todos os chats, inclusive os feitos pela API. A pessoa precisa aceitar isso ao criar a conta, e cada chat mostra o aviso |

Todas criam **chats** (ficam salvos) e **chaves de API** (`ahg_...`, aparecem uma vez só):
```bash
curl -X POST https://ahiga.onrender.com/v1/chat \
  -H "Authorization: Bearer ahg_SUA_CHAVE" -H "Content-Type: application/json" \
  -d '{"mensagem": "oi"}'
```
O mesmo e-mail pode ter uma conta pessoal e uma no perfil comercial. As senhas ficam guardadas com PBKDF2, e das sessões e chaves só fica o hash. O gateway não deixa trocar a empresa de uma conta ou de um chat.

## Auto-melhoria por pesquisa (a cada minuto)
A Ahiga pesquisa sozinha como ficar melhor e propõe **3 melhorias**. Você escolhe 1 e ela aplica na hora.

1. **A cada minuto**, se não houver propostas esperando, ela:
   - olha o que anda fraco (respostas com 👎, perguntas recentes, o prompt atual);
   - decide o que pesquisar;
   - **pesquisa na internet** (Tavily/Brave se tiver chave, senão DuckDuckGo e Wikipedia) e lê as páginas;
   - propõe 3 melhorias com as fontes, sem repetir as que já vieram antes.
2. Você escolhe com `/escolher 1|2|3` no `ahiga_termux.py` (ele avisa sozinho quando chegam). Também dá pela rota `POST /melhorias/escolher {"numero": 2}`, com o token de admin.
3. Ela aplica a escolhida, descarta as outras 2 e começa a próxima pesquisa. Se ninguém escolher em 60 min, as propostas expiram e ela pesquisa de novo.

Uma melhoria **nunca mexe no código** dela nem nas regras fixas e termos de uso. Ela só pode:
- **prompt:** acrescentar uma instrução;
- **conhecimento:** acrescentar até 3 fatos à memória;
- **ajuste:** mudar `max_consultadas` (1–6), `temperatura` (0–1,2), `max_tokens` (200–2000), `estilo` (curto, normal ou detalhado) e `pesquisar_sempre`.

**Nas respostas**, ela também pesquisa na internet sozinha quando a pergunta pede: notícias, preços, "hoje", "quem ganhou", "pesquise…", ou sempre, se você escolher o ajuste `pesquisar_sempre`. As fontes aparecem como [1], [2].

Para escolher pelo Termux, ponha o seu `AHIGA_ADMIN_TOKEN` em `"admin_token"` no `config.json` da pasta da Ahiga.

## Testes
```bash
python -m pytest -q
```
