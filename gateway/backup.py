"""Backup do Supabase para o GitHub (repositório Ahiga-ia).

Quando roda:
  - todo fim de dia (a partir de GATEWAY_BACKUP_HORA, padrão 23:30, horário de Brasília);
  - quando o Supabase passa de GATEWAY_LIMITE_PCT (padrão 80%) do limite do plano
    (500 MB de banco / 1 GB de arquivos no plano grátis) — no máximo 1x a cada 6 h;
  - quando alguém com permissão "backup" chama POST /backup (ex.: GitHub Actions).

O que vai:
  - tabelas que só recebem linhas novas (lições, prompts, opiniões, auditoria, visitados,
    backups): só as linhas novas desde o último backup (somando todos = tudo);
  - tabelas que mudam (casos, instâncias, arquivos): inteiras, toda vez;
  - arquivos do bucket ahiga-revisao que ainda não foram para o GitHub.

O repositório Ahiga-ia é PÚBLICO, então tudo vai CRIPTOGRAFADO (AES-256-GCM) com a chave
GATEWAY_BACKUP_CHAVE: qualquer senha com 16+ caracteres (no Render, botão "Generate"). Sem a chave
o backup é recusado, a não ser que GATEWAY_BACKUP_SEM_CRIPTOGRAFIA=1 (só se o repo for privado).
Para abrir um backup: python -m gateway.restaurar <pasta-do-clone>
"""
import base64
import gzip
import hashlib
import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone

import requests

AES_MAGICA = b"AHG1"
SO_INSERE = ["ahiga_licoes", "ahiga_prompts", "ahiga_opinioes", "ahiga_auditoria",
             "ahiga_visitados", "ahiga_backups", "ahiga_mensagens"]
MUDAM = ["ahiga_casos", "ahiga_instancias", "ahiga_arquivos", "ahiga_melhorias",
         "ahiga_contas", "ahiga_chats", "ahiga_apis"]  # sessões ficam de fora (temporárias)
PARTE_MAX = 40 * 1024 * 1024        # cada arquivo no GitHub fica abaixo de 50 MB
COMMIT_MAX = 150 * 1024 * 1024      # divide em vários commits se passar disso
BRT = timezone(timedelta(hours=-3))

_trava = threading.Lock()
_estado = {"rodando": False, "ultimo": None, "ultimo_erro": None, "ultimo_cheio": 0}


class ErroBackup(Exception):
    pass


def estado():
    return dict(_estado)


def _cfg():
    return {
        "token": os.environ.get("GATEWAY_GITHUB_TOKEN", ""),
        "repo": os.environ.get("GATEWAY_GITHUB_REPO", "a30208777-ai/Ahiga-ia"),
        "ramo": os.environ.get("GATEWAY_GITHUB_RAMO", "main"),
        "chave": os.environ.get("GATEWAY_BACKUP_CHAVE", ""),
        "sem_cripto": os.environ.get("GATEWAY_BACKUP_SEM_CRIPTOGRAFIA", "") == "1",
        "limite_banco": int(os.environ.get("GATEWAY_LIMITE_BANCO_MB", "500")) * 1024 * 1024,
        "limite_storage": int(os.environ.get("GATEWAY_LIMITE_STORAGE_MB", "1024")) * 1024 * 1024,
        "pct": float(os.environ.get("GATEWAY_LIMITE_PCT", "80")) / 100,
        "hora": os.environ.get("GATEWAY_BACKUP_HORA", "23:30"),
    }


# ---------------- criptografia ----------------
def _chave(senha):
    """Transforma a senha (16+ caracteres) numa chave AES de 32 bytes."""
    if len(senha or "") < 16:
        raise ErroBackup("GATEWAY_BACKUP_CHAVE precisa ter pelo menos 16 caracteres")
    return hashlib.pbkdf2_hmac("sha256", senha.encode(), b"ahiga-backup-v1", 200_000)


def cifrar(dados, senha):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce = os.urandom(12)
    return AES_MAGICA + nonce + AESGCM(_chave(senha)).encrypt(nonce, dados, AES_MAGICA)


def decifrar(dados, senha):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if not dados.startswith(AES_MAGICA):
        raise ErroBackup("arquivo não é um backup cifrado da Ahiga")
    return AESGCM(_chave(senha)).decrypt(dados[4:16], dados[16:], AES_MAGICA)


# ---------------- GitHub (API de dados do git: 1 commit com vários arquivos) ----------------
class GitHub:
    def __init__(self, token, repo, ramo):
        self.api = f"https://api.github.com/repos/{repo}"
        self.ramo = ramo
        self.h = {"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
                  "X-GitHub-Api-Version": "2022-11-28"}

    def _r(self, metodo, rota, **kw):
        r = requests.request(metodo, self.api + rota, headers=self.h, timeout=300, **kw)
        if r.status_code >= 400:
            raise ErroBackup(f"GitHub {metodo} {rota}: HTTP {r.status_code} {r.text[:200]}")
        return r.json()

    def commit(self, arquivos, mensagem):
        """arquivos: {caminho_no_repo: bytes}. Devolve o sha do commit."""
        ref = self._r("GET", f"/git/ref/heads/{self.ramo}")
        base = ref["object"]["sha"]
        arvore_base = self._r("GET", f"/git/commits/{base}")["tree"]["sha"]
        itens = []
        for caminho, conteudo in arquivos.items():
            blob = self._r("POST", "/git/blobs", json={
                "content": base64.b64encode(conteudo).decode(), "encoding": "base64"})
            itens.append({"path": caminho, "mode": "100644", "type": "blob", "sha": blob["sha"]})
        arvore = self._r("POST", "/git/trees", json={"base_tree": arvore_base, "tree": itens})
        novo = self._r("POST", "/git/commits", json={
            "message": mensagem, "tree": arvore["sha"], "parents": [base]})
        self._r("PATCH", f"/git/refs/heads/{self.ramo}", json={"sha": novo["sha"]})
        return novo["sha"]


# ---------------- coleta ----------------
def _ler_tudo(b, tabela, desde=None):
    linhas, offset = [], 0
    while True:
        pag = b.listar(tabela, ordem="criado_em", limite=1000, offset=offset)
        if not pag:
            break
        linhas += [l for l in pag if desde is None or (l.get("criado_em") or 0) >= desde]
        offset += len(pag)
        if len(pag) < 1000:
            break
    return linhas


def _partes(linhas):
    """JSONL compactado, dividido em partes de até PARTE_MAX."""
    partes, atual, tam = [], [], 0
    for l in linhas:
        txt = json.dumps(l, ensure_ascii=False, sort_keys=True) + "\n"
        if atual and tam + len(txt) > PARTE_MAX * 3:  # ~3x de compressão
            partes.append("".join(atual))
            atual, tam = [], 0
        atual.append(txt)
        tam += len(txt)
    if atual:
        partes.append("".join(atual))
    return [gzip.compress(p.encode()) for p in partes]


def ultimo_backup_ok(b):
    ok = [l for l in _ler_tudo(b, "ahiga_backups") if l.get("ok")]
    return max((l["criado_em"] for l in ok), default=None)


def fazer_backup(b, motivo="manual"):
    """Faz o backup completo. b = banco do gateway (BancoSupabase)."""
    cfg = _cfg()
    if not cfg["token"]:
        raise ErroBackup("falta GATEWAY_GITHUB_TOKEN")
    if not cfg["chave"] and not cfg["sem_cripto"]:
        raise ErroBackup("falta GATEWAY_BACKUP_CHAVE (o repositório Ahiga-ia é público: "
                         "sem criptografia os dados ficariam expostos)")
    if not _trava.acquire(blocking=False):
        raise ErroBackup("já tem um backup rodando")
    _estado["rodando"] = True
    inicio = time.time()
    try:
        if not cfg["sem_cripto"]:
            _chave(cfg["chave"])  # senha curta: falha antes de mandar qualquer coisa

        def prep(conteudo):
            return conteudo if cfg["sem_cripto"] else cifrar(conteudo, cfg["chave"])
        ext = "" if cfg["sem_cripto"] else ".enc"
        desde = ultimo_backup_ok(b)
        desde = desde - 300 if desde else None  # 5 min de sobra; o id evita duplicar
        carimbo = datetime.fromtimestamp(inicio, BRT).strftime("%Y-%m-%d_%H%M")
        pasta = f"backups/{carimbo}_{motivo}"
        arquivos, total_linhas = {}, 0
        for tabela in SO_INSERE + MUDAM:
            linhas = _ler_tudo(b, tabela, desde if tabela in SO_INSERE else None)
            total_linhas += len(linhas)
            for i, parte in enumerate(_partes(linhas), 1):
                arquivos[f"{pasta}/banco/{tabela}/parte-{i:04d}.jsonl.gz{ext}"] = prep(parte)
        manifesto = {"motivo": motivo, "inicio": inicio, "desde": desde, "linhas": total_linhas,
                     "cifrado": not cfg["sem_cripto"],
                     "incremental": SO_INSERE, "completas": MUDAM, "uso": _uso_seguro(b)}
        gh = GitHub(cfg["token"], cfg["repo"], cfg["ramo"])
        shas, lote, tam_lote, n_arquivos = [], {}, 0, 0

        def enviar(lote, msg):
            if lote:
                shas.append(gh.commit(lote, msg))

        # arquivos do bucket ainda sem backup (cada um, no máximo 50 MB)
        pendentes = [a for a in _ler_tudo(b, "ahiga_arquivos") if not a.get("backup_em")]
        feitos = []
        for a in pendentes:
            conteudo = prep(b.ler_bytes(a["caminho"]))
            lote[f"arquivos/{a['caminho']}{ext}"] = conteudo
            tam_lote += len(conteudo)
            feitos.append(a["id"])
            if tam_lote > COMMIT_MAX:
                enviar(lote, f"Ahiga: arquivos ({carimbo})")
                n_arquivos += len(lote)
                lote, tam_lote = {}, 0
        n_arquivos += len(lote)
        manifesto["arquivos_novos"] = n_arquivos
        lote.update(arquivos)
        lote[f"{pasta}/manifesto.json"] = json.dumps(manifesto, indent=1).encode()
        enviar(lote, f"Ahiga: backup {motivo} {carimbo} ({total_linhas} linhas, "
                     f"{n_arquivos} arquivos)")
        for id_ in feitos:
            b.atualizar("ahiga_arquivos", id_, {"backup_em": inicio})
        reg = b.inserir("ahiga_backups", {
            "motivo": motivo, "commit_sha": shas[-1], "linhas": total_linhas,
            "arquivos": n_arquivos, "bytes": sum(len(v) for v in arquivos.values()), "ok": True,
            "criado_em": inicio})
        _estado.update(ultimo=reg, ultimo_erro=None)
        return reg
    except Exception as e:
        _estado["ultimo_erro"] = str(e)[:300]
        try:
            b.inserir("ahiga_backups", {"motivo": motivo, "ok": False, "erro": str(e)[:300]})
        except Exception:
            pass
        raise
    finally:
        _estado["rodando"] = False
        _trava.release()


def _uso_seguro(b):
    try:
        return b.uso()
    except Exception:
        return None


def esta_cheio(b):
    cfg = _cfg()
    uso = _uso_seguro(b)
    if not uso:
        return False, None
    cheio = (uso["banco_bytes"] >= cfg["limite_banco"] * cfg["pct"] or
             uso["storage_bytes"] >= cfg["limite_storage"] * cfg["pct"])
    return cheio, uso


def verificar(b, agora=None):
    """Chamado a cada 5 min (GATEWAY_INTERVALO_MIN). Decide se precisa de backup diário ou por estar cheio."""
    cfg = _cfg()
    agora = agora or time.time()
    cheio, _ = esta_cheio(b)
    if cheio and agora - _estado["ultimo_cheio"] > 6 * 3600:
        _estado["ultimo_cheio"] = agora
        return fazer_backup(b, "cheio")
    hoje = datetime.fromtimestamp(agora, BRT)
    h, m = (int(x) for x in cfg["hora"].split(":"))
    corte = hoje.replace(hour=h, minute=m, second=0, microsecond=0).timestamp()
    if agora >= corte:
        ultimo = ultimo_backup_ok(b)
        if not ultimo or ultimo < corte:  # ainda não teve backup depois do horário de hoje
            return fazer_backup(b, "diario")
    return None


def iniciar_agendador(banco_fn):
    if not os.environ.get("GATEWAY_GITHUB_TOKEN"):
        return False

    def laço():
        while True:
            try:
                verificar(banco_fn())
            except Exception as e:
                _estado["ultimo_erro"] = str(e)[:300]
            time.sleep(int(os.environ.get("GATEWAY_INTERVALO_MIN", "5")) * 60)
    threading.Thread(target=laço, daemon=True, name="ahiga-backup").start()
    return True
