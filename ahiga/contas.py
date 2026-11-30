"""Contas, chats e APIs da Ahiga.

Dois perfis:
  PERFIL PESSOAL
    - pessoal       conta de uma pessoa. Ninguém mais vê os chats dela.
  PERFIL COMERCIAL
    - empresa       quem cria a empresa. Recebe um código de convite e VÊ TODAS AS CONVERSAS
                    das contas pessoal-empresarial dela.
    - empresarial   (pessoal-empresarial) conta criada DENTRO do perfil comercial de uma
                    empresa, com o código dela. A empresa vê todos os chats dessa conta;
                    a pessoa é avisada disso ao criar a conta e em cada chat.
As três criam chats e chaves de API.

Senhas: PBKDF2-SHA256 com sal. Sessões e chaves de API: só o SHA-256 fica guardado.
"""
import hashlib
import hmac
import re
import secrets
import time

from . import banco

TIPOS = ("pessoal", "empresa", "empresarial")
SESSAO_DIAS = 30
RE_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")


class ErroConta(Exception):
    def __init__(self, msg, cod=400):
        super().__init__(msg)
        self.cod = cod


def _h(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _hash_senha(senha):
    sal = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", senha.encode(), sal.encode(), 200_000).hex()
    return f"pbkdf2$200000${sal}${dk}"


def _senha_ok(senha, guardado):
    try:
        _, it, sal, dk = guardado.split("$")
        novo = hashlib.pbkdf2_hmac("sha256", senha.encode(), sal.encode(), int(it)).hex()
        return hmac.compare_digest(novo, dk)
    except (ValueError, AttributeError):
        return False


def publica(c):
    """Dados da conta sem segredos."""
    if not c:
        return None
    d = {k: c.get(k) for k in ("id", "tipo", "nome", "email", "empresa_id", "criado_em")}
    d["perfil"] = "pessoal" if c["tipo"] == "pessoal" else "comercial"
    d["rotulo"] = {"pessoal": "Pessoal", "empresa": "Empresa",
                   "empresarial": "Pessoal-empresarial"}[c["tipo"]]
    if c["tipo"] == "empresa":
        d["codigo_convite"] = c.get("codigo_convite")
    if c["tipo"] == "empresarial":
        emp = conta(c["empresa_id"])
        d["empresa_nome"] = emp["nome"] if emp else None
    return d


def conta(id_):
    if not id_:
        return None
    return next(iter(banco.banco().listar("ahiga_contas", {"id": id_}, limite=1)), None)


def _novo_codigo():
    return "EMP-" + secrets.token_hex(4).upper()


# ---------------------------------------------------------------- criar conta / login
def criar(perfil, nome, email, senha, codigo_empresa=None, ciente=False):
    """perfil 'pessoal'; ou 'comercial' (sem código = cria EMPRESA; com código = pessoal-empresarial)."""
    nome, email = (nome or "").strip()[:80], (email or "").strip().lower()[:254]
    if perfil not in ("pessoal", "comercial"):
        raise ErroConta("perfil precisa ser 'pessoal' ou 'comercial'")
    if len(nome) < 2:
        raise ErroConta("nome muito curto")
    if not RE_EMAIL.match(email):
        raise ErroConta("e-mail inválido")
    if len(senha or "") < 8:
        raise ErroConta("a senha precisa ter pelo menos 8 caracteres")
    b = banco.banco()
    campos = {"nome": nome, "email": email, "senha_hash": _hash_senha(senha), "ativo": True}
    if perfil == "pessoal":
        campos["tipo"] = "pessoal"
    elif not codigo_empresa:
        campos.update(tipo="empresa", codigo_convite=_novo_codigo())
    else:
        emp = next(iter(b.listar("ahiga_contas", {"codigo_convite": codigo_empresa.strip().upper(),
                                                  "tipo": "empresa"}, limite=1)), None)
        if not emp or not emp.get("ativo", True):
            raise ErroConta("código da empresa não encontrado", 404)
        if not ciente:
            raise ErroConta(f"para criar uma conta pessoal-empresarial em '{emp['nome']}' você "
                            "precisa aceitar que a empresa vê todas as suas conversas "
                            '(mande "ciente": true)')
        campos.update(tipo="empresarial", empresa_id=emp["id"], ciente_empresa_em=time.time())
    if b.listar("ahiga_contas", {"email": email, "tipo": campos["tipo"]}, limite=1):
        raise ErroConta("já existe uma conta com esse e-mail nesse perfil", 409)
    return publica(b.inserir("ahiga_contas", campos))


def entrar(email, senha, perfil=None):
    """Login. Devolve (token_de_sessao, conta). Com o mesmo e-mail em 2 perfis, use 'perfil'."""
    email = (email or "").strip().lower()
    candidatas = [c for c in banco.banco().listar("ahiga_contas", {"email": email}, limite=5)
                  if c.get("ativo", True) and _senha_ok(senha or "", c["senha_hash"])]
    if perfil in ("pessoal", "comercial"):
        candidatas = [c for c in candidatas
                      if (c["tipo"] == "pessoal") == (perfil == "pessoal")]
    if not candidatas:
        raise ErroConta("e-mail ou senha errados", 401)
    if len(candidatas) > 1:
        raise ErroConta("você tem conta nos 2 perfis: mande \"perfil\": \"pessoal\" ou \"comercial\"")
    c = candidatas[0]
    token = "ahs_" + secrets.token_urlsafe(32)
    banco.banco().inserir("ahiga_sessoes", {"conta_id": c["id"], "token_sha256": _h(token),
                                            "expira_em": time.time() + SESSAO_DIAS * 86400})
    return token, publica(c)


def sair(token):
    s = next(iter(banco.banco().listar("ahiga_sessoes", {"token_sha256": _h(token)}, limite=1)), None)
    if s:
        banco.banco().atualizar("ahiga_sessoes", s["id"], {"expira_em": 0})


def por_token(token):
    """Conta dona de um token de sessão (ahs_...) ou chave de API (ahg_...). (conta, api|None)"""
    token = (token or "").strip()
    b = banco.banco()
    if token.startswith("ahs_"):
        s = next(iter(b.listar("ahiga_sessoes", {"token_sha256": _h(token)}, limite=1)), None)
        if s and s["expira_em"] > time.time():
            c = conta(s["conta_id"])
            return (c, None) if c and c.get("ativo", True) else (None, None)
    elif token.startswith("ahg_"):
        a = next(iter(b.listar("ahiga_apis", {"chave_sha256": _h(token)}, limite=1)), None)
        if a and a.get("ativa", True):
            c = conta(a["conta_id"])
            if c and c.get("ativo", True):
                if not a.get("usado_em") or time.time() - a["usado_em"] > 300:
                    b.atualizar("ahiga_apis", a["id"], {"usado_em": time.time()})
                return c, a
    return None, None


def novo_codigo_convite(c):
    if c["tipo"] != "empresa":
        raise ErroConta("só contas de empresa têm código de convite", 403)
    codigo = _novo_codigo()
    banco.banco().atualizar("ahiga_contas", c["id"], {"codigo_convite": codigo})
    return codigo


# ---------------------------------------------------------------- chats
def pode_ver(c, chat):
    """O dono do chat vê; a empresa vê os chats das contas pessoal-empresarial dela."""
    return chat["conta_id"] == c["id"] or (c["tipo"] == "empresa" and chat.get("empresa_id") == c["id"])


def criar_chat(c, titulo="", origem="site"):
    return banco.banco().inserir("ahiga_chats", {
        "conta_id": c["id"], "empresa_id": c.get("empresa_id"),  # fixa: a empresa vê para sempre
        "titulo": (titulo or "Nova conversa").strip()[:120], "origem": origem,
        "atualizado_em": time.time()})


def chat(c, chat_id):
    ch = next(iter(banco.banco().listar("ahiga_chats", {"id": chat_id}, limite=1)), None)
    if not ch or not pode_ver(c, ch):
        raise ErroConta("chat não encontrado", 404)
    return ch


def meus_chats(c, limite=100):
    return banco.banco().listar("ahiga_chats", {"conta_id": c["id"]}, ordem="atualizado_em",
                                desc=True, limite=limite)


def mensagens(chat_id, limite=500):
    return banco.banco().listar("ahiga_mensagens", {"chat_id": chat_id}, ordem="criado_em",
                                limite=limite)


def renomear_chat(c, chat_id, titulo):
    ch = chat(c, chat_id)
    if ch["conta_id"] != c["id"]:
        raise ErroConta("só o dono do chat renomeia", 403)
    return banco.banco().atualizar("ahiga_chats", chat_id, {"titulo": titulo.strip()[:120]})


def conversar(c, chat_id, texto, responder):
    """Grava a pergunta, chama responder(texto, historico) e grava a resposta."""
    ch = chat(c, chat_id)
    if ch["conta_id"] != c["id"]:
        raise ErroConta("a empresa só lê as conversas; quem escreve é o dono do chat", 403)
    b = banco.banco()
    historico = [{"role": m["papel"], "content": m["conteudo"]} for m in mensagens(chat_id)][-10:]
    b.inserir("ahiga_mensagens", {"chat_id": chat_id, "conta_id": c["id"], "papel": "user",
                                  "conteudo": texto[:8000]})
    res = responder(texto, historico)
    b.inserir("ahiga_mensagens", {"chat_id": chat_id, "conta_id": c["id"], "papel": "assistant",
                                  "conteudo": res["resposta"][:20000]})
    mudar = {"atualizado_em": time.time()}
    if ch.get("titulo") in (None, "", "Nova conversa"):
        mudar["titulo"] = texto.strip().splitlines()[0][:60]
    b.atualizar("ahiga_chats", chat_id, mudar)
    return res


# ---------------------------------------------------------------- APIs
def criar_api(c, nome=""):
    chave = "ahg_" + secrets.token_urlsafe(32)
    a = banco.banco().inserir("ahiga_apis", {"conta_id": c["id"], "nome": (nome or "minha api")[:60],
                                             "prefixo": chave[:12], "chave_sha256": _h(chave),
                                             "ativa": True})
    return chave, _api_publica(a)  # a chave inteira só aparece AGORA


def _api_publica(a):
    return {k: a.get(k) for k in ("id", "nome", "prefixo", "ativa", "criado_em", "usado_em")}


def minhas_apis(c):
    return [_api_publica(a) for a in banco.banco().listar("ahiga_apis", {"conta_id": c["id"]},
                                                          ordem="criado_em", desc=True)]


def desativar_api(c, api_id):
    a = next(iter(banco.banco().listar("ahiga_apis", {"id": api_id}, limite=1)), None)
    if not a or a["conta_id"] != c["id"]:
        raise ErroConta("API não encontrada", 404)
    banco.banco().atualizar("ahiga_apis", api_id, {"ativa": False})


def chat_da_api(c, api):
    """Cada chave de API tem 1 chat próprio (a empresa vê, se for conta pessoal-empresarial)."""
    titulo = f"API: {api.get('nome') or api['prefixo']}"
    for ch in banco.banco().listar("ahiga_chats", {"conta_id": c["id"], "origem": "api"}):
        if ch.get("titulo") == titulo:
            return ch
    return criar_chat(c, titulo, origem="api")


# ---------------------------------------------------------------- empresa
def _so_empresa(c):
    if c["tipo"] != "empresa":
        raise ErroConta("só contas de empresa (perfil comercial) acessam isso", 403)


def membros(c):
    _so_empresa(c)
    return [publica(m) for m in banco.banco().listar("ahiga_contas", {"empresa_id": c["id"]},
                                                     ordem="criado_em")]


def conversas_da_empresa(c, limite=200):
    _so_empresa(c)
    nomes = {m["id"]: m["nome"] for m in membros(c)}
    chats = banco.banco().listar("ahiga_chats", {"empresa_id": c["id"]}, ordem="atualizado_em",
                                 desc=True, limite=limite)
    return [dict(ch, usuario=nomes.get(ch["conta_id"], "?")) for ch in chats]


def desativar_membro(c, membro_id):
    _so_empresa(c)
    m = conta(membro_id)
    if not m or m.get("empresa_id") != c["id"]:
        raise ErroConta("usuário não é da sua empresa", 404)
    banco.banco().atualizar("ahiga_contas", membro_id, {"ativo": False})
