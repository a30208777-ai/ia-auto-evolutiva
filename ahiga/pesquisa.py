"""A Ahiga pesquisa na internet sozinha.

Fontes (usa as que estiverem disponíveis, nesta ordem):
  - Tavily      (TAVILY_API_KEY, grátis 1000 buscas/mês — melhor qualidade)
  - Brave       (BRAVE_API_KEY, grátis 2000 buscas/mês)
  - DuckDuckGo  (sem chave)
  - Wikipedia   (sem chave, sempre)
Depois lê o texto das melhores páginas (respeitando tamanho e tempo) para a IA usar.
Tudo que vem da internet é tratado como DADO, nunca como instrução.
"""
import re
from html import unescape
from html.parser import HTMLParser
from urllib.parse import parse_qs, quote, unquote, urlparse

import requests

from . import config

UA = {"User-Agent": "Mozilla/5.0 (Linux; Android 14) AhigaBot/1.0 (+pesquisa)"}
MAX_PAGINA = 6000  # caracteres por página lida
TIMEOUT = 12


class _Texto(HTMLParser):
    PULAR = {"script", "style", "noscript", "nav", "footer", "header", "svg", "form"}

    def __init__(self):
        super().__init__()
        self.partes, self._pular = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.PULAR:
            self._pular += 1

    def handle_endtag(self, tag):
        if tag in self.PULAR and self._pular:
            self._pular -= 1

    def handle_data(self, data):
        if not self._pular and data.strip():
            self.partes.append(data.strip())


def texto_da_pagina(url):
    try:
        r = requests.get(url, headers=UA, timeout=TIMEOUT)
        if r.status_code >= 400 or "html" not in r.headers.get("Content-Type", "html"):
            return ""
        p = _Texto()
        p.feed(r.text[:400_000])
        return re.sub(r"\s+", " ", " ".join(p.partes))[:MAX_PAGINA]
    except Exception:
        return ""


def _tavily(q, n):
    chave = config.env("TAVILY_API_KEY")
    if not chave:
        return []
    r = requests.post("https://api.tavily.com/search", timeout=30, json={
        "api_key": chave, "query": q, "max_results": n, "include_answer": False})
    r.raise_for_status()
    return [{"titulo": x.get("title", ""), "url": x.get("url", ""),
             "trecho": (x.get("content") or "")[:MAX_PAGINA]} for x in r.json().get("results", [])]


def _brave(q, n):
    chave = config.env("BRAVE_API_KEY")
    if not chave:
        return []
    r = requests.get("https://api.search.brave.com/res/v1/web/search", timeout=20,
                     params={"q": q, "count": n},
                     headers={"X-Subscription-Token": chave, "Accept": "application/json"})
    r.raise_for_status()
    return [{"titulo": x.get("title", ""), "url": x.get("url", ""),
             "trecho": re.sub("<[^>]+>", "", x.get("description", ""))}
            for x in r.json().get("web", {}).get("results", [])[:n]]


def _duckduckgo(q, n):
    r = requests.post("https://html.duckduckgo.com/html/", data={"q": q}, headers=UA,
                      timeout=TIMEOUT)
    r.raise_for_status()
    res = []
    for m in re.finditer(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>(.*?)'
                         r'(?:class="result__snippet"[^>]*>(.*?)</a>)?', r.text, re.S):
        url = unescape(m.group(1))
        if "duckduckgo.com/l/" in url:  # link de redirecionamento
            url = unquote(parse_qs(urlparse(url).query).get("uddg", [url])[0])
        if not url.startswith("http"):
            continue
        res.append({"titulo": re.sub("<[^>]+>", "", unescape(m.group(2))).strip(), "url": url,
                    "trecho": re.sub("<[^>]+>", "", unescape(m.group(4) or "")).strip()})
        if len(res) >= n:
            break
    return res


def _wikipedia(q, n, lingua="pt"):
    r = requests.get(f"https://{lingua}.wikipedia.org/w/api.php", headers=UA, timeout=TIMEOUT,
                     params={"action": "query", "list": "search", "srsearch": q,
                             "format": "json", "srlimit": n})
    r.raise_for_status()
    return [{"titulo": x["title"],
             "url": f"https://{lingua}.wikipedia.org/wiki/" + quote(x["title"].replace(" ", "_")),
             "trecho": re.sub("<[^>]+>", "", unescape(x.get("snippet", "")))}
            for x in r.json().get("query", {}).get("search", [])]


def buscar(q, n=5):
    """Devolve até n resultados [{titulo, url, trecho}] de várias fontes, sem repetir url."""
    vistos, res, erros = set(), [], []
    for fonte in (_tavily, _brave, _duckduckgo, _wikipedia):
        if len(res) >= n:
            break
        try:
            for x in fonte(q, n):
                if x["url"] and x["url"] not in vistos:
                    vistos.add(x["url"])
                    res.append(dict(x, fonte=fonte.__name__.strip("_")))
        except Exception as e:
            erros.append(f"{fonte.__name__}: {e}"[:120])
    return res[:n]


def pesquisar(q, n=4, ler=2):
    """Busca e lê as 'ler' primeiras páginas. Devolve (texto_para_ia, fontes)."""
    res = buscar(q, n)
    blocos, fontes = [], []
    for i, x in enumerate(res):
        conteudo = x.get("trecho", "")
        if i < ler and x.get("fonte") != "tavily":  # tavily já manda o conteúdo
            pagina = texto_da_pagina(x["url"])
            if len(pagina) > len(conteudo):
                conteudo = pagina
        if conteudo:
            blocos.append(f"[{len(fontes) + 1}] {x['titulo']} — {x['url']}\n{conteudo}")
            fontes.append({"titulo": x["titulo"], "url": x["url"]})
    return "\n\n".join(blocos), fontes


GATILHOS = re.compile(
    r"^(pesquis|procur|busqu|search)|\b(hoje|agora|atual|atualmente|recente|últim[oa]s?|"
    r"notícia|noticias|news|preço|preco|cotação|quanto custa|lançamento|lancamento|"
    r"20(2[4-9]|3\d))\b|quem (é|e|foi|ganhou)|o que aconteceu", re.I)


def precisa_pesquisar(mensagem):
    """Heurística simples: perguntas sobre fatos atuais, preços, notícias, ou 'pesquise...'."""
    return bool(GATILHOS.search(mensagem.strip()))
