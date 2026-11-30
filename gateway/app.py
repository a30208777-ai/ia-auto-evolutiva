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

Usuários:
  - "ahiga": basta pôr a MESMA senha em AHIGA_GATEWAY_TOKEN nos dois serviços do Render
    (no painel: Environment -> Generate em um, copiar para o outro). Mínimo 24 caracteres.
  - outros usuários (opcional, avançado): GATEWAY_USUARIOS em JSON, ex.:
    {"dono": {"token_sha256": "<sha256 do token>", "ips": ["1.2.3.4"],
              "permissoes": ["listar","contar","mensagem"]}}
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
from ahiga import banco as _b  # noqa: E402
from ahiga.banco import BancoLocal, BancoSupabase  # noqa: E402

# Colunas que cada tabela aceita (qualquer outra coisa é recusada).
TABELAS = {
    "ahiga_licoes": {"id", "criado_em", "licao", "pergunta", "melhor_ia", "juiz", "origem"},
    "ahiga_prompts": {"id", "criado_em", "versao", "texto", "mudancas", "autor"},
    "ahiga_casos": {"id", "criado_em", "dominio", "email", "status", "prova_forte", "marcas",
                    "pago", "paginas", "avisado_em", "prazo", "economia_em", "resolvido_em",
                    "motivo", "via", "erro"},
    "ahiga_instancias": {"id", "criado_em", "dominio", "email", "visto_em"},
    "ahiga_visitados": {"id", "criado_em", "dominio", "marcas", "pago"},
    "ahiga_arquivos": {"id", "criado_em", "usuario", "nome", "tipo", "tamanho", "sha256",
                       "caminho", "status", "votos", "veredito", "licao", "julgado_em",
                       "backup_em"},
    "ahiga_opinioes": {"id", "criado_em", "arquivo_id", "usuario", "ia", "veredito",
                       "comentario"},
    "ahiga_melhorias": {"id", "criado_em", "lote", "numero", "titulo", "descricao", "tipo",
                        "conteudo", "ajustes", "fontes", "status", "autor", "aplicado_em",
                        "erro"},
    "ahiga_contas": {"id", "criado_em", "tipo", "nome", "email", "senha_hash", "empresa_id",
                     "ciente_empresa_em", "codigo_convite", "ativo"},
    "ahiga_sessoes": {"id", "criado_em", "conta_id", "token_sha256", "expira_em"},
    "ahiga_chats": {"id", "criado_em", "conta_id", "empresa_id", "titulo", "origem",
                    "atualizado_em"},
    "ahiga_mensagens": {"id", "criado_em", "chat_id", "conta_id", "papel", "conteudo"},
    "ahiga_apis": {"id", "criado_em", "conta_id", "nome", "prefixo", "chave_sha256", "ativa",
                   "usado_em"},
}
# Tabelas que podem ser atualizadas, e QUAIS colunas (as outras só recebem linhas novas).
ATUALIZAVEIS = {
    "ahiga_casos": TABELAS["ahiga_casos"],
    "ahiga_instancias": TABELAS["ahiga_instancias"],
    # o arquivo em si (dono, nome, caminho, tamanho, hash) nunca muda; só o julgamento
    "ahiga_arquivos": {"status", "votos", "veredito", "licao", "julgado_em"},
    # a proposta em si não muda depois de criada; só o que aconteceu com ela
    "ahiga_melhorias": {"status", "aplicado_em", "erro"},
    # tipo, e-mail e empresa de uma conta nunca mudam (ninguém troca de empresa por update)
    "ahiga_contas": {"nome", "senha_hash", "codigo_convite", "ativo"},
    "ahiga_sessoes": {"expira_em"},
    # a empresa dona de um chat é fixa: o chat não "foge" da empresa nem entra em outra
    "ahiga_chats": {"titulo", "atualizado_em"},
    "ahiga_apis": {"ativa", "usado_em", "nome"},
}
VALORES = {  # valores aceitos em colunas específicas
    ("ahiga_contas", "tipo"): {"pessoal", "empresa", "empresarial"},
    ("ahiga_chats", "origem"): {"site", "api"},
    ("ahiga_mensagens", "papel"): {"user", "assistant"},
}
# Tabelas onde clientes NÃO inserem direto (arquivo novo só por POST /arquivo).
SO_PELO_GATEWAY = {"ahiga_arquivos"}
VEREDITOS = {"aprender", "ignorar", "perigoso"}
# Campos que nunca mudam depois de criados.
IMUTAVEIS = {"id", "criado_em"}
ACOES = {"listar", "inserir", "atualizar", "contar"}
LIMITE_MAX = 500
STATUS_VALIDOS = {
    "ahiga_casos": {"suspeito", "avisado", "economia", "resolvido", "sem_email", "erro_email"},
    "ahiga_arquivos": {"em_revisao", "aprovado", "ignorado", "perigoso", "sem_texto"},
    "ahiga_melhorias": {"proposta", "aplicada", "descartada", "expirada", "erro"},
}
MAX_ARQUIVO = 50 * 1024 * 1024
app_config_max = MAX_ARQUIVO + 1024 * 1024

MAX_FALHAS, BLOQUEIO_S = 10, 900
_falhas = {}  # ip -> [quantas, desde]
_trava = threading.Lock()

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = app_config_max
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


PERMISSOES_AHIGA = ["listar", "inserir", "atualizar", "contar", "arquivos"]


def usuarios():
    try:
        todos = json.loads(os.environ.get("GATEWAY_USUARIOS", "{}"))
    except json.JSONDecodeError:
        todos = {}
    token = os.environ.get("AHIGA_GATEWAY_TOKEN", "")
    if len(token) >= 24:  # senha curta não vale: seria fácil de adivinhar
        todos.setdefault("ahiga", {"token_sha256": hashlib.sha256(token.encode()).hexdigest(),
                                   "ips": ["*"], "permissoes": PERMISSOES_AHIGA})
    return todos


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
        if (tabela, k) in VALORES and v not in VALORES[(tabela, k)]:
            raise Recusado(f"valor inválido em {k}")
        limite_txt = 20000 if (tabela, k) == ("ahiga_mensagens", "conteudo") else 5000
        if isinstance(v, str) and len(v) > limite_txt:
            raise Recusado(f"campo {k} grande demais")
        if isinstance(v, list) and (len(v) > 50 or not all(
                _escalar(x) and not (isinstance(x, str) and len(x) > 500) for x in v)):
            raise Recusado(f"lista inválida em {k}")
        if isinstance(v, dict):
            if k == "votos":
                ok = all(isinstance(x, int) for x in v.values())
            elif k == "ajustes":
                ok = all(_escalar(x) and not (isinstance(x, str) and len(x) > 30) for x in v.values())
            else:
                ok = False
            if not ok or len(v) > 10 or not all(isinstance(c, str) and len(c) < 30 for c in v):
                raise Recusado(f"objeto não permitido em {k}")
    if "status" in dados and dados["status"] not in STATUS_VALIDOS.get(tabela, set()):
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
        offset = op.get("offset") or 0
        if not isinstance(offset, int) or offset < 0:
            raise Recusado("offset inválido")
        return {"acao": acao, "tabela": tabela, "filtros": filtros, "ordem": ordem,
                "desc": bool(op.get("desc")), "limite": min(limite, LIMITE_MAX), "offset": offset}
    if acao == "inserir":
        if tabela in SO_PELO_GATEWAY:
            raise Recusado(f"{tabela}: use a rota própria (POST /arquivo)")
        dados = _limpar_dados(tabela, op.get("dados"))
        if tabela == "ahiga_opinioes" and dados.get("veredito") not in VEREDITOS:
            raise Recusado(f"veredito precisa ser um de {sorted(VEREDITOS)}")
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
        proibidas = set(dados) - ATUALIZAVEIS[tabela]
        if proibidas:
            raise Recusado(f"colunas que não podem mudar em {tabela}: {sorted(proibidas)}")
        return {"acao": acao, "tabela": tabela, "id": id_, "dados": dados}
    return {"acao": "contar", "tabela": tabela}


def rodar(op, usuario):
    b = banco()
    if op["acao"] == "inserir" and op["tabela"] == "ahiga_opinioes":
        d = op["dados"]
        arq = b.listar("ahiga_arquivos", {"id": str(d.get("arquivo_id", ""))}, limite=1)
        if not arq:
            raise Recusado("arquivo não existe")
        if arq[0]["status"] != "em_revisao":
            raise Recusado("esse arquivo já foi julgado")
        # quem vota é o usuário autenticado, e o id vem dele: impossível votar 2x ou por outro
        d["usuario"] = usuario
        d["id"] = _b.id_opiniao(d["arquivo_id"], usuario, str(d.get("ia", "")))
        try:
            return b.inserir("ahiga_opinioes", d)
        except _b.JaExiste:
            raise Recusado("essa IA já deu opinião sobre esse arquivo", 409)
    if op["acao"] == "listar":
        return b.listar(op["tabela"], op["filtros"], op["ordem"], op["desc"], op["limite"],
                        op.get("offset", 0))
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
            res = rodar(op, usuario)
    except Recusado as e:
        auditar(usuario, ip, acao, tabela, False, e)
        return jsonify(ok=False, erro=str(e)), e.cod
    except requests.HTTPError as e:
        auditar(usuario, ip, acao, tabela, False, e)
        return jsonify(ok=False, erro="o Supabase recusou a operação"), 502
    if acao != "listar":  # leituras são muitas; registra só escrita e mensagens
        auditar(usuario, ip, acao, tabela, True)
    return jsonify(ok=True, resultado=res)


def _autorizar(corpo, permissao):
    ip = ip_real()
    usuario, permissoes = autenticar(corpo, ip)
    if permissao not in permissoes:
        raise Recusado(f"'{usuario}' não tem permissão para {permissao}", 403)
    return usuario, ip


@app.post("/arquivo")
def arquivo_enviar():
    """Recebe um arquivo (até 50 MB), guarda no bucket ahiga-revisao e abre a revisão."""
    corpo = request.form.to_dict()
    usuario, ip = str(corpo.get("usuario") or "?"), ip_real()
    try:
        usuario, ip = _autorizar(corpo, "arquivos")
        f = request.files.get("arquivo")
        if not f or not f.filename:
            raise Recusado("mande o arquivo no campo 'arquivo'")
        conteudo = f.read(MAX_ARQUIVO + 1)
        if len(conteudo) > MAX_ARQUIVO:
            raise Recusado("arquivo maior que 50 MB", 413)
        if not conteudo:
            raise Recusado("arquivo vazio")
        linha = _b.registrar_arquivo(banco(), usuario, f.filename, f.mimetype, conteudo)
    except Recusado as e:
        auditar(usuario, ip, "arquivo", "ahiga_arquivos", False, e)
        return jsonify(ok=False, erro=str(e)), e.cod
    except requests.HTTPError:
        auditar(usuario, ip, "arquivo", "ahiga_arquivos", False, "storage recusou")
        return jsonify(ok=False, erro="o Supabase Storage recusou o arquivo"), 502
    auditar(usuario, ip, "arquivo", "ahiga_arquivos", True, f"{linha['nome']} {linha['tamanho']}B")
    return jsonify(ok=True, resultado=linha)


@app.post("/arquivo/baixar")
def arquivo_baixar():
    corpo = request.get_json(silent=True) or {}
    try:
        _autorizar(corpo, "arquivos")
        arq = banco().listar("ahiga_arquivos", {"id": str(corpo.get("id", ""))}, limite=1)
        if not arq:
            raise Recusado("arquivo não existe", 404)
        conteudo = banco().ler_bytes(arq[0]["caminho"])
    except Recusado as e:
        return jsonify(ok=False, erro=str(e)), e.cod
    return app.response_class(conteudo, mimetype="application/octet-stream")


@app.post("/uso")
def uso():
    corpo = request.get_json(silent=True) or {}
    try:
        _autorizar(corpo, "backup")
    except Recusado as e:
        return jsonify(ok=False, erro=str(e)), e.cod
    from gateway import backup
    cheio, dados = backup.esta_cheio(banco())
    return jsonify(ok=True, resultado={"uso": dados, "cheio": cheio, "backup": backup.estado()})


@app.post("/backup")
def backup_agora():
    """Faz o backup para o GitHub agora (ou só confere se é hora, com {"so_se_precisar": true})."""
    corpo = request.get_json(silent=True) or {}
    usuario, ip = str(corpo.get("usuario") or "?"), ip_real()
    from gateway import backup
    try:
        usuario, ip = _autorizar(corpo, "backup")
        if corpo.get("so_se_precisar"):
            reg = backup.verificar(banco())
        else:
            reg = backup.fazer_backup(banco(), "manual")
    except Recusado as e:
        return jsonify(ok=False, erro=str(e)), e.cod
    except backup.ErroBackup as e:
        auditar(usuario, ip, "backup", None, False, e)
        return jsonify(ok=False, erro=str(e)), 500
    auditar(usuario, ip, "backup", None, True, (reg or {}).get("commit_sha", "nada a fazer"))
    return jsonify(ok=True, resultado=reg)


def _ligar_agendador():
    if os.environ.get("GATEWAY_AGENDADOR", "1") == "1":
        from gateway import backup
        backup.iniciar_agendador(banco)


_ligar_agendador()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8090)))
