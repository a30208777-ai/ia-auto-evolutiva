"""Envio do e-mail de aviso (SMTP, ou Resend se RESEND_API_KEY estiver no .env)."""
import smtplib
from email.message import EmailMessage

import requests

from . import config


class ErroEmail(Exception):
    pass


def configurado():
    return bool(config.RESEND_API_KEY or (config.SMTP_HOST and config.EMAIL_REMETENTE))


def enviar(para, dominio):
    corpo = config.TEXTO_EMAIL + f"\n\n(site: {dominio})"
    if config.RESEND_API_KEY:
        r = requests.post("https://api.resend.com/emails", timeout=20,
                          headers={"Authorization": "Bearer " + config.RESEND_API_KEY},
                          json={"from": config.EMAIL_REMETENTE, "to": [para],
                                "subject": config.ASSUNTO_EMAIL, "text": corpo})
        if r.status_code >= 400:
            raise ErroEmail(f"Resend HTTP {r.status_code}: {r.text[:200]}")
        return "resend"
    if not (config.SMTP_HOST and config.EMAIL_REMETENTE):
        raise ErroEmail("e-mail não configurado (SMTP_HOST/SMTP_USUARIO/SMTP_SENHA ou RESEND_API_KEY)")
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = config.EMAIL_REMETENTE, para, config.ASSUNTO_EMAIL
    msg.set_content(corpo)
    try:
        with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORTA, timeout=30) as s:
            s.starttls()
            if config.SMTP_USUARIO:
                s.login(config.SMTP_USUARIO, config.SMTP_SENHA)
            s.send_message(msg)
    except (smtplib.SMTPException, OSError) as e:
        raise ErroEmail(str(e)) from e
    return "smtp"
