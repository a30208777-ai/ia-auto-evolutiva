import json
import os
import threading

import pytest
from werkzeug.serving import make_server

os.environ["AHIGA_ENV_ARQUIVO"] = "/nao/existe"
os.environ["AHIGA_AGENDADOR"] = "0"
os.environ["AHIGA_PASTA_LIGADA"] = "0"

from ahiga import banco, evolucao  # noqa: E402
from ahiga.app import criar_app  # noqa: E402
from gateway import app as gw  # noqa: E402


@pytest.fixture
def c(tmp_path, monkeypatch):
    banco.trocar_banco(banco.BancoLocal(str(tmp_path)))
    monkeypatch.setattr(evolucao, "responder", lambda t, h=None, economia=False: {
        "resposta": f"eco: {t} (histórico {len(h or [])})", "fontes": ["fake"]})
    return criar_app(iniciar_agendador=False).test_client()


def H(tok):
    return {"Authorization": "Bearer " + tok}


def criar(c, **d):
    r = c.post("/contas", json=d)
    assert r.status_code == 201, r.get_json()
    return r.get_json()


def test_tres_tipos_de_conta(c):
    pessoal = criar(c, perfil="pessoal", nome="Ana", email="ana@x.com", senha="senha1234")
    assert pessoal["conta"]["rotulo"] == "Pessoal"
    emp = criar(c, perfil="comercial", nome="Loja ABC", email="dono@abc.com", senha="senha1234")
    assert emp["conta"]["rotulo"] == "Empresa"
    codigo = emp["conta"]["codigo_convite"]
    # sem aceitar que a empresa vê as conversas, não cria
    r = c.post("/contas", json=dict(perfil="comercial", nome="Bia", email="bia@abc.com",
                                    senha="senha1234", codigo_empresa=codigo))
    assert r.status_code == 400 and "vê todas as suas conversas" in r.get_json()["erro"]
    bia = criar(c, perfil="comercial", nome="Bia", email="bia@abc.com", senha="senha1234",
                codigo_empresa=codigo.lower(), ciente=True)
    assert bia["conta"]["rotulo"] == "Pessoal-empresarial" and bia["conta"]["empresa_nome"] == "Loja ABC"
    assert c.post("/contas", json=dict(perfil="comercial", nome="Xavier", email="x@y.com", senha="senha1234",
                                       codigo_empresa="EMP-NAOEXISTE", ciente=True)).status_code == 404


def test_senha_email_e_login(c):
    for d, trecho in [(dict(perfil="pessoal", nome="A", email="a@x.com", senha="senha1234"), "nome"),
                      (dict(perfil="pessoal", nome="Ana", email="nao-email", senha="senha1234"), "e-mail"),
                      (dict(perfil="pessoal", nome="Ana", email="a@x.com", senha="123"), "8 caracteres"),
                      (dict(perfil="vip", nome="Ana", email="a@x.com", senha="senha1234"), "perfil")]:
        assert trecho in c.post("/contas", json=d).get_json()["erro"]
    criar(c, perfil="pessoal", nome="Ana", email="Ana@X.com", senha="senha1234")
    assert c.post("/contas", json=dict(perfil="pessoal", nome="Ana", email="ana@x.com",
                                       senha="outra1234")).status_code == 409
    assert c.post("/entrar", json={"email": "ana@x.com", "senha": "errada123"}).status_code == 401
    tok = c.post("/entrar", json={"email": "ANA@x.com", "senha": "senha1234"}).get_json()["sessao"]
    assert c.get("/eu", headers=H(tok)).get_json()["conta"]["nome"] == "Ana"
    # senha nunca guardada em texto puro
    linha = banco.banco().listar("ahiga_contas")[0]
    assert "senha1234" not in json.dumps(linha) and linha["senha_hash"].startswith("pbkdf2$")
    c.post("/sair", headers=H(tok))
    assert c.get("/eu", headers=H(tok)).status_code == 401


def test_mesmo_email_nos_dois_perfis(c):
    criar(c, perfil="pessoal", nome="Ana", email="ana@x.com", senha="senha1234")
    criar(c, perfil="comercial", nome="Ana ME", email="ana@x.com", senha="senha1234")
    r = c.post("/entrar", json={"email": "ana@x.com", "senha": "senha1234"})
    assert r.status_code == 400 and "2 perfis" in r.get_json()["erro"]
    r = c.post("/entrar", json={"email": "ana@x.com", "senha": "senha1234", "perfil": "comercial"})
    assert r.get_json()["conta"]["tipo"] == "empresa"


def test_quem_ve_o_que(c):
    emp = criar(c, perfil="comercial", nome="Loja", email="dono@l.com", senha="senha1234")
    outra = criar(c, perfil="comercial", nome="Outra", email="dono@o.com", senha="senha1234")
    bia = criar(c, perfil="comercial", nome="Bia", email="bia@l.com", senha="senha1234",
                codigo_empresa=emp["conta"]["codigo_convite"], ciente=True)
    ana = criar(c, perfil="pessoal", nome="Ana", email="ana@x.com", senha="senha1234")

    ch_bia = c.post("/chats", headers=H(bia["sessao"])).get_json()["chat"]
    assert "visível para a empresa Loja" in ch_bia["aviso"]
    r = c.post(f"/chats/{ch_bia['id']}/mensagens", json={"mensagem": "plano de vendas"},
               headers=H(bia["sessao"])).get_json()
    assert r["resposta"].startswith("eco: plano de vendas")
    r = c.post(f"/chats/{ch_bia['id']}/mensagens", json={"mensagem": "e agora?"},
               headers=H(bia["sessao"])).get_json()
    assert "histórico 2" in r["resposta"]  # a conversa lembra o que veio antes
    assert c.get("/chats", headers=H(bia["sessao"])).get_json()["chats"][0]["titulo"] == "plano de vendas"

    ch_ana = c.post("/chats", headers=H(ana["sessao"])).get_json()["chat"]
    c.post(f"/chats/{ch_ana['id']}/mensagens", json={"mensagem": "segredo da Ana"},
           headers=H(ana["sessao"]))
    assert ch_ana["aviso"] is None

    # a empresa vê as conversas da Bia (e só da empresa dela)
    convs = c.get("/empresa/conversas", headers=H(emp["sessao"])).get_json()["conversas"]
    assert [x["id"] for x in convs] == [ch_bia["id"]] and convs[0]["usuario"] == "Bia"
    msgs = c.get(f"/empresa/conversas/{ch_bia['id']}", headers=H(emp["sessao"])).get_json()["mensagens"]
    assert [m["conteudo"] for m in msgs][:1] == ["plano de vendas"]
    assert c.get(f"/empresa/conversas/{ch_ana['id']}", headers=H(emp["sessao"])).status_code == 404
    assert c.get(f"/empresa/conversas/{ch_bia['id']}", headers=H(outra["sessao"])).status_code == 404
    assert c.get("/empresa/conversas", headers=H(outra["sessao"])).get_json()["conversas"] == []
    # empresa só lê: não escreve no chat da Bia
    assert c.post(f"/chats/{ch_bia['id']}/mensagens", json={"mensagem": "oi"},
                  headers=H(emp["sessao"])).status_code == 403
    # usuários comuns não veem conversas de ninguém
    for quem in (bia, ana):
        assert c.get("/empresa/conversas", headers=H(quem["sessao"])).status_code == 403
        assert c.get(f"/chats/{(ch_ana if quem is bia else ch_bia)['id']}",
                     headers=H(quem["sessao"])).status_code == 404
    membros = c.get("/empresa/membros", headers=H(emp["sessao"])).get_json()["membros"]
    assert [m["nome"] for m in membros] == ["Bia"]


def test_apis(c):
    emp = criar(c, perfil="comercial", nome="Loja", email="dono@l.com", senha="senha1234")
    bia = criar(c, perfil="comercial", nome="Bia", email="bia@l.com", senha="senha1234",
                codigo_empresa=emp["conta"]["codigo_convite"], ciente=True)
    r = c.post("/apis", json={"nome": "meu bot"}, headers=H(bia["sessao"])).get_json()
    chave = r["chave"]
    assert chave.startswith("ahg_") and "chave" not in json.dumps(c.get("/apis", headers=H(bia["sessao"])).get_json())
    assert chave not in json.dumps(banco.banco().listar("ahiga_apis"))  # só o hash fica guardado
    j = c.post("/v1/chat", json={"mensagem": "oi pela api"}, headers=H(chave)).get_json()
    assert j["resposta"].startswith("eco: oi pela api") and "Loja" in j["aviso"]
    # o chat da API aparece para a empresa
    convs = c.get("/empresa/conversas", headers=H(emp["sessao"])).get_json()["conversas"]
    assert convs[0]["titulo"] == "API: meu bot"
    # chave de API não serve como login no site, e sessão não serve como API
    assert c.get("/eu", headers=H(chave)).status_code == 401
    assert c.post("/v1/chat", json={"mensagem": "x"}, headers=H(bia["sessao"])).status_code == 401
    c.post(f"/apis/{r['api']['id']}/desativar", headers=H(bia["sessao"]))
    assert c.post("/v1/chat", json={"mensagem": "x"}, headers=H(chave)).status_code == 401


def test_empresa_desativa_membro_e_troca_codigo(c):
    emp = criar(c, perfil="comercial", nome="Loja", email="dono@l.com", senha="senha1234")
    velho = emp["conta"]["codigo_convite"]
    bia = criar(c, perfil="comercial", nome="Bia", email="bia@l.com", senha="senha1234",
                codigo_empresa=velho, ciente=True)
    novo = c.post("/empresa/convite", headers=H(emp["sessao"])).get_json()["codigo_convite"]
    assert novo != velho
    assert c.post("/contas", json=dict(perfil="comercial", nome="Zé", email="ze@l.com", senha="senha1234",
                                       codigo_empresa=velho, ciente=True)).status_code == 404
    c.post(f"/empresa/membros/{bia['conta']['id']}/desativar", headers=H(emp["sessao"]))
    assert c.get("/eu", headers=H(bia["sessao"])).status_code == 401
    assert c.post("/entrar", json={"email": "bia@l.com", "senha": "senha1234"}).status_code == 401


def test_pelo_gateway_nao_troca_empresa(tmp_path, monkeypatch):
    tk = "t" * 30
    monkeypatch.delenv("GATEWAY_USUARIOS", raising=False)
    monkeypatch.setenv("AHIGA_GATEWAY_TOKEN", tk)
    gw.trocar_banco(banco.BancoLocal(str(tmp_path)))
    gw._falhas.clear()
    srv = make_server("127.0.0.1", 0, gw.app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        b = banco.BancoGateway(f"http://127.0.0.1:{srv.server_port}", "ahiga", tk)
        banco.trocar_banco(b)
        from ahiga import contas
        emp = contas.criar("comercial", "Loja", "d@l.com", "senha1234")
        bia = contas.criar("comercial", "Bia", "b@l.com", "senha1234", emp["codigo_convite"], True)
        ch = contas.criar_chat(contas.conta(bia["id"]))
        for tabela, id_, campos in [("ahiga_contas", bia["id"], {"empresa_id": None}),
                                    ("ahiga_contas", bia["id"], {"tipo": "empresa"}),
                                    ("ahiga_chats", ch["id"], {"empresa_id": None})]:
            with pytest.raises(banco.ErroGateway, match="não podem mudar"):
                b.atualizar(tabela, id_, campos)
        with pytest.raises(banco.ErroGateway, match="valor inválido"):
            b.inserir("ahiga_contas", {"tipo": "admin", "nome": "x", "email": "x@x.com", "senha_hash": "x"})
    finally:
        srv.shutdown()
