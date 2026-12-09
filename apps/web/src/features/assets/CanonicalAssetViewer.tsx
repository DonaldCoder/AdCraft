import { useEffect, useRef } from "react";
import { createPortal } from "react-dom";
import { Sparkles } from "lucide-react";

import { ChevronLeftIcon, ChevronRightIcon, CloseIcon } from "../../icons.tsx";
import { localeText, useLocale } from "../../i18n/locale.tsx";
import type { AgentAssetBrowserItem, AgentAssetRelatedEntity } from "../agent-canvas/assets/assetSelection.ts";
import { mediaAssetContentPath } from "../../workflow/mediaPreview.ts";
import { StableMediaPreview } from "../../workflow/StableMediaPreview.tsx";
import "./canonical-asset-viewer.css";

interface CanonicalAssetViewerProps {
  item: AgentAssetBrowserItem;
  hasAssetNavigation: boolean;
  onPreviousAsset: () => void;
  onNextAsset: () => void;
  onSelectRelatedAsset?: (related: AgentAssetRelatedEntity) => void;
  onOpenSpecialistChat?: () => void;
  onClose: () => void;
}

export function CanonicalAssetViewer({
  item,
  hasAssetNavigation,
  onPreviousAsset,
  onNextAsset,
  onSelectRelatedAsset,
  onOpenSpecialistChat,
  onClose,
}: CanonicalAssetViewerProps) {
  const { locale } = useLocale();
  const labels = locale === "zh-CN" ? localeText.zh.assetsPage : localeText.en.assetsPage;
  const relatedEntities = item.relatedEntities ?? [];
  const viewerRef = useRef<HTMLElement | null>(null);
  const closeButtonRef = useRef<HTMLButtonElement | null>(null);
  const source = item.projectAsset
    ? mediaAssetContentPath(item.projectAsset) || item.mediaUrl || item.previewUrl
    : item.mediaUrl ?? item.previewUrl;

  useEffect(() => {
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    const handleKeyboard = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
        return;
      }
      if (hasAssetNavigation && event.key === "ArrowLeft") {
        event.preventDefault();
        onPreviousAsset();
        return;
      }
      if (hasAssetNavigation && event.key === "ArrowRight") {
        event.preventDefault();
        onNextAsset();
        return;
      }
      if (event.key === "Tab") trapFocus(event, viewerRef.current);
    };

    document.addEventListener("keydown", handleKeyboard);
    const focusFrame = requestAnimationFrame(() => closeButtonRef.current?.focus());
    return () => {
      cancelAnimationFrame(focusFrame);
      document.body.style.overflow = previousOverflow;
      document.removeEventListener("keydown", handleKeyboard);
    };
  }, [hasAssetNavigation, onClose, onNextAsset, onPreviousAsset]);

  return createPortal(
    <div className="v2-asset-viewer-backdrop">
      <button className="v2-asset-viewer-dismiss" type="button" aria-label="Dismiss asset viewer" onClick={onClose} />
      <section
        className={`v2-asset-viewer${relatedEntities.length ? " has-related" : ""}`}
        role="dialog"
        aria-modal="true"
        aria-label={item.displayName}
        ref={viewerRef}
      >
        <div className="v2-asset-viewer-top-actions">
          {onOpenSpecialistChat ? (
            <button
              type="button"
              className="v2-asset-viewer-chat-btn"
              onClick={onOpenSpecialistChat}
            >
              <Sparkles size={15} aria-hidden="true" />
              <span>{labels.specialistChat.discussAsset}</span>
            </button>
          ) : null}
          <button className="v2-asset-viewer-close" ref={closeButtonRef} type="button" aria-label="Close asset viewer" title="Close" onClick={onClose}><CloseIcon /></button>
        </div>
        <div className="v2-asset-viewer-stage">
          {source
            ? <StableMediaPreview className="v2-asset-media" src={source} alt={item.displayName} loading="eager" decoding="async" />
            : <span className="v2-asset-viewer-empty">No image is available for this asset.</span>}
          {hasAssetNavigation ? (
            <>
              <button className="v2-asset-viewer-nav is-previous" type="button" aria-label="Previous asset" title="Previous asset" onClick={onPreviousAsset}><ChevronLeftIcon /></button>
              <button className="v2-asset-viewer-nav is-next" type="button" aria-label="Next asset" title="Next asset" onClick={onNextAsset}><ChevronRightIcon /></button>
            </>
          ) : null}
        </div>
        {item.brand || item.description || item.skuUrl ? (
          <div className="v2-asset-viewer-product-meta" aria-label={item.displayName}>
            <div className="v2-asset-viewer-product-meta-header">
              <strong>{item.displayName}</strong>
              {item.brand ? (
                <span className="v2-asset-viewer-product-brand">
                  {labels.productMeta.brand}: {item.brand}
                </span>
              ) : null}
              {item.skuUrl ? (
                <a
                  className="v2-asset-viewer-product-sku"
                  href={item.skuUrl}
                  target="_blank"
                  rel="noreferrer"
                >
                  {labels.productMeta.skuLink}
                </a>
              ) : null}
            </div>
            {item.description ? (
              <p className="v2-asset-viewer-product-description">{item.description}</p>
            ) : null}
          </div>
        ) : null}
        {relatedEntities.length ? (
          <div className="v2-asset-viewer-related" aria-label={labels.relatedAssets}>
            <span className="v2-asset-viewer-related-label">{labels.relatedAssets}</span>
            <div className="v2-asset-viewer-related-list">
              {relatedEntities.map((related) => (
                <button
                  key={related.entityId}
                  type="button"
                  className="v2-asset-viewer-related-chip"
                  onClick={() => onSelectRelatedAsset?.(related)}
                >
                  {related.previewUrl ? (
                    <StableMediaPreview
                      className="v2-asset-viewer-related-thumb"
                      src={related.previewUrl}
                      alt=""
                      loading="lazy"
                      decoding="async"
                    />
                  ) : null}
                  <span className="v2-asset-viewer-related-meta">
                    <strong>{related.displayName}</strong>
                    <small>
                      {labels.categories[related.libraryCategory]} · {labels.relations[related.relationKind]}
                    </small>
                  </span>
                </button>
              ))}
            </div>
          </div>
        ) : null}
      </section>
    </div>,
    document.body,
  );
}

function trapFocus(event: KeyboardEvent, viewer: HTMLElement | null) {
  if (!viewer) return;
  const focusable = [...viewer.querySelectorAll<HTMLElement>("button:not([disabled])")];
  if (!focusable.length) return;
  const currentIndex = focusable.indexOf(document.activeElement as HTMLElement);
  const nextIndex = event.shiftKey
    ? currentIndex <= 0 ? focusable.length - 1 : currentIndex - 1
    : currentIndex === focusable.length - 1 ? 0 : currentIndex + 1;
  event.preventDefault();
  focusable[nextIndex]?.focus();
}
