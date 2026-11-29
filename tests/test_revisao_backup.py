import base64
import gzip
import hashlib
import io
import json
import os
import subprocess
import sys
import threading
import time

import pytest
from werkzeug.serving import make_server

os.environ["AHIGA_ENV_ARQUIVO"] = "/nao/existe"
os.environ["AHIGA_AGENDADOR"] = "0"
os.environ["AHIGA_ADMIN_TOKEN"] = "teste"

from ahiga import banco, provedores, revisao  # noqa: E402
from ahiga.app import criar_app  # noqa: E402
from gateway import app as gw  # noqa: E402
from gateway import backup  # noqa: E402

IAS = [("ia1", "K", "u", "m", "openai"), ("ia2", "K", "u", "m", "openai"),
       ("ia3", "K", "u", "m", "openai")]


def _ias_votam(monkeypatch, votos):
    monkeypatch.setattr(provedores, "disponiveis", lambda: IAS)
    monkeypatch.setattr(provedores, "perguntar", lambda p, m, **k: json.dumps(
        {"veredito": votos[p[0]], "comentario": f"{p[0]} achou {votos[p[0]]}"}))
    monkeypatch.setattr(provedores, "perguntar_primeiro", lambda m, **k: (
        "ia1", '{"licoes": ["Use exemplos curtos ao explicar código."]}'))


def test_extrair_texto():
    assert revisao.extrair_texto("a.py", "", b"print(1)") == "print(1)"
    assert revisao.extrair_texto("foto.png", "image/png", b"\x89PNG\x00\x00") is None
    assert revisao.extrair_texto("x.bin", "", b"\x00\x01") is None


def test_revisao_votacao_local(tmp_path, monkeypatch):
    banco.trocar_banco(banco.BancoLocal(str(tmp_path)))
    _ias_votam(monkeypatch, {"ia1": "aprender", "ia2": "aprender", "ia3": "ignorar"})
    c = criar_app(iniciar_agendador=False).test_client()
    r = c.post("/arquivos", data={"arquivo": (io.BytesIO(b"def soma(a,b): return a+b"),
                                              "soma.py")}, content_type="multipart/form-data")
    assert r.status_code == 200 and r.get_json()["status"] == "em_revisao"
    res = revisao.ciclo()
    assert res["opinioes_dadas"] == 3
    j = res["julgados"][0]
    assert j["veredito"] == "aprender" and j["votos"] == {"aprender": 2, "ignorar": 1, "perigoso": 0}
    arq = c.get("/arquivos").get_json()["arquivos"][0]
    assert arq["status"] == "aprovado" and "exemplos" in arq["licao"]
    assert any(l.get("origem") == "arquivo" for l in banco.banco().listar("ahiga_licoes"))
    # rodar de novo não vota de novo nem duplica lição
    assert revisao.ciclo() == {"opinioes_dadas": 0, "julgados": []}


def test_empate_vai_para_o_mais_cauteloso():
    v, _ = revisao.contar_votos([{"veredito": "aprender"}, {"veredito": "perigoso"}])
    assert v == "perigoso"
    v, _ = revisao.contar_votos([{"veredito": "aprender"}, {"veredito": "ignorar"}])
    assert v == "ignorar"


def test_arquivo_grande_demais(tmp_path):
    banco.trocar_banco(banco.BancoLocal(str(tmp_path)))
    c = criar_app(iniciar_agendador=False).test_client()
    r = c.post("/arquivos", data={"arquivo": (io.BytesIO(b"x" * (50 * 1024 * 1024 + 1)), "g.txt")},
               content_type="multipart/form-data")
    assert r.status_code == 413


# ---------------- gateway ----------------
TOKEN = "tk"
H = hashlib.sha256(TOKEN.encode()).hexdigest()


@pytest.fixture
def portao(tmp_path, monkeypatch):
    perms = ["listar", "inserir", "atualizar", "contar", "arquivos", "backup"]
    monkeypatch.setenv("GATEWAY_USUARIOS", json.dumps({
        "joao": {"token_sha256": H, "ips": ["*"], "permissoes": perms},
        "maria": {"token_sha256": H, "ips": ["*"], "permissoes": perms}}))
    gw.trocar_banco(banco.BancoLocal(str(tmp_path / "gw")))
    gw._falhas.clear()
    srv = make_server("127.0.0.1", 0, gw.app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_revisao_entre_usuarios_pelo_gateway(portao, monkeypatch):
    joao = banco.BancoGateway(portao, "joao", TOKEN)
    maria = banco.BancoGateway(portao, "maria", TOKEN)
    arq = joao.enviar_arquivo("notas.md", "text/markdown", b"# Python\nlistas sao mutaveis")
    assert arq["usuario"] == "joao" and arq["caminho"].startswith("joao/")
    assert maria.baixar_arquivo(arq["id"]) == b"# Python\nlistas sao mutaveis"

    joao.votar(arq["id"], "ia1", "aprender", "ok")
    with pytest.raises(banco.JaExiste):  # mesma IA do mesmo usuário não vota 2x
        joao.votar(arq["id"], "ia1", "ignorar", "mudei")
    # maria tenta votar fingindo ser o joao: o gateway grava como maria
    maria._executar({"acao": "inserir", "tabela": "ahiga_opinioes", "dados": {
        "id": "a" * 32, "arquivo_id": arq["id"], "usuario": "joao", "ia": "ia1",
        "veredito": "perigoso", "comentario": "x", "criado_em": time.time()}})
    ops = gw.banco().listar("ahiga_opinioes")
    assert sorted(o["usuario"] for o in ops) == ["joao", "maria"]

    # ninguém cria arquivo pelo /executar, nem troca dono/caminho
    with pytest.raises(banco.ErroGateway, match="rota própria"):
        joao._executar({"acao": "inserir", "tabela": "ahiga_arquivos",
                        "dados": {"id": "b" * 32, "nome": "x"}})
    with pytest.raises(banco.ErroGateway, match="não podem mudar"):
        maria.atualizar("ahiga_arquivos", arq["id"], {"caminho": "joao/../../etc"})
    with pytest.raises(banco.ErroGateway, match="veredito"):
        maria.votar(arq["id"], "ia9", "apagar_tudo", "")

    # revisão completa usando o gateway como banco
    banco.trocar_banco(maria)
    _ias_votam(monkeypatch, {"ia1": "aprender", "ia2": "aprender", "ia3": "aprender"})
    res = revisao.ciclo()
    assert res["opinioes_dadas"] == 2  # ia1 da maria já votou acima
    assert res["julgados"][0]["votos"] == {"aprender": 3, "ignorar": 0, "perigoso": 1}
    assert gw.banco().listar("ahiga_arquivos")[0]["status"] == "aprovado"


# ---------------- backup ----------------
class FakeGitHub:
    commits = []

    def __init__(self, *a):
        pass

    def commit(self, arquivos, msg):
        FakeGitHub.commits.append((dict(arquivos), msg))
        return f"sha{len(FakeGitHub.commits)}"


def test_backup_cifrado_incremental_e_restaurar(tmp_path, monkeypatch):
    chave = base64.b64encode(os.urandom(32)).decode()
    monkeypatch.setenv("GATEWAY_GITHUB_TOKEN", "x")
    monkeypatch.setenv("GATEWAY_BACKUP_CHAVE", chave)
    monkeypatch.setattr(backup, "GitHub", FakeGitHub)
    FakeGitHub.commits = []
    b = banco.BancoLocal(str(tmp_path / "db"))
    b.inserir("ahiga_licoes", {"licao": "segredo-1", "criado_em": time.time() - 1000})
    b.inserir("ahiga_casos", {"dominio": "empresa.com", "email": "dono@empresa.com", "status": "avisado"})
    banco.registrar_arquivo(b, "joao", "a.txt", "text/plain", b"conteudo do arquivo")

    r1 = backup.fazer_backup(b, "diario")
    assert r1["ok"] and r1["arquivos"] == 1
    arquivos, _ = FakeGitHub.commits[-1]
    tudo = b"".join(arquivos.values())
    assert b"segredo-1" not in tudo and b"dono@empresa.com" not in tudo  # nada em texto puro
    assert any(k.startswith("arquivos/joao/") for k in arquivos)

    # segundo backup: só a lição nova vai; arquivo já foi
    b.inserir("ahiga_licoes", {"licao": "segredo-2"})
    backup.fazer_backup(b, "cheio")
    arquivos2, _ = FakeGitHub.commits[-1]
    licoes = [backup.decifrar(v, chave) for k, v in arquivos2.items() if "/ahiga_licoes/" in k]
    texto = gzip.decompress(licoes[0]).decode()
    assert "segredo-2" in texto and "segredo-1" not in texto
    assert not any(k.startswith("arquivos/") for k in arquivos2)

    # restaurar junta os dois backups
    clone = tmp_path / "clone"
    for arqs, _ in FakeGitHub.commits:
        for k, v in arqs.items():
            (clone / k).parent.mkdir(parents=True, exist_ok=True)
            (clone / k).write_bytes(v)
    saida = tmp_path / "restaurado"
    env = dict(os.environ, GATEWAY_BACKUP_CHAVE=chave)
    subprocess.run([sys.executable, "-m", "gateway.restaurar", str(clone), str(saida)],
                   check=True, env=env, capture_output=True)
    linhas = (saida / "tabelas" / "ahiga_licoes.jsonl").read_text().splitlines()
    assert sorted(json.loads(l)["licao"] for l in linhas) == ["segredo-1", "segredo-2"]
    assert (saida / "arquivos" / "joao").exists()


def test_backup_recusa_sem_chave_no_repo_publico(tmp_path, monkeypatch):
    monkeypatch.setenv("GATEWAY_GITHUB_TOKEN", "x")
    monkeypatch.delenv("GATEWAY_BACKUP_CHAVE", raising=False)
    with pytest.raises(backup.ErroBackup, match="público"):
        backup.fazer_backup(banco.BancoLocal(str(tmp_path)), "manual")


def test_quando_faz_backup(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "fazer_backup", lambda b, motivo: {"motivo": motivo})
    b = banco.BancoLocal(str(tmp_path))
    meio_dia = backup.datetime(2026, 11, 29, 12, 0, tzinfo=backup.BRT).timestamp()
    noite = backup.datetime(2026, 11, 29, 23, 45, tzinfo=backup.BRT).timestamp()
    assert backup.verificar(b, meio_dia) is None
    assert backup.verificar(b, noite) == {"motivo": "diario"}
    b.inserir("ahiga_backups", {"ok": True, "criado_em": noite})
    assert backup.verificar(b, noite + 60) is None  # já fez hoje
    # cheio: passa de 80% do limite
    monkeypatch.setattr(b, "uso", lambda: {"banco_bytes": 450 * 1024 * 1024, "storage_bytes": 0},
                        raising=False)
    backup._estado["ultimo_cheio"] = 0
    assert backup.verificar(b, meio_dia) == {"motivo": "cheio"}
    assert backup.verificar(b, meio_dia + 60) is None  # no máximo 1x a cada 6 h


def test_senha_do_backup():
    dados = backup.cifrar(b"oi", "uma senha bem grande 123")
    assert backup.decifrar(dados, "uma senha bem grande 123") == b"oi"
    with pytest.raises(backup.ErroBackup, match="16"):
        backup.cifrar(b"oi", "curta")
    with pytest.raises(Exception):
        backup.decifrar(dados, "outra senha bem grande 9")
