import json, requests, ssl, socket
URL = "https://licytacje.komornik.pl/services/item-back/rest/item/search"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
body = {"limit": 2, "offset": 0, "orderBy": "DESC", "orderByField": "dateCreated"}
variants = {
  "plain_requests": dict(json=body),
  "compact_ua": dict(data=json.dumps(body, separators=(",", ":")), headers={"Content-Type": "application/json", "User-Agent": UA}),
  "browserlike": dict(data=json.dumps(body, separators=(",", ":")), headers={
      "Content-Type": "application/json", "Accept": "application/json, text/plain, */*", "User-Agent": UA,
      "Origin": "https://licytacje.komornik.pl", "Referer": "https://licytacje.komornik.pl/wyszukiwarka-licytacji",
      "Accept-Language": "pl-PL,pl;q=0.9"}),
  "limit_only": dict(json={"limit": 2}, headers={"User-Agent": UA}),
}
for name, kw in variants.items():
    try:
        r = requests.post(URL, timeout=30, **kw)
        print(name, r.status_code, r.text[:200].replace("\n", " "))
    except Exception as e:
        print(name, "EXC", e)
for u in ["https://licytacje.komornik.pl/services/item-back/rest/item/category",
          "https://licytacje.komornik.pl/wyszukiwarka-licytacji?mainCategory=REAL_ESTATE&sort=dateCreated%25DESC"]:
    r = requests.get(u, headers={"User-Agent": UA}, timeout=30)
    print("GET", u[-60:], r.status_code, len(r.text), r.text.count("/licytacje/"))
try:
    r = requests.get("https://dolnoslaska.bip.policja.gov.pl/KWW/informacje-o/zbedne", timeout=30, verify=False)
    print("POLICE noverify", r.status_code, r.url[-80:])
except Exception as e:
    print("POLICE EXC", e)
