#!/usr/bin/env python3
"""Fetch + analyse Alpe d'Huez conditions. Prints one JSON document on stdout.
Sources: Open-Meteo (best_match + meteofrance_seamless), BERA Grandes-Rousses (via skitour.fr PDF copy)."""
import json, re, subprocess, sys, tempfile, os, socket, urllib.request

# Les serveurs GitHub n'ont pas d'IPv6 : on force l'IPv4 (sinon « Network is unreachable » sur skitour.fr)
_gai = socket.getaddrinfo
socket.getaddrinfo = lambda host, port, family=0, type=0, proto=0, flags=0: _gai(host, port, socket.AF_INET, type, proto, flags)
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


# ---------------- Manteau neigeux (analyse déduite des modèles + BERA) ----------------
MH = "temperature_2m,snowfall,rain,wind_gusts_10m,wind_direction_10m,freezing_level_height,snow_depth,cloud_cover"
COMPASS = ["N", "NE", "E", "SE", "S", "SO", "O", "NO"]


def compass(deg):
    return None if deg is None else COMPASS[int((deg % 360) / 45 + 0.5) % 8]


def snowpack(elev, label, today):
    j = get(f"https://api.open-meteo.com/v1/forecast?latitude={LAT}&longitude={LON}&elevation={elev}"
            f"&models=best_match&past_days=14&forecast_days=3&timezone=Europe/Paris&hourly={MH}")["hourly"]
    byday = {}
    for i, t in enumerate(j["time"]):
        byday.setdefault(t[:10], []).append({k: j[k][i] for k in j if k != "time"})
    days = []
    for d, hs in sorted(byday.items()):
        f = lambda k: [x[k] for x in hs if x[k] is not None]
        snow = sum(f("snowfall")); rain = sum(f("rain"))
        temps = f("temperature_2m"); gust = f("wind_gusts_10m"); cc = f("cloud_cover")
        snowing = [x for x in hs if (x["snowfall"] or 0) > 0.05]
        wsnow = [x["wind_gusts_10m"] for x in snowing if x["wind_gusts_10m"] is not None]
        dirs = [x["wind_direction_10m"] for x in snowing if x["wind_direction_10m"] is not None]
        depth = [x["snow_depth"] for x in hs if x["snow_depth"] is not None]
        days.append(dict(date=d, future=d > today, today=d == today, snow=r1(snow), rain=r1(rain),
                         tmin=r1(min(temps)) if temps else None, tmax=r1(max(temps)) if temps else None,
                         gust=r1(max(gust), 0) if gust else None, cloud=r1(sum(cc) / len(cc), 0) if cc else None,
                         zero=r1(max(f("freezing_level_height")), 0) if f("freezing_level_height") else None,
                         snow_wind=r1(sum(wsnow) / len(wsnow), 0) if wsnow else None,
                         snow_dir=compass(sum(dirs) / len(dirs)) if dirs else None,
                         depth_cm=r1(depth[-1] * 100, 0) if depth else None))
    past = [d for d in days if not d["future"]]
    # --- épisodes qui construisent le manteau (du plus ancien au plus récent) ---
    layers = []
    for d in past:
        notes = []
        if d["snow"] >= 3:
            kind = "chute"
            txt = f"{d['snow']:.0f} cm de neige"
            if d["snow_wind"] and d["snow_wind"] >= 50:
                kind = "plaque"
                txt += f" avec vent fort ({d['snow_wind']:.0f} km/h en rafales" + (f", {d['snow_dir']}" if d["snow_dir"] else "") + ") : plaques à vent probables"
            elif d["snow_wind"] and d["snow_wind"] >= 30:
                txt += " avec vent modéré, neige un peu tassée"
            else:
                txt += " par temps calme : neige légère, bien posée"
            layers.append(dict(date=d["date"], kind=kind, text=txt))
        if d["rain"] >= 1:
            layers.append(dict(date=d["date"], kind="pluie", text=f"pluie jusqu'à cette altitude ({d['rain']:.0f} mm) : neige lourde, croûte de regel ensuite"))
        elif d["tmax"] is not None and d["tmax"] >= 1 and d["snow"] < 3:
            layers.append(dict(date=d["date"], kind="redoux", text=f"redoux ({d['tmax']:+.0f}°C) : surface ramollie, croûte de regel à la nuit"))
        if d["snow"] < 1 and d["tmin"] is not None and d["tmin"] <= -10 and (d["cloud"] or 100) < 40:
            layers.append(dict(date=d["date"], kind="froid", text=f"ciel clair et très froid ({d['tmin']:.0f}°C) : grains fragiles (givre) possibles surtout en versant nord"))
    # --- cumuls ---
    def cum(n):
        return r1(sum(d["snow"] for d in past[-n:]), 0)
    nxt = [d for d in days if d["future"]]
    out = dict(label=label, elev=elev, days=days, layers=layers[-8:],
               cum=dict(h24=cum(1), h72=cum(3), d7=cum(7), d14=cum(14), next72=r1(sum(d["snow"] for d in nxt[:3]) + (next((d["snow"] for d in days if d["today"]), 0) if False else 0), 0)),
               depth_now=next((d["depth_cm"] for d in days if d["today"]), None),
               depth_7=past[-8]["depth_cm"] if len(past) >= 8 else None,
               zero_now=next((d["zero"] for d in days if d["today"]), None))
    return out


def manteau_synthese(m_hi, m_mid, be):
    """Lecture lisible du manteau : problèmes avalancheux + conseil. Basée sur les modèles + BERA (qui fait foi)."""
    pts, probs = [], []
    hi = m_hi["cum"]
    txt = " ".join(str(be.get(k, "")) for k in ("stability", "spontaneous", "triggered", "quality")).lower()
    if "plaque" in txt or any(l["kind"] == "plaque" for l in m_hi["layers"][-3:]):
        probs.append(dict(name="Plaques à vent", level="high" if "facilement" in txt or "nombreuses" in txt else "mid",
                          text="Neige soufflée accumulée dans les versants sous le vent et jusque loin des crêtes. Se déclenche facilement, parfois au passage d'un seul skieur."))
    if hi["h72"] >= 30 or "neige fraiche" in txt or "neige fraîche" in txt:
        probs.append(dict(name="Neige fraîche", level="high" if hi["h72"] >= 50 else "mid",
                          text=f"{hi['h72']:.0f} cm en 3 jours vers 2700 m. Les pentes raides peuvent purger en coulées, surtout pendant et juste après les chutes."))
    if any(l["kind"] in ("pluie", "redoux") for l in m_mid["layers"]) and hi["h72"] >= 15:
        probs.append(dict(name="Neige fraîche sur croûte", level="mid",
                          text="La neige tombée récemment repose sur une surface qui a ramolli puis regelé : l'adhérence entre les deux couches est à vérifier."))
    if any(l["kind"] == "froid" for l in m_hi["layers"]) and (m_hi["depth_now"] or 99) < 80:
        probs.append(dict(name="Couche fragile persistante", level="mid",
                          text="Période froide et claire sur un manteau peu épais : des grains sans cohésion peuvent s'être formés en profondeur, surtout en versant nord."))
    if "humide" in txt or "mouillée" in txt:
        probs.append(dict(name="Neige humide", level="mid", text="Avec le redoux, coulées et avalanches humides possibles l'après-midi."))
    if not probs:
        pts.append("Rien de marquant ne ressort du manteau d'après les modèles. Consulte quand même le bulletin.")
    if hi["next72"] >= 20:
        pts.append(f"Environ {hi['next72']:.0f} cm de neige encore attendus sur 3 jours en altitude : le manteau va continuer à se charger.")
    elif hi["h24"] <= 1 and hi["h72"] >= 20:
        pts.append("Pas de chute récente : le manteau peut se stabiliser peu à peu, mais les plaques déjà formées restent sensibles quelques jours.")
    return dict(problems=probs, notes=pts)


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


def interp(pts, x):
    """Interpolation linéaire par morceaux sur une liste de points (x, y) triée."""
    if x <= pts[0][0]: return pts[0][1]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x <= x1: return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return pts[-1][1]


# --- Note d'une journée de ski : soleil 45 %, qualité de la neige 30 %, vent 25 % ---
SNOW_T = [(-18, 55), (-14, 72), (-10, 88), (-4, 90), (-1, 82), (1, 68), (3, 50), (5, 34), (8, 16)]
WIND_G = [(15, 100), (25, 92), (35, 78), (45, 58), (55, 38), (70, 15), (90, 0)]


def f_sun(hours):
    return clamp(hours / 7.5 * 100)


def f_snow(temp, snow48=0, rain=0):
    v = interp(SNOW_T, temp)
    if temp <= 0.5: v += min(10, snow48 * 0.7)
    if rain >= 0.5: v -= 25
    return clamp(v)


def f_wind(gust):
    return clamp(interp(WIND_G, gust))


def day_stats(date, a_hours, m_hours):
    """Chiffres de la journée de ski (9 h - 17 h), moyennés sur les deux modèles quand ils existent."""
    keys = ["temperature_2m", "snowfall", "rain", "wind_gusts_10m", "visibility", "sunshine_duration"]
    rows = []
    for h in range(9, 17):
        t = f"{date}T{h:02d}:00"
        a = a_hours.get(t); m = m_hours.get(t) or {}
        if not a: continue
        rows.append({k: avg(a.get(k), m.get(k)) for k in keys})
    if len(rows) < 4: return None
    col = lambda k: [r[k] for r in rows if r[k] is not None]
    g = col("wind_gusts_10m") or [0]
    vis = col("visibility")
    return dict(sun=sum(col("sunshine_duration")) / 3600, temp=sum(col("temperature_2m")) / len(col("temperature_2m")),
                gust=0.6 * sum(g) / len(g) + 0.4 * max(g), snow=sum(col("snowfall")), rain=sum(col("rain")),
                vis=(sum(vis) / len(vis) / 1000) if vis else None)


def sky_label(st):
    if not st: return "?"
    if st["rain"] >= 1 and st["temp"] > 0: return "Pluie"
    f = st["sun"] / 7.5
    base = "Grand soleil" if f >= 0.8 else "Ensoleillé" if f >= 0.55 else "Éclaircies" if f >= 0.3 else "Couvert"
    return base + (", neige" if st["snow"] >= 2 else "")


def main():
    now = datetime.now(TZ)
    today = now.strftime("%Y-%m-%d")
    errors = []
    try:
        a_days, a_hours = pack("best_match", 1860)
    except Exception as e:
        print(json.dumps({"error": f"open-meteo: {e}"})); return
    try:
        m_days, m_hours = pack("meteofrance_seamless", 1860)
    except Exception as e:
        m_days = {}; m_hours = {}; errors.append(f"meteofrance model: {e}")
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

    for d in days:
        st = day_stats(d["date"], a_hours, m_hours)
        d["_st"] = st
        d["sky"] = sky_label(st)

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
        sun = clamp((x["sun"] or 0) / 60 * 100)
        sc = 0.45 * sun + 0.30 * f_snow(x["temp"] if x["temp"] is not None else 0) + 0.25 * f_wind(x["gust"] or 0)
        sc -= min(15, (x["snow"] or 0) * 6)
        if x["vis"] is not None and x["vis"] < 2: sc -= 10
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
        st = d.pop("_st", None)
        if d["past"] or not st:
            continue
        snow48 = sum((x["snow"] or 0) for x in days[max(0, k - 1):k + 1])
        S, N, W = f_sun(st["sun"]), f_snow(st["temp"], snow48, st["rain"]), f_wind(st["gust"])
        pen = min(15, st["snow"] * 2) if st["snow"] >= 2 else 0
        if st["vis"] is not None and st["vis"] < 2: pen = min(15, pen + 8)
        sc = 0.45 * S + 0.30 * N + 0.25 * W - pen
        d["score"] = int(clamp(round(sc)))
        d["parts"] = dict(soleil=int(round(S)), neige=int(round(N)), vent=int(round(W)))
        d["sun_day"] = r1(st["sun"]); d["temp_day"] = r1(st["temp"]); d["gust_day"] = r1(st["gust"], 0)
        d["verdict"] = ("Journée de rêve" if d["score"] >= 85 else "Très bonne journée" if d["score"] >= 72 else
                        "Bonne journée" if d["score"] >= 58 else "Moyenne" if d["score"] >= 42 else "À éviter")
        why = []
        h = st["sun"]
        why.append(f"grand soleil ({h:.0f} h)" if h >= 6 else f"bien ensoleillé ({h:.0f} h)" if h >= 4 else
                   f"soleil partiel ({h:.0f} h)" if h >= 2 else "ciel couvert")
        t = st["temp"]
        if st["rain"] >= 1 and t > 0: why.append("pluie : neige détrempée")
        elif t <= -2: why.append("neige froide et légère" + (f", {snow48:.0f} cm de fraîche" if snow48 >= 8 else ""))
        elif t <= 1: why.append("neige correcte" + (f", {snow48:.0f} cm de fraîche" if snow48 >= 8 else ""))
        elif t <= 3.5: why.append("neige qui ramollit l'après-midi")
        else: why.append(f"neige lourde ({t:.0f}°C)")
        g = st["gust"]
        why.append("pas de vent" if g <= 20 else "vent faible" if g <= 32 else "vent modéré" if g <= 45 else f"vent fort ({g:.0f} km/h)")
        if st["snow"] >= 2: why.append("chutes de neige, visibilité réduite")
        d["why"] = ", ".join(why[:4])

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

    manteau = None
    try:
        mh = snowpack(2700, "2700 m", today); mm = snowpack(2100, "2100 m", today); ml = snowpack(1860, "1860 m", today)
        manteau = dict(levels=[ml, mm, mh], synthese=manteau_synthese(mh, mm, be or {}))
    except Exception as e:
        errors.append("manteau: " + str(e)[:120])
    out = dict(generated=now.isoformat(timespec="minutes"), today=today, manteau=manteau,
               station=dict(name="Alpe d'Huez", elevation=1860, summit=3300), days=days, hourly=hourly,
               bera=be, bera_oisans=be2, sectors=sectors, ski_limit=limit, insights=ins, errors=errors,
               sources=["Open-Meteo (meilleur modèle + Météo-France AROME/ARPEGE)", "Bulletin avalanche Météo-France (copie skitour.fr)"])
    print(json.dumps(out, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
