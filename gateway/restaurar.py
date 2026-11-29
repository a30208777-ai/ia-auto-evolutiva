"""Abre os backups da Ahiga que estão no GitHub.

  python -m gateway.restaurar --gerar-chave          # cria uma GATEWAY_BACKUP_CHAVE nova
  python -m gateway.restaurar <clone do Ahiga-ia> [saida]
      -> decifra tudo para a pasta saida/ (padrão: restaurado/) e junta as tabelas em
         saida/tabelas/<tabela>.jsonl (sem linhas repetidas; a versão mais nova vence).
A chave é lida de GATEWAY_BACKUP_CHAVE (variável de ambiente ou .env). Guarde-a fora do GitHub:
sem ela, ninguém (nem você) abre os backups.
"""
import base64
import gzip
import json
import os
import sys

from gateway.backup import decifrar


def main():
    if "--gerar-chave" in sys.argv:
        print("GATEWAY_BACKUP_CHAVE=" + base64.b64encode(os.urandom(32)).decode())
        return
    if len(sys.argv) < 2:
        print(__doc__)
        return
    from ahiga import config  # noqa: F401  (carrega o .env)
    chave = os.environ.get("GATEWAY_BACKUP_CHAVE", "")
    origem, saida = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else "restaurado")
    tabelas = {}
    for raiz, _, nomes in sorted(os.walk(origem)):
        if ".git" in raiz.split(os.sep):
            continue
        for nome in sorted(nomes):
            caminho = os.path.join(raiz, nome)
            rel = os.path.relpath(caminho, origem)
            dados = open(caminho, "rb").read()
            if nome.endswith(".enc"):
                dados, rel = decifrar(dados, chave), rel[:-4]
            destino = os.path.join(saida, rel)
            os.makedirs(os.path.dirname(destino), exist_ok=True)
            open(destino, "wb").write(dados)
            if "/banco/" in rel.replace(os.sep, "/") and rel.endswith(".jsonl.gz"):
                tabela = rel.replace(os.sep, "/").split("/banco/")[1].split("/")[0]
                for linha in gzip.decompress(dados).decode().splitlines():
                    l = json.loads(linha)
                    tabelas.setdefault(tabela, {})[l["id"]] = l  # pastas em ordem de data
    os.makedirs(os.path.join(saida, "tabelas"), exist_ok=True)
    for tabela, linhas in tabelas.items():
        with open(os.path.join(saida, "tabelas", tabela + ".jsonl"), "w", encoding="utf-8") as f:
            for l in sorted(linhas.values(), key=lambda x: x.get("criado_em") or 0):
                f.write(json.dumps(l, ensure_ascii=False) + "\n")
        print(f"{tabela}: {len(linhas)} linhas")
    print("pronto em", saida)


if __name__ == "__main__":
    main()
