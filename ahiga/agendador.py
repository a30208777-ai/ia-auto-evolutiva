"""A própria Ahiga abre a rota vermelha, confere prazos e se auto-evolui, sozinha."""
import threading
import time
import traceback

from . import config

_estado = {"ligado": False, "proxima_vermelha": None, "proxima_evolucao": None,
           "ultimo_erro": None}
_iniciado = threading.Event()


def estado():
    return dict(_estado)


def _laço():
    from . import evolucao, licenca, rastreador
    agora = time.time()
    proxima_vermelha = agora + 60  # primeira volta 1 min depois de ligar
    proxima_evolucao = agora + config.INTERVALO_EVOLUIR_H * 3600
    proximo_prazo = agora
    while True:
        _estado.update(proxima_vermelha=proxima_vermelha, proxima_evolucao=proxima_evolucao)
        agora = time.time()
        try:
            if config.CENTRAL_URL:  # instância no servidor de alguém: só avisa a central
                if agora >= proximo_prazo:
                    licenca.heartbeat_central()
                    proximo_prazo = agora + 3600
            else:
                if agora >= proximo_prazo:
                    licenca.checar_prazos()
                    proximo_prazo = agora + 3600
                if agora >= proxima_vermelha:
                    proxima_vermelha = agora + config.INTERVALO_VERMELHO_H * 3600
                    rastreador.rodar()
            if agora >= proxima_evolucao:
                proxima_evolucao = agora + config.INTERVALO_EVOLUIR_H * 3600
                evolucao.evoluir()
        except Exception:
            _estado["ultimo_erro"] = traceback.format_exc(limit=3)
        time.sleep(30)


def iniciar():
    if _iniciado.is_set():
        return
    _iniciado.set()
    _estado["ligado"] = True
    threading.Thread(target=_laço, daemon=True, name="ahiga-agendador").start()
