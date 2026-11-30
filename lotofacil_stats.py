#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LOTOFÁCIL - ESTATÍSTICAS COMPLETAS
==================================
Busca os últimos sorteios direto da API oficial da Caixa e gera:
  * resumo no terminal
  * relatório HTML (lotofacil_relatorio.html) que abre no navegador

Uso:
    python lotofacil_stats.py              # últimos 300 sorteios
    python lotofacil_stats.py --n 500      # outra quantidade
    python lotofacil_stats.py --no-open    # não abrir o navegador
    python lotofacil_stats.py --teste      # dados aleatórios (sem internet)

Só precisa do Python 3.8+ (usa apenas a biblioteca padrão).
Os sorteios ficam em cache (lotofacil_cache.json): nas próximas execuções
ele baixa apenas os concursos novos.
"""
import argparse
import json
import os
import random
import ssl
import sys
import time
import webbrowser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from itertools import combinations
from urllib.request import Request, urlopen

BASE = "https://servicebus2.caixa.gov.br/portaldeloterias/api/lotofacil"
PASTA = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(PASTA, "lotofacil_cache.json")
SAIDA = os.path.join(PASTA, "lotofacil_relatorio.html")


def agora():
    """Hora de Brasília (UTC-3), independente do fuso do computador/servidor."""
    return datetime.now(timezone(timedelta(hours=-3)))

PRIMOS = {2, 3, 5, 7, 11, 13, 17, 19, 23}
FIBONACCI = {1, 2, 3, 5, 8, 13, 21}
MULT3 = {3, 6, 9, 12, 15, 18, 21, 24}
MIOLO = {7, 8, 9, 12, 13, 14, 17, 18, 19}
MOLDURA = set(range(1, 26)) - MIOLO


# ----------------------------------------------------------------- download
def get_json(url, tentativas=4):
    ultimo = None
    for i in range(tentativas):
        for ctx in (None, ssl._create_unverified_context()):
            try:
                req = Request(url, headers={
                    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
                    "Accept": "application/json",
                })
                with urlopen(req, timeout=20, context=ctx) as r:
                    return json.loads(r.read().decode("utf-8"))
            except Exception as e:
                ultimo = e
                if ctx is None and isinstance(getattr(e, "reason", e), ssl.SSLError):
                    continue  # problema de certificado: tenta de novo sem verificar
                break
        time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"Falha ao acessar {url}: {ultimo}")


def parse(j):
    return {
        "data": j.get("dataApuracao", ""),
        "dezenas": sorted(int(x) for x in j["listaDezenas"]),
    }


def carregar_cache():
    if os.path.exists(CACHE):
        try:
            with open(CACHE, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def salvar_cache(c):
    with open(CACHE, "w", encoding="utf-8") as f:
        json.dump(c, f)


def obter_sorteios(qtd):
    cache = carregar_cache()
    try:
        ultimo = int(get_json(BASE)["numero"])
        print(f"Último concurso na Caixa: {ultimo}")
        alvo = range(ultimo - qtd + 1, ultimo + 1)
        faltam = [n for n in alvo if str(n) not in cache]
        if faltam:
            print(f"Baixando {len(faltam)} concurso(s)...")

            def baixa(n):
                return n, parse(get_json(f"{BASE}/{n}"))

            with ThreadPoolExecutor(max_workers=6) as ex:
                for k, (n, d) in enumerate(ex.map(baixa, faltam), 1):
                    cache[str(n)] = d
                    if k % 25 == 0 or k == len(faltam):
                        print(f"  {k}/{len(faltam)}")
            salvar_cache(cache)
        else:
            print("Cache já está atualizado.")
    except Exception as e:
        if not cache:
            sys.exit(f"Erro: {e}\nSem internet e sem cache local.")
        print(f"AVISO: não consegui atualizar ({e}). Usando o cache local.")
    nums = sorted(int(k) for k in cache)[-qtd:]
    return [(n, cache[str(n)]["data"], cache[str(n)]["dezenas"]) for n in nums]


def sorteios_teste(qtd):
    random.seed(1)
    return [(3000 + i, f"01/01/2026", sorted(random.sample(range(1, 26), 15)))
            for i in range(qtd)]


# --------------------------------------------------------------- estatísticas
def linha(d):
    return (d - 1) // 5


def coluna(d):
    return (d - 1) % 5


def calcular(sorteios):
    ds = [s[2] for s in sorteios]
    total = len(ds)
    R = {"total": total, "primeiro": sorteios[0][0], "ultimo": sorteios[-1][0],
         "data_ultimo": sorteios[-1][1], "dezenas_ultimo": ds[-1]}

    # --- por dezena
    freq = {n: 0 for n in range(1, 26)}
    janelas = {w: Counter() for w in (20, 50, 100)}
    posicoes = {n: [] for n in range(1, 26)}
    for i, d in enumerate(ds):
        for n in d:
            freq[n] += 1
            posicoes[n].append(i)
        for w in janelas:
            if i >= total - w:
                janelas[w].update(d)
    tab = []
    for n in range(1, 26):
        pos = posicoes[n]
        atual = total - 1 - pos[-1] if pos else total
        gaps = []
        if pos:
            gaps.append(pos[0])  # antes da 1ª aparição
            gaps += [b - a - 1 for a, b in zip(pos, pos[1:])]
            gaps.append(atual)
        else:
            gaps = [total]
        tab.append({
            "n": n, "f": freq[n], "f20": janelas[20][n], "f50": janelas[50][n],
            "f100": janelas[100][n], "atual": atual, "max": max(gaps),
            "media": (total - freq[n]) / (freq[n] + 1) if True else 0,
        })
    R["tab"] = tab

    # --- esquemas por linha / coluna
    R["linhas"] = Counter("-".join(str(sum(1 for x in d if linha(x) == r)) for r in range(5)) for d in ds)
    R["linhas_sem_ordem"] = Counter("-".join(map(str, sorted(
        (sum(1 for x in d if linha(x) == r) for r in range(5)), reverse=True))) for d in ds)
    R["colunas"] = Counter("-".join(str(sum(1 for x in d if coluna(x) == c)) for c in range(5)) for d in ds)
    cont_linha = [[sum(1 for x in d if linha(x) == r) for r in range(5)] for d in ds]
    R["media_linha"] = [sum(c[r] for c in cont_linha) / total for r in range(5)]
    R["dist_linha"] = [Counter(c[r] for c in cont_linha) for r in range(5)]

    # --- somas
    somas = [sum(d) for d in ds]
    R["somas"] = Counter(somas)
    R["soma_min"], R["soma_max"], R["soma_media"] = min(somas), max(somas), sum(somas) / total
    R["somas_faixa"] = Counter((s // 10) * 10 for s in somas)
    R["soma_ultimo"] = somas[-1]

    # --- características
    def cnt(fn):
        return Counter(fn(d) for d in ds)

    R["pares"] = cnt(lambda d: sum(1 for x in d if x % 2 == 0))
    R["primos"] = cnt(lambda d: sum(1 for x in d if x in PRIMOS))
    R["fibo"] = cnt(lambda d: sum(1 for x in d if x in FIBONACCI))
    R["mult3"] = cnt(lambda d: sum(1 for x in d if x in MULT3))
    R["moldura"] = cnt(lambda d: sum(1 for x in d if x in MOLDURA))
    rep = Counter()
    for a, b in zip(ds, ds[1:]):
        rep[len(set(a) & set(b))] += 1
    R["repetidas"] = rep

    def maior_seq(d):
        m = a = 1
        for x, y in zip(d, d[1:]):
            a = a + 1 if y == x + 1 else 1
            m = max(m, a)
        return m

    R["seq"] = cnt(maior_seq)

    # --- duplas e trincas mais frequentes
    duplas = Counter()
    for d in ds:
        duplas.update(combinations(d, 2))
    R["duplas"] = duplas.most_common(15)
    trincas = Counter()
    for d in ds:
        trincas.update(combinations(d, 3))
    R["trincas"] = trincas.most_common(10)
    return R


# ------------------------------------------------------------------- terminal
def resumo_terminal(R):
    t = R["tab"]
    print("\n" + "=" * 64)
    print(f"LOTOFÁCIL | {R['total']} concursos ({R['primeiro']} a {R['ultimo']})")
    print("=" * 64)
    print("Último:", R["ultimo"], R["data_ultimo"], " ".join(f"{x:02d}" for x in R["dezenas_ultimo"]))
    print("\nMais sorteadas :", ", ".join(f"{x['n']:02d}({x['f']})" for x in sorted(t, key=lambda x: -x["f"])[:10]))
    print("Menos sorteadas:", ", ".join(f"{x['n']:02d}({x['f']})" for x in sorted(t, key=lambda x: x["f"])[:10]))
    print("Mais atrasadas :", ", ".join(f"{x['n']:02d}({x['atual']})" for x in sorted(t, key=lambda x: -x["atual"])[:10]))
    print("\nEsquemas por linha mais comuns:")
    for k, v in R["linhas"].most_common(5):
        print(f"  {k}  {v}x ({v / R['total']:.1%})")
    print("\nSomas mais comuns:", ", ".join(f"{k}({v})" for k, v in R["somas"].most_common(8)))
    print(f"Soma média: {R['soma_media']:.1f} (min {R['soma_min']}, max {R['soma_max']})")
    print(f"\nRelatório completo: {SAIDA}")


# ----------------------------------------------------------------------- HTML
CSS = """
:root{--bg:#fff;--fg:#1a1a1a;--mut:#666;--card:#f6f6f8;--bd:#e0e0e6;--ac:#7b2cbf;--bar:#b78be0;--hot:#d9480f;--cold:#1971c2}
@media (prefers-color-scheme:dark){:root{--bg:#16161a;--fg:#ececf0;--mut:#9a9aa8;--card:#202026;--bd:#33333c;--ac:#c9a0ff;--bar:#6b3fa0;--hot:#ff8c5a;--cold:#74b4ff}}
*{box-sizing:border-box}body{margin:0;padding:20px;background:var(--bg);color:var(--fg);font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;line-height:1.45}
.wrap{max-width:1100px;margin:auto}h1{margin:0 0 4px}h2{margin:34px 0 10px;border-bottom:2px solid var(--ac);padding-bottom:4px}
.mut{color:var(--mut);font-size:.9em}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:16px}
.card{background:var(--card);border:1px solid var(--bd);border-radius:10px;padding:14px}.card h3{margin:0 0 8px;font-size:1.02em}
.bola{display:inline-flex;width:30px;height:30px;border-radius:50%;background:var(--ac);color:var(--bg);align-items:center;justify-content:center;font-weight:700;margin:2px;font-size:.9em}
.row{display:flex;align-items:center;gap:8px;margin:3px 0;font-size:.9em}.row .l{width:92px;flex:none;font-variant-numeric:tabular-nums}
.row .b{flex:1;background:var(--bd);border-radius:4px;height:15px;overflow:hidden}.row .b i{display:block;height:100%;background:var(--bar)}
.row .v{width:96px;flex:none;text-align:right;font-variant-numeric:tabular-nums;color:var(--mut)}
table{border-collapse:collapse;width:100%;font-size:.88em;font-variant-numeric:tabular-nums}th,td{padding:5px 8px;text-align:right;border-bottom:1px solid var(--bd)}
th{cursor:pointer;background:var(--card);position:sticky;top:0}th:hover{color:var(--ac)}td:first-child,th:first-child{text-align:center}
.wide{overflow-x:auto}.hot{color:var(--hot);font-weight:600}.cold{color:var(--cold);font-weight:600}
"""

JS = """
document.querySelectorAll('table.sort').forEach(t=>{
 t.querySelectorAll('th').forEach((th,i)=>{let asc=false;th.onclick=()=>{asc=!asc;
  const rows=[...t.tBodies[0].rows];rows.sort((a,b)=>{const x=parseFloat(a.cells[i].dataset.v),y=parseFloat(b.cells[i].dataset.v);return asc?x-y:y-x});
  rows.forEach(r=>t.tBodies[0].appendChild(r));}})});
"""


def barras(titulo, itens, total, ordenar=True, top=None, nota=""):
    """itens: lista de (rotulo, contagem)."""
    if ordenar:
        itens = sorted(itens, key=lambda x: -x[1])
    if top:
        itens = itens[:top]
    mx = max((v for _, v in itens), default=1) or 1
    h = f'<div class="card"><h3>{titulo}</h3>'
    if nota:
        h += f'<div class="mut" style="margin-bottom:6px">{nota}</div>'
    for r, v in itens:
        h += (f'<div class="row"><span class="l">{r}</span><span class="b"><i style="width:{v / mx * 100:.1f}%"></i></span>'
              f'<span class="v">{v} ({v / total:.1%})</span></div>')
    return h + "</div>"


def gerar_html(R, sorteios):
    T = R["total"]
    t = R["tab"]
    bolas = "".join(f'<span class="bola">{x:02d}</span>' for x in R["dezenas_ultimo"])
    h = [f"<!DOCTYPE html><html lang='pt-BR'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
         f"<title>Lotofácil - Estatísticas</title><style>{CSS}</style></head><body><div class='wrap'>"]
    h.append(f"<h1>Lotofácil — Estatísticas completas</h1>"
             f"<div class='mut'>{T} concursos analisados ({R['primeiro']} a {R['ultimo']}) · gerado em {agora():%d/%m/%Y %H:%M} (Brasília) · fonte: API oficial da Caixa</div>")
    h.append(f"<div class='card' style='margin-top:14px'><h3>Último concurso: {R['ultimo']} ({R['data_ultimo']}) — soma {R['soma_ultimo']}</h3>{bolas}</div>")

    # ---- dezenas
    h.append("<h2>Dezenas</h2><div class='grid'>")
    h.append(barras("Mais sorteadas", [(f"{x['n']:02d}", x["f"]) for x in t], T, top=10))
    h.append(barras("Menos sorteadas", [(f"{x['n']:02d}", x["f"]) for x in sorted(t, key=lambda x: x["f"])], T, ordenar=False, top=10))
    h.append(barras("Mais atrasadas (concursos sem sair)", [(f"{x['n']:02d}", x["atual"]) for x in t], T, top=10,
                    nota="Atraso atual = quantos concursos seguidos a dezena não aparece."))
    h.append(barras(f"Mais sorteadas — últimos 20", [(f"{x['n']:02d}", x["f20"]) for x in t], 20, top=10))
    h.append(barras(f"Mais sorteadas — últimos 50", [(f"{x['n']:02d}", x["f50"]) for x in t], 50, top=10))
    h.append(barras(f"Mais sorteadas — últimos 100", [(f"{x['n']:02d}", x["f100"]) for x in t], 100, top=10))
    h.append("</div>")

    esperado = T * 15 / 25
    h.append("<h2>Tabela completa por dezena</h2><div class='mut'>Clique no título da coluna para ordenar. "
             f"Frequência esperada em {T} concursos: {esperado:.0f}. "
             "<span class='hot'>Laranja</span> = acima do esperado, <span class='cold'>azul</span> = abaixo.</div>"
             "<div class='wide'><table class='sort'><thead><tr><th>Dezena</th><th>Freq.</th><th>%</th><th>Últ. 20</th>"
             "<th>Últ. 50</th><th>Últ. 100</th><th>Atraso atual</th><th>Atraso máx.</th><th>Atraso médio</th></tr></thead><tbody>")
    for x in t:
        cls = "hot" if x["f"] > esperado * 1.05 else "cold" if x["f"] < esperado * 0.95 else ""
        h.append(f"<tr><td data-v='{x['n']}'><b>{x['n']:02d}</b></td><td data-v='{x['f']}' class='{cls}'>{x['f']}</td>"
                 f"<td data-v='{x['f'] / T * 100:.2f}'>{x['f'] / T:.1%}</td><td data-v='{x['f20']}'>{x['f20']}</td>"
                 f"<td data-v='{x['f50']}'>{x['f50']}</td><td data-v='{x['f100']}'>{x['f100']}</td>"
                 f"<td data-v='{x['atual']}'>{x['atual']}</td><td data-v='{x['max']}'>{x['max']}</td>"
                 f"<td data-v='{x['media']:.2f}'>{x['media']:.1f}</td></tr>")
    h.append("</tbody></table></div>")

    # ---- esquemas
    h.append("<h2>Esquemas por linha e coluna</h2>"
             "<div class='mut'>O volante é uma grade 5×5: linha 1 = 01–05, linha 2 = 06–10, … linha 5 = 21–25. "
             "O esquema “3-3-3-3-3” significa 3 dezenas em cada linha.</div><div class='grid' style='margin-top:10px'>")
    h.append(barras("Esquemas de linha (L1-L2-L3-L4-L5)", list(R["linhas"].items()), T, top=15))
    h.append(barras("Esquemas de linha sem ordem", list(R["linhas_sem_ordem"].items()), T, top=15,
                    nota="Ignora qual linha tem quantas; só a distribuição."))
    h.append(barras("Esquemas de coluna (C1-C2-C3-C4-C5)", list(R["colunas"].items()), T, top=15))
    med = "".join(f'<div class="row"><span class="l">Linha {i + 1}</span><span class="b"><i style="width:{m / 5 * 100:.0f}%"></i></span>'
                  f'<span class="v">{m:.2f}</span></div>' for i, m in enumerate(R["media_linha"]))
    h.append(f'<div class="card"><h3>Média de dezenas por linha</h3>{med}</div>')
    for i in range(5):
        h.append(barras(f"Linha {i + 1}: quantas dezenas saem", [(f"{k} dezena(s)", v) for k, v in R["dist_linha"][i].items()], T))
    h.append("</div>")

    # ---- somas
    h.append("<h2>Somas</h2><div class='grid'>")
    h.append(f'<div class="card"><h3>Resumo das somas</h3>Média: <b>{R["soma_media"]:.1f}</b><br>Menor: <b>{R["soma_min"]}</b> · Maior: <b>{R["soma_max"]}</b><br>'
             f'Soma do último concurso: <b>{R["soma_ultimo"]}</b></div>')
    h.append(barras("Somas que mais saíram", [(str(k), v) for k, v in R["somas"].items()], T, top=15))
    h.append(barras("Faixas de soma (de 10 em 10)", [(f"{k}–{k + 9}", v) for k, v in sorted(R["somas_faixa"].items())], T, ordenar=False))
    h.append("</div>")

    # ---- características
    h.append("<h2>Características dos jogos</h2><div class='grid'>")
    h.append(barras("Pares (de 15 dezenas)", [(f"{k} pares", v) for k, v in R["pares"].items()], T))
    h.append(barras("Ímpares (de 15 dezenas)", [(f"{15 - k} ímpares", v) for k, v in R["pares"].items()], T))
    h.append(barras("Primos (2,3,5,7,11,13,17,19,23)", [(f"{k} primos", v) for k, v in R["primos"].items()], T))
    h.append(barras("Fibonacci (1,2,3,5,8,13,21)", [(f"{k}", v) for k, v in R["fibo"].items()], T))
    h.append(barras("Múltiplos de 3", [(f"{k}", v) for k, v in R["mult3"].items()], T))
    h.append(barras("Moldura (16 dezenas das bordas)", [(f"{k} na moldura", v) for k, v in R["moldura"].items()], T,
                    nota="Miolo = 07,08,09,12,13,14,17,18,19."))
    h.append(barras("Repetidas do concurso anterior", [(f"{k} repetidas", v) for k, v in R["repetidas"].items()], T - 1))
    h.append(barras("Maior sequência de números consecutivos", [(f"{k} seguidos", v) for k, v in R["seq"].items()], T))
    h.append("</div>")

    # ---- combinações
    h.append("<h2>Combinações que mais saíram juntas</h2><div class='grid'>")
    h.append(barras("Duplas", [(f"{a:02d}-{b:02d}", v) for (a, b), v in R["duplas"]], T, ordenar=False))
    h.append(barras("Trincas", [(f"{a:02d}-{b:02d}-{c:02d}", v) for (a, b, c), v in R["trincas"]], T, ordenar=False))
    h.append("</div>")

    # ---- histórico
    h.append("<h2>Últimos 30 resultados</h2><div class='wide'><table><thead><tr><th>Conc.</th><th>Data</th><th style='text-align:left'>Dezenas</th><th>Soma</th></tr></thead><tbody>")
    for n, dt, d in reversed(sorteios[-30:]):
        h.append(f"<tr><td>{n}</td><td>{dt}</td><td style='text-align:left'>{' '.join(f'{x:02d}' for x in d)}</td><td>{sum(d)}</td></tr>")
    h.append("</tbody></table></div>")
    h.append(f"<p class='mut' style='margin-top:30px'>Lotofácil é um jogo de azar: cada concurso é independente e estas estatísticas "
             f"descrevem o passado, não preveem resultados futuros.</p></div><script>{JS}</script></body></html>")
    return "".join(h)


# ------------------------------------------------------------------------ main
def main():
    global SAIDA, CACHE
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=300, help="quantidade de concursos (padrão 300)")
    ap.add_argument("--no-open", action="store_true", help="não abrir o navegador")
    ap.add_argument("--teste", action="store_true", help="usa dados aleatórios, sem internet")
    ap.add_argument("--saida", help="caminho do relatório HTML (padrão: ao lado do script)")
    ap.add_argument("--cache", help="caminho do arquivo de cache (padrão: ao lado do script)")
    a = ap.parse_args()
    if a.saida:
        SAIDA = os.path.abspath(a.saida)
    if a.cache:
        CACHE = os.path.abspath(a.cache)
    for _p in (SAIDA, CACHE):
        os.makedirs(os.path.dirname(_p), exist_ok=True)

    sorteios = sorteios_teste(a.n) if a.teste else obter_sorteios(a.n)
    R = calcular(sorteios)
    resumo_terminal(R)
    with open(SAIDA, "w", encoding="utf-8") as f:
        f.write(gerar_html(R, sorteios))
    if not a.no_open:
        webbrowser.open("file://" + SAIDA)


if __name__ == "__main__":
    main()
