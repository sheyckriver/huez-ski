#!/usr/bin/env python3
"""Fetch + analyse Alpe d'Huez conditions. Prints one JSON document on stdout.
Sources: Open-Meteo (best_match + meteofrance_seamless), BERA Grandes-Rousses (via skitour.fr PDF copy)."""
import json, re, subprocess, sys, tempfile, os, urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Paris")
LAT, LON = 45.0917, 6.0708
H = "temperature_2m,snowfall,rain,freezing_level_height,wind_speed_10m,wind_gusts_10m,cloud_cover,visibility,weather_code,sunshine_duration"
D = "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,snowfall_sum,sunshine_duration,wind_gusts_10m_max"


def get(url, binary=False):
    req = urllib.request.Request(url, headers={"User-Agent": "huez-conditions/1.0"})
    import time
    for k in range(4):
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                b = r.read()
            return b if binary else json.loads(b)
        except Exception:
            if k == 3:
                raise
            time.sleep(2 + 2 * k)


def om(model, elev, hourly=H, past=7, fut=7):
    u = (f"https://api.open-meteo.com/v1/forecast?latitude={LAT}&longitude={LON}&elevation={elev}"
         f"&models={model}&past_days={past}&forecast_days={fut}&timezone=Europe/Paris&hourly={hourly}&daily={D}")
    return get(u)


def r1(x, n=1):
    return None if x is None else round(x, n)


def avg(*v):
    v = [x for x in v if x is not None]
    return sum(v) / len(v) if v else None


# ---------------- BERA ----------------
RISK = {"faible": 1, "limité": 2, "limite": 2, "marqué": 3, "marque": 3, "fort": 4, "très fort": 5, "tres fort": 5}


def pdf_text(data):
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        f.write(data)
        p = f.name
    try:
        try:
            out = subprocess.run(["pdftotext", "-raw", p, "-"], capture_output=True, text=True, timeout=60).stdout
            if out.strip():
                return out
        except Exception:
            pass
        from pypdf import PdfReader  # fallback
        return "\n".join(pg.extract_text() or "" for pg in PdfReader(p).pages)
    finally:
        os.unlink(p)


def section(t, start, ends):
    i = t.find(start)
    if i < 0:
        return ""
    i += len(start)
    j = min([k for k in (t.find(e, i) for e in ends) if k >= 0] or [len(t)])
    return re.sub(r"\s+", " ", t[i:j]).strip(" :")


def bera(num, label):
    url = f"https://skitour.fr/neige/bera_{num:02d}.pdf"
    t = pdf_text(get(url, binary=True)).replace("\ufeff", "")
    page1 = t.split("Conditions nivo-météo des 7 derniers jours")[0]
    out = {"massif": label, "url": url}
    m = re.search(r"MASSIF : (.+)", page1); out["massif"] = m.group(1).strip() if m else label
    m = re.search(r"Rédigé le (.+)", page1); out["issued"] = m.group(1).strip() if m else None
    m = re.search(r"Estimation des risques pour le : (.+)\n(.+)", page1)
    out["valid_for"] = m.group(1).strip() if m else None
    out["headline"] = m.group(2).strip().capitalize() if m else None
    m = re.search(r"Au-dessus de (\d+) ?m indice de risque ([a-zéèû ]+?), plus bas indice ([a-zéèû ]+?)\.", page1)
    if m:
        out["limit_m"] = int(m.group(1)); out["risk_high"] = RISK.get(m.group(2).strip()); out["risk_low"] = RISK.get(m.group(3).strip())
    else:
        m = re.search(r"indice de risque ([a-zéèû ]+?)[\.,]", page1)
        v = RISK.get(m.group(1).strip()) if m else None
        out["limit_m"] = None; out["risk_high"] = v; out["risk_low"] = v
    m = re.search(r"Au-dessus de .*|Sur .*indice de risque.*", page1)
    out["risk_sentence"] = m.group(0).strip() if m else None
    out["spontaneous"] = section(page1, "Départs spontanés :", ["Déclenchements provoqués"])
    out["triggered"] = section(page1, "Déclenchements provoqués :", ["Indices de risque"])
    out["situation"] = section(page1, "Situation avalancheuse typique :", ["Jusqu'", "Déclenchements provoqués", "Indices observables"])
    stab = section(page1, "Stabilité du manteau neigeux", ["Qualité de la neige"])
    out["stability"] = re.sub(r"^Situation avalancheuse typique : .*? (?=[A-Z][a-zé]+ )", "", stab)[:1400]
    q = section(page1, "Qualité de la neige", ["Aperçu météo"])
    out["quality"] = (q.split("Qualité de la neige :", 1)[1].strip() if "Qualité de la neige :" in q else q)[:900]
    out["limits"] = (re.search(r"Limites skiables : (.+?)(?:\n\n|\nQualité)", page1, re.S) or [None, ""])[1]
    out["limits"] = re.sub(r"\s+", " ", out["limits"]).strip()
    out["qualif"] = section(page1, "Qualification de l'enneigement :", ["Limites skiables"])
    out["weather"] = section(page1, "Aperçu météo pour le", ["Pluie-Neige"])[:500]
    m = re.search(r"Tendance du (.+)\n(Indice de risque .+)\n([\s\S]+?)Pour consulter", page1)
    if m:
        out["trend_day"] = m.group(1).strip(); out["trend_risk"] = m.group(2).strip()
        out["trend_text"] = re.sub(r"\s+", " ", m.group(3)).strip()
    m = re.search(r"Épaisseur de neige hors-piste([\s\S]{0,200})", page1)
    return out


# ---------------- Weather ----------------
def pack(model, elev):
    j = om(model, elev)
    d = j["daily"]; h = j["hourly"]
    days = {}
    for i, t in enumerate(d["time"]):
        sun = d["sunshine_duration"][i]
        days[t] = dict(tmin=d["temperature_2m_min"][i], tmax=d["temperature_2m_max"][i], snow=d["snowfall_sum"][i],
                       precip=d["precipitation_sum"][i], sun=None if sun is None else sun / 3600,
                       gust=d["wind_gusts_10m_max"][i], code=d["weather_code"][i])
    hours = {}
    for i, t in enumerate(h["time"]):
        hours[t] = {k: h[k][i] for k in h if k != "time"}
    return days, hours


def clamp(x, a=0, b=100):
    return max(a, min(b, x))


def wmo(c):
    if c is None: return "?"
    if c == 0: return "Dégagé"
    if c in (1, 2): return "Éclaircies"
    if c == 3: return "Couvert"
    if c in (45, 48): return "Brouillard"
    if 51 <= c <= 57: return "Bruine"
    if 61 <= c <= 67: return "Pluie"
    if 71 <= c <= 77 or c in (85, 86): return "Neige"
    if 80 <= c <= 82: return "Averses"
    if c >= 95: return "Orage"
    return "Variable"



# ---------------- Secteurs du Grand Domaine ----------------
SECTORS = [  # id, nom, altitude de référence, versant (S sud, W ouest, N nord, M mixte)
    ("pic", "Pic Blanc et glacier de Sarenne", 3000, "N", "haut du domaine, versant nord"),
    ("lac", "Lac Blanc et Marmottes", 2700, "M", "carrefour vers Oz et Vaujany"),
    ("signal", "Signal et Poutran", 2100, "S", "versant sud au-dessus de Villard-Reculas"),
    ("alpe", "Alpe d'Huez station", 1860, "S", "cœur du domaine, plein sud"),
    ("auris", "Auris-en-Oisans", 1600, "S", "forêt, ambiance familiale"),
    ("villard", "Villard-Reculas", 1500, "S", "village tranquille sur le versant sud"),
    ("oz", "Oz 3300", 1350, "W", "versant ouest, après le Lac Blanc"),
    ("vaujany", "Vaujany", 1250, "W", "versant ouest, bas du domaine"),
]
SH = "temperature_2m,snowfall,wind_gusts_10m,cloud_cover_low,visibility,sunshine_duration"


def sector_hours(elev):
    u = (f"https://api.open-meteo.com/v1/forecast?latitude={LAT}&longitude={LON}&elevation={elev}"
         f"&past_days=1&forecast_days=3&timezone=Europe/Paris&hourly={SH}")
    j = get(u)["hourly"]
    return {t: {k: j[k][i] for k in j if k != "time"} for i, t in enumerate(j["time"])}


def parse_limit(text):
    import re as _re
    nums = [int(n) for n in _re.findall(r"(\d{3,4})", text or "")]
    return max(nums) if nums else None


def window_score(sec, hrs, snow24, limit):
    sid, name, elev, aspect, _ = sec
    n = len(hrs)
    sun = sum((x["sunshine_duration"] or 0) for x in hrs) / n / 3600 * 60 / 60  # minutes par heure /60 -> fraction
    sunfrac = sum((x["sunshine_duration"] or 0) for x in hrs) / n / 3600
    t = sum(x["temperature_2m"] for x in hrs) / n
    gust = sum((x["wind_gusts_10m"] or 0) for x in hrs) / n
    snowrate = sum((x["snowfall"] or 0) for x in hrs) / n
    badvis = sum(1 for x in hrs if x["visibility"] is not None and x["visibility"] < 1500) / n
    sc = 55 + sunfrac * 22
    thr = 40 if elev >= 2500 else 45
    if gust > thr: sc -= min(30, (gust - thr) * 0.6)
    sc -= 25 * badvis
    sc -= min(12, snowrate * 10)
    if t > 4: sc -= (t - 4) * 4
    elif t > 1: sc -= (t - 1) * 1.5
    if t < -12: sc -= (-12 - t) * 2.5
    elif -8 <= t <= -1: sc += 6
    if snow24 >= 10: sc += 10
    elif snow24 >= 3: sc += 5
    if limit:
        if elev <= limit: sc -= 22
        elif elev <= limit + 200: sc -= 10
    start = int(hrs[0]["time"][11:13])
    if aspect == "S":
        if t <= 0 and sunfrac > 0.5: sc += 4
        if t > 2: sc -= 4
    elif aspect == "N":
        if t > 0: sc += 6
        if t < -8: sc -= 6
    elif aspect == "W":
        if start >= 13: sc += 3
    return sc, dict(t=t, gust=gust, sunfrac=sunfrac, badvis=badvis, snow=snowrate)


def reason_for(sec, info, snow24, limit):
    elev = sec[2]; bits = []
    if info["sunfrac"] >= 0.6: bits.append("bien ensoleillé")
    elif info["sunfrac"] < 0.15: bits.append("peu de soleil")
    if info["gust"] <= 25: bits.append("peu de vent")
    elif info["gust"] > (40 if elev >= 2500 else 45): bits.append(f"vent fort ({info['gust']:.0f} km/h)")
    t = info["t"]
    if t <= -1: bits.append(f"neige froide ({t:.0f}°C)")
    elif t > 3: bits.append(f"neige molle ({t:.0f}°C)")
    if snow24 >= 5: bits.append(f"{snow24:.0f} cm de fraîche en 24 h")
    if info["badvis"] >= 0.4: bits.append("visibilité réduite")
    if limit and elev <= limit: bits.append("enneigement limite, liaisons à vérifier")
    return ", ".join(bits[:3]) if bits else "conditions correctes"


def build_sectors(today_str, now, limit):
    data = {}
    for sec in SECTORS:
        try:
            data[sec[0]] = sector_hours(sec[2])
        except Exception:
            pass
    if not data:
        return None
    dates = sorted({t[:10] for h in data.values() for t in h})
    dates = [d for d in dates if d >= today_str][:3]
    wins = [("matin", 9, 12), ("midi", 12, 14), ("après-midi", 14, 17)]
    out = []
    for d in dates:
        rows = []
        plan = {}
        for sec in SECTORS:
            h = data.get(sec[0])
            if not h: continue
            allh = [dict(time=t, **v) for t, v in sorted(h.items()) if t[:10] == d and 9 <= int(t[11:13]) < 17 and v["temperature_2m"] is not None]
            if len(allh) < 4: continue
            prev = [v for t, v in h.items() if t[:10] < d or (t[:10] == d and int(t[11:13]) < 9)]
            snow24 = sum((v["snowfall"] or 0) for v in list(prev)[-24:])
            sc, info = window_score(sec, allh, snow24, limit)
            rows.append(dict(id=sec[0], name=sec[1], elev=sec[2], note=sec[4], score=int(max(0, min(100, round(sc)))),
                             reason=reason_for(sec, info, snow24, limit), t=round(info["t"]), gust=round(info["gust"]), low=bool(limit and sec[2] <= limit)))
        rows.sort(key=lambda r: -r["score"])
        for label, a, b in wins:
            best = None
            for sec in SECTORS:
                h = data.get(sec[0])
                if not h: continue
                hrs = [dict(time=t, **v) for t, v in sorted(h.items()) if t[:10] == d and a <= int(t[11:13]) < b and v["temperature_2m"] is not None]
                if not hrs: continue
                prev = [v for t, v in h.items() if t < hrs[0]["time"]]
                snow24 = sum((v["snowfall"] or 0) for v in list(prev)[-24:])
                sc, info = window_score(sec, hrs, snow24, limit)
                if best is None or sc > best[0]:
                    best = (sc, sec, info, snow24)
            if best:
                plan[label] = dict(id=best[1][0], name=best[1][1], reason=reason_for(best[1], best[2], best[3], limit))
        out.append(dict(date=d, ranking=rows, plan=plan))
    return out


def main():
    now = datetime.now(TZ)
    today = now.strftime("%Y-%m-%d")
    errors = []
    try:
        a_days, a_hours = pack("best_match", 1860)
    except Exception as e:
        print(json.dumps({"error": f"open-meteo: {e}"})); return
    try:
        m_days, _ = pack("meteofrance_seamless", 1860)
    except Exception as e:
        m_days = {}; errors.append(f"meteofrance model: {e}")
    try:
        s_days, s_hours = pack("best_match", 3300)
    except Exception as e:
        s_days, s_hours = {}, {}; errors.append(f"summit: {e}")

    days = []
    for t in sorted(a_days):
        a = a_days[t]; m = m_days.get(t, {})
        snow = avg(a["snow"], m.get("snow")); sun = avg(a["sun"], m.get("sun"))
        tmax = avg(a["tmax"], m.get("tmax")); tmin = avg(a["tmin"], m.get("tmin"))
        gust = avg(a["gust"], m.get("gust"))
        days.append(dict(date=t, past=t < today, today=t == today,
                         tmin=r1(tmin), tmax=r1(tmax), snow=r1(snow), sun=r1(sun), gust=r1(gust, 0),
                         code=a["code"], sky=wmo(a["code"]),
                         snow_a=r1(a["snow"]), snow_m=r1(m.get("snow")), sun_a=r1(a["sun"]), sun_m=r1(m.get("sun")),
                         summit_tmax=r1(s_days.get(t, {}).get("tmax")), summit_gust=r1(s_days.get(t, {}).get("gust"), 0),
                         models_disagree=bool(m and m.get("snow") is not None and (abs(a["snow"] - m["snow"]) >= 5 or abs((a["sun"] or 0) - (m.get("sun") or 0)) >= 3))))

    # hourly (today..+2), 1h steps in 8h-18h window for charts
    hourly = []
    for t in sorted(a_hours):
        if t[:10] < today or t[:10] > days[min(len(days) - 1, [d["date"] for d in days].index(today) + 2)]["date"]:
            continue
        x = a_hours[t]; hh = int(t[11:13])
        s = s_hours.get(t, {})
        hourly.append(dict(t=t, h=hh, temp=r1(x["temperature_2m"]), snow=r1(x["snowfall"]), rain=r1(x["rain"]),
                           wind=r1(x["wind_speed_10m"], 0), gust=r1(x["wind_gusts_10m"], 0), cloud=x["cloud_cover"],
                           vis=None if x["visibility"] is None else round(x["visibility"] / 1000, 1),
                           sun=None if x["sunshine_duration"] is None else round(x["sunshine_duration"] / 60),
                           fl=x["freezing_level_height"], code=x["weather_code"],
                           s_temp=r1(s.get("temperature_2m")), s_wind=r1(s.get("wind_speed_10m"), 0)))

    # hourly comfort score for best window
    def hscore(x):
        sc = 60 + (x["sun"] or 0) / 60 * 25
        sc -= max(0, (x["gust"] or 0) - 30) * 0.9
        sc -= min(30, (x["snow"] or 0) * 8)
        if x["vis"] is not None and x["vis"] < 2: sc -= 20
        if (x["temp"] or 0) > 3: sc -= (x["temp"] - 3) * 3
        if (x["temp"] or 0) < -14: sc -= (-14 - x["temp"]) * 3
        return sc

    idx = {d["date"]: i for i, d in enumerate(days)}
    for d in days:
        if d["past"]:
            continue
        hrs = [x for x in hourly if x["t"][:10] == d["date"] and 9 <= x["h"] <= 16]
        if d["today"]:
            hrs = [x for x in hrs if x["h"] >= max(9, now.hour)]
        best = None
        for i in range(len(hrs) - 2):
            w = hrs[i:i + 3]
            s = sum(hscore(x) for x in w) / 3
            if best is None or s > best[0]:
                best = (s, w[0]["h"], w[-1]["h"] + 1)
        d["best_window"] = [best[1], best[2]] if best else None

    # daily ski score
    for k, d in enumerate(days):
        if d["past"]:
            continue
        prev = [x for x in days[max(0, k - 1):k + 1]]
        snow48 = sum((x["snow"] or 0) for x in prev)
        why = []
        sc = 48
        sun = d["sun"] or 0
        sc += sun * 3.4
        if sun >= 6: why.append(f"{sun:.0f} h de soleil")
        elif sun < 2: why.append("très peu de soleil")
        g = d["gust"] or 0
        if g >= 70: sc -= 35; why.append(f"rafales à {g:.0f} km/h (remontées à risque)")
        elif g >= 50: sc -= 20; why.append(f"vent fort ({g:.0f} km/h en rafales)")
        elif g >= 35: sc -= 8; why.append("vent modéré")
        tmax = d["tmax"] if d["tmax"] is not None else 0
        if tmax > 5: sc -= 16; why.append(f"doux ({tmax:.0f}°C) : neige lourde")
        elif tmax > 2: sc -= 7; why.append("neige qui se transforme")
        elif tmax < -12: sc -= 8; why.append("très froid")
        if snow48 >= 10 and tmax < 1: sc += 16; why.insert(0, f"{snow48:.0f} cm de fraîche sur 48 h")
        elif snow48 >= 5 and tmax < 1: sc += 8; why.insert(0, "un peu de fraîche")
        if (d["snow"] or 0) >= 8 and sun < 3: sc -= 12; why.append("chutes de neige : visibilité réduite")
        if d["code"] in (61, 63, 65, 80, 81, 82) and tmax > 0: sc -= 15; why.append("pluie possible")
        d["score"] = int(clamp(round(sc)))
        d["verdict"] = ("Journée de rêve" if d["score"] >= 85 else "Très bonne journée" if d["score"] >= 70 else
                        "Correct" if d["score"] >= 55 else "Moyen" if d["score"] >= 40 else "À éviter")
        d["why"] = ", ".join(why[:4]) if why else "conditions sans particularité"

    # BERA
    be = None; be2 = None
    try:
        be = bera(12, "Grandes-Rousses")
    except Exception as e:
        errors.append(f"bera: {e}")
    try:
        b2 = bera(15, "Oisans")
        be2 = {k: b2.get(k) for k in ("massif", "limit_m", "risk_high", "risk_low", "headline", "issued", "url")}
    except Exception as e:
        errors.append(f"bera oisans: {e}")

    limit = parse_limit((be or {}).get("limits")) if be else None
    try:
        sectors = build_sectors(today, now, limit)
    except Exception as e:
        sectors = None; errors.append(f"sectors: {e}")

    hourly = [dict(t=x["t"], h=x["h"], temp=x["temp"], snow=x["snow"], gust=x["gust"], sun=x["sun"], s_temp=x["s_temp"], s_wind=x["s_wind"])
              for x in hourly if 7 <= x["h"] <= 19]
    for k in ("weather", "situation", "risk_sentence", "url"):
        if be: be.pop(k, None)

    # insights on past days
    past = [d for d in days if d["past"]]
    ins = []
    s3 = sum((d["snow"] or 0) for d in days if d["date"] <= today and d["date"] >= days[max(0, idx[today] - 2)]["date"])
    s7 = sum((d["snow"] or 0) for d in past) + (days[idx[today]]["snow"] or 0)
    ins.append(f"Neige tombée sur 3 jours (aujourd'hui inclus) : {s3:.0f} cm à 1860 m ; sur 8 jours : {s7:.0f} cm.")
    sun7 = sum((d["sun"] or 0) for d in past)
    ins.append(f"Soleil sur les 7 derniers jours : {sun7:.0f} h, soit {sun7 / 7:.1f} h par jour.")
    warm = [d for d in past if (d["tmax"] or -99) >= 5]
    if warm:
        w = max(warm, key=lambda d: d["tmax"])
        ins.append(f"Redoux le {w['date'][8:]}/{w['date'][5:7]} (jusqu'à +{w['tmax']:.0f}°C à 1860 m) : la vieille neige s'est transformée, ce qui peut former une croûte sous la fraîche.")
    cold = [d for d in past if (d["tmin"] or 99) <= -5]
    if cold:
        ins.append("Nuits froides récentes : bon pour la tenue de la neige en piste.")
    wind_past = [d for d in past[-3:] if (d["gust"] or 0) >= 55]
    if wind_past:
        ins.append("Vent fort ces derniers jours : plaques à vent probables en hors-piste, neige soufflée sur les crêtes.")
    nxt = [d for d in days if not d["past"] and not d["today"] and (d["snow"] or 0) >= 3]
    if nxt:
        n = nxt[0]
        ins.append(f"Prochaine chute de neige notable : {n['date'][8:]}/{n['date'][5:7]} ({n['snow']:.0f} cm).")
    elif True:
        ins.append("Pas de nouvelle chute de neige notable prévue sur les 7 prochains jours.")
    dis = [d for d in days if not d["past"] and d["models_disagree"]]
    if dis:
        ins.append("Les modèles ne sont pas d'accord pour : " + ", ".join(d["date"][8:] + "/" + d["date"][5:7] for d in dis[:4]) + ". Prévision moins fiable.")

    out = dict(generated=now.isoformat(timespec="minutes"), today=today,
               station=dict(name="Alpe d'Huez", elevation=1860, summit=3300), days=days, hourly=hourly,
               bera=be, bera_oisans=be2, sectors=sectors, ski_limit=limit, insights=ins, errors=errors,
               sources=["Open-Meteo (meilleur modèle + Météo-France AROME/ARPEGE)", "Bulletin avalanche Météo-France (copie skitour.fr)"])
    print(json.dumps(out, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
