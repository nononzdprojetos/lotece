#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LOTERIA FEDERAL - ESTATÍSTICAS COMPLETAS
========================================
Busca os últimos concursos direto da API oficial da Caixa e gera:
  * resumo no terminal
  * relatório HTML (federal_relatorio.html) com tema claro/escuro

A Loteria Federal não é um jogo de escolher dezenas: cada concurso (quartas e
sábados) sorteia 5 bilhetes de 5 dígitos (1º ao 5º prêmio). Por isso as
estatísticas são sobre dezena (2 últimos dígitos), unidade, centena, milhar e
dígitos por posição.

Uso:
    python federal_stats.py              # TODO o histórico (guarda no cache)
    python federal_stats.py --n 500      # só os últimos 500 concursos
    python federal_stats.py --no-open    # não abrir o navegador
    python federal_stats.py --teste      # dados aleatórios (sem internet)
    python federal_stats.py --inverter-ordem
                                         # se o 1º prêmio aparecer como 5º (e vice-versa)

Só precisa do Python 3.8+ (usa apenas a biblioteca padrão).
Os concursos ficam em cache (federal_cache.json): nas próximas execuções ele
baixa apenas os concursos novos.

ATENÇÃO: a Caixa recusa acessos vindos de servidores de nuvem (como o GitHub),
então este script deve rodar no seu computador.
"""
import argparse
import json
import os
import random
import re
import ssl
import sys
import time
import webbrowser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from itertools import combinations
from math import sqrt
from urllib.request import Request, urlopen

BASE = "https://servicebus2.caixa.gov.br/portaldeloterias/api/federal"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
PASTA = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(PASTA, "federal_cache.json")
SAIDA = os.path.join(PASTA, "federal_relatorio.html")
DIAS = ["Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"]


def agora():
    """Hora de Brasília (UTC-3), independente do fuso do computador/servidor."""
    return datetime.now(timezone(timedelta(hours=-3)))


# ======================================================================
# DOWNLOAD + CACHE
# ======================================================================
def get_json(url, tentativas=4):
    ultimo = None
    for i in range(tentativas):
        for ctx in (None, ssl._create_unverified_context()):
            try:
                req = Request(url, headers={"User-Agent": UA, "Accept": "application/json",
                                            "Accept-Language": "pt-BR,pt;q=0.9"})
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
    """Aceita os nomes de campo da API da Caixa e de espelhos dela. Bilhetes de 5 dígitos (o 6º, sempre 0, é descartado)."""
    lista = j.get("listaDezenas") or j.get("dezenasSorteadasOrdemSorteio") or j.get("dezenas") or []
    bilhetes = []
    for x in lista:
        s = re.sub(r"\D", "", str(x))
        if s:
            bilhetes.append(s.zfill(5)[-5:])
    if len(bilhetes) != 5:
        raise ValueError(f"esperava 5 bilhetes, a API devolveu {len(bilhetes)}: {lista}")
    return {"data": j.get("dataApuracao") or j.get("data") or "", "premios": bilhetes}


FONTE = "API oficial da Caixa"
META = {}            # {"completo": bool, "n_min": menor concurso já baixado da Caixa}
XLSX_PADRAO = os.path.join(PASTA, "federal_historico.xlsx")


def iso_de(data):
    try:
        return datetime.strptime(data, "%d/%m/%Y").date().isoformat()
    except ValueError:
        return None


def carregar_cache():
    """Cache: {"AAAA-MM-DD": {"n":..,"data":"dd/mm/aaaa","premios":[5]}} (+ chaves "_fonte" e "_meta")."""
    global FONTE, META
    if os.path.exists(CACHE):
        try:
            with open(CACHE, encoding="utf-8") as f:
                c = json.load(f)
            FONTE = c.pop("_fonte", FONTE)
            META = c.pop("_meta", {}) or {}
            novo = {}
            for k, d in c.items():                     # cache antigo (chave = nº do concurso): converte
                if isinstance(d, dict) and "premios" in d:
                    iso = k if not k.isdigit() else iso_de(d.get("data", ""))
                    if iso:
                        d.setdefault("n", int(k) if k.isdigit() else 0)
                        novo[iso if iso not in novo else f"{iso}#{k}"] = d
            return novo
        except Exception:
            pass
    return {}


def salvar_cache(c):
    d = dict(c)
    d["_fonte"] = FONTE
    d["_meta"] = META
    tmp = CACHE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(tmp, CACHE)


def guardar(cache, n, d):
    """Põe um concurso no cache (chave = data). Devolve True se era novo."""
    iso = iso_de(d["data"])
    if not iso:
        return False
    for k in (iso, iso + "#2"):
        if k in cache:
            if cache[k]["premios"] == d["premios"]:
                return False
        else:
            cache[k] = {"n": n, "data": d["data"], "premios": d["premios"]}
            return True
    return False


def montar_lista(cache, qtd, inverter=False):
    itens = []
    for k in sorted(cache, key=lambda k: (k[:10], cache[k].get("n", 0))):
        d = cache[k]
        premios = list(reversed(d["premios"])) if inverter else list(d["premios"])
        dt = datetime.strptime(d["data"], "%d/%m/%Y")
        itens.append({"n": d.get("n", 0), "data": d["data"], "iso": dt.date().isoformat(),
                      "dia": DIAS[dt.weekday()], "premios": premios})
    return itens[-qtd:] if qtd else itens


# ---------- planilha oficial da Caixa (Download de resultados > Loteria Federal.xlsx) ----------
def ler_xlsx(caminho):
    """Lê o .xlsx 'Federal' baixado do site da Caixa (sem bibliotecas externas)."""
    import zipfile
    import xml.etree.ElementTree as ET
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    z = zipfile.ZipFile(caminho)
    comp = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", ns):
            comp.append("".join(x.text or "" for x in si.iter("{%s}t" % ns["m"])))
    nome = sorted(n for n in z.namelist() if n.startswith("xl/worksheets/sheet"))[0]
    out = []
    for row in ET.fromstring(z.read(nome)).iter("{%s}row" % ns["m"]):
        cel = {}
        for i, c in enumerate(row.findall("m:c", ns)):
            col = re.match(r"[A-Z]+", c.get("r")).group() if c.get("r") else "ABCDEFGHIJKLMNOPQRSTUVWXYZ"[i]
            v = c.find("m:v", ns)
            if c.get("t") == "s" and v is not None:
                cel[col] = comp[int(v.text)]
            elif c.get("t") == "inlineStr":
                cel[col] = "".join(x.text or "" for x in c.iter("{%s}t" % ns["m"]))
            elif v is not None:
                cel[col] = v.text
        out.append(cel)
    return out


def importar_xlsx(cache, caminho):
    novos = 0
    for cel in ler_xlsx(caminho):
        try:
            n = int(float(cel["A"]))
            data = str(cel["B"]).strip()
            premios = [re.sub(r"\D", "", str(cel[c])).zfill(5)[-5:] for c in "CEGIK"]
        except (KeyError, ValueError):
            continue                                       # cabeçalho ou linha incompleta
        if iso_de(data) and guardar(cache, n, {"data": data, "premios": premios}):
            novos += 1
    return novos


ESPELHO = "https://loteriascaixa-api.herokuapp.com/api/federal"   # fonte alternativa (terceiros), usada se a Caixa bloquear
LIMITE_MIN = 0


def baixar_espelho(cache, url):
    """Baixa o histórico inteiro de uma vez de uma API-espelho. Devolve quantos concursos novos."""
    dados = get_json(url)
    if isinstance(dados, dict):
        dados = dados.get("resultados") or dados.get("data") or [dados]
    novos = lidos = 0
    for j in dados:
        try:
            n = int(j.get("concurso") or j.get("numero"))
            d = parse(j)
        except Exception:
            continue
        lidos += 1
        novos += guardar(cache, n, d)
    if not lidos:
        raise RuntimeError("o espelho não devolveu concursos reconhecíveis")
    return novos, lidos


def obter_sorteios(qtd, inverter, espelho=None, xlsx=None):
    global FONTE, META
    cache = carregar_cache()
    inicio = time.time()
    if xlsx and os.path.exists(xlsx):
        try:
            novos = importar_xlsx(cache, xlsx)
            print(f"Planilha {os.path.basename(xlsx)}: {novos} concurso(s) novo(s).")
            if novos or not META.get("completo"):
                META["completo"] = True
                FONTE = "planilha oficial da Caixa + atualizações"
            salvar_cache(cache)
        except Exception as e:
            print(f"AVISO: não consegui ler a planilha {xlsx}: {e}")
    try:
        try:
            ultimo = int(get_json(BASE)["numero"])
            print(f"Último concurso na Caixa: {ultimo}")
        except Exception as e_caixa:
            if not espelho:
                raise
            print(f"Caixa indisponível ({e_caixa}). Tentando a fonte alternativa...")
            novos, lidos = baixar_espelho(cache, espelho)
            fonte_esp = "espelho não oficial da Caixa (" + espelho.split('/')[2] + ")"
            FONTE = fonte_esp if not cache or novos > 100 else FONTE
            if lidos >= 1000:
                META["completo"] = True
            salvar_cache(cache)
            print(f"Fonte alternativa: {lidos} concurso(s) lido(s), {novos} novo(s).")
            ultimo = None
        if ultimo:
            def baixa(n):
                try:
                    return n, parse(get_json(f"{BASE}/{n}"))
                except ValueError as e:
                    return n, {"x": str(e)[:80]}
                except Exception as e:
                    return n, ({"x": "inexistente"} if "404" in str(e) else str(e))

            def descer(de, ate, parar_em_conhecido):
                """Baixa concursos de `de` até `ate` (decrescente), em blocos de 24."""
                n, erros, vistos = de, [], 0
                while n >= ate:
                    if LIMITE_MIN and time.time() - inicio > LIMITE_MIN * 60:
                        print(f"Tempo máximo atingido no concurso {n}; continua na próxima execução.")
                        return n, erros, False
                    bloco = list(range(n, max(ate, n - 23) - 1, -1))
                    achou_conhecido = False
                    with ThreadPoolExecutor(max_workers=6) as ex:
                        for k, d in ex.map(baixa, bloco):
                            if isinstance(d, dict) and "premios" in d:
                                if not guardar(cache, k, d):
                                    achou_conhecido = True
                            elif isinstance(d, str):
                                erros.append((k, d))
                    META["n_min"] = min(META.get("n_min", n), bloco[-1])
                    salvar_cache(cache)
                    print(f"  concursos {bloco[0]} a {bloco[-1]} lidos")
                    n = bloco[-1] - 1
                    if parar_em_conhecido and achou_conhecido:
                        return n, erros, True
                return n, erros, True

            # 1) novidades: do último para trás, até encontrar o que já tenho
            _, erros, _ = descer(ultimo, 1, True)
            # 2) histórico antigo (só se a planilha/espelho não completaram)
            if (qtd == 0) and not META.get("completo"):
                n, e2, fim = descer(META.get("n_min", ultimo) - 1, 1, False)
                erros += e2
                if fim:
                    META["completo"] = True
                    salvar_cache(cache)
                    print("Histórico completo.")
            elif qtd and len(cache) < qtd:
                _, e2, _ = descer(META.get("n_min", ultimo) - 1, max(1, ultimo - qtd + 1), False)
                erros += e2
            if erros:
                print(f"AVISO: {len(erros)} concurso(s) não puderam ser lidos (ex.: {erros[0][0]}: {erros[0][1][:120]})")
    except Exception as e:
        if not cache:
            sys.exit(f"Erro: {e}\nSem internet e sem cache local.")
        print(f"AVISO: não consegui atualizar ({e}). Usando o cache local.")
    salvar_cache(cache)
    lista = montar_lista(cache, qtd, inverter)
    if not lista:
        sys.exit("Nenhum concurso disponível.")
    return lista


def sorteios_teste(qtd):
    random.seed(11)
    out, dia, n = [], date.today(), 6500
    while len(out) < qtd:
        if dia.weekday() in (2, 5):                 # quarta e sábado
            out.append({"n": n, "data": dia.strftime("%d/%m/%Y"), "iso": dia.isoformat(), "dia": DIAS[dia.weekday()],
                        "premios": [f"{random.randint(0, 99999):05d}" for _ in range(5)]})
            n -= 1
        dia -= timedelta(days=1)
    out.reverse()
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

    # ---- dezenas (2 últimos dígitos)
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
        tab_d.append({"d": d, "f": f_all[d], "f1": f_1[d], "f50": janela[50][d], "f100": janela[100][d],
                      "at": a, "mx": m, "at1": a1, "mx1": m1})
    R["tab_d"] = tab_d

    # ---- unidades (último dígito)
    u_all = Counter(p % 10 for ps in nums for p in ps)
    u_1 = Counter(ps[0] % 10 for ps in nums)
    tab_u = []
    for u in range(10):
        p_any = [i for i, ps in enumerate(nums) if any(p % 10 == u for p in ps)]
        p_1 = [i for i, ps in enumerate(nums) if ps[0] % 10 == u]
        a, m = atrasos(p_any, T)
        a1, m1 = atrasos(p_1, T)
        tab_u.append({"u": u, "f": u_all[u], "f1": u_1[u], "at": a, "mx": m, "at1": a1, "mx1": m1})
    R["tab_u"] = tab_u

    # ---- milhares, centenas e bilhetes inteiros
    R["mil_all"] = Counter(p % 10000 for ps in nums for p in ps)
    R["mil_1"] = Counter(ps[0] % 10000 for ps in nums)
    R["cen_all"] = Counter(p % 1000 for ps in nums for p in ps)
    R["cen_1"] = Counter(ps[0] % 1000 for ps in nums)
    R["bil_all"] = Counter(p for ps in nums for p in ps)
    R["bil_rep"] = sum(1 for v in R["bil_all"].values() if v > 1)
    R["mil_rep"] = sum(1 for v in R["mil_all"].values() if v > 1)

    # ---- dígitos por posição (0 = dezena de milhar ... 4 = unidade)
    dig_all = [Counter() for _ in range(5)]
    dig_1 = [Counter() for _ in range(5)]
    for ps in nums:
        for k, p in enumerate(ps):
            s = f"{p:05d}"
            for pos in range(5):
                dig_all[pos][int(s[pos])] += 1
                if k == 0:
                    dig_1[pos][int(s[pos])] += 1
    R["dig_all"], R["dig_1"] = dig_all, dig_1

    # ---- características
    R["soma1"] = Counter(sum(map(int, f"{ps[0]:05d}")) for ps in nums)
    R["soma1_media"] = sum(k * v for k, v in R["soma1"].items()) / T
    R["par_1"] = Counter("Par" if ps[0] % 2 == 0 else "Ímpar" for ps in nums)
    R["pares_ext"] = Counter(sum(1 for p in ps if p % 2 == 0) for ps in nums)
    R["distintas"] = Counter(len({p % 100 for p in ps}) for ps in nums)
    R["distintas_u"] = Counter(len({p % 10 for p in ps}) for ps in nums)
    R["faixa1"] = Counter(ps[0] // 10000 for ps in nums)
    ov = Counter()
    rep_d = rep_u = 0
    for a, b in zip(nums, nums[1:]):
        ov[len({p % 100 for p in a} & {p % 100 for p in b})] += 1
        rep_d += (a[0] % 100 == b[0] % 100)
        rep_u += (a[0] % 10 == b[0] % 10)
    R["sobrepos"], R["rep_d"], R["rep_u"] = ov, rep_d, rep_u

    # ---- por dia da semana
    R["por_dia"] = {}
    for nome in DIAS + ["-"]:
        idx = [i for i, e in enumerate(ex) if e["dia"] == nome]
        if not idx:
            continue
        R["por_dia"][nome] = {
            "n": len(idx),
            "da": Counter(p % 100 for i in idx for p in nums[i]).most_common(5),
            "d1": Counter(nums[i][0] % 100 for i in idx).most_common(5),
            "u1": Counter(nums[i][0] % 10 for i in idx).most_common(4),
        }

    # ---- dezenas que saem juntas no mesmo concurso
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
    td, tu = R["tab_d"], R["tab_u"]
    print("\n" + "=" * 66)
    print(f"LOTERIA FEDERAL | {T} concursos ({ex[0]['n']} a {ult['n']}, {ex[0]['data']} a {ult['data']})")
    print("=" * 66)
    print(f"Último: concurso {ult['n']} - {ult['data']} ({ult['dia']})")
    print("  " + "   ".join(f"{i + 1}º {p}" for i, p in enumerate(ult["premios"])))
    print("  >> Confira com o site oficial. Se o 1º e o 5º prêmio estiverem trocados, rode com --inverter-ordem")

    def top(lst, key, fmt, k=8):
        return ", ".join(fmt(x) for x in sorted(lst, key=lambda x: -x[key])[:k])

    print("\nDezenas mais sorteadas (5 prêmios):", top(td, "f", lambda x: f"{x['d']:02d}({x['f']})"))
    print("Dezenas mais no 1º prêmio          :", top(td, "f1", lambda x: f"{x['d']:02d}({x['f1']})"))
    print("Dezenas mais atrasadas (1º prêmio) :", top(td, "at1", lambda x: f"{x['d']:02d}({x['at1']})"))
    print("Unidades mais no 1º prêmio         :", top(tu, "f1", lambda x: f"{x['u']}({x['f1']})", 5))
    print(f"\nRelatório completo: {SAIDA}")


# ======================================================================
# HTML
# ======================================================================
CSS = """
.abas{display:flex;gap:6px;margin:14px 0 0;border-bottom:1px solid var(--bd);flex-wrap:wrap}
.abas a{padding:9px 16px;border-radius:10px 10px 0 0;text-decoration:none;color:var(--mut);font-weight:600;border:1px solid transparent;border-bottom:none;margin-bottom:-1px}
.abas a.at{background:var(--card);color:var(--fg);border-color:var(--bd)}
.cortes{display:flex;flex-wrap:wrap;gap:8px;margin:14px 0 4px;align-items:center}
.cortes b{font-size:.85rem;margin-right:2px}
.cortes a{padding:6px 13px;border-radius:18px;border:1px solid var(--bd);background:var(--card);color:var(--fg);text-decoration:none;font-size:.85rem}
.cortes a.at{background:var(--ac);border-color:var(--ac);color:var(--bg);font-weight:600}
@media print{.tema,.cortes,.abas{display:none}}
:root{--bg:#fff;--fg:#1a1a1a;--mut:#666;--card:#f2f5fb;--bd:#d9e1f0;--ac:#1c4fa8;--bar:#8fb2ee;--hot:#d9480f;--cold:#1971c2;color-scheme:light}
@media (prefers-color-scheme:dark){:root{--bg:#141820;--fg:#ececf0;--mut:#9aa8c0;--card:#1c2230;--bd:#303a52;--ac:#8fb2ff;--bar:#2f55a8;--hot:#ff8c5a;--cold:#74b4ff;color-scheme:dark}}
:root[data-theme="light"]{--bg:#fff;--fg:#1a1a1a;--mut:#666;--card:#f2f5fb;--bd:#d9e1f0;--ac:#1c4fa8;--bar:#8fb2ee;--hot:#d9480f;--cold:#1971c2;color-scheme:light}
:root[data-theme="dark"]{--bg:#141820;--fg:#ececf0;--mut:#9aa8c0;--card:#1c2230;--bd:#303a52;--ac:#8fb2ff;--bar:#2f55a8;--hot:#ff8c5a;--cold:#74b4ff;color-scheme:dark}
.tema{position:fixed;top:12px;right:12px;z-index:10;padding:7px 14px;border-radius:20px;border:1px solid var(--bd);background:var(--card);color:var(--fg);font:inherit;font-size:.85rem;cursor:pointer;box-shadow:0 1px 5px rgba(0,0,0,.25)}
.tema:hover{border-color:var(--ac)}.wrap h1{padding-right:120px}
@media print{.tema{display:none}}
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

JS = """
document.querySelectorAll('table.sort').forEach(t=>{
 t.querySelectorAll('th').forEach((th,i)=>{let asc=false;th.onclick=()=>{asc=!asc;
  const rows=[...t.tBodies[0].rows];rows.sort((a,b)=>{const x=parseFloat(a.cells[i].dataset.v),y=parseFloat(b.cells[i].dataset.v);return asc?x-y:y-x});
  rows.forEach(r=>t.tBodies[0].appendChild(r));}})});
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


def barras(titulo, itens, total, ordenar=True, top=None, nota="", pct=True):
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
              f'<span class="v">{f"{v} ({v / total:.1%})" if pct else v}</span></div>')
    return h + "</div>"


def heat(titulo, dig, total, nota=""):
    esp = total / 10
    rot = ["Dez. milhar", "Un. milhar", "Centena", "Dezena", "Unidade"]
    h = f'<div class="card"><h3>{titulo}</h3>'
    if nota:
        h += f'<div class="mut" style="margin-bottom:6px">{nota}</div>'
    h += '<div class="wide"><table class="heat nosort" style="font-size:.82em"><thead><tr><th class="tl">Posição</th>' + "".join(f"<th>{d}</th>" for d in range(10)) + "</tr></thead><tbody>"
    for pos in range(5):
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
    td, tu = R["tab_d"], R["tab_u"]
    P = T * 5
    ult = ex[-1]
    h = ["<!DOCTYPE html><html lang='pt-BR'><head><meta charset='utf-8'>"
         "<meta name='viewport' content='width=device-width,initial-scale=1'>"
         f"<title>Loteria Federal - Estatísticas</title><script>{JS_TEMA_HEAD}</script><style>{CSS}</style></head>"
         "<body><button class='tema' id='tema' type='button' aria-label='Alternar entre tema claro e escuro'></button><div class='wrap'>"]
    por_dia = ", ".join(f"{n}: {v['n']}" for n, v in R["por_dia"].items())
    h.append("<h1>Loteria Federal — Estatísticas completas</h1>" + nav +
             f"<div class='mut'>{T} concursos analisados ({ex[0]['n']} a {ult['n']}, {ex[0]['data']} a {ult['data']}) · {P} bilhetes sorteados · "
             f"gerado em {agora():%d/%m/%Y %H:%M} (Brasília) · fonte: {FONTE}<br>Concursos por dia: {por_dia}</div>")
    h.append("<div class='aviso' style='margin-top:12px'>Cada concurso sorteia 5 bilhetes de 5 dígitos (1º ao 5º prêmio). "
             "A <b>dezena</b> são os 2 últimos dígitos, a <b>unidade</b> é o último dígito, a <b>centena</b> são os 3 últimos e a <b>milhar</b> os 4 últimos.</div>")

    bolas = "".join(f'<span class="premio{" p1" if i == 0 else ""}"><small>{i + 1}º</small><b>{p}</b></span>'
                    for i, p in enumerate(ult["premios"]))
    h.append(f"<div class='card' style='margin-top:14px'><h3>Último concurso: {ult['n']} — {ult['data']} ({ult['dia']})</h3>{bolas}</div>")

    # ---- dezenas
    h.append("<h2>Dezenas (00 a 99)</h2><div class='grid'>")
    h.append(barras("Mais sorteadas (nos 5 prêmios)", [(f"{x['d']:02d}", x["f"]) for x in td], P, top=10))
    h.append(barras("Menos sorteadas (nos 5 prêmios)", [(f"{x['d']:02d}", x["f"]) for x in sorted(td, key=lambda x: x["f"])], P, ordenar=False, top=10))
    h.append(barras("Mais sorteadas no 1º prêmio", [(f"{x['d']:02d}", x["f1"]) for x in td], T, top=10))
    h.append(barras("Mais atrasadas no 1º prêmio (concursos)", [(f"{x['d']:02d}", x["at1"]) for x in td], T, top=10,
                    pct=False, nota="Atraso = concursos seguidos sem a dezena sair como 1º prêmio."))
    h.append(barras("Mais atrasadas em qualquer prêmio", [(f"{x['d']:02d}", x["at"]) for x in td], T, top=10,
                    pct=False, nota="Atraso = concursos seguidos sem a dezena aparecer em nenhum dos 5 prêmios."))
    h.append(barras("Mais sorteadas — últimos 50 concursos", [(f"{x['d']:02d}", x["f50"]) for x in td], min(T, 50) * 5, top=10))
    h.append(barras("Mais sorteadas — últimos 100 concursos", [(f"{x['d']:02d}", x["f100"]) for x in td], min(T, 100) * 5, top=10))
    h.append("</div>")

    esp, dp = P / 100, sqrt(P * 0.01 * 0.99)
    esp1, dp1 = T / 100, sqrt(T * 0.01 * 0.99)
    h.append("<h2>Tabela completa por dezena</h2><div class='mut'>Clique no título da coluna para ordenar. "
             f"Esperado nos 5 prêmios: {esp:.1f} (±{dp:.1f}); no 1º prêmio: {esp1:.1f} (±{dp1:.1f}). "
             "<span class='hot'>Laranja</span> = acima de 1 desvio, <span class='cold'>azul</span> = abaixo de 1 desvio.</div>")
    linhas = []
    for x in td:
        linhas.append([(x["d"], f"<b>{x['d']:02d}</b>", ""),
                       (x["f"], x["f"], classe(x["f"], esp, dp)), (x["f1"], x["f1"], classe(x["f1"], esp1, dp1)),
                       (x["f50"], x["f50"], ""), (x["f100"], x["f100"], ""),
                       (x["at"], x["at"], ""), (x["mx"], x["mx"], ""), (x["at1"], x["at1"], ""), (x["mx1"], x["mx1"], "")])
    h.append(tabela_ord(["Dezena", "Freq. 5 prêmios", "Freq. 1º prêmio", "Últ. 50", "Últ. 100",
                         "Atraso atual", "Atraso máx.", "Atraso atual 1º", "Atraso máx. 1º"], linhas))

    # ---- unidades
    h.append("<h2>Unidades (último dígito)</h2><div class='mut'>A unidade do 1º prêmio também é uma faixa de premiação da Federal.</div>"
             "<div class='grid' style='margin-top:10px'>")
    h.append(barras("Unidade — nos 5 prêmios", [(str(x["u"]), x["f"]) for x in tu], P))
    h.append(barras("Unidade do 1º prêmio", [(str(x["u"]), x["f1"]) for x in tu], T))
    h.append(barras("Unidades mais atrasadas no 1º prêmio", [(str(x["u"]), x["at1"]) for x in tu], T, top=10,
                    pct=False, nota="Concursos seguidos sem essa unidade no 1º prêmio."))
    h.append("</div>")
    espu, dpu = T / 10, sqrt(T * 0.1 * 0.9)
    linhas = [[(x["u"], f"<b>{x['u']}</b>", ""), (x["f"], x["f"], ""), (x["f1"], x["f1"], classe(x["f1"], espu, dpu)),
               (x["at"], x["at"], ""), (x["mx"], x["mx"], ""), (x["at1"], x["at1"], ""), (x["mx1"], x["mx1"], "")] for x in tu]
    h.append("<div style='margin-top:12px'>" + tabela_ord(["Unidade", "Freq. 5 prêmios", "Freq. 1º prêmio", "Atraso atual",
                                                           "Atraso máx.", "Atraso atual 1º", "Atraso máx. 1º"], linhas) + "</div>")

    # ---- centenas, milhares, bilhetes
    h.append("<h2>Centenas, milhares e bilhetes</h2>"
             f"<div class='mut'>Há 100.000 bilhetes possíveis e só {P} sorteados: {R['bil_rep']} bilhetes inteiros se repetiram, "
             f"e {R['mil_rep']} milhares apareceram mais de uma vez. Os rankings abaixo mostram basicamente o acaso.</div>"
             "<div class='grid' style='margin-top:10px'>")
    h.append(barras("Centenas mais sorteadas (5 prêmios)", [(f"{m:03d}", v) for m, v in R["cen_all"].most_common(15)], P, ordenar=False))
    h.append(barras("Centenas mais sorteadas no 1º prêmio", [(f"{m:03d}", v) for m, v in R["cen_1"].most_common(10)], T, ordenar=False))
    h.append(barras("Milhares mais sorteadas (5 prêmios)", [(f"{m:04d}", v) for m, v in R["mil_all"].most_common(15)], P, ordenar=False))
    h.append(barras("Milhares mais sorteadas no 1º prêmio", [(f"{m:04d}", v) for m, v in R["mil_1"].most_common(10)], T, ordenar=False))
    h.append("</div>")

    # ---- dígitos
    h.append("<h2>Dígitos por posição</h2><div class='grid'>")
    h.append(heat("Todos os prêmios", R["dig_all"], P, f"Esperado por célula: {P / 10:.0f}. Laranja = acima, azul = abaixo."))
    h.append(heat("Apenas o 1º prêmio", R["dig_1"], T, f"Esperado por célula: {T / 10:.1f}."))
    h.append("</div>")

    # ---- características
    h.append("<h2>Características dos concursos</h2><div class='grid'>")
    h.append(f'<div class="card"><h3>Resumo</h3>Soma média dos dígitos do 1º prêmio: <b>{R["soma1_media"]:.1f}</b><br>'
             f'1º prêmio com a mesma dezena do concurso anterior: <b>{R["rep_d"]}</b> vezes ({R["rep_d"] / max(T - 1, 1):.1%})<br>'
             f'1º prêmio com a mesma unidade do concurso anterior: <b>{R["rep_u"]}</b> vezes ({R["rep_u"] / max(T - 1, 1):.1%})</div>')
    h.append(barras("Soma dos dígitos do 1º prêmio", [(str(k), v) for k, v in sorted(R["soma1"].items())], T, ordenar=False, top=46))
    h.append(barras("1º prêmio: par ou ímpar", list(R["par_1"].items()), T))
    h.append(barras("Quantos dos 5 bilhetes são pares", [(f"{k} pares", v) for k, v in sorted(R["pares_ext"].items())], T, ordenar=False))
    h.append(barras("1º dígito do 1º prêmio", [(f"{k}xxxx", v) for k, v in sorted(R["faixa1"].items())], T, ordenar=False))
    h.append(barras("Dezenas diferentes nos 5 bilhetes", [(f"{k} diferentes", v) for k, v in sorted(R["distintas"].items())], T, ordenar=False,
                    nota="Menos de 5 = alguma dezena se repetiu no mesmo concurso."))
    h.append(barras("Unidades diferentes nos 5 bilhetes", [(f"{k} diferentes", v) for k, v in sorted(R["distintas_u"].items())], T, ordenar=False))
    h.append(barras("Dezenas repetidas do concurso anterior", [(f"{k} repetidas", v) for k, v in sorted(R["sobrepos"].items())], max(T - 1, 1), ordenar=False,
                    nota="Quantas das dezenas de um concurso também saíram no anterior."))
    h.append("</div>")

    # ---- por dia
    h.append("<h2>Por dia da semana</h2><div class='grid'>")
    for nome, v in R["por_dia"].items():
        itens = ("<b>Dezenas no 1º prêmio:</b> " + ", ".join(f"{d:02d}({c})" for d, c in v["d1"]) +
                 "<br><b>Dezenas (5 prêmios):</b> " + ", ".join(f"{d:02d}({c})" for d, c in v["da"]) +
                 "<br><b>Unidade do 1º prêmio:</b> " + ", ".join(f"{d}({c})" for d, c in v["u1"]))
        h.append(f'<div class="card"><h3>{"Outros dias" if nome == "-" else nome} — {v["n"]} concursos</h3><div style="font-size:.9em">{itens}</div></div>')
    h.append("</div>")

    # ---- pares
    h.append("<h2>Dezenas que mais saem juntas</h2><div class='grid'>")
    h.append(barras("Pares de dezenas no mesmo concurso", [(f"{a:02d} + {b:02d}", v) for (a, b), v in R["pares"]], T, ordenar=False,
                    nota="Percentual sobre o total de concursos."))
    h.append("</div>")

    # ---- histórico
    h.append("<h2>Últimos 40 concursos</h2><div class='wide'><table class='nosort'><thead><tr><th>Conc.</th><th>Data</th><th>Dia</th>"
             + "".join(f"<th>{i}º</th>" for i in range(1, 6)) + "</tr></thead><tbody>")
    for e in reversed(ex[-40:]):
        h.append(f"<tr><td>{e['n']}</td><td>{e['data']}</td><td>{e['dia']}</td>" +
                 "".join(f"<td{' style=font-weight:700' if i == 0 else ''}>{p}</td>" for i, p in enumerate(e["premios"])) + "</tr>")
    h.append("</tbody></table></div>")
    h.append("<p class='mut' style='margin-top:30px'>A Loteria Federal é um jogo de azar: cada concurso é independente e estas estatísticas "
             f"descrevem o passado, não preveem resultados futuros. Site não oficial, sem vínculo com a Caixa.</p></div><script>{JS}{JS_TEMA}</script></body></html>")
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
    global SAIDA, CACHE, LIMITE_MIN
    ap = argparse.ArgumentParser(description="Estatísticas da Loteria Federal")
    ap.add_argument("--n", type=int, default=0, help="quantidade de concursos (padrão 0 = TODO o histórico)")
    ap.add_argument("--tempo-max", type=int, default=20, help="minutos máximos baixando histórico antigo por execução (0 = sem limite)")
    ap.add_argument("--cortes", default="50,100,300,500,1000,2000,5000", help="períodos extras (últimos N concursos), separados por vírgula")
    ap.add_argument("--xlsx", default=XLSX_PADRAO,
                    help="planilha 'Federal.xlsx' baixada do site da Caixa (padrão: federal_historico.xlsx ao lado do script, se existir)")
    ap.add_argument("--abas", default="", help="menu de abas: 'arquivo.html:Rótulo|arquivo2.html:Rótulo2'")
    ap.add_argument("--espelho", default=ESPELHO, help="URL de API alternativa, usada se a Caixa bloquear ('' desliga)")
    ap.add_argument("--no-open", action="store_true", help="não abrir o navegador")
    ap.add_argument("--teste", action="store_true", help="usa dados aleatórios, sem internet")
    ap.add_argument("--inverter-ordem", action="store_true", help="inverte a ordem dos prêmios (se 1º e 5º estiverem trocados)")
    ap.add_argument("--saida", help="caminho do relatório HTML (padrão: ao lado do script)")
    ap.add_argument("--cache", help="caminho do arquivo de cache (padrão: ao lado do script)")
    a = ap.parse_args()
    LIMITE_MIN = a.tempo_max
    if a.saida:
        SAIDA = os.path.abspath(a.saida)
    if a.cache:
        CACHE = os.path.abspath(a.cache)
    for _p in (SAIDA, CACHE):
        os.makedirs(os.path.dirname(_p), exist_ok=True)

    sorteios = sorteios_teste(a.n or 1500) if a.teste else obter_sorteios(a.n, a.inverter_ordem, a.espelho or None, a.xlsx)
    total = len(sorteios)
    cortes = sorted({int(x) for x in a.cortes.replace(" ", "").split(",") if x.isdigit() and 0 < int(x) < total})
    base, ext = os.path.splitext(SAIDA)
    nome = lambda c: os.path.basename(SAIDA if c == 0 else f"{base}-{c}{ext}")
    rotulo = lambda c: f"Todo o histórico ({total})" if c == 0 else f"Últimos {c}"
    todos = [0] + cortes[::-1]
    for c in todos:
        sub = sorteios if c == 0 else sorteios[-c:]
        nav = abas_html(a.abas, os.path.basename(SAIDA)) + ("<div class='cortes'><b>Período:</b>" + "".join(
            f"<a href='{nome(k)}'{' class=at' if k == c else ''}>{rotulo(k)}</a>" for k in todos) + "</div>")
        R = calcular(sub)
        if c == 0:
            resumo_terminal(R)
        with open(SAIDA if c == 0 else f"{base}-{c}{ext}", "w", encoding="utf-8") as f:
            f.write(gerar_html(R, nav))
    print(f"Relatórios gerados: {', '.join(nome(c) for c in todos)}")
    if not a.no_open:
        webbrowser.open("file://" + SAIDA)


if __name__ == "__main__":
    main()
