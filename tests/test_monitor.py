import json
import os

import pytest

from monitor.main import run
from monitor.models import CAT_AUTO, CAT_REAL_ESTATE, Listing
from monitor.notify import Telegram, TelegramError, format_digest, format_listing
from monitor.sources import amw, kas, komornik, page_watch
from monitor.sources.base import Source
from monitor.state import State

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def fixture(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        return f.read()


class FakeResp:
    def __init__(self, text="", data=None, url="", status=200):
        self.text = text
        self.content = text.encode("utf-8")
        self._data = data
        self.url = url
        self.status_code = status

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeSession:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def post(self, url, **kw):
        self.calls.append(("POST", url, kw))
        return self.handler("POST", url, kw)

    def get(self, url, **kw):
        self.calls.append(("GET", url, kw))
        return self.handler("GET", url, kw)


# ---------------- eLicytacje KAS ----------------

def test_kas_parse_vehicle_and_real_estate():
    data = json.loads(fixture("kas_page.json"))
    car = kas.parse_item(data["content"][0], CAT_AUTO, "kas", "eLicytacje KAS")
    assert car.title == "Kia Cee'd"
    assert car.price == 20700.0
    assert car.location == "Kępno (wielkopolskie)"
    assert car.auction_start == "22.12.2026 10:00"   # 09:00 UTC -> 10:00 w Warszawie
    assert car.auction_end == "29.12.2026 10:00"
    assert car.deposit_due == "18.12.2026"
    assert car.url.endswith("/announcements/54805a83-05e3-427c-b375-cf49b301fb18")

    land = kas.parse_item(data["content"][1], CAT_REAL_ESTATE, "kas", "eLicytacje KAS")
    assert land.price is None
    assert land.location == "GOŚCICINO (pomorskie)"


def test_kas_fetch_sends_correct_filters_and_stops_on_seen():
    data = json.loads(fixture("kas_page.json"))
    sess = FakeSession(lambda m, u, kw: FakeResp(data=data))
    src = kas.KasSource("kas", "eLicytacje KAS", {"page_size": 2, "max_pages": 5})
    out = src.fetch(sess, lambda i: True, {})  # wszystko już widziane -> po 1 stronie na kategorię
    assert len(sess.calls) == 2
    bodies = [c[2]["json"] for c in sess.calls]
    assert bodies[0] == {"sectionId": kas.SECTION_MOVABLE, "categoryId": kas.CATEGORY_VEHICLES}
    assert bodies[1] == {"sectionId": kas.SECTION_REAL_ESTATE}
    assert sess.calls[0][2]["params"]["sort"] == "creationTimestamp,desc"
    assert len(out) == 4


# ---------------- Komornik ----------------

def test_komornik_parse_search_page():
    out = komornik.parse_search_page(fixture("komornik_search.html"), CAT_AUTO, "komornik", "Licytacje komornicze")
    assert [l.id for l in out] == ["96102", "96105"]
    car, flat = out
    assert car.title == "OPEL CORSA rok prod.2014 przebieg 92 tys. km"
    assert car.subcategory == "Samochody osobowe"
    assert car.price == 9000.0 and car.estimate == 12000.0
    assert car.location == "parking przy skrzyżowaniu ulic Jana Dymka i Jęczmiennej, 44-194 Knurów (śląskie)"
    assert car.auction_start == "07.01.2027 13:00"
    assert car.published == "04.12.2026"
    assert "Tryb: licytacja stacjonarna" in car.extra
    assert car.url == "https://licytacje.komornik.pl/licytacje/96102"
    assert flat.price == 60750.0 and flat.auction_start == "18.02.2027 11:00"
    assert "Tryb: e-licytacja" in flat.extra


def test_komornik_search_url_encodes_sort():
    u = komornik.search_url({"mainCategory": "MOVABLE", "subCategory": "CARS"}, 50, 100)
    assert "sort=dateCreated%25DESC" in u and "subCategory=CARS" in u and "offset=100" in u and "limit=50" in u


def _cards(ids):
    return "".join(f'<a class="auction" href="/licytacje/{i}/x"><span>Opublikowano:</span><span>d</span><h3>T{i}</h3></a>' for i in ids)


def test_komornik_pagination_and_watermarks():
    pages = {0: [200, 199], 2: [198, 197], 4: [196, 195]}
    def handler(m, u, kw):
        off = int(u.split("offset=")[1].split("&")[0])
        return FakeResp(text=_cards(pages[off]), url=u)
    sess = FakeSession(handler)
    src = komornik.KomornikSource("komornik", "K", {"page_size": 2, "max_pages": 10, "vehicle_subcategories": []})
    meta = {"max_id": {"REAL_ESTATE": 197}}
    out = src.fetch(sess, lambda i: False, meta)
    assert len(sess.calls) == 2                        # druga strona zawiera 197 -> stop
    assert meta["max_id"]["REAL_ESTATE"] == 200
    assert [l.id for l in out] == ["200", "199", "198", "197"]


def test_komornik_queries_include_vehicle_subcategories():
    src = komornik.KomornikSource("komornik", "K", {"vehicle_subcategories": ["CARS", "TRUCKS"]})
    keys = [q[0] for q in src.queries()]
    assert keys == ["REAL_ESTATE", "CARS", "TRUCKS"]


def test_komornik_blocked_page_raises():
    sess = FakeSession(lambda m, u, kw: FakeResp(text="<title>Strona zablokowana</title>", url=u))
    src = komornik.KomornikSource("komornik", "K", {})
    with pytest.raises(RuntimeError):
        src.fetch(sess, lambda i: False, {})


# ---------------- AMW ----------------

def test_amw_movable():
    out = amw.parse_movable_page(fixture("amw_movable.html"), "amw", "AMW")
    assert len(out) == 1
    l = out[0]
    assert l.id == "ruch-2200"
    assert l.title == "Przetarg AMW: OR AMW w Lublinie ul. Łęczyńska 1"
    assert l.auction_start == "08.12.2026 r., godz. 12:00"
    assert l.url.endswith("/sprzedaz-przetargowa-1/2200")


def test_amw_real_estate():
    out = amw.parse_real_estate_page(fixture("amw_real_estate.html"), "amw", "AMW")
    assert len(out) == 1
    l = out[0]
    assert l.id == "nier-5979@07.12.2026 10:00"
    assert l.price == 1182000.0
    assert "Poznań" in l.title and "dz. 3/181" in l.title
    assert l.location.endswith("(wielkopolskie)")
    assert l.auction_start == "07.12.2026 10:00"
    assert "Powierzchnia: 0,2357 ha" in l.extra
    assert "Kategoria: usługowo - handlowe" in l.extra


# ---------------- Obserwator stron ----------------

def test_page_watch_keywords_and_redirect():
    html = """<html><head><title>Doc</title></head><body><h1>Wykaz pojazdów 2026</h1>
      <a href="/aktualnosci/sprzedajemy-odholowane-samochody-47-aut/">Sprzedajemy odholowane samochody. 47 aut</a>
      <a href="/aktualnosci/nowe-buspasy-na-ulicy/">Nowe buspasy na ulicy</a>
      <a href="mailto:x@y.pl">mail</a></body></html>"""
    page = {"url": "https://zdm.waw.pl/aktualnosci/", "link_pattern": r"/aktualnosci/[a-z0-9-]{8,}",
            "keywords": "odholowan|sprzedaj"}
    links = page_watch.extract_links(html, page["url"], page["url"], page)
    assert [u for u, _ in links] == ["https://zdm.waw.pl/aktualnosci/sprzedajemy-odholowane-samochody-47-aut/"]

    # BIP przekierowuje dział na najnowszy dokument -> sam adres docelowy też się liczy
    page2 = {"url": "https://x.bip.policja.gov.pl/KWW/informacje-o/zbedne",
             "link_pattern": r"/KWW/informacje-o/zbedne/\d+,.*\.html$"}
    final = "https://x.bip.policja.gov.pl/KWW/informacje-o/zbedne/48242,Informacja.html"
    links2 = page_watch.extract_links("<html><h1>Informacja o zbędnych</h1></html>", page2["url"], final, page2)
    assert links2 == [(final, "Informacja o zbędnych")]


def test_page_watch_new_page_is_silent_first_time():
    html = '<a href="/a/przetarg-sprzedaz-1">Przetarg sprzedaż 1</a>'
    sess = FakeSession(lambda m, u, kw: FakeResp(text=html, url=u))
    cfg = {"pages": [{"name": "G", "url": "https://g.pl/bip", "keywords": "przetarg"}]}
    src = page_watch.PageWatchSource("pages", "BIP", cfg)
    meta = {}
    first = src.fetch(sess, lambda i: False, meta)
    assert first and all(l.silent for l in first)
    second = src.fetch(sess, lambda i: False, meta)
    assert second and not any(l.silent for l in second)


# ---------------- Formatowanie ----------------

def test_format_listing_escapes_html():
    l = Listing(source="s", source_name="Src <b>", id="1", title="A & B <script>", url="https://x.pl/?a=1&b=2",
                category=CAT_AUTO, price=20700.0)
    text = format_listing(l)
    assert "A &amp; B &lt;script&gt;" in text
    assert "20 700 zł" in text
    assert 'href="https://x.pl/?a=1&amp;b=2"' in text


def test_digest_splits_long_messages():
    items = [Listing(source="s", source_name="S", id=str(i), title="T" * 120, url=f"https://x.pl/{i}") for i in range(100)]
    msgs = format_digest(items, "Сводка")
    assert len(msgs) > 1
    assert all(len(m) <= 4096 for m in msgs)


# ---------------- Główna pętla ----------------

class ListSource(Source):
    """Źródło testowe zwracające zadaną listę."""
    batches: list = []

    def fetch(self, session, is_seen, meta):
        b = self.options["batches"].pop(0)
        if isinstance(b, Exception):
            raise b
        return b


def mk(i, cat=CAT_AUTO):
    return Listing(source="t", source_name="Test", id=str(i), title=f"Item {i}", url=f"https://t.pl/{i}", category=cat)


class RecordingTelegram(Telegram):
    def __init__(self, fail_after=None):
        super().__init__("x", "y", dry_run=True)
        self.messages = []
        self.fail_after = fail_after

    def send(self, text, chat=""):
        if self.fail_after is not None and len(self.messages) >= self.fail_after:
            raise TelegramError("boom")
        self.messages.append(text)
        self.chat_log = getattr(self, "chat_log", []) + [chat]
        self.sent += 1


@pytest.fixture
def patch_sources(monkeypatch):
    def _patch(batches):
        from monitor import main as m
        monkeypatch.setattr(m, "build_sources", lambda cfg: [ListSource("t", "Test", {"batches": batches})])
    return _patch


def test_run_seeds_then_sends_only_new(tmp_path, patch_sources):
    state = State(str(tmp_path / "s.json"))
    patch_sources([[mk(3), mk(2), mk(1)], [mk(5), mk(4), mk(3), mk(2)]])
    tg = RecordingTelegram()
    run({}, state, tg, None)
    assert len(tg.messages) == 1 and "запомнил 3" in tg.messages[0]   # tylko komunikat o podłączeniu
    tg2 = RecordingTelegram()
    run({}, state, tg2, None)
    titles = [m for m in tg2.messages if "Item" in m]
    assert len(titles) == 2
    assert "Item 4" in titles[0] and "Item 5" in titles[1]            # w kolejności pojawienia się


def test_run_overflow_goes_to_digest(tmp_path, patch_sources):
    state = State(str(tmp_path / "s.json"))
    patch_sources([[mk(0)], [mk(i) for i in range(10, 0, -1)]])
    run({}, state, RecordingTelegram(), None)
    tg = RecordingTelegram()
    run({"settings": {"max_messages_per_run": 3}}, state, tg, None)
    assert len(tg.messages) == 4                                       # 3 pojedyncze + 1 sumaryczna
    assert "Ещё 7" in tg.messages[-1]
    assert all(state.is_seen("t", str(i)) for i in range(1, 11))


def test_run_telegram_failure_keeps_unsent_for_next_time(tmp_path, patch_sources):
    state = State(str(tmp_path / "s.json"))
    patch_sources([[mk(0)], [mk(3), mk(2), mk(1)]])
    run({}, state, RecordingTelegram(), None)
    run({}, state, RecordingTelegram(fail_after=1), None)
    assert state.is_seen("t", "1")          # wysłany
    assert not state.is_seen("t", "2")      # nie wysłany -> spróbujemy ponownie
    assert not state.is_seen("t", "3")


def test_run_failure_notification_and_recovery(tmp_path, patch_sources):
    state = State(str(tmp_path / "s.json"))
    patch_sources([RuntimeError("x"), RuntimeError("x"), RuntimeError("x"), RuntimeError("x"), [mk(1)]])
    msgs = []
    for _ in range(5):
        tg = RecordingTelegram()
        run({"settings": {"notify_after_failures": 3}}, state, tg, None)
        msgs.append(tg.messages)
    assert msgs[0] == [] and msgs[1] == []
    assert len(msgs[2]) == 1 and "не отвечает" in msgs[2][0]
    assert msgs[3] == []                                              # bez powtarzania
    assert any("снова работает" in m for m in msgs[4])


def test_state_roundtrip_and_prune(tmp_path):
    p = tmp_path / "s.json"
    st = State(str(p))
    st.mark_seen("a", "1", "2020-01-01")
    st.mark_seen("a", "2")
    st.save()
    st2 = State(str(p))
    assert st2.is_seen("a", "1") and st2.is_seen("a", "2")
    assert st2.prune(30) == 1
    assert not st2.is_seen("a", "1")
