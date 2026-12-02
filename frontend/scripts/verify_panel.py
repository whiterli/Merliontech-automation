"""Проверяет основные страницы BI на запущенных frontend и API с материалами кейса."""

import argparse
import json
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:5173")
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--chromium", default=None)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    if args.screenshots:
        args.screenshots.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as playwright, playwright.chromium.launch(executable_path=args.chromium) as browser:
        page = browser.new_page(viewport={"width": 1440, "height": 1080})
        page.set_default_timeout(12000)
        errors: list[str] = []
        requests: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("request", lambda request: requests.append(request.url) if "/api/" in request.url else None)

        def navigate(section: str, heading: str) -> None:
            page.goto(f"{args.url}/#/{section}")
            expect(page.get_by_role("heading", name=heading, exact=True, level=1)).to_be_visible()

        def screenshot(name: str) -> None:
            if args.screenshots:
                page.screenshot(path=args.screenshots / f"{name}.png")

        navigate("collection", "Сбор данных")
        page.get_by_label("Источники для запуска").select_option("demo")
        with page.expect_response(lambda response: "/api/collection/run" in response.url, timeout=30000) as event:
            page.get_by_role("button", name="Запустить сбор").click()
        result = event.value.json()["sources"]
        assert len(result) == 5 and all(row["status"] == "success" and row["is_demo"] for row in result), result
        assert sum(row["offers_saved"] for row in result) == 14
        expect(page.get_by_role("heading", name="Результат последнего запуска")).to_be_visible()
        screenshot("collection")

        navigate("home", "Обзор рынка")
        expect(page.get_by_role("img", name="Динамика средней цены")).to_be_visible()
        overview = page.request.get(f"{args.api}/api/overview").json()
        assert overview["products_tracked"] >= 14 and overview["offers_total"] >= 14
        expect(page.locator(".metric").filter(has_text="Товары под наблюдением")).to_contain_text(str(overview["products_tracked"]))
        expect(page.locator(".metric").filter(has_text="Предложения магазинов")).to_contain_text(str(overview["offers_total"]))
        screenshot("overview")

        navigate("catalog", "Каталог товаров")
        page.get_by_label("Бренд", exact=True).select_option("Toshiba")
        expect(page.get_by_role("row")).to_have_count(2)
        link = page.get_by_role("link", name="Toshiba", exact=False).first
        product_name = link.inner_text()
        link.click()
        expect(page.get_by_role("heading", name=product_name, exact=True)).to_be_visible()
        expect(page.get_by_text("Демо", exact=True).first).to_be_visible()
        screenshot("product")

        page.get_by_role("link", name="Сравнить цены").click()
        expect(page.get_by_role("heading", name="Сравнение цен", exact=True)).to_be_visible()
        page.get_by_label("Сортировка", exact=True).select_option("desc")
        product_id = page.url.rsplit("/", 1)[-1]
        navigate(f"history/{product_id}", "История цен")
        expect(page.locator(".recharts-surface").first).to_be_visible()
        assert any(url.endswith(f"/api/products/{product_id}/history") for url in requests)

        navigate("promotions", "Акции и скидки")
        page.get_by_label("Размер скидки").select_option("10")
        navigate("stores", "Магазины")
        expect(page.get_by_role("heading", name="BYTEHARBOR", exact=True)).to_be_visible()
        assert not any("/api/dashboard/" in url for url in requests), requests

        # Check the data error is visible and the retry restores the dashboard.
        page.route("**/api/market-feed", lambda route: route.abort())
        page.reload()
        expect(page.get_by_text("Проверьте, что FastAPI запущен", exact=False)).to_be_visible()
        page.unroute("**/api/market-feed")
        page.get_by_role("button", name="Повторить загрузку", exact=True).click()
        expect(page.get_by_role("heading", name="Магазины", exact=True)).to_be_visible()

        page.set_viewport_size({"width": 390, "height": 844})
        page.get_by_role("button", name="Открыть меню").click()
        page.get_by_role("navigation").get_by_role("link", name="Главная").click()
        expect(page.get_by_role("heading", name="Обзор рынка", exact=True)).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        screenshot("mobile")
        assert not errors, errors
        print(json.dumps({"products": overview["products_tracked"], "offers": overview["offers_total"],
                          "case_mappings": 14, "sections": 8, "browser_errors": errors}, ensure_ascii=False))


if __name__ == "__main__":
    main()
