import requests, re
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
s = requests.Session(); s.headers.update({"User-Agent": UA, "Accept-Language": "es-ES,es;q=0.9"})
B = "https://w6.seg-social.es/subastas/"
for name, url, params in [
    ("root", B, None),
    ("step1", B + "SubaSeControladorInter", [("opcion","10"),("EMB_TIPOBIEN","0101"),("EMB_TIPOBIEN","0102"),("EMB_TIPOBIEN","0211")]),
    ("step2", B + "SubaSeControladorInter", {"opcion":"8","tipoOperacion":"1"}),
]:
    try:
        r = s.get(url, params=params, timeout=30)
        t = r.text
        print(name, r.status_code, r.url[-90:], "len", len(t), "enc", r.encoding, "cookies", list(s.cookies.keys()))
        print("  captions:", len(re.findall("<caption", t)), "| total:", re.findall(r"total de \d+", t)[:1], "| territorio:", re.findall(r"territorio espa\S+ \(\d+\)", t, re.I)[:1])
        print("  snippet:", re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", t))[:300])
    except Exception as e:
        print(name, "EXC", e)
