import hashlib
import json
import os
import threading

import pytest
from werkzeug.serving import make_server

os.environ["AHIGA_ENV_ARQUIVO"] = "/nao/existe"
os.environ["AHIGA_AGENDADOR"] = "0"

from ahiga import banco  # noqa: E402
from gateway import app as gw  # noqa: E402

TOKEN = "token-de-teste"
H = hashlib.sha256(TOKEN.encode()).hexdigest()


@pytest.fixture
def portao(tmp_path, monkeypatch):
    monkeypatch.setenv("GATEWAY_USUARIOS", json.dumps({
        "ahiga": {"token_sha256": H, "ips": ["127.0.0.1"],
                  "permissoes": ["listar", "inserir", "atualizar", "contar"]},
        "leitor": {"token_sha256": H, "ips": ["*"], "permissoes": ["listar"]},
    }))
    gw.trocar_banco(banco.BancoLocal(str(tmp_path)))
    gw._falhas.clear()
    srv = make_server("127.0.0.1", 0, gw.app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_ahiga_usa_o_gateway(portao):
    b = banco.BancoGateway(portao, "ahiga", TOKEN)
    assert b.meu_ip() == "127.0.0.1"
    linha = b.inserir("ahiga_casos", {"dominio": "x.com", "status": "suspeito"})
    assert b.listar("ahiga_casos", {"dominio": "x.com"})[0]["id"] == linha["id"]
    assert b.atualizar("ahiga_casos", linha["id"], {"status": "avisado"})["status"] == "avisado"
    assert b.contar("ahiga_casos") == 1
    # tudo que escreveu ficou na auditoria
    assert [a["acao"] for a in gw.banco().listar("ahiga_auditoria")] == ["inserir", "atualizar", "contar"]


def _post(c, corpo, token=TOKEN, xff=None):
    h = {"Authorization": "Bearer " + token}
    if xff:
        h["X-Forwarded-For"] = xff
    return c.post("/executar", json=corpo, headers=h, environ_base={"REMOTE_ADDR": "127.0.0.1"})


@pytest.mark.parametrize("texto,trecho", [
    ({"acao": "apagar", "tabela": "ahiga_casos"}, "apagar NÃO existe"),
    ({"acao": "deletar", "tabela": "ahiga_casos"}, "não existe"),
    ("DROP TABLE ahiga_casos", "precisa ser JSON"),
    ({"acao": "listar", "tabela": "auth.users"}, "não permitida"),
    ({"acao": "listar", "tabela": "ahiga_auditoria"}, "não permitida"),
    ({"acao": "atualizar", "tabela": "ahiga_licoes", "id": "a" * 32, "dados": {"licao": "x"}},
     "não pode ser alterada"),
    ({"acao": "atualizar", "tabela": "ahiga_casos", "id": "a" * 32, "dados": {"id": "b" * 32}},
     "não podem mudar"),
    ({"acao": "listar", "tabela": "ahiga_casos", "filtros": {"id;drop": 1}}, "filtros inválidos"),
    ({"acao": "inserir", "tabela": "ahiga_casos", "dados": {"id": "a" * 32, "hack": 1}},
     "não permitidas"),
])
def test_operacoes_perigosas_recusadas(portao, texto, trecho):
    c = gw.app.test_client()
    r = _post(c, {"usuario": "ahiga", "ip": "127.0.0.1", "texto": texto})
    assert r.status_code == 400 and trecho in r.get_json()["erro"]


def test_autenticacao(portao):
    c = gw.app.test_client()
    ok = {"usuario": "ahiga", "ip": "127.0.0.1", "texto": {"acao": "contar", "tabela": "ahiga_casos"}}
    assert _post(c, ok).status_code == 200
    assert _post(c, ok, token="errado").status_code == 401
    assert _post(c, dict(ok, usuario="ninguem")).status_code == 401
    assert _post(c, dict(ok, ip="")).status_code == 400
    # IP falso: o cliente inventa X-Forwarded-For, mas vale o último item (posto pelo Render)
    r = _post(c, dict(ok, ip="9.9.9.9"), xff="127.0.0.1, 9.9.9.9")
    assert r.status_code == 403 and "não autorizado" in r.get_json()["erro"]
    r = _post(c, dict(ok, ip="127.0.0.1"), xff="127.0.0.1, 9.9.9.9")
    assert r.status_code == 403
    # sem permissão
    r = _post(c, dict(ok, usuario="leitor"))
    assert r.status_code == 403 and "permissão" in r.get_json()["erro"]
    r = _post(c, {"usuario": "leitor", "ip": "127.0.0.1", "mensagem": "oi"})
    assert r.status_code == 403


def test_bloqueio_por_tentativas(portao):
    c = gw.app.test_client()
    corpo = {"usuario": "ahiga", "ip": "127.0.0.1", "texto": {"acao": "contar", "tabela": "ahiga_casos"}}
    for _ in range(gw.MAX_FALHAS):
        _post(c, corpo, token="errado")
    assert _post(c, corpo).status_code == 429  # até com o token certo, por 15 min


def test_token_simples_nos_dois_servicos(tmp_path, monkeypatch):
    """Sem JSON nem hash: a mesma AHIGA_GATEWAY_TOKEN nos dois serviços basta."""
    monkeypatch.delenv("GATEWAY_USUARIOS", raising=False)
    gw.trocar_banco(banco.BancoLocal(str(tmp_path)))
    gw._falhas.clear()
    c = gw.app.test_client()
    corpo = {"usuario": "ahiga", "ip": "127.0.0.1", "texto": {"acao": "contar", "tabela": "ahiga_casos"}}
    monkeypatch.setenv("AHIGA_GATEWAY_TOKEN", "curta")  # < 24 caracteres: não vale
    assert _post(c, corpo, token="curta").status_code == 401
    senha = "x" * 40
    monkeypatch.setenv("AHIGA_GATEWAY_TOKEN", senha)
    assert _post(c, corpo, token=senha).status_code == 200
    assert _post(c, corpo, token="y" * 40).status_code == 401
