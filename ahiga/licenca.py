"""Avisos, prazo de 1 semana e modo economia.

Fluxo de um caso:
  suspeito  -> (e-mail enviado)      -> avisado   (prazo = agora + 7 dias)
  avisado   -> (prazo venceu e o site AINDA cobra) -> economia
  avisado   -> (prazo venceu e o site parou)       -> resolvido
  qualquer  -> POST /vermelho/resolver/<id>        -> resolvido

A Ahiga que roda no servidor da empresa pergunta à central (AHIGA_CENTRAL_URL)
se o domínio dela está em modo economia. Se estiver, responde bem curto e todo
chat começa com o aviso (config.AVISO_ECONOMIA).
"""
import time

import requests

from . import banco, config, email_aviso

DIA = 86400
_cache = {}  # dominio -> (quando, economia?)


def avisar(caso_id):
    b = banco.banco()
    caso = next(iter(b.listar("ahiga_casos", {"id": caso_id})), None)
    if not caso:
        return {"ok": False, "motivo": "caso não encontrado"}
    if caso["status"] not in ("suspeito", "erro_email"):
        return {"ok": False, "motivo": f"caso já está como '{caso['status']}'"}
    if not caso.get("email"):
        b.atualizar("ahiga_casos", caso_id, {"status": "sem_email"})
        return {"ok": False, "motivo": "nenhum e-mail encontrado no site; edite o caso"}
    try:
        via = email_aviso.enviar(caso["email"], caso["dominio"])
    except email_aviso.ErroEmail as e:
        b.atualizar("ahiga_casos", caso_id, {"status": "erro_email", "erro": str(e)[:300]})
        return {"ok": False, "motivo": str(e)}
    agora = time.time()
    b.atualizar("ahiga_casos", caso_id, {"status": "avisado", "avisado_em": agora,
                                         "prazo": agora + config.PRAZO_DIAS * DIA, "via": via})
    return {"ok": True, "email": caso["email"], "via": via}


def resolver(caso_id, motivo="marcado como resolvido"):
    linha = banco.banco().atualizar("ahiga_casos", caso_id,
                                    {"status": "resolvido", "resolvido_em": time.time(),
                                     "motivo": motivo})
    _cache.clear()
    return linha


def checar_prazos(reverificar=True):
    """Casos 'avisado' com prazo vencido: confere o site de novo e liga o modo economia."""
    from . import rastreador
    b = banco.banco()
    mudou = []
    for caso in b.listar("ahiga_casos", {"status": "avisado"}):
        if not caso.get("prazo") or caso["prazo"] > time.time():
            continue
        if reverificar:
            res, _ = rastreador.verificar_site("https://" + caso["dominio"] + "/")
            if res["paginas"] and not (res["marcas"] and res["pago"]):
                resolver(caso["id"], "o site parou de usar a Ahiga de forma paga")
                mudou.append((caso["dominio"], "resolvido"))
                continue
        b.atualizar("ahiga_casos", caso["id"], {"status": "economia", "economia_em": time.time()})
        mudou.append((caso["dominio"], "economia"))
    _cache.clear()
    return mudou


def em_economia_local(dominio):
    dominio = (dominio or "").lower().removeprefix("www.")
    if not dominio:
        return False
    try:
        return bool(banco.banco().listar("ahiga_casos", {"dominio": dominio, "status": "economia"}))
    except Exception:
        return False


def em_economia(dominio=None):
    """Esta instância (ou o domínio pedido) está em modo economia?"""
    dominio = (dominio or config.DOMINIO_INSTANCIA or "").lower().removeprefix("www.")
    if not dominio:
        return False
    quando, valor = _cache.get(dominio, (0, False))
    if time.time() - quando < 600:
        return valor
    if config.CENTRAL_URL:
        try:
            r = requests.get(config.CENTRAL_URL + "/licenca", params={"dominio": dominio},
                             timeout=10)
            valor = bool(r.json().get("economia"))
        except (requests.RequestException, ValueError):
            valor = _cache.get(dominio, (0, False))[1]  # central fora do ar: mantém o último
    else:
        valor = em_economia_local(dominio)
    _cache[dominio] = (time.time(), valor)
    return valor


def heartbeat_central():
    """A instância avisa a central em qual domínio está rodando (a central usa isso na rota vermelha)."""
    if not (config.CENTRAL_URL and config.DOMINIO_INSTANCIA):
        return None
    try:
        r = requests.post(config.CENTRAL_URL + "/instancias/heartbeat", timeout=10,
                          json={"dominio": config.DOMINIO_INSTANCIA,
                                "email": config.env("AHIGA_EMAIL_DONO")})
        return r.status_code
    except requests.RequestException:
        return None
