import { Plus, Sparkles } from "lucide-react";
import { CatalogToolbar, CatalogFilterButton, CatalogSearch } from "../components/CatalogToolbar";
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";

import { PageHeader } from "../components/Layout.tsx";
import { AssetContactSheet } from "../features/assets/AssetContactSheet.tsx";
import { AssetSpecialistChatDrawer } from "../features/assets/AssetSpecialistChatDrawer.tsx";
import { ProductAssetIngestModal } from "../features/assets/ProductAssetIngestModal.tsx";
import { RecommendedCharacterGrid } from "../features/assets/RecommendedCharacterGrid.tsx";
import { RecommendedSceneHologram } from "../features/assets/RecommendedSceneHologram.tsx";
import { useAgentCanvasAssets } from "../features/agent-canvas/assets/useAgentCanvasAssets.ts";
import type { AgentAssetBrowserItem, AgentAssetRelatedEntity } from "../features/agent-canvas/assets/assetSelection.ts";
import type {
  AssetSpecialistChatContextV2,
  AssetSpecialistChatMessageV2,
  AssetSpecialistRoleV2,
  V2AssetLibraryCategory,
} from "../types-v2.ts";
import "./assets.css";
import { useLocale, localeText } from "../i18n/locale.tsx";

type AssetPageScope = "my" | "recommended";

function specialistRoleForCategory(category: V2AssetLibraryCategory): AssetSpecialistRoleV2 | null {
  if (category === "characters") return "character";
  if (category === "scenes") return "scene";
  if (category === "props") return "prop";
  return null;
}

function toAssetChatContext(asset: AgentAssetBrowserItem): AssetSpecialistChatContextV2 {
  return {
    entity_id: asset.identity.entityId,
    display_name: asset.displayName,
    entity_type: asset.entityType ?? null,
    library_category: asset.libraryCategory ?? null,
    tags: asset.tags,
    related_names: (asset.relatedEntities ?? []).map((item) => item.displayName),
  };
}

const CanonicalAssetViewer = lazy(() => import("../features/assets/CanonicalAssetViewer.tsx").then((module) => ({
  default: module.CanonicalAssetViewer,
})));

const ASSET_CATEGORIES: Array<{ id: V2AssetLibraryCategory; label: string }> = [
  { id: "characters", label: "Characters" },
  { id: "scenes", label: "Scenes" },
  { id: "products", label: "Products" },
  { id: "props", label: "Props" },
];

export function AssetsPage() {
  const { locale } = useLocale();
  const labels = locale === "zh-CN" ? localeText.zh.assetsPage : localeText.en.assetsPage;
  const [scope, setScope] = useState<AssetPageScope>("my");
  const [category, setCategory] = useState<V2AssetLibraryCategory>("characters");
  const [search, setSearch] = useState("");
  const [selectedAssetId, setSelectedAssetId] = useState<string | null>(null);
  const [pendingRelatedAsset, setPendingRelatedAsset] = useState<{
    entityId: string;
    category: V2AssetLibraryCategory;
  } | null>(null);
  const [activeChatRole, setActiveChatRole] = useState<AssetSpecialistRoleV2 | null>(null);
  const [productIngestOpen, setProductIngestOpen] = useState(false);
  const [chatAssetContext, setChatAssetContext] = useState<AssetSpecialistChatContextV2 | null>(null);
  const [chatHistoryByRole, setChatHistoryByRole] = useState<
    Record<AssetSpecialistRoleV2, AssetSpecialistChatMessageV2[]>
  >({
    character: [],
    scene: [],
    prop: [],
  });
  const assetLibraryRef = useRef<HTMLElement | null>(null);
  const selectedCardRef = useRef<HTMLButtonElement | null>(null);
  const assetCardRefsRef = useRef(new Map<string, HTMLButtonElement>());
  const library = useAgentCanvasAssets({ scope, category, mediaType: "image", search });
  const displayedAssets = useMemo(
    () => library.loading ? [] : library.items,
    [library.items, library.loading],
  );
  const showRecommendedCharacterGrid = scope === "recommended" && category === "characters";
  const showRecommendedSceneHologram = scope === "recommended" && category === "scenes";
  const selectedAsset = useMemo(
    () => displayedAssets.find((asset) => asset.id === selectedAssetId) ?? null,
    [displayedAssets, selectedAssetId],
  );

  const restoreViewerFocus = useCallback(() => {
    if (selectedCardRef.current?.isConnected) {
      selectedCardRef.current.focus();
      return;
    }
    assetLibraryRef.current?.querySelector<HTMLButtonElement>('.v2-asset-library-tabs button[aria-selected="true"]')?.focus();
  }, []);

  const closePreview = useCallback(({ restoreFocus = true }: { restoreFocus?: boolean } = {}) => {
    if (restoreFocus) restoreViewerFocus();
    setSelectedAssetId(null);
  }, [restoreViewerFocus]);

  const navigateSelectedAsset = useCallback((direction: -1 | 1) => {
    if (!selectedAssetId || displayedAssets.length < 2) return;
    const currentIndex = displayedAssets.findIndex((asset) => asset.id === selectedAssetId);
    if (currentIndex < 0) return;
    const nextIndex = (currentIndex + direction + displayedAssets.length) % displayedAssets.length;
    const nextAsset = displayedAssets[nextIndex];
    if (!nextAsset) return;
    selectedCardRef.current = assetCardRefsRef.current.get(nextAsset.id) ?? null;
    setSelectedAssetId(nextAsset.id);
  }, [displayedAssets, selectedAssetId]);

  useEffect(() => {
    if (library.loading || !pendingRelatedAsset || category !== pendingRelatedAsset.category) return;
    const match = displayedAssets.find((asset) => asset.identity.entityId === pendingRelatedAsset.entityId);
    if (!match) return;
    selectedCardRef.current = assetCardRefsRef.current.get(match.id) ?? null;
    setSelectedAssetId(match.id);
    setPendingRelatedAsset(null);
  }, [category, displayedAssets, library.loading, pendingRelatedAsset]);

  useEffect(() => {
    if (library.loading || pendingRelatedAsset || !selectedAssetId || selectedAsset) return;
    closePreview({ restoreFocus: false });
  }, [closePreview, library.loading, pendingRelatedAsset, selectedAsset, selectedAssetId]);

  function selectAsset(asset: AgentAssetBrowserItem, trigger: HTMLButtonElement) {
    selectedCardRef.current = trigger;
    setPendingRelatedAsset(null);
    setSelectedAssetId(asset.id);
  }

  function openRelatedAsset(related: AgentAssetRelatedEntity) {
    const directMatch = displayedAssets.find((asset) => asset.identity.entityId === related.entityId);
    if (directMatch && related.libraryCategory === category) {
      selectedCardRef.current = assetCardRefsRef.current.get(directMatch.id) ?? null;
      setSelectedAssetId(directMatch.id);
      return;
    }
    setSearch("");
    setSelectedAssetId(null);
    setPendingRelatedAsset({ entityId: related.entityId, category: related.libraryCategory });
    setCategory(related.libraryCategory);
  }

  function changeScope(nextScope: AssetPageScope) {
    if (nextScope === scope) return;
    setPendingRelatedAsset(null);
    closePreview({ restoreFocus: false });
    setScope(nextScope);
  }

  const activeCategorySpecialistRole = specialistRoleForCategory(category);

  const updateRoleMessages = useCallback((
    role: AssetSpecialistRoleV2,
    updater: (prev: AssetSpecialistChatMessageV2[]) => AssetSpecialistChatMessageV2[],
  ) => {
    setChatHistoryByRole((prev) => ({
      ...prev,
      [role]: updater(prev[role]),
    }));
  }, []);

  function openCategorySpecialistChat(role: AssetSpecialistRoleV2, asset?: AgentAssetBrowserItem) {
    if (asset) {
      closePreview({ restoreFocus: false });
      setChatAssetContext(toAssetChatContext(asset));
    } else {
      setChatAssetContext(null);
    }
    setActiveChatRole(role);
  }

  function changeCategory(nextCategory: V2AssetLibraryCategory) {
    if (nextCategory === category) return;
    setPendingRelatedAsset(null);
    closePreview({ restoreFocus: false });
    setCategory(nextCategory);
  }

  return (
    <section ref={assetLibraryRef} className="v2-asset-library-page">
      <PageHeader title={labels.title} editorial />
      <CatalogToolbar className="asset-catalog-toolbar">
        <div className="v2-asset-library-tabs toolbar-row" role="tablist" aria-label={labels.scope}>
          <CatalogFilterButton active={scope === "my"} type="button" role="tab" aria-selected={scope === "my"} onClick={() => changeScope("my")}>{labels.my}</CatalogFilterButton>
          <CatalogFilterButton active={scope === "recommended"} type="button" role="tab" aria-selected={scope === "recommended"} onClick={() => changeScope("recommended")}>{labels.recommended}</CatalogFilterButton>
        </div>
        <div className="catalog-toolbar-actions">
          <CatalogSearch aria-label={labels.search} value={search} placeholder={labels.search} onChange={(event) => setSearch(event.currentTarget.value)} />
        </div>
      </CatalogToolbar>
      <div className="v2-asset-library-category-bar">
        <div className="v2-asset-library-categories toolbar-row" role="tablist" aria-label={labels.category}>
          {ASSET_CATEGORIES.map((item) => (
            <CatalogFilterButton key={item.id} active={category === item.id} type="button" role="tab" aria-selected={category === item.id} onClick={() => changeCategory(item.id)}>{labels.categories[item.id]}</CatalogFilterButton>
          ))}
        </div>
        {activeCategorySpecialistRole ? (
          <button
            type="button"
            className="v2-asset-specialist-chat-trigger"
            onClick={() => openCategorySpecialistChat(activeCategorySpecialistRole)}
          >
            <Sparkles size={15} aria-hidden="true" />
            <span>{labels.specialistChat.openButton[activeCategorySpecialistRole]}</span>
          </button>
        ) : category === "products" ? (
          <button
            type="button"
            className="v2-asset-specialist-chat-trigger"
            onClick={() => setProductIngestOpen(true)}
          >
            <Plus size={15} aria-hidden="true" />
            <span>{labels.productIngest.openButton}</span>
          </button>
        ) : null}
      </div>
      <div className="v2-asset-library-layout">
        <div>
          {showRecommendedCharacterGrid ? (
            <RecommendedCharacterGrid
              assets={displayedAssets}
              selectedAssetId={selectedAssetId}
              loading={library.loading}
              error={library.error}
              buttonRef={(assetId, button) => {
                if (button) assetCardRefsRef.current.set(assetId, button);
                else assetCardRefsRef.current.delete(assetId);
              }}
              onSelect={selectAsset}
            />
          ) : (
            <>
              {library.error ? <p className="asset-library-status is-error">{library.error}</p> : null}
              {library.loading ? <p className="asset-library-status">{labels.loading}</p> : null}
              {!library.loading && !library.error && !displayedAssets.length ? <p className="asset-library-empty">{labels.empty}</p> : null}
              {showRecommendedSceneHologram ? (
                <RecommendedSceneHologram
                  assets={displayedAssets}
                  buttonRef={(assetId, button) => {
                    if (button) assetCardRefsRef.current.set(assetId, button);
                    else assetCardRefsRef.current.delete(assetId);
                  }}
                  onOpen={selectAsset}
                  viewerOpen={Boolean(selectedAsset)}
                />
              ) : (
                <AssetContactSheet
                  assets={displayedAssets}
                  selectedAssetId={selectedAssetId}
                  buttonRef={(assetId, button) => {
                    if (button) assetCardRefsRef.current.set(assetId, button);
                    else assetCardRefsRef.current.delete(assetId);
                  }}
                  onSelect={selectAsset}
                />
              )}
            </>
          )}
        </div>
      </div>
      {selectedAsset ? (
        <Suspense fallback={null}>
          <CanonicalAssetViewer
            item={selectedAsset}
            hasAssetNavigation={displayedAssets.length > 1}
            onPreviousAsset={() => navigateSelectedAsset(-1)}
            onNextAsset={() => navigateSelectedAsset(1)}
            onSelectRelatedAsset={openRelatedAsset}
            onOpenSpecialistChat={
              activeCategorySpecialistRole
                ? () => openCategorySpecialistChat(activeCategorySpecialistRole, selectedAsset)
                : undefined
            }
            onClose={closePreview}
          />
        </Suspense>
      ) : null}
      {activeChatRole ? (
        <AssetSpecialistChatDrawer
          role={activeChatRole}
          messages={chatHistoryByRole[activeChatRole]}
          assetContext={chatAssetContext}
          onUpdateMessages={updateRoleMessages}
          onClearAssetContext={() => setChatAssetContext(null)}
          onClose={() => setActiveChatRole(null)}
        />
      ) : null}
      <ProductAssetIngestModal
        open={productIngestOpen}
        onClose={() => setProductIngestOpen(false)}
        onCreated={() => {
          if (scope !== "my") {
            setScope("my");
          } else {
            void library.retry();
          }
        }}
      />
    </section>
  );
}
