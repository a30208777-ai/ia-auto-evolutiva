"""A própria Ahiga abre a rota vermelha, confere prazos, revisa arquivos e se auto-evolui.

Roda de dois jeitos (os dois chamam passo()). No Render hoje só o primeiro está ligado:
  - por dentro: uma thread que chama passo() a cada 30 s (quando o servidor está acordado);
  - por fora: o Cron Job do Render chama POST /tick a cada 5 min (acorda o servidor no
    plano grátis, que dorme depois de 15 min sem visitas).
"""
import threading
import time
import traceback

from . import config

_estado = {"ligado": False, "proxima_vermelha": None, "proxima_evolucao": None,
           "proxima_revisao": None, "proximo_prazo": None, "proxima_melhoria": None, "ultimo_passo": None,
           "ultimo_erro": None}
_iniciado = threading.Event()
_trava = threading.Lock()


def estado():
    return dict(_estado)


def _rodar(nome, func, feito):
    try:
        func()
        feito.append(nome)
    except Exception:
        _estado["ultimo_erro"] = f"{nome}: " + traceback.format_exc(limit=3)


def passo(agora=None):
    """Uma rodada: faz só o que já está na hora. Devolve o que rodou."""
    from . import evolucao, licenca, melhorias, rastreador, revisao
    if not _trava.acquire(blocking=False):
        return ["(outra rodada em andamento)"]
    try:
        agora = agora or time.time()
        e = _estado
        if e["proxima_vermelha"] is None:
            e.update(proxima_vermelha=agora + 60, proximo_prazo=agora, proxima_revisao=agora,
                     proxima_evolucao=agora + config.INTERVALO_EVOLUIR_H * 3600,
                     proxima_melhoria=agora)
        feito = []
        if agora >= e["proximo_prazo"]:
            e["proximo_prazo"] = agora + 3600
            if config.CENTRAL_URL:  # instância no servidor de alguém: só avisa a central
                _rodar("heartbeat", licenca.heartbeat_central, feito)
            else:
                _rodar("prazos", licenca.checar_prazos, feito)
        if not config.CENTRAL_URL and agora >= e["proxima_vermelha"]:
            e["proxima_vermelha"] = agora + config.INTERVALO_VERMELHO_H * 3600
            threading.Thread(target=rastreador.rodar, daemon=True).start()  # demora: em paralelo
            feito.append("rota vermelha (aberta)")
        if agora >= e["proxima_revisao"]:  # todas as Ahigas (central e de usuários) votam
            e["proxima_revisao"] = agora + config.env_int("AHIGA_INTERVALO_REVISAO_MIN", 5) * 60 - 30
            _rodar("revisao", revisao.ciclo, feito)
        if agora >= e.get("proxima_melhoria", agora):  # a cada minuto: pesquisa e propõe 3
            e["proxima_melhoria"] = agora + melhorias.INTERVALO_MIN * 60 - 5
            threading.Thread(target=melhorias.ciclo, daemon=True).start()  # pesquisa demora
            feito.append("melhorias")
        if agora >= e["proxima_evolucao"]:
            e["proxima_evolucao"] = agora + config.INTERVALO_EVOLUIR_H * 3600
            _rodar("evolucao", evolucao.evoluir, feito)
        e["ultimo_passo"] = agora
        return feito
    finally:
        _trava.release()


def _laço():
    while True:
        passo()
        time.sleep(30)


def iniciar():
    if _iniciado.is_set():
        return
    _iniciado.set()
    _estado["ligado"] = True
    threading.Thread(target=_laço, daemon=True, name="ahiga-agendador").start()
