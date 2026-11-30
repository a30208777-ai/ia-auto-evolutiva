"""Banco de dados da Ahiga.

A Ahiga NUNCA fala direto com o Supabase. Ela fala com o GATEWAY no Render
(AHIGA_GATEWAY_URL), que confere usuário + token + IP e só então fala com o Supabase.
O gateway não tem operação de apagar. Sem gateway configurado, usa arquivos JSON em `dados/`.
As tabelas estão em supabase/schema.sql. O gateway está em gateway/app.py.
"""
import hashlib
import json
import os
import re
import threading
import time
import uuid

import requests

from . import config

_trava = threading.Lock()

TABELAS = ("ahiga_licoes", "ahiga_prompts", "ahiga_casos", "ahiga_instancias", "ahiga_visitados")


def agora():
    return time.time()


def novo_id():
    return uuid.uuid4().hex


def id_opiniao(arquivo_id, usuario, ia):
    """Uma opinião por (arquivo, usuário, IA): o id é o hash disso, então não dá para votar 2x."""
    return hashlib.sha256(f"{arquivo_id}|{usuario}|{ia}".encode()).hexdigest()[:32]


def caminho_arquivo(usuario, arquivo_id, nome):
    seguro = re.sub(r"[^A-Za-z0-9._-]+", "_", nome)[-80:] or "arquivo"
    usuario = re.sub(r"[^A-Za-z0-9_-]+", "_", usuario)[:40] or "anon"
    return f"{usuario}/{arquivo_id}/{seguro}"


class JaExiste(Exception):
    """Linha com esse id já existe (ex.: a IA já votou nesse arquivo)."""


class BancoLocal:
    nome = "local (JSON)"

    def __init__(self, pasta):
        self.pasta = pasta
        os.makedirs(pasta, exist_ok=True)

    def _arq(self, tabela):
        return os.path.join(self.pasta, tabela + ".json")

    def _ler(self, tabela):
        try:
            with open(self._arq(tabela), encoding="utf-8") as f:
                return json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            return []

    def _gravar(self, tabela, linhas):
        tmp = self._arq(tabela) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(linhas, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self._arq(tabela))

    def inserir(self, tabela, linha):
        with _trava:
            linhas = self._ler(tabela)
            linha = dict(linha)
            linha.setdefault("id", novo_id())
            linha.setdefault("criado_em", agora())
            if any(l.get("id") == linha["id"] for l in linhas):
                raise JaExiste(linha["id"])
            linhas.append(linha)
            self._gravar(tabela, linhas)
            return linha

    def listar(self, tabela, filtros=None, ordem=None, desc=False, limite=None, offset=0):
        with _trava:
            linhas = self._ler(tabela)
        if filtros:
            linhas = [l for l in linhas if all(l.get(k) == v for k, v in filtros.items())]
        if ordem:
            linhas.sort(key=lambda l: (l.get(ordem) is None, l.get(ordem)), reverse=desc)
        linhas = linhas[offset:]
        return linhas[:limite] if limite else linhas

    def atualizar(self, tabela, id_, campos):
        with _trava:
            linhas = self._ler(tabela)
            for l in linhas:
                if l.get("id") == id_:
                    l.update(campos)
                    self._gravar(tabela, linhas)
                    return l
        return None

    def contar(self, tabela):
        return len(self.listar(tabela))

    # ---- arquivos (no modo local ficam em dados/arquivos/) ----
    def guardar_bytes(self, caminho, conteudo, tipo=None):
        destino = os.path.join(self.pasta, "arquivos", caminho)
        os.makedirs(os.path.dirname(destino), exist_ok=True)
        with open(destino, "wb") as f:
            f.write(conteudo)

    def ler_bytes(self, caminho):
        with open(os.path.join(self.pasta, "arquivos", caminho), "rb") as f:
            return f.read()

    def uso(self):
        total = 0
        for raiz, _, nomes in os.walk(self.pasta):
            total += sum(os.path.getsize(os.path.join(raiz, n)) for n in nomes)
        return {"banco_bytes": total, "storage_bytes": 0}

    # mesma interface do BancoGateway (usada pela revisão de arquivos)
    usuario = "local"

    def enviar_arquivo(self, nome, tipo, conteudo):
        return registrar_arquivo(self, self.usuario, nome, tipo, conteudo)

    def baixar_arquivo(self, arquivo_id):
        arq = next(iter(self.listar("ahiga_arquivos", {"id": arquivo_id})), None)
        if not arq:
            raise FileNotFoundError(arquivo_id)
        return self.ler_bytes(arq["caminho"])

    def votar(self, arquivo_id, ia, veredito, comentario):
        return self.inserir("ahiga_opinioes", {
            "id": id_opiniao(arquivo_id, self.usuario, ia), "arquivo_id": arquivo_id,
            "usuario": self.usuario, "ia": ia, "veredito": veredito,
            "comentario": comentario[:1000]})


def registrar_arquivo(b, usuario, nome, tipo, conteudo):
    """Guarda o arquivo (Storage/pasta) e cria a linha em ahiga_arquivos. Usado pelo gateway e pelo modo local."""
    arquivo_id = novo_id()
    caminho = caminho_arquivo(usuario, arquivo_id, nome)
    b.guardar_bytes(caminho, conteudo, tipo)
    return b.inserir("ahiga_arquivos", {
        "id": arquivo_id, "usuario": usuario, "nome": nome[:200], "tipo": (tipo or "")[:100],
        "tamanho": len(conteudo), "sha256": hashlib.sha256(conteudo).hexdigest(),
        "caminho": caminho, "status": "em_revisao", "votos": {}})


class BancoSupabase:
    nome = "supabase"

    BUCKET = "ahiga-revisao"

    def __init__(self, url, chave):
        self.url = url
        self.base = url + "/rest/v1/"
        self.h = {
            "apikey": chave,
            "Authorization": "Bearer " + chave,
            "Content-Type": "application/json",
            "Prefer": "return=representation",
        }

    def _q(self, filtros):
        return {k: "eq." + str(v) for k, v in (filtros or {}).items()}

    def inserir(self, tabela, linha):
        linha = dict(linha)
        linha.setdefault("id", novo_id())
        linha.setdefault("criado_em", agora())
        r = requests.post(self.base + tabela, headers=self.h, json=linha, timeout=20)
        if r.status_code == 409:
            raise JaExiste(linha["id"])
        r.raise_for_status()
        return r.json()[0]

    def listar(self, tabela, filtros=None, ordem=None, desc=False, limite=None, offset=0):
        p = self._q(filtros)
        if ordem:
            p["order"] = ordem + (".desc" if desc else ".asc")
        if limite:
            p["limit"] = limite
        if offset:
            p["offset"] = offset
        r = requests.get(self.base + tabela, headers=self.h, params=p, timeout=20)
        r.raise_for_status()
        return r.json()

    def atualizar(self, tabela, id_, campos):
        r = requests.patch(self.base + tabela, headers=self.h, params={"id": "eq." + id_},
                           json=campos, timeout=20)
        r.raise_for_status()
        dados = r.json()
        return dados[0] if dados else None

    def contar(self, tabela):
        h = dict(self.h, Prefer="count=exact")
        r = requests.head(self.base + tabela, headers=h, params={"select": "id"}, timeout=20)
        faixa = r.headers.get("Content-Range", "*/0")
        try:
            return int(faixa.split("/")[-1])
        except ValueError:
            return 0

    def uso(self):
        r = requests.post(self.base + "rpc/ahiga_uso", headers=self.h, json={}, timeout=20)
        r.raise_for_status()
        return r.json()

    def guardar_bytes(self, caminho, conteudo, tipo=None):
        h = {"apikey": self.h["apikey"], "Authorization": self.h["Authorization"],
             "Content-Type": tipo or "application/octet-stream", "x-upsert": "false"}
        r = requests.post(f"{self.url}/storage/v1/object/{self.BUCKET}/{caminho}",
                          headers=h, data=conteudo, timeout=300)
        r.raise_for_status()

    def ler_bytes(self, caminho):
        h = {"apikey": self.h["apikey"], "Authorization": self.h["Authorization"]}
        r = requests.get(f"{self.url}/storage/v1/object/{self.BUCKET}/{caminho}",
                         headers=h, timeout=300)
        r.raise_for_status()
        return r.content


class ErroGateway(Exception):
    pass


class BancoGateway:
    """Cliente do gateway: manda {usuario, ip, texto} com o token, nunca a chave do Supabase."""
    nome = "gateway (Render -> Supabase)"

    def __init__(self, url, usuario, token):
        self.url, self.usuario, self.token = url.rstrip("/"), usuario, token
        self._ip = None

    def meu_ip(self):
        if self._ip is None:
            try:
                r = requests.get(self.url + "/meu-ip", timeout=15)
                self._ip = r.json().get("ip", "")
            except (requests.RequestException, ValueError):
                self._ip = ""
        return self._ip

    def _pedir(self, rota, timeout=30, **kw):
        try:
            r = requests.post(self.url + rota, timeout=timeout,
                              headers={"Authorization": "Bearer " + self.token}, **kw)
        except requests.RequestException as e:
            raise ErroGateway(f"gateway fora do ar: {e}") from e
        return r

    def _executar(self, operacao):
        corpo = {"usuario": self.usuario, "ip": self.meu_ip(), "texto": operacao}
        r = self._pedir("/executar", json=corpo)
        return self._resultado(r)

    def _resultado(self, r):
        try:
            dados = r.json()
        except ValueError:
            raise ErroGateway(f"gateway HTTP {r.status_code}")
        if r.status_code == 409:
            raise JaExiste(dados.get("erro"))
        if r.status_code >= 400 or not dados.get("ok"):
            if r.status_code == 403 and "ip" in str(dados.get("erro", "")).lower():
                self._ip = None  # IP pode ter mudado; descobre de novo no próximo pedido
            raise ErroGateway(dados.get("erro") or f"gateway HTTP {r.status_code}")
        return dados.get("resultado")

    def inserir(self, tabela, linha):
        linha = dict(linha)
        linha.setdefault("id", novo_id())
        linha.setdefault("criado_em", agora())
        return self._executar({"acao": "inserir", "tabela": tabela, "dados": linha})

    def listar(self, tabela, filtros=None, ordem=None, desc=False, limite=None, offset=0):
        return self._executar({"acao": "listar", "tabela": tabela, "filtros": filtros or {},
                               "ordem": ordem, "desc": desc, "limite": limite, "offset": offset})

    def atualizar(self, tabela, id_, campos):
        return self._executar({"acao": "atualizar", "tabela": tabela, "id": id_,
                               "dados": campos})

    def contar(self, tabela):
        return self._executar({"acao": "contar", "tabela": tabela})

    def enviar_arquivo(self, nome, tipo, conteudo):
        r = self._pedir("/arquivo", timeout=300,
                        data={"usuario": self.usuario, "ip": self.meu_ip()},
                        files={"arquivo": (nome, conteudo, tipo or "application/octet-stream")})
        return self._resultado(r)

    def baixar_arquivo(self, arquivo_id):
        r = self._pedir("/arquivo/baixar", timeout=300,
                        json={"usuario": self.usuario, "ip": self.meu_ip(), "id": arquivo_id})
        if r.status_code != 200 or r.headers.get("Content-Type", "").startswith("application/json"):
            self._resultado(r)  # levanta o erro
        return r.content

    def votar(self, arquivo_id, ia, veredito, comentario):
        # o gateway troca id e usuario pelos verdadeiros: ninguém vota no nome de outro
        return self._executar({"acao": "inserir", "tabela": "ahiga_opinioes", "dados": {
            "id": id_opiniao(arquivo_id, self.usuario, ia), "arquivo_id": arquivo_id,
            "usuario": self.usuario, "ia": ia, "veredito": veredito,
            "comentario": comentario[:1000], "criado_em": agora()}})


_banco = None


def banco():
    global _banco
    if _banco is None:
        if config.GATEWAY_URL:
            _banco = BancoGateway(config.GATEWAY_URL, config.GATEWAY_USUARIO, config.GATEWAY_TOKEN)
        else:
            _banco = BancoLocal(config.DADOS_DIR)
    return _banco


def trocar_banco(novo):
    """Usado nos testes."""
    global _banco
    _banco = novo
