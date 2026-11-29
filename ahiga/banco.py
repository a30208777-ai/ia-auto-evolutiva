"""Banco de dados da Ahiga.

Usa o Supabase (REST) quando SUPABASE_URL e SUPABASE_SERVICE_KEY estão no .env.
Enquanto você não conecta, guarda tudo em arquivos JSON na pasta `dados/`.
As tabelas estão em supabase/schema.sql.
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


_banco = None


def banco():
    global _banco
    if _banco is None:
        if config.SUPABASE_URL and config.SUPABASE_KEY:
            _banco = BancoSupabase(config.SUPABASE_URL, config.SUPABASE_KEY)
        else:
            _banco = BancoLocal(config.DADOS_DIR)
    return _banco


def trocar_banco(novo):
    """Usado nos testes."""
    global _banco
    _banco = novo
