"""Tests for product asset upload and SKU URL scraping ingestion."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from app.auth.clerk import AuthenticatedUser
from app.auth.obac import ObacService, resolve_optional_user
from app.core.config import Settings
from app.main import create_app
from app.persistence.database import create_v2_database
from app.services import product_asset_ingestion


TEST_USER = AuthenticatedUser(
    user_id="user_product_tester",
    email="tester@example.com",
    display_name="Product Tester",
)


def _png_bytes(color: tuple[int, int, int] = (48, 120, 210)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (64, 64), color).save(buf, format="PNG")
    return buf.getvalue()


def _test_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    settings = Settings(media_data_dir=tmp_path / "runtime")
    app = create_app(settings)

    def _override_user() -> AuthenticatedUser:
        service = getattr(app.state, "obac_service", None)
        if not isinstance(service, ObacService):
            service = ObacService(create_v2_database(settings.media_data_dir).session_factory)
            app.state.obac_service = service
        service.sync_user(TEST_USER)
        return TEST_USER

    app.dependency_overrides[resolve_optional_user] = _override_user
    return TestClient(app)


def test_parse_product_sku_html_extracts_json_ld_and_og() -> None:
    html = """
    <html>
      <head>
        <title>Aura Glow Serum - LumaLabs</title>
        <meta property="og:image" content="/images/og-front.jpg" />
        <script type="application/ld+json">
          {
            "@context": "https://schema.org",
            "@type": "Product",
            "name": "Aura Glow Vitamin C Serum 30ml",
            "brand": {"@type": "Brand", "name": "LumaLabs"},
            "description": "Lightweight brightening serum with 15% stabilized vitamin C.",
            "image": [
              "https://cdn.example.com/products/aura-front.png",
              "https://cdn.example.com/products/aura-side.png"
            ]
          }
        </script>
      </head>
      <body>
        <img src="/images/detail.jpg" />
        <img src="/images/favicon.ico" />
      </body>
    </html>
    """
    result = product_asset_ingestion.parse_product_sku_html(
        html,
        base_url="https://shop.example.com/sku/aura-serum",
    )
    assert result.brand == "LumaLabs"
    assert result.display_name == "Aura Glow Vitamin C Serum 30ml"
    assert "brightening serum" in result.description
    assert result.front_image_url == "https://cdn.example.com/products/aura-front.png"
    assert "https://shop.example.com/images/og-front.jpg" in result.candidate_image_urls
    assert not any("favicon" in url for url in result.candidate_image_urls)
    assert result.warnings == ()


def test_validate_public_http_url_blocks_loopback_and_private() -> None:
    with pytest.raises(product_asset_ingestion.ProductAssetIngestionError) as exc_info:
        product_asset_ingestion.validate_public_http_url("http://127.0.0.1:8000/secret")
    assert exc_info.value.code == "sku_url_blocked"

    with pytest.raises(product_asset_ingestion.ProductAssetIngestionError) as exc_info2:
        product_asset_ingestion.validate_public_http_url("http://169.254.169.254/latest/meta-data/")
    assert exc_info2.value.code == "sku_url_blocked"


def test_upload_product_asset_endpoint_persists_brand_description_and_front_image(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _test_client(tmp_path, monkeypatch) as client:
        response = client.post(
            "/api/v2/assets/products/upload",
            data={
                "brand": "AeroBrew",
                "display_name": "AeroBrew Pocket Espresso",
                "description": "Portable 15-bar manual espresso maker for travel.",
                "tags": "coffee, portable",
            },
            files={"front_image": ("front.png", _png_bytes(), "image/png")},
        )
        assert response.status_code == 201, response.text
        created = response.json()
        assert created["entity_type"] == "product"
        assert created["library_category"] == "products"
        assert created["display_name"] == "AeroBrew Pocket Espresso"
        assert created["description"] == "Portable 15-bar manual espresso maker for travel."
        assert created["metadata"]["brand"] == "AeroBrew"
        assert created["metadata"]["ingest_mode"] == "upload"
        assert created["preview_member"]["semantic_type"] == "product_main"
        assert created["preview_url"]

        mine = client.get("/api/v2/assets/mine", params={"category": "products"})
        assert mine.status_code == 200
        items = mine.json()["items"]
        assert len(items) == 1
        assert items[0]["entity_id"] == created["entity_id"]
        assert items[0]["metadata"]["brand"] == "AeroBrew"
        assert items[0]["description"] == "Portable 15-bar manual espresso maker for travel."


def test_scrape_and_create_product_asset_from_sku_endpoint(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.api.v2.endpoints.agent_canvas.scrape_product_from_sku_url",
        lambda url: product_asset_ingestion.ProductSkuScrapeResponseV2(
            source_url=url,
            display_name="NovaBuds Pro",
            brand="NovaAudio",
            description="Active noise cancelling earbuds with 36h battery life.",
            front_image_url="https://cdn.example.com/novabuds-front.png",
            candidate_image_urls=(
                "https://cdn.example.com/novabuds-front.png",
                "https://cdn.example.com/novabuds-case.png",
            ),
            warnings=(),
        ),
    )
    monkeypatch.setattr(
        "app.api.v2.endpoints.agent_canvas.download_remote_product_image",
        lambda url: product_asset_ingestion.DownloadedProductImage(
            content=_png_bytes((20, 200, 140)),
            mime_type="image/png",
            filename="novabuds-front.png",
            resolved_url=url,
        ),
    )

    with _test_client(tmp_path, monkeypatch) as client:
        scrape_res = client.post(
            "/api/v2/assets/products/scrape-sku",
            json={"url": "https://shop.example.com/p/novabuds-pro"},
        )
        assert scrape_res.status_code == 200, scrape_res.text
        scraped = scrape_res.json()
        assert scraped["brand"] == "NovaAudio"
        assert scraped["front_image_url"] == "https://cdn.example.com/novabuds-front.png"

        create_res = client.post(
            "/api/v2/assets/products/from-sku",
            json={
                "sku_url": scraped["source_url"],
                "brand": scraped["brand"],
                "display_name": scraped["display_name"],
                "description": scraped["description"],
                "front_image_url": scraped["front_image_url"],
            },
        )
        assert create_res.status_code == 201, create_res.text
        created = create_res.json()
        assert created["metadata"]["brand"] == "NovaAudio"
        assert created["metadata"]["sku_url"] == "https://shop.example.com/p/novabuds-pro"
        assert created["metadata"]["ingest_mode"] == "sku_url"
        assert created["preview_member"]["semantic_type"] == "product_main"
