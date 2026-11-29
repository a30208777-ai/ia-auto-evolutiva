"""Rota vermelha: a Ahiga vai de site em site procurando quem usa a Ahiga de forma paga.

Como ela reconhece a Ahiga num site:
- cabeçalho HTTP  X-Ahiga  ou  X-Powered-By: ahiga   (toda Ahiga manda isso — ver app.py)
- <meta name="generator" content="ahiga">
- script/iframe/link com "ahiga" no endereço (widget, /ahiga/chat ...)
- domínio registrado em ahiga_instancias (a instância avisa a central sozinha)
Como ela reconhece cobrança: páginas de preço/planos/assinatura/checkout, "R$", "/mês",
links de pagamento (Stripe, Hotmart, Mercado Pago, PayPal, Kiwify...).

Ela respeita o robots.txt, espera entre pedidos e não visita endereços de rede interna.
"""
import ipaddress
import re
import socket
import time
from collections import deque
from html.parser import HTMLParser
from urllib import robotparser
from urllib.parse import urljoin, urlparse

import requests

from . import banco, config

PALAVRAS_PAGO = [
    r"\bpre[çc]os?\b", r"\bplanos?\b", r"\bassinatura\b", r"\bassine\b", r"\bpricing\b",
    r"\bsubscribe\b", r"\bsubscription\b", r"\bcheckout\b", r"\bcomprar\b", r"\bpremium\b",
    r"R\$\s?\d", r"US\$\s?\d", r"\$\s?\d+[.,]?\d*\s?/\s?(m[eê]s|month|mo)\b", r"/\s?m[eê]s\b",
    r"\bper month\b", r"\bpor m[eê]s\b", r"\bpague\b", r"\bpix\b",
]
SITES_PAGAMENTO = ("stripe.com", "checkout.stripe", "hotmart", "mercadopago", "pagseguro",
                   "paypal.com", "kiwify", "eduzz", "gumroad", "lemonsqueezy", "paddle.com",
                   "pay.google", "asaas")
CAMINHOS_INTERESSE = re.compile(
    r"pre[cç]o|pricing|plano|plans|assin|subscri|checkout|premium|contato|contact|sobre|about|"
    r"termos|terms|ia|ai|chat|bot", re.I)
RE_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PAGINAS_POR_SITE = 8
ESPERA_S = 1.0

_estado = {"rodando": False, "inicio": None, "fim": None, "paginas": 0, "sites": 0,
           "casos_novos": 0, "erro": None}


def estado():
    return dict(_estado)


class _Leitor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self.emails, self.marcas, self.texto = [], set(), [], []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta" and (a.get("name") or "").lower() == "generator" and \
                "ahiga" in (a.get("content") or "").lower():
            self.marcas.append("meta generator=ahiga")
        for campo in ("src", "href", "data-src", "action"):
            v = a.get(campo) or ""
            if campo == "href" and tag == "a":
                if v.lower().startswith("mailto:"):
                    self.emails.add(v[7:].split("?")[0].strip())
                else:
                    self.links.append(v)
            if "ahiga" in v.lower() and tag in ("script", "iframe", "link", "form", "img"):
                self.marcas.append(f"<{tag} {campo}={v[:120]}>")
        if tag == "form" and a.get("action"):
            self.links.append(a["action"])
        for k, v in a.items():
            if k.startswith("data-ahiga"):
                self.marcas.append(f"atributo {k}")

    def handle_data(self, data):
        if len(self.texto) < 4000:
            self.texto.append(data)


def dominio_de(url):
    host = (urlparse(url if "//" in url else "https://" + url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _endereco_permitido(url):
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        return False
    if config.PERMITIR_REDE_LOCAL:
        return True
    try:
        for info in socket.getaddrinfo(p.hostname, None):
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                return False
    except (socket.gaierror, ValueError):
        return False
    return True


class _Robots:
    def __init__(self, sessao):
        self.s, self.cache = sessao, {}

    def pode(self, url):
        p = urlparse(url)
        base = f"{p.scheme}://{p.netloc}"
        if base not in self.cache:
            rp = robotparser.RobotFileParser()
            try:
                r = self.s.get(base + "/robots.txt", timeout=10)
                rp.parse(r.text.splitlines() if r.status_code == 200 else [])
            except requests.RequestException:
                rp.parse([])
            self.cache[base] = rp
        return self.cache[base].can_fetch(config.USER_AGENT, url)


def analisar_pagina(url, resposta):
    """Devolve dict com marcas da Ahiga, sinais de cobrança, e-mails e links da página."""
    h = {k.lower(): v for k, v in resposta.headers.items()}
    marcas = []
    if "x-ahiga" in h:
        marcas.append("cabeçalho X-Ahiga")
    if "ahiga" in h.get("x-powered-by", "").lower():
        marcas.append("cabeçalho X-Powered-By: ahiga")
    leitor = _Leitor()
    tipo = h.get("content-type", "")
    if "html" in tipo or not tipo:
        try:
            leitor.feed(resposta.text[:600_000])
        except Exception:
            pass
    marcas += leitor.marcas
    texto = " ".join(leitor.texto)
    if re.search(r"powered by ahiga|feito com ahiga|usa a ahiga|ia ahiga", texto, re.I):
        marcas.append("texto menciona Ahiga")
    pago = sorted({p for p in PALAVRAS_PAGO if re.search(p, texto, re.I)})
    links = [urljoin(url, l) for l in leitor.links if not l.startswith(("javascript:", "#"))]
    pago += sorted({"link de pagamento: " + s for l in links for s in SITES_PAGAMENTO if s in l})
    emails = set(leitor.emails) | set(RE_EMAIL.findall(texto))
    return {"marcas": marcas, "pago": pago, "emails": emails, "links": links}


def _escolher_email(emails, dominio):
    emails = [e.lower().strip(".") for e in emails if not e.lower().endswith((".png", ".jpg"))]
    do_site = [e for e in emails if e.split("@")[-1].endswith(dominio)]
    for preferido in ("contato", "contact", "legal", "juridico", "suporte", "support", "admin"):
        for e in do_site:
            if e.startswith(preferido):
                return e
    return (do_site or emails or [None])[0]


def verificar_site(url_inicial, sessao=None, robots=None):
    """Visita até PAGINAS_POR_SITE páginas de um site. Devolve o resumo e os links externos."""
    sessao = sessao or _sessao()
    robots = robots or _Robots(sessao)
    dominio = dominio_de(url_inicial)
    fila, vistos = deque([url_inicial]), set()
    res = {"dominio": dominio, "marcas": [], "pago": [], "emails": set(), "paginas": [],
           "pagina_marca": None}
    externos = set()
    while fila and len(vistos) < PAGINAS_POR_SITE:
        url = fila.popleft().split("#")[0]
        if url in vistos or not _endereco_permitido(url) or not robots.pode(url):
            vistos.add(url)
            continue
        vistos.add(url)
        try:
            r = sessao.get(url, timeout=15, allow_redirects=True)
        except requests.RequestException:
            continue
        finally:
            _estado["paginas"] += 1
            time.sleep(ESPERA_S)
        if r.status_code >= 400:
            continue
        a = analisar_pagina(r.url, r)
        res["paginas"].append(r.url)
        if a["marcas"] and not res["pagina_marca"]:
            res["pagina_marca"] = r.url
        res["marcas"] += [f"{m} ({r.url})" for m in a["marcas"]]
        res["pago"] += [f"{p} ({r.url})" for p in a["pago"]]
        res["emails"] |= a["emails"]
        for l in a["links"]:
            d = dominio_de(l)
            if d == dominio:
                if CAMINHOS_INTERESSE.search(urlparse(l).path or "") or len(vistos) < 2:
                    fila.append(l)
            elif d and urlparse(l).scheme in ("http", "https"):
                externos.add(f"{urlparse(l).scheme}://{urlparse(l).netloc}/")
    res["email"] = _escolher_email(res["emails"], dominio)
    res["emails"] = sorted(res["emails"])
    return res, externos


def _sessao():
    s = requests.Session()
    s.headers["User-Agent"] = config.USER_AGENT
    return s


def _registrar_caso(res, instancia=None):
    """Cria um caso se o site tem a Ahiga + cobrança e ainda não há caso aberto para ele."""
    b = banco.banco()
    abertos = [c for c in b.listar("ahiga_casos", {"dominio": res["dominio"]})
               if c["status"] != "resolvido"]
    if abertos:
        return None
    if not res["marcas"] and instancia:
        res["marcas"] = ["domínio registrado como instância da Ahiga"]
    if not res["marcas"] or not res["pago"]:
        return None
    # Prova forte = marca técnica achada no próprio site. Só texto, ou só o registro
    # (que qualquer um pode fazer), é prova fraca e espera confirmação manual.
    forte = any("texto menciona" not in m and "registrado" not in m for m in res["marcas"])
    email = res["email"] or (instancia or {}).get("email")
    caso = b.inserir("ahiga_casos", {
        "dominio": res["dominio"], "email": email, "status": "suspeito",
        "prova_forte": forte, "marcas": res["marcas"][:20], "pago": res["pago"][:20],
        "paginas": res["paginas"][:20], "avisado_em": None, "prazo": None,
    })
    _estado["casos_novos"] += 1
    if config.ENVIO_AUTOMATICO and forte and email:
        from . import licenca
        licenca.avisar(caso["id"])
    return caso


def rodar(sites=None, max_paginas=None):
    """Roda a rota vermelha inteira. Chamada pelo agendador (a própria Ahiga) ou por /vermelho."""
    if _estado["rodando"]:
        return {"ok": False, "motivo": "a rota vermelha já está rodando"}
    max_paginas = max_paginas or config.MAX_PAGINAS
    _estado.update(rodando=True, inicio=time.time(), fim=None, paginas=0, sites=0,
                   casos_novos=0, erro=None)
    b = banco.banco()
    try:
        instancias = {i["dominio"]: i for i in b.listar("ahiga_instancias") if i.get("dominio")}
        semente = list(sites or []) + config.SITES_INICIAIS + [
            "https://" + d + "/" for d in instancias]
        fila = deque(s if "//" in s else "https://" + s for s in semente)
        feitos = set()
        sessao = _sessao()
        robots = _Robots(sessao)
        while fila and _estado["paginas"] < max_paginas:
            url = fila.popleft()
            d = dominio_de(url)
            if not d or d in feitos:
                continue
            feitos.add(d)
            res, externos = verificar_site(url, sessao, robots)
            _estado["sites"] += 1
            try:
                b.inserir("ahiga_visitados", {"dominio": d, "marcas": len(res["marcas"]),
                                              "pago": len(res["pago"])})
            except Exception:
                pass
            _registrar_caso(res, instancias.get(d))
            fila.extend(e for e in externos if dominio_de(e) not in feitos)
    except Exception as e:
        _estado["erro"] = str(e)
    finally:
        _estado.update(rodando=False, fim=time.time())
    return {"ok": True, **estado()}
