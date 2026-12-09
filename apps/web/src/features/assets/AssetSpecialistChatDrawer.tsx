import { useEffect, useRef, useState, type FormEvent } from "react";
import { Sparkles, Trash2, X } from "lucide-react";

import { agentCanvasApi, isV2ApiError } from "../../api/agentCanvasApi.ts";
import { localeText, useLocale } from "../../i18n/locale.tsx";
import type {
  AssetSpecialistChatContextV2,
  AssetSpecialistChatMessageV2,
  AssetSpecialistRoleV2,
} from "../../types-v2.ts";
import "./asset-specialist-chat-drawer.css";

interface AssetSpecialistChatDrawerProps {
  role: AssetSpecialistRoleV2;
  messages: AssetSpecialistChatMessageV2[];
  assetContext: AssetSpecialistChatContextV2 | null;
  onUpdateMessages: (
    role: AssetSpecialistRoleV2,
    updater: (prev: AssetSpecialistChatMessageV2[]) => AssetSpecialistChatMessageV2[],
  ) => void;
  onClearAssetContext: () => void;
  onClose: () => void;
}

export function AssetSpecialistChatDrawer({
  role,
  messages,
  assetContext,
  onUpdateMessages,
  onClearAssetContext,
  onClose,
}: AssetSpecialistChatDrawerProps) {
  const { locale } = useLocale();
  const chatCopy = (locale === "zh-CN" ? localeText.zh : localeText.en).assetsPage.specialistChat;
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<{ message: string; needsApiSpace: boolean } | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const timelineRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    const frame = requestAnimationFrame(() => inputRef.current?.focus());
    return () => {
      cancelAnimationFrame(frame);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [onClose, role]);

  useEffect(() => {
    if (timelineRef.current) {
      timelineRef.current.scrollTop = timelineRef.current.scrollHeight;
    }
  }, [messages, sending]);

  async function sendMessage(rawText: string) {
    const text = rawText.trim();
    if (!text || sending) return;
    const historySnapshot = messages;
    setDraft("");
    setError(null);
    setSending(true);
    onUpdateMessages(role, (prev) => [...prev, { role: "user", content: text }]);

    try {
      const response = await agentCanvasApi.sendAssetSpecialistChat({
        role,
        message: text,
        history: historySnapshot,
        locale,
        asset_context: assetContext,
      });
      onUpdateMessages(role, (prev) => [...prev, { role: "assistant", content: response.reply }]);
    } catch (err) {
      const needsApiSpace =
        isV2ApiError(err)
        && (err.code === "provider_credentials_missing" || err.code === "provider_credentials_invalid");
      const message =
        err instanceof Error && err.message.trim()
          ? err.message
          : "Unable to reach the specialist agent.";
      setError({ message, needsApiSpace });
    } finally {
      setSending(false);
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void sendMessage(draft);
  }

  const starters = chatCopy.starters[role];

  return (
    <div className="asset-specialist-drawer-backdrop">
      <button
        type="button"
        className="asset-specialist-drawer-dismiss"
        aria-label="Dismiss specialist chat"
        onClick={onClose}
      />
      <aside
        className="asset-specialist-drawer"
        role="dialog"
        aria-modal="true"
        aria-label={chatCopy.titles[role]}
      >
        <header className="asset-specialist-drawer__header">
          <div className="asset-specialist-drawer__identity">
            <span className="asset-specialist-drawer__icon" aria-hidden="true">
              <Sparkles size={16} />
            </span>
            <div>
              <h2>{chatCopy.titles[role]}</h2>
              <p>{chatCopy.subtitles[role]}</p>
            </div>
          </div>
          <div className="asset-specialist-drawer__header-actions">
            {messages.length > 0 ? (
              <button
                type="button"
                className="asset-specialist-drawer__icon-btn"
                title={chatCopy.clearChat}
                aria-label={chatCopy.clearChat}
                onClick={() => {
                  onUpdateMessages(role, () => []);
                  setError(null);
                }}
              >
                <Trash2 size={15} />
              </button>
            ) : null}
            <button
              type="button"
              className="asset-specialist-drawer__icon-btn"
              title={chatCopy.close}
              aria-label={chatCopy.close}
              onClick={onClose}
            >
              <X size={16} />
            </button>
          </div>
        </header>

        {assetContext ? (
          <div className="asset-specialist-drawer__context">
            <span>
              {chatCopy.contextPrefix}: <strong>{assetContext.display_name}</strong>
            </span>
            <button
              type="button"
              aria-label={chatCopy.clearContext}
              onClick={onClearAssetContext}
            >
              <X size={13} />
            </button>
          </div>
        ) : null}

        <div className="asset-specialist-drawer__timeline" ref={timelineRef}>
          {messages.length === 0 ? (
            <div className="asset-specialist-drawer__empty">
              <p>{chatCopy.subtitles[role]}</p>
              <div className="asset-specialist-drawer__starters">
                {starters.map((prompt) => (
                  <button
                    key={prompt}
                    type="button"
                    className="asset-specialist-drawer__starter"
                    disabled={sending}
                    onClick={() => void sendMessage(prompt)}
                  >
                    {prompt}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            messages.map((message, index) => (
              <div
                key={`${message.role}-${index}`}
                className={`asset-specialist-drawer__bubble is-${message.role}`}
              >
                <p>{message.content}</p>
              </div>
            ))
          )}
          {sending ? (
            <div className="asset-specialist-drawer__bubble is-assistant is-pending">
              <p>{chatCopy.sending}</p>
            </div>
          ) : null}
        </div>

        {error ? (
          <div className="asset-specialist-drawer__error" role="alert">
            <span>{error.message}</span>
            {error.needsApiSpace ? (
              <a href="/api-space" className="asset-specialist-drawer__error-link">
                {chatCopy.openApiSpace}
              </a>
            ) : null}
          </div>
        ) : null}

        <form className="asset-specialist-drawer__composer" onSubmit={handleSubmit}>
          <textarea
            ref={inputRef}
            rows={2}
            value={draft}
            placeholder={chatCopy.placeholder}
            aria-label={chatCopy.placeholder}
            disabled={sending}
            onChange={(event) => setDraft(event.currentTarget.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                void sendMessage(draft);
              }
            }}
          />
          <button
            type="submit"
            className="asset-specialist-drawer__send"
            disabled={sending || !draft.trim()}
          >
            {sending ? chatCopy.sending : chatCopy.send}
          </button>
        </form>
      </aside>
    </div>
  );
}
