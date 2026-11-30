import hashlib
import json
import os
import threading
import time

import pytest
from werkzeug.serving import make_server

os.environ["AHIGA_ENV_ARQUIVO"] = "/nao/existe"
os.environ["AHIGA_AGENDADOR"] = "0"
os.environ["AHIGA_ADMIN_TOKEN"] = "teste"

from ahiga import banco, evolucao, melhorias, pesquisa, provedores  # noqa: E402
from ahiga.app import criar_app  # noqa: E402
from gateway import app as gw  # noqa: E402

PROPOSTAS = {"melhorias": [
    {"titulo": "Exemplos curtos", "descricao": "Usar exemplos pequenos.", "tipo": "prompt",
     "conteudo": "Sempre que explicar código, mostre um exemplo de no máximo 5 linhas.", "fontes": [1]},
    {"titulo": "Fatos de Python", "descricao": "Aprender fatos.", "tipo": "conhecimento",
     "conteudo": "- enumerate() dá índice e valor\n- with fecha arquivos sozinho", "fontes": [2]},
    {"titulo": "Mais IAs", "descricao": "Consultar mais IAs e ser curta.", "tipo": "ajuste",
     "ajustes": {"max_consultadas": 99, "estilo": "curto", "hackear": True, "temperatura": "x"}},
]}


class Resp:
    def __init__(self, texto="", js=None, status=200, tipo="text/html"):
        self.text, self._js, self.status_code = texto, js, status
        self.headers = {"Content-Type": tipo}

    def json(self):
        return self._js

    def raise_for_status(self):
        pass


@pytest.fixture
def fake(tmp_path, monkeypatch):
    banco.trocar_banco(banco.BancoLocal(str(tmp_path)))
    melhorias._cache["quando"] = 0
    melhorias._estado["pesquisando"] = False
    monkeypatch.setattr(provedores, "disponiveis", lambda: [("ia1", "K", "u", "m", "openai")])
    pedidos = []
    rodada = {"n": 0}

    def propostas():
        """Rodada 1 = PROPOSTAS; depois, ideias novas a cada rodada (como uma IA de verdade)."""
        rodada["n"] += 1
        n = rodada["n"]
        if n == 1:
            return json.dumps(PROPOSTAS)
        p = json.loads(json.dumps(PROPOSTAS))
        for m in p["melhorias"]:
            m["titulo"] += f" v{n}"
            if m["tipo"] != "ajuste":
                novo = f"- Fato novo número {n} sobre outro assunto" if m["tipo"] == "conhecimento" \
                    else f"Na rodada {n}, faça perguntas de volta quando faltar informação."
                m["conteudo"] = novo + "\n" + m["conteudo"]
            else:
                m["ajustes"]["temperatura"] = round(0.1 * n, 1)
        return json.dumps(p)

    def primeiro(m, **k):
        txt = m[-1]["content"]
        pedidos.append(txt)
        if "buscas curtas" in txt:
            return "ia1", '{"buscas": ["como explicar codigo", "boas praticas python"]}'
        return "ia1", propostas()
    monkeypatch.setattr(provedores, "perguntar_primeiro", primeiro)
    monkeypatch.setattr(provedores, "perguntar", lambda p, m, **k: primeiro(m)[1])
    monkeypatch.setattr(pesquisa, "pesquisar", lambda q, n=3, ler=1: (
        f"[1] Pagina sobre {q} — https://exemplo.com/{q.replace(' ', '-')}\nconteudo",
        [{"titulo": q, "url": "https://exemplo.com/" + q.replace(" ", "-")}]))
    return pedidos


def test_ciclo_propoe_3_e_espera(fake):
    r = melhorias.ciclo()
    assert r["feito"] and [m["numero"] for m in r["propostas"]] == [1, 2, 3]
    assert r["propostas"][0]["fontes"] == ["https://exemplo.com/como-explicar-codigo"]
    # ajuste inválido foi limpo: 99 -> 6, chave desconhecida e temperatura "x" fora
    assert r["propostas"][2]["ajustes"] == {"max_consultadas": 6, "estilo": "curto"}
    # no próximo minuto não pesquisa de novo: espera a escolha
    r2 = melhorias.ciclo()
    assert not r2["feito"] and "esperando" in r2["motivo"]


def test_escolher_cada_tipo(fake):
    melhorias.ciclo()
    r = melhorias.escolher(numero=1)
    assert r["ok"] and r["tipo"] == "prompt"
    v, texto = evolucao.prompt_atual()
    assert v == 1 and "no máximo 5 linhas" in texto
    st = {m["numero"]: m["status"] for m in melhorias.historico()}
    assert st == {1: "aplicada", 2: "descartada", 3: "descartada"}
    assert melhorias.pendentes() == []

    melhorias.ciclo()  # nova rodada logo depois da escolha
    assert melhorias.escolher(numero=2)["ok"]
    assert "enumerate() dá índice e valor" in [l["licao"] for l in evolucao.licoes_recentes()]

    melhorias.ciclo()
    assert melhorias.escolher(numero=3)["ok"]
    assert melhorias.ajustes_atuais() == {"max_consultadas": 6, "estilo": "curto", "temperatura": 0.3}
    assert not melhorias.escolher(numero=1)["ok"]  # nada esperando


def test_propostas_expiram(fake):
    melhorias.ciclo()
    for m in melhorias.pendentes():
        banco.banco().atualizar("ahiga_melhorias", m["id"], {"criado_em": time.time() - 7200})
    r = melhorias.ciclo()
    assert r["feito"]
    assert sum(m["status"] == "expirada" for m in melhorias.historico(10)) == 3


def test_menos_de_3_validas_nao_vale(fake, monkeypatch):
    monkeypatch.setattr(provedores, "perguntar", lambda p, m, **k:
                        '{"melhorias": [{"titulo": "so uma", "tipo": "prompt", "conteudo": "uma instrução válida"}]}')
    r = melhorias.ciclo()
    assert not r["feito"] and melhorias.pendentes() == []


def test_json_quebrado_tenta_outra_ia(fake, monkeypatch):
    monkeypatch.setattr(provedores, "disponiveis", lambda: [("ruim", "K", "u", "m", "openai"),
                                                            ("boa", "K", "u", "m", "openai")])
    monkeypatch.setattr(provedores, "perguntar", lambda p, m, **k:
                        '{"melhorias": [{"titulo": "cort' if p[0] == "ruim" else json.dumps(PROPOSTAS))
    r = melhorias.ciclo()
    assert r["feito"] and {m["autor"] for m in r["propostas"]} == {"boa"}


def test_rotas(fake):
    c = criar_app(iniciar_agendador=False).test_client()
    assert c.post("/melhorias/pesquisar").status_code == 401
    assert c.post("/melhorias/pesquisar", headers={"Authorization": "Bearer teste"}).get_json()["feito"]
    j = c.get("/melhorias").get_json()
    assert len(j["propostas"]) == 3 and j["a_cada_minutos"] == 1
    assert c.post("/melhorias/escolher", json={"numero": 2}).status_code == 401
    r = c.post("/melhorias/escolher", json={"numero": 2}, headers={"Authorization": "Bearer teste"})
    assert r.get_json()["tipo"] == "conhecimento"


def test_resposta_usa_ajustes_e_pesquisa(fake, monkeypatch):
    melhorias.ciclo()
    melhorias.escolher(numero=3)  # estilo curto, 6 IAs
    vistos = {}

    def perguntar(p, msgs, **kw):
        vistos["sistema"], vistos["kw"] = msgs[0]["content"], kw
        return "resposta"
    monkeypatch.setattr(provedores, "perguntar", perguntar)
    r = evolucao.responder("Qual a cotação do dólar hoje?")
    assert "curta e direta" in vistos["sistema"]
    assert "pesquisa na internet" in vistos["sistema"] and r["pesquisa"]
    r = evolucao.responder("me explique recursão")  # não precisa pesquisar
    assert "pesquisa na internet" not in vistos["sistema"] and r["pesquisa"] == []


def test_precisa_pesquisar():
    assert pesquisa.precisa_pesquisar("pesquise o preço do iPhone")
    assert pesquisa.precisa_pesquisar("quem ganhou o jogo ontem? notícias de hoje")
    assert not pesquisa.precisa_pesquisar("como fazer um for em python")


def test_parse_duckduckgo_e_wikipedia(monkeypatch):
    ddg = ('<a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fdocs.python.org'
           '%2F3%2F&amp;rut=x">Python <b>docs</b></a><a class="result__snippet" href="#">A doc oficial</a>')
    wiki = {"query": {"search": [{"title": "Python (linguagem)", "snippet": "uma <b>linguagem</b>"}]}}
    monkeypatch.setattr(pesquisa.requests, "post", lambda *a, **k: Resp(ddg))
    monkeypatch.setattr(pesquisa.requests, "get", lambda url, **k: Resp(js=wiki, tipo="application/json")
                        if "wikipedia" in url else Resp("<html><body><p>pagina</p><script>x</script></body></html>"))
    res = pesquisa.buscar("python", n=3)
    assert res[0]["url"] == "https://docs.python.org/3/" and res[0]["titulo"] == "Python docs"
    assert res[1]["url"].endswith("/wiki/Python_%28linguagem%29") and res[1]["trecho"] == "uma linguagem"
    texto, fontes = pesquisa.pesquisar("python", n=2, ler=1)
    assert "[1] Python docs" in texto and "pagina" in texto and "x" not in texto.split("pagina")[1]


def test_gateway_melhorias(tmp_path, monkeypatch):
    tk = "t" * 30
    monkeypatch.delenv("GATEWAY_USUARIOS", raising=False)
    monkeypatch.setenv("AHIGA_GATEWAY_TOKEN", tk)
    gw.trocar_banco(banco.BancoLocal(str(tmp_path)))
    gw._falhas.clear()
    srv = make_server("127.0.0.1", 0, gw.app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        b = banco.BancoGateway(f"http://127.0.0.1:{srv.server_port}", "ahiga", tk)
        m = b.inserir("ahiga_melhorias", {"lote": "a" * 32, "numero": 1, "titulo": "t", "tipo": "ajuste",
                                          "ajustes": {"estilo": "curto"}, "fontes": ["https://x.com"],
                                          "status": "proposta"})
        assert b.atualizar("ahiga_melhorias", m["id"], {"status": "aplicada"})["status"] == "aplicada"
        with pytest.raises(banco.ErroGateway, match="não podem mudar"):  # proposta não muda depois
            b.atualizar("ahiga_melhorias", m["id"], {"conteudo": "outra coisa"})
        with pytest.raises(banco.ErroGateway, match="objeto"):
            b.inserir("ahiga_melhorias", {"lote": "b" * 32, "tipo": "ajuste", "status": "proposta",
                                          "ajustes": {"x": {"aninhado": 1}}})
    finally:
        srv.shutdown()


def test_nao_repete_o_que_ja_foi_proposto(fake, monkeypatch):
    melhorias.ciclo()
    melhorias.escolher(numero=1)
    # a IA "teimosa" devolve as mesmas 3 de novo: todas são repetidas -> não vale
    monkeypatch.setattr(provedores, "perguntar", lambda p, m, **k: json.dumps(PROPOSTAS))
    r = melhorias.ciclo()
    assert not r["feito"] and "0 válidas" in r["motivo"]
    # o pedido avisou a IA do que já foi proposto
    assert "NÃO repita" in fake[-1] or any("NÃO repita" in p for p in fake)
