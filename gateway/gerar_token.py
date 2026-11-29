"""Gera um token novo para um usuário do gateway.

    python -m gateway.gerar_token ahiga listar,inserir,atualizar,contar,arquivos "*"
    python -m gateway.gerar_token dono listar,contar,mensagem 1.2.3.4

O TOKEN vai no .env de quem chama (ex.: AHIGA_GATEWAY_TOKEN da Ahiga).
O trecho JSON vai dentro de GATEWAY_USUARIOS no Render (só o hash, nunca o token).
"""
import hashlib
import json
import secrets
import sys

nome = sys.argv[1] if len(sys.argv) > 1 else "ahiga"
perms = (sys.argv[2] if len(sys.argv) > 2 else "listar,inserir,atualizar,contar,arquivos").split(",")
ips = (sys.argv[3] if len(sys.argv) > 3 else "*").split(",")
token = secrets.token_urlsafe(32)
print("TOKEN (guarde, aparece só agora):", token)
print("Trecho para GATEWAY_USUARIOS:")
print(json.dumps({nome: {"token_sha256": hashlib.sha256(token.encode()).hexdigest(),
                         "ips": ips, "permissoes": perms}}))
