"""Cron Job do Render (a cada 5 min): acorda a Ahiga e o gateway e manda cada um trabalhar.

Ahiga:   POST /tick    -> prazos, rota vermelha, revisão de arquivos, auto-evolução
Gateway: POST /backup  {"so_se_precisar": true} -> backup se o Supabase estiver cheio
                                                   ou se for fim do dia
Variáveis: AHIGA_URL, AHIGA_ADMIN_TOKEN, AHIGA_GATEWAY_URL, TICK_GATEWAY_USUARIO,
           TICK_GATEWAY_TOKEN (usuário do gateway com permissão "backup")
"""
import os
import sys
import time

import requests


def pedir(nome, metodo, url, **kw):
    for tentativa in range(3):  # o plano grátis pode levar ~1 min para acordar
        try:
            r = requests.request(metodo, url, timeout=240, **kw)
            print(f"[{nome}] HTTP {r.status_code}: {r.text[:300]}")
            return r.status_code < 400
        except requests.RequestException as e:
            print(f"[{nome}] tentativa {tentativa + 1}: {e}")
            time.sleep(20)
    return False


def main():
    ok = True
    ahiga = os.environ.get("AHIGA_URL", "").rstrip("/")
    if ahiga:
        ok &= pedir("ahiga", "POST", ahiga + "/tick", headers={
            "Authorization": "Bearer " + os.environ.get("AHIGA_ADMIN_TOKEN", "")})
    gw = os.environ.get("AHIGA_GATEWAY_URL", "").rstrip("/")
    token = os.environ.get("TICK_GATEWAY_TOKEN", "")
    if gw and token:
        h = {"Authorization": "Bearer " + token}
        ip = requests.get(gw + "/meu-ip", timeout=120).json().get("ip", "")
        ok &= pedir("gateway", "POST", gw + "/backup", headers=h, json={
            "usuario": os.environ.get("TICK_GATEWAY_USUARIO", "tick"), "ip": ip,
            "so_se_precisar": True})
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
