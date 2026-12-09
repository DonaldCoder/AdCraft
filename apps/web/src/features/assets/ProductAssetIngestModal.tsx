import { Link2, Loader2, Upload, X } from "lucide-react";
import { type ChangeEvent, type FormEvent, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { agentCanvasApi } from "../../api/agentCanvasApi.ts";
import { localeText, useLocale } from "../../i18n/locale.tsx";
import "./product-asset-ingest-modal.css";

type IngestMode = "upload" | "sku";

interface ProductAssetIngestModalProps {
  open: boolean;
  onClose: () => void;
  onCreated: () => void;
}

export function ProductAssetIngestModal({
  open,
  onClose,
  onCreated,
}: ProductAssetIngestModalProps) {
  const { locale } = useLocale();
  const copy = (locale === "zh-CN" ? localeText.zh.assetsPage : localeText.en.assetsPage).productIngest;
  const [mode, setMode] = useState<IngestMode>("upload");
  const [skuUrl, setSkuUrl] = useState("");
  const [brand, setBrand] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [description, setDescription] = useState("");
  const [localFile, setLocalFile] = useState<File | null>(null);
  const [localPreviewUrl, setLocalPreviewUrl] = useState<string | null>(null);
  const [selectedRemoteImageUrl, setSelectedRemoteImageUrl] = useState<string | null>(null);
  const [candidateImageUrls, setCandidateImageUrls] = useState<string[]>([]);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [fetchingSku, setFetchingSku] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!localFile) {
      setLocalPreviewUrl(null);
      return undefined;
    }
    const objectUrl = URL.createObjectURL(localFile);
    setLocalPreviewUrl(objectUrl);
    return () => {
      URL.revokeObjectURL(objectUrl);
    };
  }, [localFile]);

  useEffect(() => {
    if (!open) return undefined;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !submitting) {
        event.preventDefault();
        onClose();
      }
    };
    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, [onClose, open, submitting]);

  if (!open) return null;

  const activeFrontPreviewUrl = localPreviewUrl ?? (mode === "sku" ? selectedRemoteImageUrl : null);

  function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0] ?? null;
    if (!file) return;
    setLocalFile(file);
    setError(null);
  }

  async function handleFetchSku() {
    const trimmed = skuUrl.trim();
    if (!trimmed) {
      setError(copy.missingSkuUrl);
      return;
    }
    setFetchingSku(true);
    setError(null);
    setWarnings([]);
    try {
      const result = await agentCanvasApi.scrapeProductSku({ url: trimmed });
      setSkuUrl(result.source_url || trimmed);
      if (result.brand) setBrand(result.brand);
      if (result.display_name) setDisplayName(result.display_name);
      if (result.description) setDescription(result.description);
      setCandidateImageUrls(result.candidate_image_urls ?? []);
      setSelectedRemoteImageUrl(result.front_image_url ?? result.candidate_image_urls?.[0] ?? null);
      setLocalFile(null);
      setWarnings(result.warnings ?? []);
    } catch (fetchError) {
      setError(fetchError instanceof Error ? fetchError.message : "Failed to fetch SKU info.");
    } finally {
      setFetchingSku(false);
    }
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const cleanBrand = brand.trim();
    const cleanDescription = description.trim();
    const cleanName = displayName.trim();

    if (!cleanBrand) {
      setError(copy.missingBrand);
      return;
    }
    if (!cleanDescription) {
      setError(copy.missingDescription);
      return;
    }

    const useLocalUpload = mode === "upload" || localFile !== null;
    if (useLocalUpload) {
      if (!localFile) {
        setError(copy.missingFrontImage);
        return;
      }
    } else if (!selectedRemoteImageUrl) {
      setError(copy.missingFrontImage);
      return;
    }

    setSubmitting(true);
    setError(null);
    try {
      if (useLocalUpload && localFile) {
        const formData = new FormData();
        formData.append("front_image", localFile);
        formData.append("brand", cleanBrand);
        formData.append("description", cleanDescription);
        if (cleanName) formData.append("display_name", cleanName);
        await agentCanvasApi.uploadProductAsset(formData);
      } else if (selectedRemoteImageUrl) {
        await agentCanvasApi.createProductAssetFromSku({
          sku_url: skuUrl.trim(),
          brand: cleanBrand,
          description: cleanDescription,
          display_name: cleanName || null,
          front_image_url: selectedRemoteImageUrl,
        });
      }
      setSkuUrl("");
      setBrand("");
      setDisplayName("");
      setDescription("");
      setLocalFile(null);
      setSelectedRemoteImageUrl(null);
      setCandidateImageUrls([]);
      setWarnings([]);
      onCreated();
      onClose();
    } catch (submitError) {
      setError(submitError instanceof Error ? submitError.message : "Failed to save product asset.");
    } finally {
      setSubmitting(false);
    }
  }

  return createPortal(
    <div className="v2-product-ingest-backdrop" role="presentation">
      <button
        type="button"
        className="v2-product-ingest-dismiss"
        aria-label={copy.close}
        onClick={() => {
          if (!submitting) onClose();
        }}
      />
      <section
        className="v2-product-ingest-modal"
        role="dialog"
        aria-modal="true"
        aria-label={copy.title}
      >
        <header className="v2-product-ingest-header">
          <div>
            <h2>{copy.title}</h2>
            <p>{copy.subtitle}</p>
          </div>
          <button
            type="button"
            className="v2-product-ingest-close"
            aria-label={copy.close}
            disabled={submitting}
            onClick={onClose}
          >
            <X size={18} aria-hidden="true" />
          </button>
        </header>

        <div className="v2-product-ingest-tabs" role="tablist" aria-label={copy.title}>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "upload"}
            className={`v2-product-ingest-tab${mode === "upload" ? " is-active" : ""}`}
            onClick={() => {
              setMode("upload");
              setError(null);
            }}
          >
            <Upload size={15} aria-hidden="true" />
            <span>{copy.tabUpload}</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "sku"}
            className={`v2-product-ingest-tab${mode === "sku" ? " is-active" : ""}`}
            onClick={() => {
              setMode("sku");
              setError(null);
            }}
          >
            <Link2 size={15} aria-hidden="true" />
            <span>{copy.tabSku}</span>
          </button>
        </div>

        <form className="v2-product-ingest-form" onSubmit={(event) => void handleSubmit(event)}>
          {mode === "sku" ? (
            <div className="v2-product-ingest-field">
              <label htmlFor="product-sku-url">{copy.skuUrlLabel}</label>
              <div className="v2-product-ingest-sku-row">
                <input
                  id="product-sku-url"
                  type="url"
                  value={skuUrl}
                  placeholder={copy.skuUrlPlaceholder}
                  onChange={(event) => setSkuUrl(event.currentTarget.value)}
                />
                <button
                  type="button"
                  className="v2-product-ingest-fetch-btn"
                  disabled={fetchingSku || !skuUrl.trim()}
                  onClick={() => void handleFetchSku()}
                >
                  {fetchingSku ? (
                    <>
                      <Loader2 size={14} className="is-spinning" aria-hidden="true" />
                      <span>{copy.fetchingSku}</span>
                    </>
                  ) : (
                    <span>{copy.fetchSku}</span>
                  )}
                </button>
              </div>
              {warnings.length > 0 ? (
                <ul className="v2-product-ingest-warnings">
                  {warnings.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              ) : null}
            </div>
          ) : null}

          <div className="v2-product-ingest-grid">
            <div className="v2-product-ingest-field">
              <label htmlFor="product-brand">
                {copy.brandLabel} <span className="is-required">*</span>
              </label>
              <input
                id="product-brand"
                type="text"
                value={brand}
                placeholder={copy.brandPlaceholder}
                onChange={(event) => setBrand(event.currentTarget.value)}
              />
            </div>
            <div className="v2-product-ingest-field">
              <label htmlFor="product-display-name">{copy.nameLabel}</label>
              <input
                id="product-display-name"
                type="text"
                value={displayName}
                placeholder={copy.namePlaceholder}
                onChange={(event) => setDisplayName(event.currentTarget.value)}
              />
            </div>
          </div>

          <div className="v2-product-ingest-field">
            <label htmlFor="product-description">
              {copy.descriptionLabel} <span className="is-required">*</span>
            </label>
            <textarea
              id="product-description"
              rows={3}
              value={description}
              placeholder={copy.descriptionPlaceholder}
              onChange={(event) => setDescription(event.currentTarget.value)}
            />
          </div>

          <div className="v2-product-ingest-field">
            <label htmlFor="product-front-image">
              {copy.frontImageLabel} <span className="is-required">*</span>
            </label>

            {mode === "sku" && candidateImageUrls.length > 0 ? (
              <div className="v2-product-ingest-candidates">
                <span className="v2-product-ingest-hint">{copy.candidateImagesLabel}</span>
                <div className="v2-product-ingest-candidate-grid">
                  {candidateImageUrls.map((url) => {
                    const isSelected = !localFile && selectedRemoteImageUrl === url;
                    return (
                      <button
                        key={url}
                        type="button"
                        className={`v2-product-ingest-candidate${isSelected ? " is-selected" : ""}`}
                        onClick={() => {
                          setLocalFile(null);
                          setSelectedRemoteImageUrl(url);
                        }}
                      >
                        <img src={url} alt="" loading="lazy" />
                      </button>
                    );
                  })}
                </div>
              </div>
            ) : null}

            <div className="v2-product-ingest-upload-box">
              <input
                ref={fileInputRef}
                id="product-front-image"
                type="file"
                accept="image/png,image/jpeg,image/webp,image/gif"
                className="v2-product-ingest-file-input"
                onChange={handleFileChange}
              />
              {activeFrontPreviewUrl ? (
                <div className="v2-product-ingest-preview-row">
                  <img
                    className="v2-product-ingest-preview-img"
                    src={activeFrontPreviewUrl}
                    alt={displayName || brand || copy.frontImageLabel}
                  />
                  <div className="v2-product-ingest-preview-actions">
                    <span className="v2-product-ingest-hint">
                      {localFile ? localFile.name : copy.customImageFallback}
                    </span>
                    <button
                      type="button"
                      className="v2-product-ingest-secondary-btn"
                      onClick={() => fileInputRef.current?.click()}
                    >
                      <Upload size={14} aria-hidden="true" />
                      <span>{copy.replaceImage}</span>
                    </button>
                  </div>
                </div>
              ) : (
                <button
                  type="button"
                  className="v2-product-ingest-dropzone"
                  onClick={() => fileInputRef.current?.click()}
                >
                  <Upload size={18} aria-hidden="true" />
                  <span>{copy.chooseImage}</span>
                  <small>{copy.frontImageHint}</small>
                </button>
              )}
            </div>
          </div>

          {error ? (
            <p className="v2-product-ingest-error" role="alert">
              {error}
            </p>
          ) : null}

          <footer className="v2-product-ingest-footer">
            <button
              type="button"
              className="v2-product-ingest-secondary-btn"
              disabled={submitting}
              onClick={onClose}
            >
              {copy.cancel}
            </button>
            <button
              type="submit"
              className="v2-product-ingest-primary-btn"
              disabled={submitting}
            >
              {submitting ? (
                <>
                  <Loader2 size={15} className="is-spinning" aria-hidden="true" />
                  <span>{copy.saving}</span>
                </>
              ) : (
                <span>{copy.save}</span>
              )}
            </button>
          </footer>
        </form>
      </section>
    </div>,
    document.body,
  );
}
