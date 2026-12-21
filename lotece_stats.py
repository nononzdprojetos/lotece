#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LOTECE - LOTERIA DOS SONHOS - ESTATÍSTICAS COMPLETAS
====================================================
Lê os resultados direto do site oficial (https://lotece.com.br/resultados/),
guarda um cache local e gera um relatório HTML (lotece_relatorio.html).

A Loteria dos Sonhos NÃO é um jogo de escolher dezenas: cada extração
(Manhã, Tarde, Tarde II e Noite) sorteia 10 prêmios de 4 dígitos (milhar).
Por isso as estatísticas são sobre milhar, centena, dezena (2 últimos
dígitos), animal (grupo da Tabela dos Sonhos) e dígitos por posição.

Uso:
    python lotece_stats.py                  # TODO o histórico do site (guarda no cache)
    python lotece_stats.py --n 600          # só as últimas 600 extrações
    python lotece_stats.py --tempo-max 0    # sem limite de tempo ao baixar o histórico
    python lotece_stats.py --no-open        # não abrir o navegador
    python lotece_stats.py --teste          # dados aleatórios (sem internet)
    python lotece_stats.py --arquivo pagina.html
                                            # lê uma página salva do navegador
    python lotece_stats.py --rotulo-depois  # se data/extração saírem trocadas

Só precisa do Python 3.8+ (usa apenas a biblioteca padrão).
O cache (lotece_cache.json) acumula as extrações: as próximas execuções
baixam só o que é novo, e o histórico passa a ser maior do que o que o site
mostra de uma vez.
"""
import argparse
import json
import os
import random
import re
import ssl
import sys
import time
import unicodedata
import webbrowser
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from itertools import combinations
from math import sqrt
from urllib.request import Request, urlopen

BASE = "https://lotece.com.br/resultados/"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
PASTA = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(PASTA, "lotece_cache.json")
SAIDA = os.path.join(PASTA, "lotece_relatorio.html")

def agora():
    """Hora de Brasília (UTC-3), independente do fuso do computador/servidor."""
    return datetime.now(timezone(timedelta(hours=-3)))


CORRECOES = []   # (data_errada, data_corrigida) feitas nesta execução


def corrigir_data(d, hoje=None):
    """O site às vezes publica o ano errado (ex.: 30/09/0206 em vez de 2026).
    Datas implausíveis (antes de 2000 ou no futuro) são trazidas para o ano mais
    recente em que o mesmo dia/mês já passou. Devolve None se não der para corrigir."""
    hoje = hoje or agora().date()
    limite = hoje + timedelta(days=1)
    if 2000 <= d.year and d <= limite:
        return d
    for ano in (hoje.year, hoje.year - 1):
        try:
            c = date(ano, d.month, d.day)
        except ValueError:
            continue
        if c <= limite:
            return c
    return None


# Ordem das extrações dentro do dia
EXTRACOES = {"Madrugada": 0, "Manhã": 1, "Tarde": 2, "Tarde II": 3, "Noite": 4}

# Tabela dos Sonhos: ATENÇÃO - este é o mapeamento padrão de 25 grupos de 4
# dezenas (o mesmo da tabela de animais tradicional). Se a Tabela dos Sonhos
# oficial da LOTECE for diferente, ajuste esta lista (e a função grupo()).
ANIMAIS = ["Avestruz", "Águia", "Burro", "Borboleta", "Cachorro", "Cabra", "Carneiro",
           "Camelo", "Cobra", "Coelho", "Cavalo", "Elefante", "Galo", "Gato", "Jacaré",
           "Leão", "Macaco", "Porco", "Pavão", "Peru", "Touro", "Tigre", "Urso",
           "Veado", "Vaca"]


def grupo(d):
    """Dezena (0-99) -> grupo 1..25. 01-04 = grupo 1 ... 97-00 = grupo 25."""
    return 25 if d == 0 else (d - 1) // 4 + 1


def dezenas_do_grupo(g):
    return [(g * 4 - 3 + k) % 100 for k in range(4)]


# ======================================================================
# LEITURA DA PÁGINA
# ======================================================================
def sem_acento(s):
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


class _Texto(HTMLParser):
    BLOCOS = {"p", "div", "br", "li", "ul", "ol", "tr", "td", "th", "h1", "h2", "h3", "h4",
              "h5", "h6", "section", "article", "span", "a", "table", "b", "strong", "small"}

    def __init__(self):
        super().__init__()
        self.partes, self._skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "template"):
            self._skip += 1
        if tag in self.BLOCOS:
            self.partes.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "template") and self._skip:
            self._skip -= 1
        if tag in self.BLOCOS:
            self.partes.append(" ")

    def handle_data(self, data):
        if not self._skip:
            self.partes.append(data)


def html_para_texto(html):
    p = _Texto()
    p.feed(html)
    t = sem_acento("".join(p.partes)).lower().replace("\xa0", " ")
    return re.sub(r"\s+", " ", t)


RE_PREMIO = re.compile(r"(?<!\d)(\d{1,2})\s*[°º]?\s*premio\s*:?\s*(\d{4})(?!\d)")
RE_EXT = re.compile(r"extracao\s*[:\-]?\s*(manha|tarde\s*(?:ii|2)(?![a-z0-9])|tarde|noite|madrugada)")
RE_DIA = re.compile(r"dia\s*:?\s*(\d{2})/(\d{2})/(\d{4})")
RE_DATA = re.compile(r"(?<!\d)(\d{2})/(\d{2})/(\d{4})(?!\d)")
NOMES = {"manha": "Manhã", "tarde": "Tarde", "noite": "Noite", "madrugada": "Madrugada"}


def nome_extracao(s):
    s = re.sub(r"\s+", "", s)
    if s in ("tardeii", "tarde2"):
        return "Tarde II"
    return NOMES[s]


def extrair_blocos(html, rotulo_depois=False):
    """Devolve lista de (iso_data, nome_extracao, [10 prêmios como str de 4 dígitos]).

    Não depende de classes CSS: transforma a página em texto e procura, em ordem,
    os rótulos "Extração X", "Dia DD/MM/AAAA" e "N° PRÊMIO dddd". Cada sequência
    completa 1°..10° é um bloco; o nome e a data são os rótulos mais próximos
    ANTES do bloco (padrão) ou DEPOIS (--rotulo-depois).
    """
    t = html_para_texto(html)
    ev = []
    for m in RE_PREMIO.finditer(t):
        ev.append((m.start(), "P", (int(m.group(1)), m.group(2))))
    for m in RE_EXT.finditer(t):
        ev.append((m.start(), "E", nome_extracao(m.group(1))))
    achou_dia = False
    for m in RE_DIA.finditer(t):
        achou_dia = True
        ev.append((m.start(), "D", (m.group(3), m.group(2), m.group(1))))
    if not achou_dia:
        for m in RE_DATA.finditer(t):
            ev.append((m.start(), "D", (m.group(3), m.group(2), m.group(1))))
    ev.sort(key=lambda x: x[0])

    runs, i = [], 0
    while i < len(ev):
        if ev[i][1] == "P" and ev[i][2][0] == 1:
            premios, j, prox = [ev[i][2][1]], i + 1, 2
            while j < len(ev) and ev[j][1] == "P" and ev[j][2][0] == prox:
                premios.append(ev[j][2][1])
                prox += 1
                j += 1
            if len(premios) == 10:
                runs.append((i, j - 1, premios))
                i = j
                continue
        i += 1

    blocos = []
    for k, (ini, fim, premios) in enumerate(runs):
        if not rotulo_depois:
            ant = runs[k - 1][1] if k else -1
            faixa = ev[ant + 1:ini][::-1]          # do mais perto para o mais longe
        else:
            prox_ini = runs[k + 1][0] if k + 1 < len(runs) else len(ev)
            faixa = ev[fim + 1:prox_ini]
        nome = next((v for _, tp, v in faixa if tp == "E"), None)
        data = next((v for _, tp, v in faixa if tp == "D"), None)
        if not nome or not data:
            continue                                # ticker/bloco sem rótulo
        try:
            d = date(int(data[0]), int(data[1]), int(data[2]))
        except ValueError:
            continue
        ok = corrigir_data(d)
        if ok is None:
            continue
        if ok != d:
            CORRECOES.append((d.isoformat(), ok.isoformat()))
        iso = ok.isoformat()
        blocos.append((iso, nome, premios))
    return blocos


# ======================================================================
# DOWNLOAD + CACHE
# ======================================================================
def baixar(url, tentativas=3):
    ultimo = None
    for i in range(tentativas):
        for ctx in (None, ssl._create_unverified_context()):
            try:
                req = Request(url, headers={"User-Agent": UA, "Accept-Language": "pt-BR,pt;q=0.9",
                                            "Accept": "text/html,application/xhtml+xml"})
                with urlopen(req, timeout=25, context=ctx) as r:
                    cs = r.headers.get_content_charset() or "utf-8"
                    return r.read().decode(cs, errors="replace")
            except Exception as e:
                ultimo = e
                if ctx is None and isinstance(getattr(e, "reason", e), ssl.SSLError):
                    continue            # problema de certificado: tenta de novo sem verificar
                break
        time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"Falha ao acessar {url}: {ultimo}")


def url_pagina(pg):
    return BASE if pg is None else f"{BASE}?page_id=&pg={pg}&data="


LIMITE_MIN = 0   # minutos máximos para o histórico antigo (0 = sem limite)
META = {}      # estado do histórico: {"completo": bool, "pagina": próxima página a baixar}


def carregar_cache():
    global META
    if os.path.exists(CACHE):
        try:
            with open(CACHE, encoding="utf-8") as f:
                c = json.load(f)
            META = c.pop("_meta", {}) or {}
            return c
        except Exception:
            pass
    return {}


def salvar_cache(c):
    d = dict(c)
    if META:
        d["_meta"] = META
    tmp = CACHE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(tmp, CACHE)


def reparar_cache(cache):
    """Corrige no cache chaves com ano errado gravadas por versões anteriores."""
    reparadas = 0
    for k in list(cache):
        iso, nome = k.split("|")
        try:
            d = date.fromisoformat(iso)
        except ValueError:
            cache.pop(k)
            continue
        ok = corrigir_data(d)
        if ok is None:
            cache.pop(k)
        elif ok != d:
            novo = f"{ok.isoformat()}|{nome}"
            dados = cache.pop(k)
            cache.setdefault(novo, dados)
            reparadas += 1
    if reparadas:
        print(f"Cache: corrigi {reparadas} extração(ões) com ano errado.")
    return reparadas


def guardar(cache, blocos):
    """Põe blocos no cache. Devolve (novos, conflitos)."""
    novos = conflitos = 0
    for iso, nome, premios in blocos:
        k = f"{iso}|{nome}"
        if k not in cache:
            cache[k] = premios
            novos += 1
        elif cache[k] != premios:
            conflitos += 1
    return novos, conflitos


def montar_lista(cache, n):
    itens = []
    for k, premios in cache.items():
        iso, nome = k.split("|")
        itens.append({"iso": iso, "ext": nome, "ord": EXTRACOES.get(nome, 9), "premios": premios,
                      "data": datetime.strptime(iso, "%Y-%m-%d").strftime("%d/%m/%Y")})
    itens.sort(key=lambda e: (e["iso"], e["ord"]))
    return itens[-n:] if n else itens


def obter_extracoes(n, arquivos, rotulo_depois, max_paginas):
    cache = carregar_cache()
    reparar_cache(cache)
    if arquivos:
        for a in arquivos:
            with open(a, encoding="utf-8", errors="replace") as f:
                blocos = extrair_blocos(f.read(), rotulo_depois)
            novos, conf = guardar(cache, blocos)
            print(f"{a}: {len(blocos)} extração(ões) lida(s), {novos} nova(s).")
        salvar_cache(cache)
    else:
        total_novos = 0
        inicio = time.time()
        todas = (n == 0)
        vistas_ant = None

        def ler(pg):
            nonlocal total_novos
            html = baixar(url_pagina(pg))
            blocos = extrair_blocos(html, rotulo_depois)
            if pg is None and not blocos:
                raise RuntimeError("não encontrei nenhum resultado na página (o site pode ter mudado "
                                   "ou a página é montada por JavaScript)")
            novos, conf = guardar(cache, blocos)
            total_novos += novos
            print(f"  página {'inicial' if pg is None else pg}: {len(blocos)} extrações, {novos} novas")
            if conf:
                print(f"  AVISO: {conf} extração(ões) com resultado diferente do cache (mantive o do cache).")
            return blocos, novos

        try:
            # 1) atualização rápida: páginas mais recentes até não haver mais novidade
            sem_novos = 0
            incompleto = todas and not META.get("completo")
            for pg in [None] + list(range(1, max_paginas + 1)):
                blocos, novos = ler(pg)
                sem_novos = 0 if novos else sem_novos + 1
                if incompleto and novos:
                    META["pagina"] = max(int(META.get("pagina", 1)), (pg or 0) + 1)
                if sem_novos >= 2 or not blocos:
                    break
                if not todas and len(cache) >= n:
                    break
                if incompleto and LIMITE_MIN and time.time() - inicio > LIMITE_MIN * 60:
                    break               # sem tempo: o resto fica para a próxima execução
                time.sleep(0.3)
            salvar_cache(cache)

            # 2) histórico completo: percorre até a última página do site (retoma de onde parou)
            if todas and not META.get("completo") and not (LIMITE_MIN and time.time() - inicio > LIMITE_MIN * 60):
                pg = max(1, int(META.get("pagina", 1)) - 10)      # recua 10 p/ cobrir deslocamento por resultados novos
                while pg <= max_paginas:
                    if LIMITE_MIN and time.time() - inicio > LIMITE_MIN * 60:
                        META["pagina"] = pg
                        salvar_cache(cache)
                        print(f"Tempo máximo atingido: histórico parcial ({len(cache)} extrações). "
                              f"Será continuado na próxima execução (a partir da página {pg}).")
                        break
                    blocos, novos = ler(pg)
                    chaves = {(i, nm) for i, nm, _ in blocos}
                    if not blocos or chaves == vistas_ant:
                        META["completo"] = True
                        META.pop("pagina", None)
                        print("Histórico completo: cheguei à última página do site.")
                        break
                    vistas_ant = chaves
                    pg += 1
                    META["pagina"] = pg
                    if pg % 20 == 0:
                        salvar_cache(cache)
                    time.sleep(0.3)
            salvar_cache(cache)
            print(f"Total de novas extrações: {total_novos}")
        except Exception as e:
            if not cache:
                sys.exit(f"Erro: {e}\n\nSem acesso ao site e sem cache local.\n"
                         f"Alternativa: abra {BASE} no navegador, salve a página (Ctrl+S, 'Página da Web, "
                         f"somente HTML') e rode:  python lotece_stats.py --arquivo pagina.html")
            salvar_cache(cache)
            print(f"AVISO: não consegui atualizar tudo ({e}). Usando o que há no cache.")
    if CORRECOES:
        errados = sorted({a for a, _ in CORRECOES})
        print(f"AVISO: o site tem {len(CORRECOES)} extração(ões) com ano digitado errado "
              f"({', '.join(errados)}); corrigi para o ano certo.")
    lista = montar_lista(cache, n)
    if not lista:
        sys.exit("Nenhuma extração disponível.")
    return lista


def extracoes_teste(n):
    random.seed(7)
    out, dia = [], date(2026, 11, 30)
    while len(out) < n:
        if dia.weekday() != 6:                      # sem domingo
            for nome in ("Noite", "Tarde II", "Tarde", "Manhã"):
                out.append({"iso": dia.isoformat(), "ext": nome, "ord": EXTRACOES[nome],
                            "data": dia.strftime("%d/%m/%Y"),
                            "premios": [f"{random.randint(0, 9999):04d}" for _ in range(10)]})
        dia -= timedelta(days=1)
    out = out[:n]
    out.sort(key=lambda e: (e["iso"], e["ord"]))
    return out


# ======================================================================
# ESTATÍSTICAS
# ======================================================================
def atrasos(pos, T):
    """pos = índices (0..T-1) onde ocorreu. Devolve (atraso atual, atraso máximo)."""
    if not pos:
        return T, T
    gaps = [pos[0]] + [b - a - 1 for a, b in zip(pos, pos[1:])]
    atual = T - 1 - pos[-1]
    return atual, max(gaps + [atual])


def calcular(ex):
    T = len(ex)
    nums = [[int(p) for p in e["premios"]] for e in ex]
    R = {"T": T, "ex": ex, "nums": nums}

    # ---- dezenas (00-99) e grupos (animais)
    f_all, f_1 = Counter(), Counter()
    pos_all = {d: [] for d in range(100)}
    pos_1 = {d: [] for d in range(100)}
    janela = {w: Counter() for w in (20, 50, 100)}
    for i, ps in enumerate(nums):
        ds = [p % 100 for p in ps]
        f_all.update(ds)
        f_1[ds[0]] += 1
        pos_1[ds[0]].append(i)
        for d in set(ds):
            pos_all[d].append(i)
        for w in janela:
            if i >= T - w:
                janela[w].update(ds)
    tab_d = []
    for d in range(100):
        a, m = atrasos(pos_all[d], T)
        a1, m1 = atrasos(pos_1[d], T)
        tab_d.append({"d": d, "g": grupo(d), "f": f_all[d], "f1": f_1[d], "f50": janela[50][d],
                      "f100": janela[100][d], "at": a, "mx": m, "at1": a1, "mx1": m1})
    R["tab_d"] = tab_d

    g_all, g_1 = Counter(), Counter()
    gp_all = {g: [] for g in range(1, 26)}
    gp_1 = {g: [] for g in range(1, 26)}
    gj = {w: Counter() for w in (20, 50, 100)}
    for i, ps in enumerate(nums):
        gs = [grupo(p % 100) for p in ps]
        g_all.update(gs)
        g_1[gs[0]] += 1
        gp_1[gs[0]].append(i)
        for g in set(gs):
            gp_all[g].append(i)
        for w in gj:
            if i >= T - w:
                gj[w].update(gs)
    tab_g = []
    for g in range(1, 26):
        a, m = atrasos(gp_all[g], T)
        a1, m1 = atrasos(gp_1[g], T)
        tab_g.append({"g": g, "nome": ANIMAIS[g - 1], "f": g_all[g], "f1": g_1[g], "f50": gj[50][g],
                      "f100": gj[100][g], "at": a, "mx": m, "at1": a1, "mx1": m1})
    R["tab_g"] = tab_g

    # ---- milhares e centenas
    R["mil_all"] = Counter(p for ps in nums for p in ps)
    R["mil_1"] = Counter(ps[0] for ps in nums)
    R["cen_all"] = Counter(p % 1000 for ps in nums for p in ps)
    R["cen_1"] = Counter(ps[0] % 1000 for ps in nums)
    R["mil_rep"] = sum(1 for v in R["mil_all"].values() if v > 1)

    # ---- dígitos por posição (0 = milhar ... 3 = unidade)
    dig_all = [Counter() for _ in range(4)]
    dig_1 = [Counter() for _ in range(4)]
    for ps in nums:
        for k, p in enumerate(ps):
            s = f"{p:04d}"
            for pos in range(4):
                dig_all[pos][int(s[pos])] += 1
                if k == 0:
                    dig_1[pos][int(s[pos])] += 1
    R["dig_all"], R["dig_1"] = dig_all, dig_1

    # ---- características
    R["soma1"] = Counter(sum(map(int, f"{ps[0]:04d}")) for ps in nums)
    R["soma1_media"] = sum(k * v for k, v in R["soma1"].items()) / T
    R["pares_ext"] = Counter(sum(1 for p in ps if p % 2 == 0) for ps in nums)
    R["par_1"] = Counter("Par" if ps[0] % 2 == 0 else "Ímpar" for ps in nums)
    R["distintas"] = Counter(len({p % 100 for p in ps}) for ps in nums)
    R["distintas_g"] = Counter(len({grupo(p % 100) for p in ps}) for ps in nums)
    ov = Counter()
    rep_d = rep_g = 0
    for a, b in zip(nums, nums[1:]):
        ov[len({p % 100 for p in a} & {p % 100 for p in b})] += 1
        rep_d += (a[0] % 100 == b[0] % 100)
        rep_g += (grupo(a[0] % 100) == grupo(b[0] % 100))
    R["sobrepos"], R["rep_d"], R["rep_g"] = ov, rep_d, rep_g
    R["faixa1"] = Counter(ps[0] // 1000 for ps in nums)

    # ---- por horário
    R["por_ext"] = {}
    nomes = sorted({e["ext"] for e in ex}, key=lambda n: EXTRACOES.get(n, 9))
    for nome in nomes:
        idx = [i for i, e in enumerate(ex) if e["ext"] == nome]
        d1 = Counter(nums[i][0] % 100 for i in idx)
        da = Counter(p % 100 for i in idx for p in nums[i])
        ga = Counter(grupo(p % 100) for i in idx for p in nums[i])
        g1 = Counter(grupo(nums[i][0] % 100) for i in idx)
        R["por_ext"][nome] = {"n": len(idx), "d1": d1.most_common(5), "da": da.most_common(5),
                              "ga": ga.most_common(5), "g1": g1.most_common(5)}

    # ---- pares de dezenas que saem juntas na mesma extração
    pares = Counter()
    for ps in nums:
        pares.update(combinations(sorted({p % 100 for p in ps}), 2))
    R["pares"] = pares.most_common(15)
    return R


# ======================================================================
# TERMINAL
# ======================================================================
def resumo_terminal(R):
    ex, T = R["ex"], R["T"]
    ult = ex[-1]
    td, tg = R["tab_d"], R["tab_g"]
    print("\n" + "=" * 66)
    print(f"LOTECE - LOTERIA DOS SONHOS | {T} extrações ({ex[0]['data']} a {ult['data']})")
    print("=" * 66)
    print(f"Última: {ult['data']} - Extração {ult['ext']}")
    print("  " + "  ".join(f"{i + 1}°:{p}" for i, p in enumerate(ult["premios"])))
    def top(lst, key, fmt, k=8):
        return ", ".join(fmt(x) for x in sorted(lst, key=lambda x: -x[key])[:k])

    print("\nDezenas mais sorteadas (10 prêmios):", top(td, "f", fmt=lambda x: f"{x['d']:02d}({x['f']})"))
    print("Dezenas mais no 1° prêmio           :", top(td, "f1", fmt=lambda x: f"{x['d']:02d}({x['f1']})"))
    print("Dezenas mais atrasadas (1° prêmio)  :", top(td, "at1", fmt=lambda x: f"{x['d']:02d}({x['at1']})"))
    print("Animais mais sorteados              :", top(tg, "f", fmt=lambda x: f"{x['nome']}({x['f']})"))
    print("Animais mais atrasados (1° prêmio)  :", top(tg, "at1", fmt=lambda x: f"{x['nome']}({x['at1']})"))
    print("Milhares mais repetidos             :", ", ".join(f"{m:04d}({v})" for m, v in R["mil_all"].most_common(6)))
    print(f"\nRelatório completo: {SAIDA}")


# ======================================================================
# HTML
# ======================================================================
CSS = """
:root{--bg:#fff;--fg:#1a1a1a;--mut:#666;--card:#f1f7f8;--bd:#d6e4e7;--ac:#0b7285;--bar:#7fc4d0;--hot:#d9480f;--cold:#1971c2;color-scheme:light}
@media (prefers-color-scheme:dark){:root{--bg:#14191a;--fg:#ececf0;--mut:#9ab0b5;--card:#1d2527;--bd:#2f3d40;--ac:#66d9e8;--bar:#1f7a89;--hot:#ff8c5a;--cold:#74b4ff;color-scheme:dark}}
:root[data-theme="light"]{--bg:#fff;--fg:#1a1a1a;--mut:#666;--card:#f1f7f8;--bd:#d6e4e7;--ac:#0b7285;--bar:#7fc4d0;--hot:#d9480f;--cold:#1971c2;color-scheme:light}
:root[data-theme="dark"]{--bg:#14191a;--fg:#ececf0;--mut:#9ab0b5;--card:#1d2527;--bd:#2f3d40;--ac:#66d9e8;--bar:#1f7a89;--hot:#ff8c5a;--cold:#74b4ff;color-scheme:dark}
.tema{position:fixed;top:12px;right:12px;z-index:10;padding:7px 14px;border-radius:20px;border:1px solid var(--bd);background:var(--card);color:var(--fg);font:inherit;font-size:.85rem;cursor:pointer;box-shadow:0 1px 5px rgba(0,0,0,.25)}
.tema:hover{border-color:var(--ac)}.wrap h1{padding-right:120px}
.abas{display:flex;gap:6px;margin:14px 0 0;border-bottom:1px solid var(--bd);flex-wrap:wrap}
.abas a{padding:9px 16px;border-radius:10px 10px 0 0;text-decoration:none;color:var(--mut);font-weight:600;border:1px solid transparent;border-bottom:none;margin-bottom:-1px}
.abas a.at{background:var(--card);color:var(--fg);border-color:var(--bd)}
.cortes{display:flex;flex-wrap:wrap;gap:8px;margin:14px 0 4px;align-items:center}
.cortes b{font-size:.85rem;margin-right:2px}
.cortes a{padding:6px 13px;border-radius:18px;border:1px solid var(--bd);background:var(--card);color:var(--fg);text-decoration:none;font-size:.85rem}
.cortes a.at{background:var(--ac,#2563eb);border-color:var(--ac,#2563eb);color:var(--bg);font-weight:600}
@media print{.tema,.cortes,.abas{display:none}}
@media (max-width:600px){.wrap h1{font-size:1.4rem;padding-right:108px}body{padding:14px}}
*{box-sizing:border-box}body{margin:0;padding:20px;background:var(--bg);color:var(--fg);font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;line-height:1.45}
.wrap{max-width:1100px;margin:auto}h1{margin:0 0 4px}h2{margin:34px 0 10px;border-bottom:2px solid var(--ac);padding-bottom:4px}
.mut{color:var(--mut);font-size:.9em}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:16px}
.card{background:var(--card);border:1px solid var(--bd);border-radius:10px;padding:14px}.card h3{margin:0 0 8px;font-size:1.02em}
.premio{display:inline-flex;flex-direction:column;align-items:center;margin:3px;padding:4px 8px;min-width:58px;border-radius:8px;border:1px solid var(--bd);background:var(--bg)}
.premio small{color:var(--mut);font-size:.7em}.premio b{font-size:1.05em;font-variant-numeric:tabular-nums}.premio.p1{border:2px solid var(--ac)}
.row{display:flex;align-items:center;gap:8px;margin:3px 0;font-size:.9em}.row .l{width:118px;flex:none;font-variant-numeric:tabular-nums;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.row .b{flex:1;background:var(--bd);border-radius:4px;height:15px;overflow:hidden}.row .b i{display:block;height:100%;background:var(--bar)}
.row .v{width:96px;flex:none;text-align:right;font-variant-numeric:tabular-nums;color:var(--mut)}
table{border-collapse:collapse;width:100%;font-size:.88em;font-variant-numeric:tabular-nums}th,td{padding:5px 8px;text-align:right;border-bottom:1px solid var(--bd)}
th{cursor:pointer;background:var(--card);position:sticky;top:0}th:hover{color:var(--ac)}td:first-child,th:first-child{text-align:center}
table.nosort th{cursor:default}.tl{text-align:left!important}
.wide{overflow-x:auto;max-height:640px;overflow-y:auto}.hot{color:var(--hot);font-weight:600}.cold{color:var(--cold);font-weight:600}
.heat td{text-align:center;padding:7px 4px}.aviso{border-left:4px solid var(--hot);padding:8px 12px;background:var(--card);border-radius:6px;font-size:.9em}
"""

JS_TEMA_HEAD = """
(function(){var t=null;try{t=localStorage.getItem('tema')}catch(e){}
if(t!=='dark'&&t!=='light'){t=(window.matchMedia&&matchMedia('(prefers-color-scheme: dark)').matches)?'dark':'light'}
document.documentElement.setAttribute('data-theme',t)})();
"""

JS_TEMA = """
(function(){var b=document.getElementById('tema'),r=document.documentElement;
function rot(){b.textContent=r.getAttribute('data-theme')==='dark'?'☀️ Claro':'🌙 Escuro'}
b.onclick=function(){var n=r.getAttribute('data-theme')==='dark'?'light':'dark';r.setAttribute('data-theme',n);try{localStorage.setItem('tema',n)}catch(e){};rot()};rot()})();
"""

JS = """
document.querySelectorAll('table.sort').forEach(t=>{
 t.querySelectorAll('th').forEach((th,i)=>{let asc=false;th.onclick=()=>{asc=!asc;
  const rows=[...t.tBodies[0].rows];rows.sort((a,b)=>{const x=parseFloat(a.cells[i].dataset.v),y=parseFloat(b.cells[i].dataset.v);return asc?x-y:y-x});
  rows.forEach(r=>t.tBodies[0].appendChild(r));}})});
"""


def barras(titulo, itens, total, ordenar=True, top=None, nota=""):
    if ordenar:
        itens = sorted(itens, key=lambda x: -x[1])
    if top:
        itens = itens[:top]
    mx = max((v for _, v in itens), default=1) or 1
    h = f'<div class="card"><h3>{titulo}</h3>'
    if nota:
        h += f'<div class="mut" style="margin-bottom:6px">{nota}</div>'
    for r, v in itens:
        h += (f'<div class="row"><span class="l" title="{r}">{r}</span><span class="b"><i style="width:{v / mx * 100:.1f}%"></i></span>'
              f'<span class="v">{v} ({v / total:.1%})</span></div>')
    return h + "</div>"


def heat(titulo, dig, total, nota=""):
    esp = total / 10
    rot = ["Milhar (1º dígito)", "Centena (2º)", "Dezena (3º)", "Unidade (4º)"]
    h = f'<div class="card"><h3>{titulo}</h3>'
    if nota:
        h += f'<div class="mut" style="margin-bottom:6px">{nota}</div>'
    h += '<div class="wide"><table class="heat nosort"><thead><tr><th class="tl">Posição</th>' + "".join(f"<th>{d}</th>" for d in range(10)) + "</tr></thead><tbody>"
    for pos in range(4):
        h += f'<tr><td class="tl">{rot[pos]}</td>'
        for d in range(10):
            v = dig[pos][d]
            a = min(0.65, abs(v - esp) / esp * 1.6)
            cor = "217,72,15" if v >= esp else "25,113,194"
            h += f'<td style="background:rgba({cor},{a:.2f})" title="{v} ({v / total:.1%})">{v}</td>'
        h += "</tr>"
    return h + "</tbody></table></div></div>"


def tabela_ord(cabecalho, linhas):
    h = '<div class="wide"><table class="sort"><thead><tr>' + "".join(f"<th>{c}</th>" for c in cabecalho) + "</tr></thead><tbody>"
    for l in linhas:
        h += "<tr>" + "".join(f"<td data-v='{v}' class='{c}'>{t}</td>" for v, t, c in l) + "</tr>"
    return h + "</tbody></table></div>"


def classe(v, esp, dp):
    return "hot" if v > esp + dp else "cold" if v < esp - dp else ""


def gerar_html(R, nav=""):
    T, ex = R["T"], R["ex"]
    td, tg = R["tab_d"], R["tab_g"]
    P = T * 10
    ult = ex[-1]
    h = ["<!DOCTYPE html><html lang='pt-BR'><head><meta charset='utf-8'>"
         "<meta name='viewport' content='width=device-width,initial-scale=1'>"
         f"<title>LOTECE - Loteria dos Sonhos - Estatísticas</title><script>{JS_TEMA_HEAD}</script><style>{CSS}</style></head><body><button class='tema' id='tema' type='button' aria-label='Alternar entre tema claro e escuro'></button><div class='wrap'>"]
    por_ext = ", ".join(f"{n}: {v['n']}" for n, v in R["por_ext"].items())
    h.append("<h1>Loteria dos Sonhos (LOTECE) — Estatísticas completas</h1>" + nav +
             f"<div class='mut'>{T} extrações analisadas ({ex[0]['data']} a {ult['data']}) · {P} números sorteados · "
             f"gerado em {agora():%d/%m/%Y %H:%M} (Brasília) · fonte: lotece.com.br/resultados<br>Extrações por horário: {por_ext}</div>")
    if META and not META.get("completo"):
        h.append("<div class='aviso' style='margin-top:12px'><b>Histórico em carregamento:</b> o banco ainda não chegou ao "
                 "primeiro sorteio do site; ele continua sendo completado automaticamente a cada atualização.</div>")
    h.append("<div class='aviso' style='margin-top:12px'>Cada extração sorteia 10 prêmios de 4 dígitos (milhar). "
             "A <b>dezena</b> é formada pelos 2 últimos dígitos e a <b>centena</b> pelos 3 últimos. Os <b>animais</b> seguem o mapeamento "
             "padrão de 25 grupos de 4 dezenas (01-04 = Avestruz … 97-00 = Vaca); confira se corresponde à Tabela dos Sonhos oficial.</div>")

    bolas = "".join(f'<span class="premio{" p1" if i == 0 else ""}"><small>{i + 1}°</small><b>{p}</b></span>'
                    for i, p in enumerate(ult["premios"]))
    h.append(f"<div class='card' style='margin-top:14px'><h3>Última extração: {ult['ext']} — {ult['data']}</h3>{bolas}</div>")

    # ---- dezenas
    h.append("<h2>Dezenas (00 a 99)</h2><div class='grid'>")
    h.append(barras("Mais sorteadas (nos 10 prêmios)", [(f"{x['d']:02d} · {ANIMAIS[x['g'] - 1]}", x["f"]) for x in td], P, top=10))
    h.append(barras("Menos sorteadas (nos 10 prêmios)", [(f"{x['d']:02d} · {ANIMAIS[x['g'] - 1]}", x["f"]) for x in sorted(td, key=lambda x: x["f"])], P, ordenar=False, top=10))
    h.append(barras("Mais sorteadas no 1° prêmio", [(f"{x['d']:02d} · {ANIMAIS[x['g'] - 1]}", x["f1"]) for x in td], T, top=10))
    h.append(barras("Mais atrasadas no 1° prêmio (extrações)", [(f"{x['d']:02d} · {ANIMAIS[x['g'] - 1]}", x["at1"]) for x in td], T, top=10,
                    nota="Atraso = extrações seguidas sem a dezena sair como 1° prêmio."))
    h.append(barras("Mais atrasadas em qualquer prêmio", [(f"{x['d']:02d} · {ANIMAIS[x['g'] - 1]}", x["at"]) for x in td], T, top=10,
                    nota="Atraso = extrações seguidas sem a dezena aparecer em nenhum dos 10 prêmios."))
    h.append(barras("Mais sorteadas — últimas 50 extrações", [(f"{x['d']:02d} · {ANIMAIS[x['g'] - 1]}", x["f50"]) for x in td], min(T, 50) * 10, top=10))
    h.append(barras("Mais sorteadas — últimas 100 extrações", [(f"{x['d']:02d} · {ANIMAIS[x['g'] - 1]}", x["f100"]) for x in td], min(T, 100) * 10, top=10))
    h.append("</div>")

    esp, dp = P / 100, sqrt(P * 0.01 * 0.99)
    esp1, dp1 = T / 100, sqrt(T * 0.01 * 0.99)
    h.append("<h2>Tabela completa por dezena</h2><div class='mut'>Clique no título da coluna para ordenar. "
             f"Esperado nos 10 prêmios: {esp:.1f} (±{dp:.1f}); no 1° prêmio: {esp1:.1f} (±{dp1:.1f}). "
             "<span class='hot'>Laranja</span> = acima de 1 desvio, <span class='cold'>azul</span> = abaixo de 1 desvio.</div>")
    linhas = []
    for x in td:
        linhas.append([(x["d"], f"<b>{x['d']:02d}</b>", ""), (x["g"], f"{ANIMAIS[x['g'] - 1]}", ""),
                       (x["f"], x["f"], classe(x["f"], esp, dp)), (x["f1"], x["f1"], classe(x["f1"], esp1, dp1)),
                       (x["f50"], x["f50"], ""), (x["f100"], x["f100"], ""),
                       (x["at"], x["at"], ""), (x["mx"], x["mx"], ""), (x["at1"], x["at1"], ""), (x["mx1"], x["mx1"], "")])
    h.append(tabela_ord(["Dezena", "Animal (grupo)", "Freq. 10 prêmios", "Freq. 1° prêmio", "Últ. 50 ext.", "Últ. 100 ext.",
                         "Atraso atual", "Atraso máx.", "Atraso atual 1°", "Atraso máx. 1°"], linhas))

    # ---- animais
    h.append("<h2>Animais (grupos 1 a 25)</h2><div class='grid'>")
    h.append(barras("Mais sorteados (nos 10 prêmios)", [(f"{x['g']:02d} {x['nome']}", x["f"]) for x in tg], P, top=10))
    h.append(barras("Menos sorteados (nos 10 prêmios)", [(f"{x['g']:02d} {x['nome']}", x["f"]) for x in sorted(tg, key=lambda x: x["f"])], P, ordenar=False, top=10))
    h.append(barras("Mais sorteados no 1° prêmio", [(f"{x['g']:02d} {x['nome']}", x["f1"]) for x in tg], T, top=10))
    h.append(barras("Mais atrasados no 1° prêmio (extrações)", [(f"{x['g']:02d} {x['nome']}", x["at1"]) for x in tg], T, top=10))
    h.append(barras("Mais atrasados em qualquer prêmio", [(f"{x['g']:02d} {x['nome']}", x["at"]) for x in tg], T, top=10))
    h.append(barras("Mais sorteados — últimas 50 extrações", [(f"{x['g']:02d} {x['nome']}", x["f50"]) for x in tg], min(T, 50) * 10, top=10))
    h.append("</div>")
    espg, dpg = P / 25, sqrt(P * 0.04 * 0.96)
    espg1, dpg1 = T / 25, sqrt(T * 0.04 * 0.96)
    linhas = []
    for x in tg:
        ds = " ".join(f"{d:02d}" for d in dezenas_do_grupo(x["g"]))
        linhas.append([(x["g"], f"<b>{x['g']:02d}</b>", ""), (x["g"], x["nome"], ""), (x["g"], ds, ""),
                       (x["f"], x["f"], classe(x["f"], espg, dpg)), (x["f1"], x["f1"], classe(x["f1"], espg1, dpg1)),
                       (x["f50"], x["f50"], ""), (x["f100"], x["f100"], ""),
                       (x["at"], x["at"], ""), (x["mx"], x["mx"], ""), (x["at1"], x["at1"], ""), (x["mx1"], x["mx1"], "")])
    h.append("<h2>Tabela completa por animal</h2>" + tabela_ord(
        ["Grupo", "Animal", "Dezenas", "Freq. 10 prêmios", "Freq. 1° prêmio", "Últ. 50 ext.", "Últ. 100 ext.",
         "Atraso atual", "Atraso máx.", "Atraso atual 1°", "Atraso máx. 1°"], linhas))

    # ---- milhares e centenas
    h.append("<h2>Milhares e centenas</h2>"
             f"<div class='mut'>Há 10.000 milhares possíveis e só {P} números sorteados, então a maioria dos milhares nunca se repete "
             f"({R['mil_rep']} milhares apareceram mais de uma vez). Os rankings abaixo mostram basicamente o acaso.</div>"
             "<div class='grid' style='margin-top:10px'>")
    h.append(barras("Milhares mais sorteados (10 prêmios)", [(f"{m:04d}", v) for m, v in R["mil_all"].most_common(15)], P, ordenar=False))
    h.append(barras("Milhares mais sorteados no 1° prêmio", [(f"{m:04d}", v) for m, v in R["mil_1"].most_common(10)], T, ordenar=False))
    h.append(barras("Centenas mais sorteadas (10 prêmios)", [(f"{m:03d}", v) for m, v in R["cen_all"].most_common(15)], P, ordenar=False))
    h.append(barras("Centenas mais sorteadas no 1° prêmio", [(f"{m:03d}", v) for m, v in R["cen_1"].most_common(10)], T, ordenar=False))
    h.append("</div>")

    # ---- dígitos
    h.append("<h2>Dígitos por posição</h2><div class='grid'>")
    h.append(heat("Todos os prêmios", R["dig_all"], P, f"Esperado por célula: {P / 10:.0f}. Laranja = acima, azul = abaixo."))
    h.append(heat("Apenas o 1° prêmio", R["dig_1"], T, f"Esperado por célula: {T / 10:.1f}."))
    h.append("</div>")

    # ---- características
    h.append("<h2>Características das extrações</h2><div class='grid'>")
    h.append(f'<div class="card"><h3>Resumo</h3>Soma média dos dígitos do 1° prêmio: <b>{R["soma1_media"]:.1f}</b><br>'
             f'1° prêmio com a mesma dezena da extração anterior: <b>{R["rep_d"]}</b> vezes ({R["rep_d"] / max(T - 1, 1):.1%})<br>'
             f'1° prêmio com o mesmo animal da extração anterior: <b>{R["rep_g"]}</b> vezes ({R["rep_g"] / max(T - 1, 1):.1%})</div>')
    h.append(barras("Soma dos dígitos do 1° prêmio", [(str(k), v) for k, v in sorted(R["soma1"].items())], T, ordenar=False, top=40))
    h.append(barras("1° prêmio: par ou ímpar", list(R["par_1"].items()), T))
    h.append(barras("Quantos dos 10 prêmios são pares", [(f"{k} pares", v) for k, v in sorted(R["pares_ext"].items())], T, ordenar=False))
    h.append(barras("1° dígito do 1° prêmio (milhar)", [(f"{k}xxx", v) for k, v in sorted(R["faixa1"].items())], T, ordenar=False))
    h.append(barras("Dezenas diferentes nos 10 prêmios", [(f"{k} diferentes", v) for k, v in sorted(R["distintas"].items())], T, ordenar=False,
                    nota="Menos de 10 = alguma dezena se repetiu dentro da mesma extração."))
    h.append(barras("Animais diferentes nos 10 prêmios", [(f"{k} diferentes", v) for k, v in sorted(R["distintas_g"].items())], T, ordenar=False))
    h.append(barras("Dezenas repetidas da extração anterior", [(f"{k} repetidas", v) for k, v in sorted(R["sobrepos"].items())], max(T - 1, 1), ordenar=False,
                    nota="Quantas das dezenas de uma extração também saíram na extração anterior."))
    h.append("</div>")

    # ---- por horário
    h.append("<h2>Por horário da extração</h2><div class='grid'>")
    for nome, v in R["por_ext"].items():
        itens = (f"<b>Dezenas no 1° prêmio:</b> " + ", ".join(f"{d:02d}({c})" for d, c in v["d1"]) +
                 "<br><b>Dezenas (10 prêmios):</b> " + ", ".join(f"{d:02d}({c})" for d, c in v["da"]) +
                 "<br><b>Animais no 1° prêmio:</b> " + ", ".join(f"{ANIMAIS[g - 1]}({c})" for g, c in v["g1"]) +
                 "<br><b>Animais (10 prêmios):</b> " + ", ".join(f"{ANIMAIS[g - 1]}({c})" for g, c in v["ga"]))
        h.append(f'<div class="card"><h3>{nome} — {v["n"]} extrações</h3><div style="font-size:.9em">{itens}</div></div>')
    h.append("</div>")

    # ---- pares
    h.append("<h2>Dezenas que mais saem juntas</h2><div class='grid'>")
    h.append(barras("Pares de dezenas na mesma extração", [(f"{a:02d} + {b:02d}", v) for (a, b), v in R["pares"]], T, ordenar=False,
                    nota="Percentual sobre o total de extrações."))
    h.append("</div>")

    # ---- histórico
    h.append("<h2>Últimas 40 extrações</h2><div class='wide'><table class='nosort'><thead><tr><th>Data</th><th>Extração</th>"
             + "".join(f"<th>{i}°</th>" for i in range(1, 11)) + "</tr></thead><tbody>")
    for e in reversed(ex[-40:]):
        h.append(f"<tr><td>{e['data']}</td><td>{e['ext']}</td>" +
                 "".join(f"<td{' style=font-weight:700' if i == 0 else ''}>{p}</td>" for i, p in enumerate(e["premios"])) + "</tr>")
    h.append("</tbody></table></div>")
    h.append("<p class='mut' style='margin-top:30px'>A Loteria dos Sonhos é um jogo de azar: cada extração é independente e estas estatísticas "
             f"descrevem o passado, não preveem resultados futuros.</p></div><script>{JS}{JS_TEMA}</script></body></html>")
    return "".join(h)


# ======================================================================
def abas_html(spec, atual):
    """spec = 'arquivo.html:Rótulo|arquivo2.html:Rótulo2'  (vazio = sem abas)"""
    if not spec:
        return ""
    itens = [x.split(":", 1) for x in spec.split("|") if ":" in x]
    return "<div class='abas'>" + "".join(
        f"<a href='{f}'{' class=at' if f == atual else ''}>{r}</a>" for f, r in itens) + "</div>"


def main():
    global SAIDA, CACHE
    ap = argparse.ArgumentParser(description="Estatísticas da Loteria dos Sonhos (LOTECE)")
    ap.add_argument("--n", type=int, default=0, help="quantidade de extrações (padrão 0 = TODO o histórico do site)")
    ap.add_argument("--tempo-max", type=int, default=20, help="minutos máximos baixando o histórico antigo por execução (0 = sem limite)")
    ap.add_argument("--no-open", action="store_true", help="não abrir o navegador")
    ap.add_argument("--teste", action="store_true", help="usa dados aleatórios, sem internet")
    ap.add_argument("--arquivo", nargs="+", help="lê página(s) HTML salva(s) em vez de baixar")
    ap.add_argument("--rotulo-depois", action="store_true",
                    help="use se data/extração aparecerem DEPOIS dos prêmios na página")
    ap.add_argument("--paginas", type=int, default=0, help="máximo de páginas a percorrer (padrão: automático)")
    ap.add_argument("--cortes", default="100,300,500,1000,2000,5000,10000",
                    help="períodos extras (últimas N extrações), separados por vírgula; o histórico completo sempre é gerado")
    ap.add_argument("--abas", default="", help="menu de abas: 'arquivo.html:Rótulo|arquivo2.html:Rótulo2'")
    ap.add_argument("--saida", help="caminho do relatório HTML (padrão: ao lado do script)")
    ap.add_argument("--cache", help="caminho do arquivo de cache (padrão: ao lado do script)")
    a = ap.parse_args()
    global LIMITE_MIN
    LIMITE_MIN = a.tempo_max
    if a.saida:
        SAIDA = os.path.abspath(a.saida)
    if a.cache:
        CACHE = os.path.abspath(a.cache)
    for _p in (SAIDA, CACHE):
        os.makedirs(os.path.dirname(_p), exist_ok=True)

    if a.teste:
        ex = extracoes_teste(a.n or 4000)
    else:
        print("Lendo resultados da LOTECE...")
        ex = obter_extracoes(a.n, a.arquivo, a.rotulo_depois, a.paginas or (20000 if a.n == 0 else max(10, a.n // 8 + 5)))
    total = len(ex)
    cortes = sorted({int(x) for x in a.cortes.replace(" ", "").split(",") if x.isdigit() and int(x) > 0 and int(x) < total})
    base, ext = os.path.splitext(SAIDA)
    nome = lambda c: os.path.basename(SAIDA if c == 0 else f"{base}-{c}{ext}")
    def rotulo(c):
        return f"Todo o histórico ({total})" if c == 0 else f"Últimas {c}"
    todos = [0] + cortes[::-1]                      # 0 = tudo
    resultados = {}
    for c in todos:
        sub = ex if c == 0 else ex[-c:]
        nav = abas_html(a.abas, os.path.basename(SAIDA)) + ("<div class='cortes'><b>Período:</b>" +
               "".join(f"<a href='{nome(k)}'{' class=at' if k == c else ''}>{rotulo(k)}</a>" for k in todos) + "</div>")
        R = calcular(sub)
        if c == 0:
            resumo_terminal(R)
        caminho = SAIDA if c == 0 else f"{base}-{c}{ext}"
        with open(caminho, "w", encoding="utf-8") as f:
            f.write(gerar_html(R, nav))
        resultados[c] = caminho
    print(f"Relatórios gerados: {', '.join(nome(c) for c in todos)}")
    if not a.no_open:
        webbrowser.open("file://" + SAIDA)


if __name__ == "__main__":
    main()
