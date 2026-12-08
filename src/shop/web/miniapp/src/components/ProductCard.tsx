import { useState } from "react";
import { ShoppingBag } from "@phosphor-icons/react";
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

function thumbUrl(product: CatalogProduct): string | null {
  const media = product.media?.[0];
  if (!media) return null;
  return media.thumbnail_url || `/media/${media.id}`;
}

export function ProductCard({ product, onOpen, onAdd, inCart, disabled }: ProductCardProps) {
  const thumb = thumbUrl(product);
  // Битое фото (сервер не отдал картинку) — показываем значок, а не пустое место:
  // пустая плашка выглядит как ошибка вёрстки и ничего не объясняет.
  const [failed, setFailed] = useState(false);
  const showThumb = thumb && !failed;
  return (
    <article
      className="card"
      style={{ padding: 0, overflow: "hidden", display: "flex", flexDirection: "column" }}
    >
      <button
        type="button"
        onClick={() => {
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
        }}
      >
        {showThumb ? (
          <img
            src={thumb}
            alt=""
            loading="lazy"
            onError={() => setFailed(true)}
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
