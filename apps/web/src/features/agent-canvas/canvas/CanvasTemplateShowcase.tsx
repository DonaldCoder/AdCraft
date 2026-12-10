import { ArrowUpRight } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "../../../i18n/useTranslation";

const templates = [
  ["beverage", "汐游", "Xiyou sparkling water ad"],
  ["goods", "NIUBE玻璃水", "Windshield washer fluid ad"],
  ["electronics", "续格充电宝", "Power bank ad"],
  ["appliance", "电饭电饭煲", "Rice cooker ad"],
] as const;

export function CanvasTemplateShowcase({ onOpenChat }: { onOpenChat?: () => void }) {
  const t = useTranslation();
  const [hoveredFile, setHoveredFile] = useState<string | null>(null);
  return (
    <section className="agent-canvas-empty" aria-labelledby="canvas-templates-title">
      <h2 id="canvas-templates-title">{t("Template showcase")}</h2>
      <div className="canvas-template-gallery">
        {templates.map(([file, name, description]) => {
          const hovered = hoveredFile === file;
          return (
            <figure
              key={file}
              onMouseEnter={() => setHoveredFile(file)}
              onMouseLeave={() => setHoveredFile((current) => (current === file ? null : current))}
            >
              <picture>
                <source media="(prefers-reduced-motion: reduce)" srcSet={`/workflow-templates/${file}.webp`} />
                <img
                  src={hovered ? `/workflow-templates/${file}.gif` : `/workflow-templates/${file}.webp`}
                  alt={t(description)}
                  width="240"
                  height="135"
                  loading="lazy"
                  decoding="async"
                  draggable={false}
                />
              </picture>
              <figcaption>{name}</figcaption>
            </figure>
          );
        })}
      </div>
      {onOpenChat && (
        <button className="canvas-start-chat" type="button" onClick={onOpenChat}>
          <img src="/imgs/logo.png" alt="" width="22" height="22" />
          <span>{t("Discuss your idea with AdCraft")}</span>
          <ArrowUpRight aria-hidden="true" size={16} />
        </button>
      )}
    </section>
  );
}
