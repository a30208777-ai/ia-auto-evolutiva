#!/usr/bin/env bash
# Termux / Linux:  bash ligar.sh
cd "$(dirname "$0")"
pip install -q -r requirements.txt 2>/dev/null || pip install -q flask requests
[ -f .env ] || { cp .env.exemplo .env; echo "Criei o .env — preencha as chaves e rode de novo."; exit 1; }

# Tira do .env os campos que não são mais usados aqui (gateway, rota vermelha, outro servidor).
# O AHIGA_GATEWAY_TOKEN da Ahiga (linha sem #) fica. Cópia do .env antigo: .env.bak
if grep -qE '^#? ?(SUPABASE_URL|SUPABASE_SERVICE_KEY|GATEWAY_BACKUP_CHAVE|GATEWAY_GITHUB_TOKEN|GATEWAY_AHIGA_URL|AHIGA_SITES_INICIAIS|AHIGA_MAX_PAGINAS|AHIGA_INTERVALO_VERMELHO_H|AHIGA_PRAZO_DIAS|AHIGA_ENVIO_AUTOMATICO|AHIGA_CENTRAL_URL|AHIGA_DOMINIO|AHIGA_EMAIL_DONO)=|^# AHIGA_GATEWAY_TOKEN=|^# (=+ SÓ NO SERVIÇO DO GATEWAY|---- Rota vermelha|---- Só para uma Ahiga|sites por onde ela começa|1 = manda o e-mail sozinha|gere com: python -m gateway|GATEWAY_USUARIOS=|---- Supabase \(deixe vazio)' .env; then
  cp .env .env.bak && chmod 600 .env.bak
  sed -i -E \
    -e '/^#? ?(SUPABASE_URL|SUPABASE_SERVICE_KEY|GATEWAY_BACKUP_CHAVE|GATEWAY_GITHUB_TOKEN|GATEWAY_AHIGA_URL)=/d' \
    -e '/^#? ?(AHIGA_SITES_INICIAIS|AHIGA_MAX_PAGINAS|AHIGA_INTERVALO_VERMELHO_H|AHIGA_PRAZO_DIAS|AHIGA_ENVIO_AUTOMATICO)=/d' \
    -e '/^#? ?(AHIGA_CENTRAL_URL|AHIGA_DOMINIO|AHIGA_EMAIL_DONO)=/d' \
    -e '/^# AHIGA_GATEWAY_TOKEN=/d' \
    -e '/^# (=+ SÓ NO SERVIÇO DO GATEWAY|---- Rota vermelha|---- Só para uma Ahiga|sites por onde ela começa|1 = manda o e-mail sozinha|gere com: python -m gateway|GATEWAY_USUARIOS=|---- Supabase \(deixe vazio)/d' \
    .env
  cat -s .env > .env.tmp && mv .env.tmp .env && chmod 600 .env
  echo "Limpei campos antigos do .env (cópia em .env.bak)."
fi

pkill -f "python main.py" 2>/dev/null
python main.py
