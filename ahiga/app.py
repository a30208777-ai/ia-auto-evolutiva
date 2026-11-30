"""Servidor da Ahiga (Flask).

Rotas:
  GET  /                         página simples de chat
  POST /chat                     conversar com a Ahiga   {"mensagem": "...", "historico": [...]}
  GET  /laranja                  ROTA LARANJA: a Ahiga está rodando? (status completo)
  GET  /vermelho                 ROTA VERMELHA: estado do rastreador + casos
  POST /vermelho/iniciar         abre a rota vermelha agora (a Ahiga também abre sozinha)   [admin]
  POST /vermelho/confirmar/<id>  manda o e-mail de aviso de um caso suspeito                [admin]
  POST /vermelho/resolver/<id>   marca o caso como resolvido (sai do modo economia)         [admin]
  GET  /licenca?dominio=x        o domínio está em modo economia?
  POST /instancias/heartbeat     instâncias da Ahiga avisam em qual domínio rodam
  POST /evoluir                  força um ciclo de auto-evolução                            [admin]
  POST /arquivos                 manda um arquivo (até 50 MB) para a revisão das IAs  (campo "arquivo")
  GET  /arquivos                 arquivos em revisão e o resultado (votos, veredito, lições)
  POST /tick                     uma rodada das tarefas (o Cron Job do Render chama a cada 5 min) [admin]
  POST /revisar                  roda agora: as IAs opinam e o juiz conta os votos          [admin]
  ---- contas (perfil pessoal / perfil comercial) — Authorization: Bearer <sessão ahs_...> ----
  POST /contas                   cria conta {"perfil": "pessoal"|"comercial", "nome", "email", "senha",
                                 "codigo_empresa"?, "ciente"?}  (comercial + código = pessoal-empresarial)
  POST /entrar  POST /sair  GET /eu
  GET|POST /chats   GET /chats/<id>   POST /chats/<id>/mensagens {"mensagem"}   POST /chats/<id>/renomear
  GET|POST /apis    POST /apis/<id>/desativar
  POST /v1/chat                  usar a Ahiga com uma chave de API: Authorization: Bearer ahg_...
  GET  /empresa/membros   GET /empresa/conversas   GET /empresa/conversas/<id>
  POST /empresa/convite (novo código)   POST /empresa/membros/<id>/desativar
  GET  /melhorias                as 3 melhorias que ela pesquisou e propõe agora + histórico
  POST /melhorias/escolher       escolhe uma das 3   {"numero": 1|2|3}                      [admin]
  POST /melhorias/pesquisar      pesquisa de novo agora (descarta as 3 atuais)             [admin]
  POST /feedback                 👍/👎 numa resposta  {"pergunta","resposta","nota":"bom|ruim","correcao"}
  GET  /evolucao                 versão do prompt e lições aprendidas
[admin] = precisa do cabeçalho  Authorization: Bearer <AHIGA_ADMIN_TOKEN>
"""
import hmac
import os
import threading
import time
from functools import wraps
from urllib.parse import urlparse

from flask import Flask, jsonify, request

from . import (agendador, banco, config, contas, email_aviso, evolucao, licenca, melhorias,
               pasta, provedores, rastreador, revisao)

INICIO = time.time()
app = Flask(__name__)
MAX_ARQUIVO = 50 * 1024 * 1024
app.config["MAX_CONTENT_LENGTH"] = MAX_ARQUIVO + 1024 * 1024


@app.errorhandler(413)
def _grande_demais(_e):
    return jsonify(erro="arquivo maior que 50 MB"), 413


@app.after_request
def _marca(resp):
    # Marca que a rota vermelha usa para reconhecer a Ahiga em outros servidores.
    resp.headers["X-Ahiga"] = "1"
    resp.headers["X-Powered-By"] = "ahiga"
    resp.headers.setdefault("Access-Control-Allow-Origin", "*")
    resp.headers.setdefault("Access-Control-Allow-Headers", "Content-Type, Authorization")
    return resp


def admin(f):
    @wraps(f)
    def w(*a, **kw):
        token = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        if not config.ADMIN_TOKEN:
            return jsonify(erro="defina AHIGA_ADMIN_TOKEN no .env para usar esta rota"), 503
        if not hmac.compare_digest(token, config.ADMIN_TOKEN):
            return jsonify(erro="não autorizado"), 401
        return f(*a, **kw)
    return w


def _dominio_do_pedido():
    if config.DOMINIO_INSTANCIA:
        return config.DOMINIO_INSTANCIA
    origem = request.headers.get("Origin") or request.headers.get("Referer") or ""
    return rastreador.dominio_de(origem) if origem else ""


PAGINA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pagina.html")


@app.get("/")
def inicio():
    with open(PAGINA, encoding="utf-8") as f:
        return f.read()


@app.errorhandler(contas.ErroConta)
def _erro_conta(e):
    return jsonify(erro=str(e)), e.cod


def _token():
    return request.headers.get("Authorization", "").removeprefix("Bearer ").strip()


def logado(f):
    """Exige sessão (ahs_...). Passa a conta como primeiro argumento."""
    @wraps(f)
    def w(*a, **kw):
        c, api = contas.por_token(_token())
        if not c or api:
            return jsonify(erro="faça login (POST /entrar) e mande Authorization: Bearer <sessão>"), 401
        return f(c, *a, **kw)
    return w


def _responder(texto, historico):
    economia = licenca.em_economia(_dominio_do_pedido())
    res = evolucao.responder(texto, historico, economia=economia)
    res["resposta"], salvos = pasta.aplicar_salvamentos(res["resposta"])
    if salvos:
        res["salvos"] = salvos
    return res


def _texto_pedido():
    msg = str((request.get_json(silent=True) or {}).get("mensagem") or "").strip()[:8000]
    if not msg:
        raise contas.ErroConta('mande {"mensagem": "..."}')
    return msg


@app.post("/contas")
def contas_criar():
    d = request.get_json(silent=True) or {}
    c = contas.criar(d.get("perfil"), d.get("nome"), d.get("email"), d.get("senha"),
                     d.get("codigo_empresa"), bool(d.get("ciente")))
    token, c = contas.entrar(d.get("email"), d.get("senha"), d.get("perfil"))
    return jsonify(ok=True, conta=c, sessao=token), 201


@app.post("/entrar")
def contas_entrar():
    d = request.get_json(silent=True) or {}
    token, c = contas.entrar(d.get("email"), d.get("senha"), d.get("perfil"))
    return jsonify(ok=True, conta=c, sessao=token)


@app.post("/sair")
def contas_sair():
    contas.sair(_token())
    return jsonify(ok=True)


@app.get("/eu")
@logado
def eu(c):
    return jsonify(conta=contas.publica(c))


def _aviso_chat(c, ch):
    if ch.get("empresa_id"):
        emp = contas.conta(ch["empresa_id"])
        return f"Esta conversa é visível para a empresa {emp['nome'] if emp else ''}."
    return None


@app.get("/chats")
@logado
def chats_listar(c):
    return jsonify(chats=[dict(ch, aviso=_aviso_chat(c, ch)) for ch in contas.meus_chats(c)])


@app.post("/chats")
@logado
def chats_criar(c):
    ch = contas.criar_chat(c, (request.get_json(silent=True) or {}).get("titulo", ""))
    return jsonify(chat=dict(ch, aviso=_aviso_chat(c, ch))), 201


@app.get("/chats/<chat_id>")
@logado
def chats_ver(c, chat_id):
    ch = contas.chat(c, chat_id)
    return jsonify(chat=dict(ch, aviso=_aviso_chat(c, ch)), mensagens=contas.mensagens(chat_id))


@app.post("/chats/<chat_id>/mensagens")
@logado
def chats_mensagem(c, chat_id):
    try:
        return jsonify(contas.conversar(c, chat_id, _texto_pedido(), _responder))
    except provedores.ErroIA as e:
        return jsonify(erro=str(e)), 503


@app.post("/chats/<chat_id>/renomear")
@logado
def chats_renomear(c, chat_id):
    titulo = str((request.get_json(silent=True) or {}).get("titulo") or "").strip()
    if not titulo:
        raise contas.ErroConta('mande {"titulo": "..."}')
    return jsonify(chat=contas.renomear_chat(c, chat_id, titulo))


@app.get("/apis")
@logado
def apis_listar(c):
    return jsonify(apis=contas.minhas_apis(c))


@app.post("/apis")
@logado
def apis_criar(c):
    chave, api = contas.criar_api(c, (request.get_json(silent=True) or {}).get("nome", ""))
    return jsonify(api=api, chave=chave,
                   aviso="Guarde a chave agora: ela não aparece de novo."), 201


@app.post("/apis/<api_id>/desativar")
@logado
def apis_desativar(c, api_id):
    contas.desativar_api(c, api_id)
    return jsonify(ok=True)


@app.post("/v1/chat")
def api_chat():
    """Usar a Ahiga com uma chave de API. Cada chave guarda as conversas num chat próprio."""
    c, api = contas.por_token(_token())
    if not c or not api:
        return jsonify(erro="chave de API inválida (Authorization: Bearer ahg_...)"), 401
    ch = contas.chat_da_api(c, api)
    try:
        res = contas.conversar(c, ch["id"], _texto_pedido(), _responder)
    except provedores.ErroIA as e:
        return jsonify(erro=str(e)), 503
    return jsonify(resposta=res["resposta"], chat_id=ch["id"], fontes=res.get("fontes"),
                   aviso=_aviso_chat(c, ch))


@app.get("/empresa/membros")
@logado
def empresa_membros(c):
    return jsonify(membros=contas.membros(c), codigo_convite=c.get("codigo_convite"))


@app.post("/empresa/convite")
@logado
def empresa_convite(c):
    return jsonify(codigo_convite=contas.novo_codigo_convite(c))


@app.get("/empresa/conversas")
@logado
def empresa_conversas(c):
    return jsonify(conversas=contas.conversas_da_empresa(c))


@app.get("/empresa/conversas/<chat_id>")
@logado
def empresa_conversa(c, chat_id):
    if c["tipo"] != "empresa":
        raise contas.ErroConta("só contas de empresa", 403)
    ch = contas.chat(c, chat_id)
    dono = contas.conta(ch["conta_id"])
    return jsonify(chat=ch, usuario=contas.publica(dono), mensagens=contas.mensagens(chat_id))


@app.post("/empresa/membros/<membro_id>/desativar")
@logado
def empresa_desativar(c, membro_id):
    contas.desativar_membro(c, membro_id)
    return jsonify(ok=True)


@app.post("/chat")
def chat():
    dados = request.get_json(silent=True) or {}
    msg = str(dados.get("mensagem") or "").strip()[:8000]
    if not msg:
        return jsonify(erro="mande {\"mensagem\": \"...\"}"), 400
    economia = licenca.em_economia(_dominio_do_pedido())
    try:
        res = evolucao.responder(msg, dados.get("historico") or [], economia=economia)
    except provedores.ErroIA as e:
        return jsonify(erro=str(e)), 503
    res["resposta"], salvos = pasta.aplicar_salvamentos(res["resposta"])
    if salvos:
        res["salvos"] = salvos
    return jsonify(res)


@app.get("/laranja")
def laranja():
    """Rota laranja: confirma que a Ahiga está rodando e mostra a saúde de cada parte."""
    b = banco.banco()
    try:
        licoes = b.contar("ahiga_licoes")
        casos = b.listar("ahiga_casos")
        banco_ok = True
    except Exception as e:
        licoes, casos, banco_ok = 0, [], f"erro: {e}"
    versao, _ = evolucao.prompt_atual()
    contagem = {}
    for c in casos:
        contagem[c["status"]] = contagem.get(c["status"], 0) + 1
    return jsonify(
        rota="laranja", ia=config.NOME_IA, rodando=True,
        nome_da_ia=config.NOME_IA, status="ahiga está rodando",
        online_ha_segundos=int(time.time() - INICIO),
        banco={"tipo": b.nome, "ok": banco_ok},
        ias_consultadas=[p[0] for p in provedores.disponiveis()],
        evolucao={"versao_prompt": versao, "licoes": licoes, **evolucao.estado()},
        rota_vermelha={**rastreador.estado(), "casos": contagem},
        email_configurado=email_aviso.configurado(),
        modo_economia=licenca.em_economia(config.DOMINIO_INSTANCIA) if config.DOMINIO_INSTANCIA else False,
        agendador=agendador.estado(),
        revisao=revisao.estado(),
        pasta={"ligada": pasta.ligada(), "caminho": pasta.caminho_pasta() if pasta.ligada() else None},
        melhorias={**melhorias.estado(), "esperando_escolha": len(melhorias.pendentes())},
    )


@app.get("/vermelho")
def vermelho():
    casos = banco.banco().listar("ahiga_casos", ordem="criado_em", desc=True)
    publicos = [{k: c.get(k) for k in ("id", "dominio", "status", "prova_forte", "criado_em",
                                       "avisado_em", "prazo")} for c in casos]
    detalhado = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    if config.ADMIN_TOKEN and hmac.compare_digest(detalhado, config.ADMIN_TOKEN):
        publicos = casos
    return jsonify(rota="vermelho", rastreador=rastreador.estado(), casos=publicos)


@app.post("/vermelho/iniciar")
@admin
def vermelho_iniciar():
    dados = request.get_json(silent=True) or {}
    if rastreador.estado()["rodando"]:
        return jsonify(ok=False, motivo="já está rodando"), 409
    threading.Thread(target=rastreador.rodar, daemon=True,
                     kwargs={"sites": dados.get("sites"), "max_paginas": dados.get("max_paginas")}
                     ).start()
    return jsonify(ok=True, mensagem="rota vermelha aberta; acompanhe em GET /vermelho")


@app.post("/vermelho/confirmar/<caso_id>")
@admin
def vermelho_confirmar(caso_id):
    dados = request.get_json(silent=True) or {}
    if dados.get("email"):
        banco.banco().atualizar("ahiga_casos", caso_id, {"email": dados["email"],
                                                          "status": "suspeito"})
    r = licenca.avisar(caso_id)
    return jsonify(r), (200 if r["ok"] else 400)


@app.post("/vermelho/resolver/<caso_id>")
@admin
def vermelho_resolver(caso_id):
    linha = licenca.resolver(caso_id)
    return (jsonify(ok=True, caso=linha) if linha else (jsonify(ok=False), 404))


@app.get("/licenca")
def licenca_rota():
    dominio = request.args.get("dominio", "")
    eco = licenca.em_economia_local(dominio)
    return jsonify(dominio=dominio, economia=eco, aviso=config.AVISO_ECONOMIA if eco else None)


@app.post("/instancias/heartbeat")
def heartbeat():
    dados = request.get_json(silent=True) or {}
    dominio = rastreador.dominio_de(str(dados.get("dominio") or ""))
    if not dominio:
        return jsonify(erro="falta dominio"), 400
    b = banco.banco()
    existente = next(iter(b.listar("ahiga_instancias", {"dominio": dominio})), None)
    campos = {"dominio": dominio, "visto_em": time.time(),
              "email": str(dados.get("email") or "")[:200] or None}
    if existente:
        b.atualizar("ahiga_instancias", existente["id"], campos)
    else:
        b.inserir("ahiga_instancias", campos)
    return jsonify(ok=True, economia=licenca.em_economia_local(dominio))


@app.post("/evoluir")
@admin
def evoluir():
    return jsonify(evolucao.evoluir())


@app.post("/arquivos")
def arquivos_enviar():
    f = request.files.get("arquivo")
    if not f or not f.filename:
        return jsonify(erro='mande o arquivo no campo "arquivo" (multipart/form-data)'), 400
    conteudo = f.read(MAX_ARQUIVO + 1)
    if len(conteudo) > MAX_ARQUIVO:
        return jsonify(erro="arquivo maior que 50 MB"), 413
    if not conteudo:
        return jsonify(erro="arquivo vazio"), 400
    try:
        linha = banco.banco().enviar_arquivo(f.filename, f.mimetype, conteudo)
    except banco.ErroGateway as e:
        return jsonify(erro=str(e)), 502
    tem_texto = revisao.extrair_texto(f.filename, f.mimetype, conteudo) is not None
    return jsonify(ok=True, id=linha["id"], nome=linha["nome"], tamanho=linha["tamanho"],
                   status=linha["status"],
                   aviso=None if tem_texto else
                   "guardado, mas as IAs só conseguem revisar texto, código, PDF e DOCX")


@app.get("/arquivos")
def arquivos_listar():
    campos = ("id", "nome", "tipo", "tamanho", "status", "votos", "veredito", "licao",
              "criado_em", "julgado_em", "usuario")
    linhas = banco.banco().listar("ahiga_arquivos", ordem="criado_em", desc=True, limite=50)
    return jsonify(arquivos=[{k: a.get(k) for k in campos} for a in linhas],
                   revisao=revisao.estado())


@app.post("/tick")
@admin
def tick():
    """Chamado pelo Cron Job do Render a cada 5 min: faz as tarefas que estão na hora."""
    return jsonify(feito=agendador.passo(), agendador=agendador.estado())


@app.post("/revisar")
@admin
def revisar():
    return jsonify(revisao.ciclo())


def _melhoria_publica(m):
    return {k: m.get(k) for k in ("id", "numero", "titulo", "descricao", "tipo", "conteudo",
                                  "ajustes", "fontes", "status", "criado_em", "aplicado_em")}


@app.get("/melhorias")
def melhorias_ver():
    return jsonify(
        propostas=[_melhoria_publica(m) for m in melhorias.pendentes()],
        ajustes_em_vigor=melhorias.ajustes_atuais(),
        historico=[_melhoria_publica(m) for m in melhorias.historico(20)
                   if m["status"] in ("aplicada", "erro")],
        estado=melhorias.estado(),
        a_cada_minutos=melhorias.INTERVALO_MIN)


@app.post("/melhorias/escolher")
@admin
def melhorias_escolher():
    d = request.get_json(silent=True) or {}
    r = melhorias.escolher(numero=d.get("numero"), id_=d.get("id"))
    return jsonify(r), (200 if r["ok"] else 400)


@app.post("/melhorias/pesquisar")
@admin
def melhorias_pesquisar():
    return jsonify(melhorias.ciclo(forcar=True))


@app.post("/feedback")
def feedback():
    d = request.get_json(silent=True) or {}
    if not d.get("pergunta") or not d.get("resposta") or not d.get("nota"):
        return jsonify(erro='mande {"pergunta", "resposta", "nota": "bom|ruim", "correcao"?}'), 400
    try:
        return jsonify(revisao.aprender_com_feedback(str(d["pergunta"]), str(d["resposta"]),
                                                     d["nota"], str(d.get("correcao") or "")))
    except provedores.ErroIA as e:
        return jsonify(erro=str(e)), 503


@app.get("/evolucao")
def ver_evolucao():
    versao, texto = evolucao.prompt_atual()
    return jsonify(versao=versao, prompt=texto,
                   licoes=[l["licao"] for l in evolucao.licoes_recentes(30)])


def criar_app(iniciar_agendador=True):
    if iniciar_agendador and config.AGENDADOR_LIGADO:
        agendador.iniciar()
    return app
