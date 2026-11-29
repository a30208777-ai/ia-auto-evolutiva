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
2. Gere o token da Ahiga com `python -m gateway.gerar_token ahiga listar,inserir,atualizar,contar "*"`.
3. No Render, no serviço **ahiga-gateway**, coloque `SUPABASE_URL`, `SUPABASE_SERVICE_KEY`, `GATEWAY_USUARIOS` (o JSON que o comando mostrou) e `GATEWAY_AHIGA_URL`.
4. No serviço **ahiga**, coloque `AHIGA_GATEWAY_URL` e `AHIGA_GATEWAY_TOKEN` (o token).

O Render muda o IP de saída da Ahiga, então para ela use `"ips": ["*"]` (o token protege). Para você (ex.: celular), use o seu IP.

## Testes
```bash
python -m pytest -q
```
