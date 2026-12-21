#!/usr/bin/env python3
"""Télécharge les pistes et remontées du Grand Domaine depuis OpenStreetMap (Overpass) -> pistes.json (GeoJSON compact)."""
import json, sys, socket, urllib.parse, urllib.request, time
_gai = socket.getaddrinfo
socket.getaddrinfo = lambda host, port, family=0, type=0, proto=0, flags=0: _gai(host, port, socket.AF_INET, type, proto, flags)
BBOX = "45.03,5.97,45.19,6.17"
Q = f'''[out:json][timeout:90];
(way["piste:type"="downhill"]({BBOX});
 way["aerialway"~"^(gondola|cable_car|chair_lift|drag_lift|t-bar|j-bar|platter|magic_carpet|mixed_lift|rope_tow)$"]({BBOX}););
out geom tags;'''
HOSTS = ["https://overpass-api.de/api/interpreter", "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
         "https://overpass.kumi.systems/api/interpreter", "https://overpass.private.coffee/api/interpreter"]
def fetch():
    body = urllib.parse.urlencode({"data": Q}).encode()
    for k in range(2):
        for h in HOSTS:
            try:
                with urllib.request.urlopen(urllib.request.Request(h, body, {"User-Agent": "huez-ski/1.0"}), timeout=120) as r:
                    j = json.load(r)
                if j.get("elements"):
                    return j
            except Exception as e:
                print("overpass", h, e, file=sys.stderr)
        time.sleep(5)
    raise SystemExit("overpass indisponible")
def main():
    j = fetch(); feats = []
    for e in j["elements"]:
        g = e.get("geometry")
        if not g or len(g) < 2: continue
        t = e.get("tags", {})
        coords = [[round(p["lon"], 5), round(p["lat"], 5)] for p in g]
        if "piste:type" in t:
            d = t.get("piste:difficulty", "unknown")
            if t.get("area") == "yes": continue
            feats.append({"type": "Feature", "properties": {"k": "piste", "d": d, "n": t.get("name") or t.get("piste:name") or t.get("ref", ""), "ref": t.get("ref", "")},
                          "geometry": {"type": "LineString", "coordinates": coords}})
        else:
            feats.append({"type": "Feature", "properties": {"k": "lift", "t": t.get("aerialway", ""), "n": t.get("name", "")},
                          "geometry": {"type": "LineString", "coordinates": coords}})
    out = {"type": "FeatureCollection", "generated": time.strftime("%Y-%m-%d"), "features": feats}
    print(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
if __name__ == "__main__":
    main()
