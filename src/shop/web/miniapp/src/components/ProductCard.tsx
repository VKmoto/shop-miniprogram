import { useRef, useState, type CSSProperties, type TouchEvent } from "react";
import { CaretLeft, CaretRight, ShoppingBag } from "@phosphor-icons/react";
import { formatMoney } from "../lib/format";
import { hapticImpact } from "../lib/host";
import type { CatalogProduct } from "../lib/types";

interface ProductCardProps {
  product: CatalogProduct;
  onOpen: (id: string) => void;
  onAdd: (id: string) => void;
  inCart: number;
  disabled?: boolean;
}

/** Обложка = первое фото из списка (фото товара + фасовок).
    Если фото несколько — по обложке можно свайпать (карусель). */
function slideList(product: CatalogProduct): string[] {
  return (product.media ?? [])
    .map((m) => m.thumbnail_url || `/media/${m.id}`)
    .filter(Boolean)
    .slice(0, 5);
}

export function ProductCard({ product, onOpen, onAdd, inCart, disabled }: ProductCardProps) {
  const slides = slideList(product);
  const [index, setIndex] = useState(0);
  // Битое фото (сервер не отдал картинку) — показываем значок, а не пустое место.
  const [failed, setFailed] = useState<string[]>([]);
  const startX = useRef<number | null>(null);
  const swiped = useRef(false);

  const shown = slides.filter((s) => !failed.includes(s));
  const src = shown[Math.min(index, Math.max(shown.length - 1, 0))];

  const go = (delta: number) => {
    if (shown.length < 2) return;
    setIndex((prev) => (prev + delta + shown.length) % shown.length);
    hapticImpact("light");
  };

  const onTouchStart = (e: TouchEvent) => {
    startX.current = e.touches[0]?.clientX ?? null;
    swiped.current = false;
  };

  const onTouchEnd = (e: TouchEvent) => {
    const start = startX.current;
    startX.current = null;
    if (start === null) return;
    const end = e.changedTouches[0]?.clientX ?? start;
    const dx = end - start;
    if (Math.abs(dx) < 30) return;      // это тап, а не свайп
    swiped.current = true;
    go(dx < 0 ? 1 : -1);
  };

  return (
    <article
      className="card"
      style={{ padding: 0, overflow: "hidden", display: "flex", flexDirection: "column" }}
    >
      <button
        type="button"
        onClick={() => {
          // после свайпа не открываем товар — человек листал фото
          if (swiped.current) {
            swiped.current = false;
            return;
          }
          hapticImpact("light");
          onOpen(product.id);
        }}
        className="pressable"
        aria-label={`Открыть ${product.title}`}
        style={{
          border: 0,
          background: "var(--surface-2)",
          aspectRatio: "1 / 1",
          width: "100%",
          padding: 0,
          display: "block",
          cursor: "pointer",
          position: "relative",
        }}
      >
        {src ? (
          <img
            src={src}
            alt=""
            loading="lazy"
            onTouchStart={onTouchStart}
            onTouchEnd={onTouchEnd}
            onError={() => setFailed((prev) => (prev.includes(src) ? prev : [...prev, src]))}
            style={{ width: "100%", height: "100%", objectFit: "cover", display: "block" }}
          />
        ) : (
          <div
            style={{
              width: "100%",
              height: "100%",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              color: "var(--text-muted)",
            }}
          >
            <ShoppingBag size={32} weight="duotone" />
          </div>
        )}

        {shown.length > 1 ? (
          <>
            {/* точки: сколько фото и на каком остановились */}
            <div
              aria-hidden
              style={{
                position: "absolute", left: 0, right: 0, bottom: 6,
                display: "flex", gap: 4, justifyContent: "center",
              }}
            >
              {shown.map((s, i) => (
                <span
                  key={s}
                  style={{
                    width: 6, height: 6, borderRadius: "50%",
                    background: i === index ? "var(--primary)" : "rgba(255,255,255,0.75)",
                    boxShadow: "0 0 2px rgba(0,0,0,0.4)",
                  }}
                />
              ))}
            </div>
            {/* стрелки для мыши/десктопа */}
            <span
              role="button"
              aria-label="Предыдущее фото"
              onClick={(e) => { e.stopPropagation(); go(-1); }}
              style={arrowStyle("left")}
            >
              <CaretLeft size={16} weight="bold" />
            </span>
            <span
              role="button"
              aria-label="Следующее фото"
              onClick={(e) => { e.stopPropagation(); go(1); }}
              style={arrowStyle("right")}
            >
              <CaretRight size={16} weight="bold" />
            </span>
          </>
        ) : null}
      </button>
      <div style={{ padding: "10px 12px 12px", display: "flex", flexDirection: "column", gap: 8, flex: 1 }}>
        <button
          type="button"
          onClick={() => onOpen(product.id)}
          className="pressable"
          style={{
            border: 0,
            background: "transparent",
            padding: 0,
            textAlign: "left",
            color: "var(--text)",
            fontSize: 14,
            fontWeight: 600,
            lineHeight: 1.3,
            cursor: "pointer",
            display: "-webkit-box",
            WebkitLineClamp: 2,
            WebkitBoxOrient: "vertical",
            overflow: "hidden",
            minHeight: 36,
          }}
        >
          {product.title}
        </button>
        <div className="row row--between" style={{ marginTop: "auto" }}>
          <span className="price" style={{ fontSize: 15 }}>
            {product.has_variants ? `от ${formatMoney(product.price)}` : formatMoney(product.price)}
          </span>
          <button
            type="button"
            className="pressable"
            disabled={disabled}
            onClick={() => {
              hapticImpact("light");
              onAdd(product.id);
            }}
            aria-label={`В корзину: ${product.title}`}
            style={{
              width: 44,
              height: 44,
              borderRadius: "var(--radius-sm)",
              border: 0,
              background: "var(--primary)",
              color: "var(--primary-contrast)",
              display: "inline-flex",
              alignItems: "center",
              justifyContent: "center",
              position: "relative",
              cursor: disabled ? "default" : "pointer",
              opacity: disabled ? 0.6 : 1,
            }}
          >
            <ShoppingBag size={20} weight="bold" />
            {inCart > 0 ? (
              <span
                style={{
                  position: "absolute",
                  top: -4,
                  right: -4,
                  minWidth: 18,
                  height: 18,
                  padding: "0 4px",
                  borderRadius: 9,
                  background: "var(--brand-leaf)",
                  color: "#fff",
                  fontSize: 11,
                  fontWeight: 700,
                  lineHeight: "18px",
                }}
              >
                {inCart}
              </span>
            ) : null}
          </button>
        </div>
      </div>
    </article>
  );
}

function arrowStyle(side: "left" | "right"): CSSProperties {
  return {
    position: "absolute",
    top: "50%",
    transform: "translateY(-50%)",
    [side]: 4,
    width: 28,
    height: 28,
    borderRadius: "50%",
    background: "rgba(0,0,0,0.45)",
    color: "#fff",
    display: "flex",
    alignItems: "center",
    justifyContent: "center",
    cursor: "pointer",
  };
}
