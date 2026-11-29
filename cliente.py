"""Ahiga no terminal (Termux/PC). Depois vira APK: a lógica já fala só por HTTP com o servidor.

    python cliente.py                       # usa AHIGA_URL ou http://127.0.0.1:8080
    AHIGA_URL=https://ahiga.onrender.com python cliente.py

Comandos dentro do chat:
    /arquivo caminho/do/arquivo   manda para a revisão das IAs (até 50 MB)
    /arquivos                     mostra os arquivos e como as IAs votaram
    /bom                          a última resposta foi boa (a Ahiga aprende)
    /ruim [correção]              a última resposta foi ruim; escreva a certa se souber
    /status                       rota laranja: a Ahiga está rodando?
    /sair
"""
import mimetypes
import os
import sys

import requests

URL = os.environ.get("AHIGA_URL", "http://127.0.0.1:8080").rstrip("/")
MAX = 50 * 1024 * 1024


class Cliente:
    def __init__(self, url=URL):
        self.url = url
        self.historico = []
        self.ultima = None  # (pergunta, resposta)

    def conversar(self, texto):
        r = requests.post(self.url + "/chat", timeout=240,
                          json={"mensagem": texto, "historico": self.historico[-10:]})
        j = r.json()
        if "erro" in j:
            return "⚠ " + j["erro"]
        resp = j["resposta"]
        self.historico += [{"role": "user", "content": texto},
                           {"role": "assistant", "content": resp}]
        self.ultima = (texto, resp)
        fontes = ", ".join(j.get("fontes") or [])
        return resp + (f"\n   (consultou: {fontes})" if fontes else "")

    def enviar_arquivo(self, caminho):
        caminho = os.path.expanduser(caminho.strip().strip('"'))
        if not os.path.isfile(caminho):
            return "⚠ arquivo não encontrado: " + caminho
        if os.path.getsize(caminho) > MAX:
            return "⚠ arquivo maior que 50 MB"
        tipo = mimetypes.guess_type(caminho)[0] or "application/octet-stream"
        with open(caminho, "rb") as f:
            r = requests.post(self.url + "/arquivos", timeout=600,
                              files={"arquivo": (os.path.basename(caminho), f, tipo)})
        j = r.json()
        if "erro" in j:
            return "⚠ " + j["erro"]
        msg = f"✓ enviado para revisão: {j['nome']} ({j['tamanho']} bytes) id={j['id']}"
        return msg + (f"\n  {j['aviso']}" if j.get("aviso") else "")

    def arquivos(self):
        j = requests.get(self.url + "/arquivos", timeout=60).json()
        linhas = []
        for a in j.get("arquivos", []):
            votos = " ".join(f"{k}:{v}" for k, v in (a.get("votos") or {}).items() if v)
            linhas.append(f"- {a['nome']} [{a['status']}] {votos}"
                          + (f"\n    lição: {a['licao']}" if a.get("licao") else ""))
        return "\n".join(linhas) or "nenhum arquivo ainda"

    def avaliar(self, nota, correcao=""):
        if not self.ultima:
            return "⚠ ainda não tem resposta para avaliar"
        j = requests.post(self.url + "/feedback", timeout=120, json={
            "pergunta": self.ultima[0], "resposta": self.ultima[1], "nota": nota,
            "correcao": correcao}).json()
        if j.get("aprendeu"):
            return "✓ aprendi: " + j["licao"]
        return "⚠ " + (j.get("erro") or j.get("motivo") or "não aprendeu")

    def status(self):
        j = requests.get(self.url + "/laranja", timeout=30).json()
        return (f"🟠 {j.get('status')} | online há {j.get('online_ha_segundos')} s | "
                f"banco: {j['banco']['tipo']} | IAs: {', '.join(j.get('ias_consultadas', []))} | "
                f"prompt v{j['evolucao']['versao_prompt']} | lições: {j['evolucao']['licoes']}")


def main():
    c = Cliente()
    print(f"Ahiga ({c.url}) — /status /arquivo /arquivos /bom /ruim /sair")
    while True:
        try:
            texto = input("\nvocê> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not texto:
            continue
        cmd, _, resto = texto.partition(" ")
        try:
            if cmd == "/sair":
                break
            elif cmd == "/status":
                print(c.status())
            elif cmd == "/arquivo":
                print(c.enviar_arquivo(resto) if resto else "use: /arquivo caminho")
            elif cmd == "/arquivos":
                print(c.arquivos())
            elif cmd == "/bom":
                print(c.avaliar("bom"))
            elif cmd == "/ruim":
                print(c.avaliar("ruim", resto))
            else:
                print("ahiga>", c.conversar(texto))
        except requests.RequestException as e:
            print("⚠ não consegui falar com a Ahiga:", e)
        except (ValueError, KeyError):
            print("⚠ resposta estranha do servidor")


if __name__ == "__main__":
    sys.exit(main())
