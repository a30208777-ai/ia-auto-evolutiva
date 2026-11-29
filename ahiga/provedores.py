"""As "outras IAs" que a Ahiga consulta para aprender.

Cada provedor só é usado se a chave dele estiver no .env.
Para adicionar outra IA compatível com OpenAI, basta acrescentar uma linha em PROVEDORES.
"""
import requests

from . import config

# nome, variável da chave, url, modelo(s) — vários separados por vírgula = reservas, formato
PROVEDORES = [
    ("cohere", "COHERE_API_KEY", "https://api.cohere.ai/v2/chat",
     config.env("COHERE_MODELO", "command-a-03-2025,command-r-plus-08-2024"), "cohere"),
    ("glm", "GLM_API_KEY", "https://open.bigmodel.cn/api/paas/v4/chat/completions",
     config.env("GLM_MODELO", "glm-4.5-flash,glm-4.7-flash"), "glm"),
    ("mistral", "MISTRAL_API_KEY", "https://api.mistral.ai/v1/chat/completions",
     config.env("MISTRAL_MODELO", "mistral-small-latest"), "openai"),
    ("aion", "AION_API_KEY", "https://api.aionlabs.ai/v1/chat/completions",
     config.env("AION_MODELO", "aion-labs/aion-2.0"), "openai"),
    ("groq", "GROQ_API_KEY", "https://api.groq.com/openai/v1/chat/completions",
     config.env("GROQ_MODELO", "llama-3.3-70b-versatile"), "openai"),
    ("openrouter", "OPENROUTER_API_KEY", "https://openrouter.ai/api/v1/chat/completions",
     config.env("OPENROUTER_MODELO", "meta-llama/llama-3.3-70b-instruct:free"), "openai"),
]


class ErroIA(Exception):
    pass


def disponiveis():
    """Lista os provedores com chave configurada."""
    return [p for p in PROVEDORES if config.env(p[1])]


def _texto_cohere(dados):
    partes = dados.get("message", {}).get("content", [])
    return "".join(p.get("text", "") for p in partes if p.get("type") == "text")


def perguntar(provedor, mensagens, max_tokens=700, temperatura=0.7, timeout=90):
    """Manda as mensagens (formato [{role, content}]) para um provedor e devolve o texto.
    Se o modelo estiver sobrecarregado (429/5xx), tenta o próximo modelo da lista."""
    nome, var, url, modelos, formato = provedor
    chave = config.env(var)
    if not chave:
        raise ErroIA(f"{nome}: sem chave ({var})")
    erro = None
    for modelo in [m.strip() for m in modelos.split(",") if m.strip()]:
        corpo = {"model": modelo, "messages": mensagens, "max_tokens": max_tokens,
                 "temperature": temperatura}
        if formato == "glm":
            corpo["thinking"] = {"type": "disabled"}  # resposta direta, sem gastar tokens "pensando"
        try:
            r = requests.post(url, json=corpo, timeout=timeout,
                              headers={"Authorization": "Bearer " + chave,
                                       "Content-Type": "application/json"})
        except requests.RequestException as e:
            erro = ErroIA(f"{nome}/{modelo}: {e}")
            continue
        if r.status_code == 429 or r.status_code >= 500:
            erro = ErroIA(f"{nome}/{modelo}: HTTP {r.status_code} {r.text[:200]}")
            continue
        if r.status_code >= 400:
            raise ErroIA(f"{nome}/{modelo}: HTTP {r.status_code} {r.text[:200]}")
        dados = r.json()
        if formato == "cohere":
            texto = _texto_cohere(dados)
        else:
            texto = (dados.get("choices") or [{}])[0].get("message", {}).get("content") or ""
        texto = texto.strip()
        if texto:
            return texto
        erro = ErroIA(f"{nome}/{modelo}: resposta vazia")
    raise erro or ErroIA(f"{nome}: nenhum modelo configurado")


def perguntar_primeiro(mensagens, **kw):
    """Tenta os provedores em ordem até um responder. Devolve (nome, texto)."""
    erros = []
    for p in disponiveis():
        try:
            return p[0], perguntar(p, mensagens, **kw)
        except ErroIA as e:
            erros.append(str(e))
    raise ErroIA("nenhuma IA respondeu: " + " | ".join(erros) if erros else
                 "nenhuma IA configurada (coloque ao menos uma chave no .env)")
