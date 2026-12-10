import { NodeWorkbenchFeedback } from "./NodeWorkbenchFeedback.tsx";
import { Link } from "react-router-dom";

import type { NodeWorkbenchDraft } from "./useNodeWorkbenchDraft.ts";
import type { CanvasNodeErrorV2 } from "../../../types-v2.ts";
import { useTranslation } from "../../../i18n/useTranslation.ts";
import { referenceImageRejection, REFERENCE_IMAGE_REJECTION_MESSAGE } from "./referenceImageRejection.ts";

function executionErrorMessage(message: string): string {
  if (referenceImageRejection(message)) return REFERENCE_IMAGE_REJECTION_MESSAGE;
  const detail = message.split(/\r?\npayload=/, 1)[0] ?? "";
  if (/\bSetLimitExceeded\b/i.test(detail)) {
    return "The model's usage limit was reached (SetLimitExceeded). Check its usage limit and Safe Experience Mode in the Ark console before running again.";
  }
  const hint = detail.match(/^user_action=(.+)$/m)?.[1]?.trim();
  if (hint) return hint.length > 320 ? `${hint.slice(0, 319)}…` : hint;
  if (/media_api_failed:|\b(?:endpoint|response_body|payload)=/.test(message)) {
    const cleaned = detail.trim();
    return cleaned.length > 480 ? `${cleaned.slice(0, 479)}…` : (cleaned || "Generation failed. Check the provider settings before running this node again.");
  }
  const trimmed = message.trim();
  if (trimmed.length > 480) return `${trimmed.slice(0, 479)}…`;
  return trimmed || "Generation failed.";
}

function isCuratedNotice(message: string): boolean {
  return message === REFERENCE_IMAGE_REJECTION_MESSAGE || /\bSetLimitExceeded\b/i.test(message);
}

function executionErrorMeta(executionError?: CanvasNodeErrorV2 | null, message?: string | null): string | null {
  if (!executionError || (message && isCuratedNotice(message))) return null;
  const parts: string[] = [];
  if (executionError.code) parts.push(`code: ${executionError.code}`);
  if (executionError.field_path) parts.push(`field: ${executionError.field_path}`);
  if (executionError.violation_category) parts.push(`category: ${executionError.violation_category}`);
  if (executionError.retryable) parts.push("retryable");
  return parts.length ? parts.join(" · ") : null;
}

export function NodeWorkbenchError({ draft, executionError }: {
  draft: NodeWorkbenchDraft;
  executionError?: CanvasNodeErrorV2 | null;
}) {
  const t = useTranslation("en-US");
  if (draft.promptSaveStatus === "conflict") {
    return (
      <NodeWorkbenchFeedback>
        <div className="agent-node-workbench__error" role="alert">
          <span>{t("This prompt was changed elsewhere. Review the latest workflow before continuing.")}</span>
          <button
            type="button"
            disabled={draft.pending}
            onClick={() => void draft.retryPromptSave()}
          >
            {t("Retry local prompt")}
          </button>
          <button
            type="button"
            disabled={draft.pending}
            onClick={() => {
              draft.discardPromptChanges();
              void draft.refreshWorkflow?.();
            }}
          >
            {t("Discard local prompt")}
          </button>
        </div>
      </NodeWorkbenchFeedback>
    );
  }
  const message = draft.error ?? (executionError ? executionErrorMessage(executionError.message) : null);
  if (!message) {
    return draft.promptSaveStatus === "saved" && draft.prompt.trim()
      ? <p className="agent-node-workbench__prompt-saved" role="status">{t("Prompt ready · direct-ready")}</p>
      : null;
  }
  const action = draft.error ? draft.errorAction : null;
  const errorMeta = draft.error ? null : executionErrorMeta(executionError, message);
  return (
    <NodeWorkbenchFeedback>
      <div className="agent-node-workbench__error" role="alert">
        <span>{message === REFERENCE_IMAGE_REJECTION_MESSAGE ? t(REFERENCE_IMAGE_REJECTION_MESSAGE) : message}</span>
        {errorMeta ? (
          <div style={{ fontSize: "11px", opacity: 0.8, marginTop: "4px", fontFamily: "monospace" }}>
            {errorMeta}
          </div>
        ) : null}
        {action === "open_api_space" ? <Link to="/api-space">{t("Configure provider")}</Link> : null}
        {action === "sync_models" ? <Link to="/api-space">{t("Sync models")}</Link> : null}
        {action === "choose_model" ? <span> {t("Choose a compatible model below.")}</span> : null}
      </div>
    </NodeWorkbenchFeedback>
  );
}
