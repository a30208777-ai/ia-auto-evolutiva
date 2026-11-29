import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

os.environ["AHIGA_ENV_ARQUIVO"] = "/nao/existe"
os.environ["AHIGA_ADMIN_TOKEN"] = "teste"
os.environ["AHIGA_AGENDADOR"] = "0"

from ahiga import banco, config, email_aviso, evolucao, licenca, provedores, rastreador  # noqa
from ahiga.app import criar_app  # noqa

PAGINAS = {
    "/": ('<html><head><meta name="generator" content="ahiga"></head><body>'
          '<script src="/ahiga/widget.js"></script><a href="/precos">Preços</a>'
          '<a href="mailto:contato@localhost">fale</a></body></html>'),
    "/precos": "<html><body>Plano Pro R$ 49 /mês - assine já <a href='https://checkout.stripe.com/x'>pagar</a></body></html>",
}


class Site(BaseHTTPRequestHandler):
    limpo = False

    def do_GET(self):
        if self.path == "/robots.txt":
            corpo, cod = "User-agent: *\nAllow: /\n", 200
        elif Site.limpo:
            corpo, cod = "<html><body>site sem nada</body></html>", 200
        else:
            corpo = PAGINAS.get(self.path)
            cod = 200 if corpo else 404
            corpo = corpo or "não"
        self.send_response(cod)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(corpo.encode())

    def log_message(self, *a):
        pass


@pytest.fixture
def ambiente(tmp_path, monkeypatch):
    banco.trocar_banco(banco.BancoLocal(str(tmp_path)))
    monkeypatch.setattr(config, "PERMITIR_REDE_LOCAL", True)
    monkeypatch.setattr(rastreador, "ESPERA_S", 0)
    licenca._cache.clear()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    Site.limpo = False
    yield f"http://localhost:{srv.server_address[1]}/"
    srv.shutdown()


def test_laranja():
    c = criar_app(iniciar_agendador=False).test_client()
    r = c.get("/laranja")
    assert r.status_code == 200
    j = r.get_json()
    assert j["rodando"] is True and j["nome_da_ia"] == "ahiga"
    assert r.headers["X-Ahiga"] == "1"


def test_rota_vermelha_aviso_e_economia(ambiente, monkeypatch):
    enviados = []
    monkeypatch.setattr(email_aviso, "enviar", lambda para, dom: enviados.append((para, dom)) or "teste")
    res = rastreador.rodar(sites=[ambiente], max_paginas=20)
    assert res["casos_novos"] == 1
    caso = banco.banco().listar("ahiga_casos")[0]
    assert caso["dominio"] == "localhost" and caso["prova_forte"]
    assert caso["email"] == "contato@localhost"
    assert caso["status"] == "suspeito"  # sem envio automático, espera confirmação

    c = criar_app(iniciar_agendador=False).test_client()
    assert c.post(f"/vermelho/confirmar/{caso['id']}").status_code == 401
    r = c.post(f"/vermelho/confirmar/{caso['id']}", headers={"Authorization": "Bearer teste"})
    assert r.get_json()["ok"] and enviados == [("contato@localhost", "localhost")]

    # prazo vence com o site ainda cobrando -> modo economia
    caso = banco.banco().atualizar("ahiga_casos", caso["id"], {"prazo": time.time() - 1})
    monkeypatch.setattr(rastreador, "verificar_site", lambda url, *a: _real_verificar(ambiente))
    assert licenca.checar_prazos() == [("localhost", "economia")]
    assert licenca.em_economia("localhost")

    monkeypatch.setattr(provedores, "perguntar_primeiro", lambda m, **k: ("fake", "Resposta curta."))
    r = c.post("/chat", json={"mensagem": "oi"}, headers={"Origin": "http://localhost:1234"})
    j = r.get_json()
    assert j["modo"] == "economia" and j["resposta"].startswith(config.AVISO_ECONOMIA)
    assert c.get("/licenca?dominio=localhost").get_json()["economia"] is True


_real_verificar = rastreador.verificar_site


def test_prazo_vencido_site_arrumou(ambiente, monkeypatch):
    rastreador.rodar(sites=[ambiente], max_paginas=20)
    caso = banco.banco().listar("ahiga_casos")[0]
    banco.banco().atualizar("ahiga_casos", caso["id"], {"status": "avisado", "prazo": time.time() - 1})
    Site.limpo = True
    monkeypatch.setattr(rastreador, "verificar_site", lambda url, *a: _real_verificar(ambiente))
    assert licenca.checar_prazos() == [("localhost", "resolvido")]
    assert not licenca.em_economia("localhost")


def test_auto_evolucao(tmp_path, monkeypatch):
    banco.trocar_banco(banco.BancoLocal(str(tmp_path)))
    fake = [("a", "K", "u", "m", "openai"), ("b", "K", "u", "m", "openai")]
    monkeypatch.setattr(provedores, "disponiveis", lambda: fake)
    monkeypatch.setattr(provedores, "perguntar", lambda p, m, **k: f"resposta de {p[0]}")
    monkeypatch.setattr(provedores, "perguntar_primeiro", lambda m, **k: (
        "a", '{"resposta": "melhor", "melhor_ia": "b", "licao": "Dê exemplos."}'
        if "Compare" in m[-1]["content"] else
        '{"prompt": "Prompt novo e melhorado com exemplos sempre que possível.", "mudancas": "exemplos"}'))
    r = evolucao.responder("como somar?")
    assert r["resposta"] == "melhor" and r["fontes"] == ["a", "b"] and r["licao"] == "Dê exemplos."
    assert "Dê exemplos." in evolucao.montar_sistema()
    e = evolucao.evoluir()
    assert e["evoluiu"] and e["versao"] == 1
    assert evolucao.prompt_atual()[0] == 1
