"""GATEWAY da Ahiga (roda no Render). É o ÚNICO que fala com o Supabase.

A Ahiga (e qualquer outro cliente) manda para POST /executar:
    Authorization: Bearer <token do usuário>
    {"usuario": "ahiga", "ip": "<ip de quem pede>", "texto": <operação>}
ou, para falar com as IAs:
    {"usuario": "dono", "ip": "...", "mensagem": "texto para as IAs"}

O gateway confere, nesta ordem:
  1. usuário existe e o token bate (guardamos só o SHA-256 do token);
  2. o IP REAL da conexão está na lista de IPs do usuário E é igual ao "ip" enviado;
  3. o usuário tem permissão para aquela ação;
  4. a operação é uma das permitidas: listar | inserir | atualizar (por id) | contar.
     NÃO EXISTE apagar, nem SQL livre. Tabela e colunas passam por lista branca.
Tudo que chega (aceito ou recusado) fica registrado em ahiga_auditoria.
Muitos erros de senha seguidos do mesmo IP = bloqueio de 15 min.

Usuários (variável GATEWAY_USUARIOS, JSON):
  {"ahiga": {"token_sha256": "...", "ips": ["*"], "permissoes": ["listar","inserir","atualizar","contar"]},
   "dono":  {"token_sha256": "...", "ips": ["1.2.3.4"], "permissoes": ["listar","contar","mensagem"]}}
Gerar token + hash:  python -m gateway.gerar_token
"""
import hashlib
import hmac
import json
import os
import re
import sys
import threading
import time

import requests
from flask import Flask, jsonify, request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ahiga import config  # noqa: E402  (carrega o .env)
from ahiga.banco import BancoLocal, BancoSupabase  # noqa: E402

# Colunas que cada tabela aceita (qualquer outra coisa é recusada).
TABELAS = {
    "ahiga_licoes": {"id", "criado_em", "licao", "pergunta", "melhor_ia", "juiz"},
    "ahiga_prompts": {"id", "criado_em", "versao", "texto", "mudancas", "autor"},
    "ahiga_casos": {"id", "criado_em", "dominio", "email", "status", "prova_forte", "marcas",
                    "pago", "paginas", "avisado_em", "prazo", "economia_em", "resolvido_em",
                    "motivo", "via", "erro"},
    "ahiga_instancias": {"id", "criado_em", "dominio", "email", "visto_em"},
    "ahiga_visitados": {"id", "criado_em", "dominio", "marcas", "pago"},
}
# Tabelas que podem ser atualizadas (as outras só recebem linhas novas).
ATUALIZAVEIS = {"ahiga_casos", "ahiga_instancias"}
# Campos que nunca mudam depois de criados.
IMUTAVEIS = {"id", "criado_em"}
ACOES = {"listar", "inserir", "atualizar", "contar"}
LIMITE_MAX = 500
STATUS_VALIDOS = {"suspeito", "avisado", "economia", "resolvido", "sem_email", "erro_email"}

MAX_FALHAS, BLOQUEIO_S = 10, 900
_falhas = {}  # ip -> [quantas, desde]
_trava = threading.Lock()

app = Flask(__name__)
_banco = None


class Recusado(Exception):
    def __init__(self, msg, cod=400):
        super().__init__(msg)
        self.cod = cod


def banco():
    global _banco
    if _banco is None:
        if config.SUPABASE_URL and config.SUPABASE_KEY:
            _banco = BancoSupabase(config.SUPABASE_URL, config.SUPABASE_KEY)
        else:  # sem Supabase ainda: o gateway guarda em JSON (útil para testar)
            _banco = BancoLocal(os.environ.get("GATEWAY_DADOS_DIR", "dados_gateway"))
    return _banco


def trocar_banco(novo):
    global _banco
    _banco = novo


def usuarios():
    try:
        return json.loads(os.environ.get("GATEWAY_USUARIOS", "{}"))
    except json.JSONDecodeError:
        return {}


def ip_real():
    """IP de quem conectou. No Render o cliente pode inventar X-Forwarded-For, mas o proxy do
    Render ACRESCENTA o IP verdadeiro no fim — então usamos o ÚLTIMO item, não o primeiro."""
    cab = os.environ.get("GATEWAY_CABECALHO_IP", "X-Forwarded-For")
    valor = request.headers.get(cab, "")
    if valor:
        return valor.split(",")[-1].strip()
    return request.remote_addr or ""


def _bloqueado(ip):
    with _trava:
        n, desde = _falhas.get(ip, (0, 0))
        if n >= MAX_FALHAS and time.time() - desde < BLOQUEIO_S:
            return True
        if time.time() - desde >= BLOQUEIO_S:
            _falhas.pop(ip, None)
        return False


def _falhou(ip):
    with _trava:
        n, desde = _falhas.get(ip, (0, time.time()))
        _falhas[ip] = (n + 1, desde)


def autenticar(corpo, ip):
    if _bloqueado(ip):
        raise Recusado("muitas tentativas erradas; tente em 15 min", 429)
    nome = str(corpo.get("usuario") or "")
    u = usuarios().get(nome)
    token = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    hash_ = hashlib.sha256(token.encode()).hexdigest()
    if not u or not token or not hmac.compare_digest(hash_, str(u.get("token_sha256", ""))):
        _falhou(ip)
        raise Recusado("usuário ou token inválido", 401)
    ips = u.get("ips") or []
    if "*" not in ips and ip not in ips:
        raise Recusado(f"IP {ip} não autorizado para '{nome}'", 403)
    enviado = str(corpo.get("ip") or "")
    if not enviado:
        raise Recusado("falta o campo 'ip' (consulte GET /meu-ip)", 400)
    if enviado != ip:
        raise Recusado(f"IP enviado ({enviado}) diferente do IP real ({ip})", 403)
    return nome, set(u.get("permissoes") or [])


def _escalar(v):
    return v is None or isinstance(v, (str, int, float, bool))


def _limpar_dados(tabela, dados):
    if not isinstance(dados, dict) or not dados:
        raise Recusado("'dados' precisa ser um objeto com campos")
    ruins = set(dados) - TABELAS[tabela]
    if ruins:
        raise Recusado(f"colunas não permitidas em {tabela}: {sorted(ruins)}")
    for k, v in dados.items():
        if isinstance(v, str) and len(v) > 5000:
            raise Recusado(f"campo {k} grande demais")
        if isinstance(v, list) and (len(v) > 50 or not all(_escalar(x) for x in v)):
            raise Recusado(f"lista inválida em {k}")
        if isinstance(v, dict):
            raise Recusado(f"objeto não permitido em {k}")
    if "status" in dados and dados["status"] not in STATUS_VALIDOS:
        raise Recusado("status inválido")
    return dados


def validar(op):
    """Transforma o 'texto' em uma operação segura ou recusa."""
    if isinstance(op, str):
        try:
            op = json.loads(op)
        except json.JSONDecodeError:
            raise Recusado("'texto' precisa ser JSON, ex.: "
                           '{"acao":"listar","tabela":"ahiga_casos"}')
    if not isinstance(op, dict):
        raise Recusado("'texto' inválido")
    acao, tabela = op.get("acao"), op.get("tabela")
    if acao not in ACOES:
        raise Recusado(f"ação '{acao}' não existe. Permitidas: {sorted(ACOES)} (apagar NÃO existe)")
    if tabela not in TABELAS:
        raise Recusado(f"tabela '{tabela}' não permitida")
    if acao == "listar":
        filtros = op.get("filtros") or {}
        if not isinstance(filtros, dict) or set(filtros) - TABELAS[tabela] or \
                not all(_escalar(v) for v in filtros.values()):
            raise Recusado("filtros inválidos")
        ordem = op.get("ordem")
        if ordem is not None and ordem not in TABELAS[tabela]:
            raise Recusado("ordem inválida")
        limite = op.get("limite") or LIMITE_MAX
        if not isinstance(limite, int) or limite < 1:
            raise Recusado("limite inválido")
        return {"acao": acao, "tabela": tabela, "filtros": filtros, "ordem": ordem,
                "desc": bool(op.get("desc")), "limite": min(limite, LIMITE_MAX)}
    if acao == "inserir":
        dados = _limpar_dados(tabela, op.get("dados"))
        if not re.fullmatch(r"[0-9a-f]{32}", str(dados.get("id", ""))):
            raise Recusado("id precisa ser 32 caracteres hex")
        return {"acao": acao, "tabela": tabela, "dados": dados}
    if acao == "atualizar":
        if tabela not in ATUALIZAVEIS:
            raise Recusado(f"{tabela} não pode ser alterada, só receber linhas novas")
        id_ = str(op.get("id") or "")
        if not re.fullmatch(r"[0-9a-f]{32}", id_):
            raise Recusado("atualizar precisa de um 'id' válido (uma linha por vez)")
        dados = _limpar_dados(tabela, op.get("dados"))
        if set(dados) & IMUTAVEIS:
            raise Recusado("id e criado_em não podem mudar")
        return {"acao": acao, "tabela": tabela, "id": id_, "dados": dados}
    return {"acao": "contar", "tabela": tabela}


def rodar(op):
    b = banco()
    if op["acao"] == "listar":
        return b.listar(op["tabela"], op["filtros"], op["ordem"], op["desc"], op["limite"])
    if op["acao"] == "inserir":
        return b.inserir(op["tabela"], op["dados"])
    if op["acao"] == "atualizar":
        return b.atualizar(op["tabela"], op["id"], op["dados"])
    return b.contar(op["tabela"])


def falar_com_ias(mensagem):
    url = os.environ.get("GATEWAY_AHIGA_URL", "").rstrip("/")
    if not url:
        raise Recusado("GATEWAY_AHIGA_URL não configurada", 503)
    try:
        r = requests.post(url + "/chat", json={"mensagem": mensagem[:8000]}, timeout=180)
        return r.json()
    except (requests.RequestException, ValueError) as e:
        raise Recusado(f"Ahiga fora do ar: {e}", 502)


def auditar(usuario, ip, acao, tabela, ok, detalhe=""):
    try:
        banco().inserir("ahiga_auditoria", {"usuario": usuario[:60], "ip": ip[:60],
                                            "acao": acao, "tabela": tabela, "ok": ok,
                                            "detalhe": str(detalhe)[:300]})
    except Exception:
        pass  # auditoria nunca derruba o pedido


@app.get("/")
@app.get("/saude")
def saude():
    return jsonify(ok=True, servico="ahiga-gateway",
                   supabase=bool(config.SUPABASE_URL and config.SUPABASE_KEY))


@app.get("/meu-ip")
def meu_ip():
    return jsonify(ip=ip_real())


@app.post("/executar")
def executar():
    ip = ip_real()
    corpo = request.get_json(silent=True) or {}
    usuario = str(corpo.get("usuario") or "?")
    acao, tabela = "?", None
    try:
        usuario, permissoes = autenticar(corpo, ip)
        if corpo.get("mensagem") is not None:
            acao = "mensagem"
            if "mensagem" not in permissoes:
                raise Recusado("sem permissão para mandar mensagem às IAs", 403)
            res = falar_com_ias(str(corpo["mensagem"]))
        else:
            if "texto" not in corpo:
                raise Recusado("mande 'texto' (operação) ou 'mensagem' (para as IAs)")
            op = validar(corpo["texto"])
            acao, tabela = op["acao"], op["tabela"]
            if acao not in permissoes:
                raise Recusado(f"'{usuario}' não tem permissão para {acao}", 403)
            res = rodar(op)
    except Recusado as e:
        auditar(usuario, ip, acao, tabela, False, e)
        return jsonify(ok=False, erro=str(e)), e.cod
    except requests.HTTPError as e:
        auditar(usuario, ip, acao, tabela, False, e)
        return jsonify(ok=False, erro="o Supabase recusou a operação"), 502
    if acao != "listar":  # leituras são muitas; registra só escrita e mensagens
        auditar(usuario, ip, acao, tabela, True)
    return jsonify(ok=True, resultado=res)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8090)))
