"""Calcula indicadores públicos de BTC (1 h) y una cartera Donchian diaria en papel, y los guarda en estado.json.

Solo lee velas públicas de Binance. Sin claves, sin cuentas, no opera. Solo librería estándar de Python.
Dos bloques independientes, indicadores y Donchian: si uno falla o su comprobación no coincide, solo ese queda en
"error" y sin datos. Una vela o un cierre que aún no llega no es un error: se ve en ultima_vela_utc y cierre_utc.
"""
import datetime as dt
import json
import os
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

UTC = dt.timezone.utc
URL = "https://data-api.binance.vision/api/v3/klines?symbol={}&interval={}&limit=1000&startTime={}"
SALIDA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "estado.json")
MONEDAS = ["BTC", "ETH", "SOL", "BNB", "XRP", "ADA", "LTC"]
PLAZOS = (5, 10, 20, 30, 60, 90, 150, 250, 360)
H, DIA, COSTE, VELAS = 3600, 86400, 0.001, 120
seg = lambda *a: int(dt.datetime(*a, tzinfo=UTC).timestamp())
iso = lambda t: dt.datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
DESDE_DIARIO = seg(2021, 1, 1)
INICIO = seg(2026, 12, 27)        # primer cierre diario del papel; no mover
COMUN = INICIO + DIA
# valores de control
REF_VELA = seg(2026, 12, 26, 23)
REF = {"osc": (-0.38, .01), "k": (39.9, .2), "d": (52.5, .2), "e50": (49199, 2), "e200": (47800, 2)}
REF_DIA, REF_PLAZOS, REF_PESO = seg(2026, 12, 26), 2, 9.48


def pedir(simbolo, intervalo, desde):
    for intento in range(3):
        try:
            with urllib.request.urlopen(URL.format(simbolo, intervalo, desde * 1000), timeout=20) as r:
                return json.load(r)
        except OSError:
            if intento == 2:
                raise
            time.sleep(3 * (intento + 1))


def horas(desde, ahora):
    """[(apertura, máximo, mínimo, cierre)] de velas de 1 h cerradas."""
    v = [(x[0] // 1000, float(x[2]), float(x[3]), float(x[4])) for x in pedir("BTCUSDT", "1h", desde) if x[6] < ahora * 1000]
    if any(b[0] - a[0] != H for a, b in zip(v, v[1:])):
        raise ValueError("faltan velas de 1 h")
    return v


def ema(x, n):
    e, a, out = x[0], 2 / (n + 1), []
    for y in x:
        e += a * (y - e)
        out.append(e)
    return out


def sma3(x):
    return [sum(x[max(0, i - 2):i + 1]) / min(i + 1, 3) for i in range(len(x))]


def rocwma(h, l, c, n=55, m=7, umbral=0.5):
    x = [(a + b + 2 * d) / 4 for a, b, d in zip(h, l, c)]
    e1 = ema(x, m); e2 = ema(e1, m); e3 = ema(e2, m)
    base = [3 * (p - q) + r for p, q, r in zip(e1, e2, e3)]
    roc = [0.0] * n + [100 * (x[i] / x[i - n] - 1) for i in range(n, len(x))]
    rw = []
    for i in range(len(x)):
        w = roc[max(0, i - n + 1):i + 1]
        lo, hi = min(w), max(w)
        rw.append(base[i] + ((roc[i] - lo) / (hi - lo) if hi > lo else 0) * (x[i] - base[i]))
    osc, color, k = [0.0] * len(x), [0] * len(x), 0
    for i in range(3 * n, len(x)):
        w = rw[i - n + 1:i + 1]
        mu = sum(w) / n
        sd = (sum((y - mu) ** 2 for y in w) / n) ** 0.5
        osc[i] = (rw[i] - mu) / sd if sd else 0.0
        k = 1 if osc[i] > umbral else -1 if osc[i] < -umbral else k
        color[i] = k
    return osc, color


def stoch_rsi(c, n=14):
    g = p = 0.0
    r = [50.0]
    for a, b in zip(c, c[1:]):
        g += (max(b - a, 0) - g) / n
        p += (max(a - b, 0) - p) / n
        r.append(100 * g / (g + p) if g + p else 50.0)
    s = []
    for i in range(len(r)):
        w = r[max(0, i - n + 1):i + 1]
        lo, hi = min(w), max(w)
        s.append(100 * (r[i] - lo) / (hi - lo) if hi > lo else 50.0)
    k = sma3(s)
    return k, sma3(k)


def indicadores(v):
    _, h, l, c = zip(*v)
    osc, color = rocwma(h, l, c)
    k, d = stoch_rsi(c)
    return dict(osc=osc, color=color, k=k, d=d, e50=ema(c, 50), e200=ema(c, 200))


def fila(v, N, i):
    s = lambda x: "compra" if x > 0 else "venta" if x < 0 else "sin_acuerdo"
    sg = lambda x: (x > 0) - (x < 0)
    st = sg(N["k"][i] - N["d"][i])
    return {"abre_utc": iso(v[i][0]), "maximo": v[i][1], "minimo": v[i][2], "cierre": v[i][3],
            "rocwma": round(N["osc"][i], 2), "color": {1: "verde", -1: "rojo", 0: "sin_definir"}[N["color"][i]],
            "k": round(N["k"][i], 1), "d": round(N["d"][i], 1), "ema50": round(N["e50"][i], 1), "ema200": round(N["e200"][i], 1),
            "nivel2": s(st if st == N["color"][i] else 0), "nivel3": s(sg(N["e50"][i] - N["e200"][i]))}


def diario(moneda, ahora):
    out, t = {}, DESDE_DIARIO
    while True:
        f = pedir(moneda + "USDT", "1d", t)
        out.update({x[0] // 1000: float(x[4]) for x in f if x[6] < ahora * 1000})
        if len(f) < 1000:
            break
        t = f[-1][0] // 1000 + DIA
    t = sorted(out)
    if any(b - a != DIA for a, b in zip(t, t[1:])):
        raise ValueError(f"{moneda}: faltan días")
    return out


def pesos(c):
    """(peso, plazos dentro) por día. Donchian conjunto sobre cierres, con volatilidad objetivo del 25 %."""
    n, don, out = len(c), [0] * len(c), []
    for p in PLAZOS:
        den, st = False, 0.0
        for i in range(p, n):
            w = c[i - p + 1:i + 1]
            hi, lo = max(w), min(w)
            if den:
                st = max(st, (hi + lo) / 2)
                den = c[i] >= st
            elif c[i] >= hi:
                den, st = True, (hi + lo) / 2
            don[i] += den
    for i in range(n):
        if i < 360:
            out.append(0.0)
            continue
        r = [c[j] / c[j - 1] - 1 for j in range(i - 89, i + 1)]
        m = sum(r) / 90
        out.append(don[i] / 9 * min(1, .25 / (sum((x - m) ** 2 for x in r) / 89 * 365) ** .5))
    return out, don


def papel(D, W, ult, inicio=INICIO):
    """Curva acumulada en % desde inicio, neta de costes; un valor por cierre diario."""
    val, pre, curva, t = 1.0, dict.fromkeys(D, 0.0), [], inicio
    while t <= ult:
        if curva:
            val *= 1 + sum(pre[m] * (D[m][t] / D[m][t - DIA] - 1) for m in D) / len(D)
        val *= 1 - COSTE * sum(abs(W[m][t] - pre[m]) for m in D) / len(D)
        pre = {m: W[m][t] for m in D}
        curva.append(100 * (val - 1))
        t += DIA
    return curva


def caida(curva):
    pico = peor = 0.0
    for x in curva:
        pico = max(pico, x)
        peor = max(peor, pico - x)
    return peor


def bloque_indicadores(ahora):
    actual = int(ahora) // H * H
    with ThreadPoolExecutor(3) as ex:
        fv = ex.submit(horas, actual - 999 * H, ahora)
        fr = ex.submit(horas, REF_VELA - 999 * H, REF_VELA + H + 1)
        fb = ex.submit(horas, COMUN - H, min(ahora, COMUN + 1)) if ahora >= COMUN else None
        v, ref, base = fv.result(), fr.result(), fb.result() if fb else None
    if len(v) < 900:
        raise ValueError("falta historia de velas de 1 h")
    if actual - v[-1][0] > 4 * H:
        raise ValueError("velas de 1 h con más de 3 horas de atraso")
    R = indicadores(ref)
    if ref[-1][0] != REF_VELA or R["color"][-1] != 1 or any(abs(R[k][-1] - x) > tol for k, (x, tol) in REF.items()):
        raise ValueError("la comprobación de los indicadores no coincide")
    N = indicadores(v)
    return {"ultima_vela_utc": iso(v[-1][0]), "mantener_btc_pct": round(100 * (v[-1][3] / base[0][3] - 1), 2) if base else None,
            "velas": [fila(v, N, i) for i in range(len(v) - VELAS, len(v))]}


def bloque_donchian(ahora):
    with ThreadPoolExecutor(4) as ex:
        D = dict(zip(MONEDAS, ex.map(lambda m: diario(m, ahora), MONEDAS)))
    ult, W, P = min(max(d) for d in D.values()), {}, {}
    if int(ahora) // DIA * DIA - ult > 2 * DIA:
        raise ValueError("cierre diario con más de un día de atraso")
    for m, d in D.items():
        t = sorted(d)
        w, n = pesos([d[x] for x in t])
        W[m], P[m] = dict(zip(t, w)), dict(zip(t, n))
    if P["BTC"][REF_DIA] != REF_PLAZOS or abs(100 * W["BTC"][REF_DIA] - REF_PESO) > .05:
        raise ValueError("la comprobación de Donchian no coincide")
    curva = papel(D, W, ult)
    inv = lambda t: 100 * sum(W[m][t] for m in D) / len(D)
    return {"cierre_utc": iso(ult)[:10], "btc_plazos_dentro": P["BTC"][ult], "btc_peso_pct": round(100 * W["BTC"][ult], 1),
            "pesos_pct": {m: round(100 * W[m][ult], 1) for m in D}, "invertido_pct": round(inv(ult), 1),
            "invertido_medio_pct": round(sum(inv(INICIO + i * DIA) for i in range(len(curva))) / len(curva), 1) if curva else None,
            "papel_desde_utc": iso(COMUN), "resultado_pct": round(curva[-1], 2) if curva else None,
            "caida_maxima_pct": round(caida([0.0] + curva), 2) if curva else None, "cierres_registrados": len(curva)}


def intentar(f, ahora):
    try:
        return "ok", None, f(ahora)
    except Exception as e:      # el lector debe enterarse de cualquier fallo
        return "error", f"{type(e).__name__}: {e}"[:200], None


def ya_calculado(ahora):
    try:
        e = json.load(open(SALIDA, encoding="utf-8"))
        return (e["estado_indicadores"] == e["estado_donchian"] == "ok" and e["indicadores"]["ultima_vela_utc"] == iso(int(ahora) // H * H - H)
                and e["donchian"]["cierre_utc"] == iso(int(ahora) // DIA * DIA - DIA)[:10])
    except (OSError, ValueError, KeyError, TypeError):
        return False


def texto(r):
    """JSON con una vela por línea, para que sea corto y fácil de leer."""
    velas = (r["indicadores"] or {}).get("velas")
    if velas:
        r = {**r, "indicadores": {**r["indicadores"], "velas": "@"}}
    out = json.dumps(r, ensure_ascii=False, indent=1)
    if velas:
        out = out.replace('"@"', "[\n" + ",\n".join("   " + json.dumps(x, ensure_ascii=False) for x in velas) + "\n  ]")
    return out + "\n"


def main():
    ahora = time.time()
    if ya_calculado(ahora) and "--forzar" not in sys.argv:
        return print("Ya estaba calculada la última vela; no hay cambios.")
    ei, mi, ind = intentar(bloque_indicadores, ahora)
    ed, md, don = intentar(bloque_donchian, ahora)
    r = {"version": 2, "estado_indicadores": ei, "estado_donchian": ed,
         "errores": [f"{n}: {m}" for n, m in (("indicadores", mi), ("donchian", md)) if m],
         "calculado_utc": iso(ahora), "fuente": "Binance BTCUSDT", "indicadores": ind, "donchian": don}
    tmp = SALIDA + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(texto(r))
    os.replace(tmp, SALIDA)
    print(ei, ed, r["errores"], ind["ultima_vela_utc"] if ind else "")


if __name__ == "__main__":
    main()
