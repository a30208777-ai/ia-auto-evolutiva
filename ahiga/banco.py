"""Banco de dados da Ahiga.

A Ahiga NUNCA fala direto com o Supabase. Ela fala com o GATEWAY no Render
(AHIGA_GATEWAY_URL), que confere usuário + token + IP e só então fala com o Supabase.
O gateway não tem operação de apagar. Sem gateway configurado, usa arquivos JSON em `dados/`.
As tabelas estão em supabase/schema.sql. O gateway está em gateway/app.py.
"""
import json
import os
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
            linhas.append(linha)
            self._gravar(tabela, linhas)
            return linha

    def listar(self, tabela, filtros=None, ordem=None, desc=False, limite=None):
        with _trava:
            linhas = self._ler(tabela)
        if filtros:
            linhas = [l for l in linhas if all(l.get(k) == v for k, v in filtros.items())]
        if ordem:
            linhas.sort(key=lambda l: (l.get(ordem) is None, l.get(ordem)), reverse=desc)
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


class BancoSupabase:
    nome = "supabase"

    def __init__(self, url, chave):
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
        r.raise_for_status()
        return r.json()[0]

    def listar(self, tabela, filtros=None, ordem=None, desc=False, limite=None):
        p = self._q(filtros)
        if ordem:
            p["order"] = ordem + (".desc" if desc else ".asc")
        if limite:
            p["limit"] = limite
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

    def _executar(self, operacao):
        corpo = {"usuario": self.usuario, "ip": self.meu_ip(), "texto": operacao}
        try:
            r = requests.post(self.url + "/executar", json=corpo, timeout=30,
                              headers={"Authorization": "Bearer " + self.token})
        except requests.RequestException as e:
            raise ErroGateway(f"gateway fora do ar: {e}") from e
        try:
            dados = r.json()
        except ValueError:
            raise ErroGateway(f"gateway HTTP {r.status_code}")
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

    def listar(self, tabela, filtros=None, ordem=None, desc=False, limite=None):
        return self._executar({"acao": "listar", "tabela": tabela, "filtros": filtros or {},
                               "ordem": ordem, "desc": desc, "limite": limite})

    def atualizar(self, tabela, id_, campos):
        return self._executar({"acao": "atualizar", "tabela": tabela, "id": id_,
                               "dados": campos})

    def contar(self, tabela):
        return self._executar({"acao": "contar", "tabela": tabela})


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
