"""Tests for splitting product and prop asset-library categories while preserving relations."""

from __future__ import annotations

from pathlib import Path

from app.persistence.agent_canvas_repository import AgentCanvasWorkflowRepository
from app.persistence.asset_library_repository import V2AssetLibraryRepository
from app.persistence.database import create_v2_database
from app.persistence.event_repository import EventRepository
from app.persistence.project_repository import ProjectRepository
from app.persistence.schema import upgrade_v2_schema
from app.schemas.v2_asset_library import (
    AssetEntityCreate,
    AssetEntityMemberCreate,
    AssetRecordCreate,
    AssetVersionCreate,
)
from app.services.agent_canvas_assets import AgentCanvasAssetService


def _build_asset_service(
    tmp_path: Path,
) -> tuple[AgentCanvasAssetService, V2AssetLibraryRepository, Path]:
    data_dir = tmp_path / "runtime"
    (data_dir / "v2").mkdir(parents=True, exist_ok=True)
    database = create_v2_database(data_dir)
    upgrade_v2_schema(database)
    assets_repo = V2AssetLibraryRepository(database)
    workflows_repo = AgentCanvasWorkflowRepository(
        database, ProjectRepository(database), EventRepository(database)
    )
    service = AgentCanvasAssetService(
        data_dir,
        assets_repo,
        workflows_repo,
    )
    return service, assets_repo, data_dir


def _seed_image_asset(
    repo: V2AssetLibraryRepository,
    storage_root: Path,
    *,
    asset_id: str,
    version_id: str,
    source_workflow_id: str | None = None,
) -> None:
    rel_key = f"assets/objects/sha256/aa/aa/{asset_id}.png"
    full_path = storage_root / rel_key
    full_path.parent.mkdir(parents=True, exist_ok=True)
    full_path.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    repo.create_asset_version(
        AssetRecordCreate(
            asset_id=asset_id,
            media_type="image",
            source_type="generated",
            display_name=asset_id,
        ),
        AssetVersionCreate(
            version_id=version_id,
            asset_id=asset_id,
            storage_key=rel_key,
            sha256="a" * 64,
            size_bytes=12,
            mime_type="image/png",
            source_workflow_id=source_workflow_id,
        ),
    )


def test_product_and_prop_categories_split_and_preserve_relations(tmp_path: Path) -> None:
    service, repo, media_root = _build_asset_service(tmp_path)

    _seed_image_asset(
        repo,
        media_root,
        asset_id="asset_prod_1",
        version_id="ver_prod_1",
        source_workflow_id="wf_campaign_1",
    )
    _seed_image_asset(
        repo,
        media_root,
        asset_id="asset_prop_1",
        version_id="ver_prop_1",
        source_workflow_id="wf_campaign_1",
    )
    _seed_image_asset(
        repo,
        media_root,
        asset_id="asset_prop_2",
        version_id="ver_prop_2",
        source_workflow_id="wf_other",
    )

    product_entity = service.save_image_to_library(
        "asset_prod_1",
        category="product",
        display_name="Hero Espresso Machine",
        idempotency_key="save-prod-1",
    )
    assert product_entity.entity_type == "product"
    assert product_entity.library_category == "products"

    prop_shared = service.save_image_to_library(
        "asset_prop_1",
        category="prop",
        display_name="Ceramic Pour-Over Cup",
        idempotency_key="save-prop-1",
    )
    assert prop_shared.entity_type == "prop"
    assert prop_shared.library_category == "props"

    # Explicit derived_from relation from product -> prop
    prop_derived = repo.create_entity(
        AssetEntityCreate(
            entity_id="ent_prop_derived",
            scope="user",
            entity_type="prop",
            library_category="props",
            display_name="Espresso Tamper Accessory",
            derived_from_entity_id=product_entity.entity_id,
        ),
        members=(
            AssetEntityMemberCreate(
                member_id="mem_prop_derived",
                asset_id="asset_prop_2",
                version_id="ver_prop_2",
                semantic_type="prop_main",
                is_primary=True,
                is_default_reference=True,
                sort_order=0,
            ),
        ),
    )

    products = service.list_images(scope="my", category="products")
    props = service.list_images(scope="my", category="props")

    assert [item.entity_id for item in products] == [product_entity.entity_id]
    assert {item.entity_id for item in props} == {prop_shared.entity_id, prop_derived.entity_id}

    product_relations = {
        (rel.entity_id, rel.library_category, rel.relation_kind)
        for rel in products[0].related_entities
    }
    assert (prop_derived.entity_id, "props", "derived_child") in product_relations
    assert (prop_shared.entity_id, "props", "shared_workflow") in product_relations

    props_by_id = {item.entity_id: item for item in props}
    assert props_by_id[prop_derived.entity_id].derived_from_entity_id == product_entity.entity_id
    assert {
        (rel.entity_id, rel.library_category, rel.relation_kind)
        for rel in props_by_id[prop_derived.entity_id].related_entities
    } == {(product_entity.entity_id, "products", "derived_from")}
    assert {
        (rel.entity_id, rel.library_category, rel.relation_kind)
        for rel in props_by_id[prop_shared.entity_id].related_entities
    } == {(product_entity.entity_id, "products", "shared_workflow")}
