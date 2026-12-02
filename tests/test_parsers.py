from app.database import SessionLocal
from app.models import CompetitorOffer, PriceHistory, Product, Store
from app.parsers.base import CatalogQuery, Listing
from app.parsers.compday import CompdayParser
from app.parsers.eldorado import EldoradoParser
from app.parsers.selection import choose_listing, listing_fits
from app.services.collection import collect_prices
from app.services.seed import seed_citilink

ELDORADO_PAGE = """
<article data-testid="dti-listing-feed-card-0">
  <img alt="Logitech MX Master 3S Graphite" src="https://mcdn.mvideo.ru/mouse.jpg">
  <a href="/products/50175521">В корзину</a>
  <div data-testid="dti-listing-feed-card-0-price">
    <span>7&#160;599 ₽</span>
    <span class="_priceOld_d5sqq_16">9&#160;990 ₽</span>
  </div>
</article>
<article data-testid="dti-listing-feed-card-1">
  <img alt="Смартфон Apple iPhone 15 Plus 128GB" src="https://mcdn.mvideo.ru/plus.jpg">
  <a href="/products/111">В корзину</a>
  <div data-testid="dti-listing-feed-card-1-price"><span>80&#160;000 ₽</span></div>
</article>
<article data-testid="dti-listing-feed-card-2">
  <img alt="Восстановленный смартфон Apple iPhone 15 128GB Black" src="https://mcdn.mvideo.ru/ref.jpg">
  <a href="/products/222">В корзину</a>
  <div data-testid="dti-listing-feed-card-2-price"><span>40&#160;000 ₽</span></div>
</article>
"""

COMPDAY_PAGE = """
<div class="item active" id="catItem336042">
  <a href="/periferiya-dlya-pk/myshi/336042.htm" class="name">Logitech MX Master 3S Graphite (910-006559)</a>
  <span class="description">беспроводная, 8000 dpi</span>
  <b class="actual price">6 542</b>
</div>
"""

MOUSE = CatalogQuery(
    product_name="Мышь Logitech MX Master 3S Graphite",
    brand="Logitech",
    model="MX Master 3S",
    article="910-006560",
    category="Мыши",
    specifications={"цвет": "Graphite"},
)
IPHONE = CatalogQuery(
    product_name="Смартфон Apple iPhone 15 128GB Black",
    brand="Apple",
    model="iPhone 15 128GB",
    article="APL-IP15-128-BLK",
    category="Смартфоны",
    specifications={"цвет": "Black"},
)


class MapFetcher:
    def __init__(self, pages: dict[str, str]) -> None:
        self.pages = pages
        self.urls: list[str] = []

    def get_text(self, url: str) -> str:
        self.urls.append(url)
        for key, page in self.pages.items():
            if key in url:
                return page
        return "<html><title>поиск</title></html>"

    def close(self) -> None:
        return None


def test_eldorado_parser_reads_public_card():
    listings = EldoradoParser(MapFetcher({"eldorado.ru": ELDORADO_PAGE})).search(MOUSE)
    assert len(listings) == 3
    first = listings[0]
    assert first.product_name == "Logitech MX Master 3S Graphite"
    assert first.article == "50175521"
    assert first.current_price == "7 599 ₽"
    assert first.old_price == "9 990 ₽"
    assert first.availability is True
    assert first.product_url == "https://www.eldorado.ru/products/50175521"
    assert first.store == "Эльдорадо"


def test_compday_parser_reads_public_card():
    listings = CompdayParser(MapFetcher({"compday.ru": COMPDAY_PAGE})).search(MOUSE)
    assert len(listings) == 1
    item = listings[0]
    assert item.article == "910-006559"
    assert item.current_price == "6 542"
    assert item.availability is True
    assert item.product_url == "https://www.compday.ru/periferiya-dlya-pk/myshi/336042.htm"
    assert item.specifications["краткое описание"] == "беспроводная, 8000 dpi"


def test_selection_rejects_version_suffix_and_other_memory():
    superlight = CatalogQuery(
        product_name="Мышь Logitech G Pro X Superlight",
        brand="Logitech",
        model="G Pro X Superlight",
        article="910-005878",
        category="Мыши",
        specifications={},
    )
    keys = CatalogQuery(
        product_name="Клавиатура Logitech MX Keys",
        brand="Logitech",
        model="MX Keys",
        article="920-009294",
        category="Клавиатуры",
        specifications={},
    )
    macbook = CatalogQuery(
        product_name="Ноутбук Apple MacBook Air 13 M3 16/512",
        brand="Apple",
        model="MacBook Air 13 M3",
        article="MRXQ3",
        category="Ноутбуки",
        specifications={"память": "16 ГБ", "накопитель": "512 ГБ"},
    )
    assert listing_fits(superlight, Listing("Logitech G Pro X Superlight 2C Black", "x", "1", "https://example.invalid", "CompDay")) is False
    assert listing_fits(keys, Listing("Logitech MX Keys S Graphite", "x", "1", "https://example.invalid", "CompDay")) is False
    mouse = CatalogQuery(
        product_name="Мышь Logitech MX Master 3S Graphite",
        brand="Logitech",
        model="MX Master 3S",
        article="910-006560",
        category="Мыши",
        specifications={"датчик": "8000 DPI"},
    )
    assert listing_fits(keys, Listing("Клавиатура беспроводная Logitech MX Keys графитовый", "x", "1", "https://example.invalid", "Эльдорадо")) is True
    assert (
        listing_fits(
            mouse,
            Listing("Logitech MX Master 3S Graphite 4000dpi", "x", "1", "https://example.invalid", "Эльдорадо"),
        )
        is False
    )
    assert (
        listing_fits(
            macbook,
            Listing('Apple MacBook Air 13" M3 (2024) 24/512 Starlight', "x", "1", "https://example.invalid", "Эльдорадо"),
        )
        is False
    )


def test_selection_keeps_same_model_and_drops_other_variants():
    listings = EldoradoParser(MapFetcher({"eldorado.ru": ELDORADO_PAGE})).search(MOUSE)
    chosen = choose_listing(MOUSE, listings)
    assert chosen is not None
    assert chosen.article == "50175521"
    plus = listings[1]
    refurbished = listings[2]
    assert listing_fits(IPHONE, plus) is False
    assert listing_fits(IPHONE, refurbished) is False
    assert choose_listing(IPHONE, listings) is None


def test_collection_saves_matching_offer_once(client):
    db = SessionLocal()
    try:
        seed_citilink(db)
        db.commit()
        fetcher = MapFetcher({"eldorado.ru": ELDORADO_PAGE, "compday.ru": COMPDAY_PAGE})
        first = collect_prices(db, sources=["eldorado", "compday"], fetcher=fetcher)
        second = collect_prices(db, sources=["eldorado", "compday"], fetcher=fetcher)
        assert db.query(Product).count() == 14
        eldorado = db.query(CompetitorOffer).join(Store).filter(Store.name == "Эльдорадо").all()
        compday = db.query(CompetitorOffer).join(Store).filter(Store.name == "CompDay").all()
        assert len(eldorado) == 1
        assert len(compday) == 1
        assert eldorado[0].is_demo is False
        assert eldorado[0].product_url.startswith("https://www.eldorado.ru/products/")
        assert float(eldorado[0].current_price) == 7599
        assert float(eldorado[0].old_price) == 9990
        mouse = db.query(Product).filter(Product.article == "910-006560").one()
        assert eldorado[0].product_id == mouse.id
        assert compday[0].product_id == mouse.id
        history = db.query(PriceHistory).filter(PriceHistory.offer_id == eldorado[0].id).count()
        assert history == 1
    finally:
        db.close()

    by_key = {item["key"]: item for item in first["sources"]}
    assert by_key["eldorado"]["products_found"] == 1
    assert by_key["eldorado"]["not_found"]
    assert by_key["compday"]["offers_saved"] == 1
    again = {item["key"]: item for item in second["sources"]}
    assert again["eldorado"]["offers_updated"] == 1
    assert again["eldorado"]["offers"][0]["created_offer"] is False
    assert "APL-IP15-128-BLK" in by_key["eldorado"]["not_found"]


def test_unavailable_source_does_not_invent_offers(client):
    db = SessionLocal()

    class ExplodingFetcher:
        def get_text(self, url: str) -> str:
            raise AssertionError(url)

        def close(self) -> None:
            return None

    try:
        seed_citilink(db)
        db.commit()
        result = collect_prices(db, sources=["wildberries", "ozon"], fetcher=ExplodingFetcher())
        assert db.query(CompetitorOffer).join(Store).filter(Store.name == "Wildberries").count() == 0
        assert db.query(CompetitorOffer).join(Store).filter(Store.name == "Ozon").count() == 0
    finally:
        db.close()
    statuses = {item["key"]: item for item in result["sources"]}
    assert statuses["wildberries"]["status"] == "failed"
    assert statuses["wildberries"]["products_found"] == 0
    assert "403" in statuses["wildberries"]["limitation"]
    assert "challenge" in statuses["ozon"]["limitation"]


def test_collection_endpoint_returns_report(client, monkeypatch):
    monkeypatch.setattr(
        "app.api.routes.run_full_cycle",
        lambda sources=None, trigger="manual", **kwargs: {"collection": {"sources": []}, "matching": None},
    )
    response = client.post("/api/collection/run?sources=eldorado")
    assert response.status_code == 200
    assert response.json() == {"sources": []}
def test_catalog_http_classifies_terminal_statuses_and_bounds_retries(monkeypatch):
    import httpx
    import pytest

    from app.parsers.base import SourceError
    from app.parsers.http import PageFetcher

    urls = {
        "/denied": [403], "/missing": [404], "/busy": [429, 200],
        "/broken": [500, 500, 500], "/empty": [200],
    }
    attempts = []

    def respond(request):
        path = request.url.path
        attempts.append(path)
        if path == "/dns":
            raise httpx.ConnectError("DNS unavailable", request=request)
        if path == "/timeout":
            raise httpx.ReadTimeout("Timeout", request=request)
        status = urls[path].pop(0)
        return httpx.Response(status, headers={"Retry-After": "1"} if status == 429 else {},
                              text="" if path == "/empty" else "catalog")

    sleeps = []
    monkeypatch.setattr("app.parsers.http.time.sleep", sleeps.append)
    fetcher = PageFetcher(delay_seconds=0)
    fetcher._client = httpx.Client(transport=httpx.MockTransport(respond))
    try:
        for path, outcome, count in [("denied", "site_error", 1), ("missing", "not_found", 1),
                                      ("broken", "site_error", 3), ("empty", "parse_error", 1),
                                      ("dns", "site_error", 3), ("timeout", "site_error", 3)]:
            with pytest.raises(SourceError) as failure:
                fetcher.get_text(f"https://example.test/{path}")
            assert failure.value.outcome == outcome
            assert attempts.count(f"/{path}") == count
        assert fetcher.get_text("https://example.test/busy") == "catalog"
        assert attempts.count("/busy") == 2 and sleeps[-1] == 1
    finally:
        fetcher.close()
