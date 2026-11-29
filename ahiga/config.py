"""Configuração da Ahiga — tudo vem de variáveis de ambiente (ou do arquivo .env).

Nunca coloque chaves direto no código nem no GitHub: use o .env (que está no .gitignore).
"""
import os


def _carregar_env(caminho=".env"):
    """Lê um .env simples (CHAVE=valor) sem precisar de biblioteca extra."""
    if not os.path.exists(caminho):
        return
    with open(caminho, encoding="utf-8") as f:
        for linha in f:
            linha = linha.strip()
            if not linha or linha.startswith("#") or "=" not in linha:
                continue
            k, v = linha.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_carregar_env(os.environ.get("AHIGA_ENV_ARQUIVO", ".env"))


def env(nome, padrao=""):
    return os.environ.get(nome, padrao)


def env_bool(nome, padrao=False):
    v = os.environ.get(nome)
    if v is None:
        return padrao
    return v.strip().lower() in ("1", "true", "sim", "yes", "on")


def env_int(nome, padrao):
    try:
        return int(os.environ.get(nome, padrao))
    except ValueError:
        return padrao


NOME_IA = "ahiga"
ASSINATURA = "onemapasofficeal-ia"

# ---- Servidor ----
PORTA = env_int("PORT", 8080)
ADMIN_TOKEN = env("AHIGA_ADMIN_TOKEN")  # protege as rotas de administração
DADOS_DIR = env("AHIGA_DADOS_DIR", "dados")  # banco local enquanto o Supabase não está ligado

# ---- Banco: a Ahiga fala com o GATEWAY no Render, nunca direto com o Supabase ----
GATEWAY_URL = env("AHIGA_GATEWAY_URL").rstrip("/")
GATEWAY_USUARIO = env("AHIGA_GATEWAY_USUARIO", "ahiga")
GATEWAY_TOKEN = env("AHIGA_GATEWAY_TOKEN")

# ---- Só o GATEWAY usa isto (não coloque no .env da Ahiga) ----
SUPABASE_URL = env("SUPABASE_URL").rstrip("/")
SUPABASE_KEY = env("SUPABASE_SERVICE_KEY") or env("SUPABASE_KEY")

# ---- Licença / modo economia ----
# Se esta Ahiga roda no servidor de outra pessoa, ela pergunta à central se foi bloqueada.
CENTRAL_URL = env("AHIGA_CENTRAL_URL").rstrip("/")
DOMINIO_INSTANCIA = env("AHIGA_DOMINIO")  # domínio do site onde esta instância roda
PRAZO_DIAS = env_int("AHIGA_PRAZO_DIAS", 7)

# ---- Rota vermelha (rastreador) ----
SITES_INICIAIS = [s.strip() for s in env("AHIGA_SITES_INICIAIS").split(",") if s.strip()]
MAX_PAGINAS = env_int("AHIGA_MAX_PAGINAS", 200)
INTERVALO_VERMELHO_H = env_int("AHIGA_INTERVALO_VERMELHO_H", 24)
# Só manda o e-mail sozinha quando a prova é forte (marca da ahiga + cobrança achadas).
# Se 0, todo caso espera você confirmar em /vermelho/confirmar/<id>.
ENVIO_AUTOMATICO = env_bool("AHIGA_ENVIO_AUTOMATICO", False)
PERMITIR_REDE_LOCAL = env_bool("AHIGA_PERMITIR_REDE_LOCAL", False)  # só para testes
USER_AGENT = "AhigaBot/1.0 (+verificacao de termos de uso)"

# ---- E-mail ----
SMTP_HOST = env("SMTP_HOST")
SMTP_PORTA = env_int("SMTP_PORTA", 587)
SMTP_USUARIO = env("SMTP_USUARIO")
SMTP_SENHA = env("SMTP_SENHA")
EMAIL_REMETENTE = env("AHIGA_EMAIL_REMETENTE") or SMTP_USUARIO
RESEND_API_KEY = env("RESEND_API_KEY")  # alternativa ao SMTP

# ---- Auto-evolução ----
INTERVALO_EVOLUIR_H = env_int("AHIGA_INTERVALO_EVOLUIR_H", 6)
AGENDADOR_LIGADO = env_bool("AHIGA_AGENDADOR", True)

ASSUNTO_EMAIL = "ISSO É UM AVISO DE AHIGA — Notice"

TEXTO_EMAIL = (
    "ISSO É UM AVISO DE AHIGA\n"
    "Notice\n\n"
    "We found data from the AI (ahiga) on their servers, which is a paid service, "
    "and the terms of use state: \"companies/individuals cannot use the AI to make money.\" "
    "You have up to 1 week to resolve this.\n\n"
    "Signature: " + ASSINATURA
)

AVISO_ECONOMIA = (
    "Esta empresa está usando a ahiga de uma forma paga e isso é proibido pelos termos de uso. "
    "Demos 1 semana para a empresa arrumar e ela não arrumou, então a IA está no modo economia."
)
