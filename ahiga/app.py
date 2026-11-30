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
  GET  /melhorias                as 3 melhorias que ela pesquisou e propõe agora + histórico
  POST /melhorias/escolher       escolhe uma das 3   {"numero": 1|2|3}                      [admin]
  POST /melhorias/pesquisar      pesquisa de novo agora (descarta as 3 atuais)             [admin]
  POST /feedback                 👍/👎 numa resposta  {"pergunta","resposta","nota":"bom|ruim","correcao"}
  GET  /evolucao                 versão do prompt e lições aprendidas
[admin] = precisa do cabeçalho  Authorization: Bearer <AHIGA_ADMIN_TOKEN>
"""
import hmac
import threading
import time
from functools import wraps
from urllib.parse import urlparse

from flask import Flask, jsonify, request

from . import (agendador, banco, config, email_aviso, evolucao, licenca, melhorias, pasta,
               provedores, rastreador, revisao)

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


PAGINA = """<!doctype html><html lang="pt-br"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="generator" content="ahiga"><title>Ahiga</title>
<style>body{font-family:system-ui;max-width:720px;margin:auto;padding:16px;background:#111;color:#eee}
#c div{margin:8px 0;padding:10px;border-radius:8px;white-space:pre-wrap}.u{background:#1e3a5f}.a{background:#2a2a2a}
form{display:flex;gap:8px}input{flex:1;padding:10px;border-radius:8px;border:0}button{padding:10px 16px}
small{color:#999}</style></head><body><h2>Ahiga <small>IA auto-evolutiva</small></h2><div id="c"></div>
<form id="f"><input id="m" placeholder="Pergunte algo" autocomplete="off"><button>Enviar</button></form>
<script>const h=[];const c=document.getElementById('c');
function add(t,k){const d=document.createElement('div');d.className=k;d.textContent=t;c.appendChild(d);d.scrollIntoView()}
document.getElementById('f').onsubmit=async e=>{e.preventDefault();const i=document.getElementById('m');const t=i.value.trim();if(!t)return;i.value='';add(t,'u');
const r=await fetch('/chat',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({mensagem:t,historico:h})});
const j=await r.json();const txt=j.resposta||('Erro: '+j.erro);add(txt+(j.fontes?'\\n\\n— consultou: '+j.fontes.join(', '):''),'a');
h.push({role:'user',content:t},{role:'assistant',content:txt});}</script></body></html>"""


@app.get("/")
def inicio():
    return PAGINA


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
