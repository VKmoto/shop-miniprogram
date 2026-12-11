import { useMemo, useState } from "react";
import { ShoppingCart, Package } from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { useApi } from "../../hooks/useApi";
import { formatMoney } from "../../lib/format";
import { useRouter } from "../../router";
import { useCart } from "../../state/cart";
import { TopBar } from "../../components/TopBar";
import { Button } from "../../components/Button";
import { Stepper } from "../../components/Stepper";
import { ScreenState } from "../../components/ScreenState";
import { Skeleton } from "../../components/Skeleton";
import { EmptyState } from "../../components/EmptyState";
import type { Product } from "../../lib/types";

/** Карточка товара. Товар может продаваться в нескольких ФАСОВКАХ («100 г»,
    «1 кг», «250 мл»): у каждой своя цена и остаток, и покупатель набирает
    количество по каждой отдельно — за один заход можно взять несколько. */
export function ProductScreen({ id }: { id: string }) {
  const router = useRouter();
  const { addMany, pending } = useCart();
  const [qty, setQty] = useState(1);
  const [active, setActive] = useState(0);
  // Какие вложения не открылись: показываем значок вместо битой картинки.
  const [failed, setFailed] = useState<string[]>([]);
  // Количество по фасовкам: ключ — id фасовки ("" = товар без фасовок).
  const [byVariant, setByVariant] = useState<Record<string, number>>({});

  const { data, loading, error, reload } = useApi(() => api.product(id), [id]);

  const variants = useMemo(
    () => (data?.variants ?? []).filter((v) => v.is_active !== false),
    [data],
  );
  const hasVariants = variants.length > 0;

  const picked = hasVariants
    ? variants
        .map((v) => ({ v, qty: byVariant[v.id] ?? 0 }))
        .filter((row) => row.qty > 0)
    : [];
  const pickedTotal = picked.reduce(
    (sum, row) => sum + Number(row.v.price) * row.qty,
    0,
  );
  const pickedCount = picked.reduce((sum, row) => sum + row.qty, 0);

  const setVariantQty = (variantId: string, next: number) =>
    setByVariant((prev) => ({ ...prev, [variantId]: Math.max(0, next) }));

  const addAndBack = async () => {
    if (hasVariants) {
      if (pickedCount === 0) return;
      await addMany(
        picked.map((row) => ({
          product_id: id,
          variant_id: row.v.id,
          qty: row.qty,
        })),
      );
    } else {
      await addMany([{ product_id: id, qty }]);
    }
    router.navigate("/cart");
  };

  return (
    <div className="screen" style={{ paddingBottom: "calc(var(--safe-bottom) + 88px)" }}>
      <TopBar title={data?.title ?? "Товар"} back />
      <ScreenState
        loading={loading}
        error={error}
        data={data}
        reload={reload}
        skeleton={
          <div className="screen__inner stack">
            <Skeleton height={300} radius="var(--radius)" />
            <Skeleton height={24} width="60%" />
            <Skeleton height={60} />
          </div>
        }
        empty={() => (
          <EmptyState
            icon={<Package size={36} weight="duotone" />}
            title="Товар недоступен"
            description="Возможно, его сняли с продажи."
          />
        )}
        content={(product) => (
          <Body
            product={product}
            variants={variants}
            hasVariants={hasVariants}
            active={active}
            setActive={setActive}
            failed={failed}
            setFailed={setFailed}
            qty={qty}
            setQty={setQty}
            byVariant={byVariant}
            setVariantQty={setVariantQty}
            pickedCount={pickedCount}
            pickedTotal={pickedTotal}
            pending={pending}
            onAdd={() => void addAndBack()}
          />
        )}
      />
    </div>
  );
}

interface BodyProps {
  product: Product;
  variants: Product["variants"] extends undefined ? never[] : NonNullable<Product["variants"]>;
  hasVariants: boolean;
  active: number;
  setActive: (i: number) => void;
  failed: string[];
  setFailed: (fn: (prev: string[]) => string[]) => void;
  qty: number;
  setQty: (v: number) => void;
  byVariant: Record<string, number>;
  setVariantQty: (variantId: string, next: number) => void;
  pickedCount: number;
  pickedTotal: number;
  pending: boolean;
  onAdd: () => void;
}

function Body({
  product, variants, hasVariants, active, setActive, failed, setFailed,
  qty, setQty, byVariant, setVariantQty, pickedCount, pickedTotal, pending, onAdd,
}: BodyProps) {
  const media = product.media ?? [];
  // Показываем фото выбранной фасовки первыми, дальше — все остальные фото
  // товара (включая фото других фасовок): товар не должен оставаться «без фото».
  const firstPicked = variants.find((v) => (byVariant[v.id] ?? 0) > 0) ?? variants[0];
  const variantMedia = (firstPicked?.media ?? []) as { id: string; kind: string; url: string }[];
  const gallery = (() => {
    const seen = new Set<string>();
    const out: { id: string; kind: string; url: string }[] = [];
    for (const m of [...variantMedia, ...media]) {
      const url = m.url ?? (m as { thumbnail_url?: string }).thumbnail_url ?? "";
      if (!url || seen.has(m.id)) continue;
      seen.add(m.id);
      out.push({ id: m.id, kind: m.kind, url });
    }
    return out;
  })();
  const current = gallery[active] ?? gallery[0];

  const outOfStock = product.stock !== null && product.stock <= 0;
  const nothingPicked = hasVariants
    ? pickedCount === 0
    : outOfStock;

  return (
    <>
      <div className="stack" style={{ gap: 16, padding: "0 0 16px" }}>
        <div
          style={{
            background: "var(--surface-2)",
            aspectRatio: "4 / 3",
            width: "100%",
            borderRadius: "var(--radius)",
            overflow: "hidden",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
          }}
        >
          {current?.url && !failed.includes(current.id) ? (
            current.kind === "video" ? (
              <video
                src={current.url}
                poster={(current as { poster_url?: string }).poster_url}
                controls
                playsInline
                preload="metadata"
                onError={() => setFailed((prev) => (prev.includes(current.id) ? prev : [...prev, current.id]))}
                style={{ width: "100%", height: "100%" }}
              />
            ) : (
              <img
                src={current.url}
                alt={product.title}
                onError={() => setFailed((prev) => (prev.includes(current.id) ? prev : [...prev, current.id]))}
                style={{ width: "100%", height: "100%", objectFit: "cover" }}
              />
            )
          ) : current?.kind === "video" ? (
            // Видео не открылось (например, MAX удалил старую загрузку):
            // честно говорим об этом, а не оставляем мёртвый плеер.
            <div style={{ textAlign: "center", padding: 16 }}>
              <Package size={40} weight="duotone" color="var(--text-muted)" />
              <div className="muted" style={{ fontSize: 13, marginTop: 8 }}>
                Видео недоступно — его нужно загрузить заново
              </div>
            </div>
          ) : (
            <Package size={48} weight="duotone" color="var(--text-muted)" />
          )}
        </div>

        {gallery.length > 1 ? (
          <div className="row" style={{ gap: 8, overflowX: "auto" }}>
            {gallery.map((m, i) => (
              <button
                key={m.id}
                type="button"
                onClick={() => setActive(i)}
                className="pressable"
                aria-label={`Фото ${i + 1}`}
                style={{
                  width: 56,
                  height: 56,
                  flex: "0 0 auto",
                  borderRadius: "var(--radius-sm)",
                  overflow: "hidden",
                  border: `2px solid ${i === active ? "var(--primary)" : "transparent"}`,
                  background: "var(--surface-2)",
                  padding: 0,
                  cursor: "pointer",
                }}
              >
                {m.kind === "photo" ? (
                  <img src={m.url} alt="" style={{ width: "100%", height: "100%", objectFit: "cover" }} />
                ) : null}
              </button>
            ))}
          </div>
        ) : null}

        <div className="screen__inner" style={{ padding: 0 }}>
          <div className="stack" style={{ gap: 12 }}>
            <h2 style={{ margin: 0, fontSize: 22, fontWeight: 800 }}>{product.title}</h2>

            {!hasVariants ? (
              <>
                <div className="price" style={{ fontSize: 24 }}>{formatMoney(product.price)}</div>
                {product.stock !== null ? (
                  <div className="muted" style={{ fontSize: 14 }}>
                    {outOfStock ? "Нет в наличии" : `В наличии: ${product.stock} шт`}
                  </div>
                ) : (
                  <div className="muted" style={{ fontSize: 14 }}>Под заказ</div>
                )}
                {product.description ? (
                  <p style={{ color: "var(--text)", fontSize: 15, lineHeight: 1.55, margin: 0 }}>
                    {product.description}
                  </p>
                ) : null}
                <div className="row row--between" style={{ paddingTop: 8 }}>
                  <span style={{ fontWeight: 600 }}>Количество</span>
                  <Stepper value={qty} onChange={setQty} min={1} max={product.stock ?? 999} />
                </div>
              </>
            ) : (
              <>
                {product.description ? (
                  <p style={{ color: "var(--text)", fontSize: 15, lineHeight: 1.55, margin: 0 }}>
                    {product.description}
                  </p>
                ) : null}
                <div className="card stack" style={{ padding: 12, gap: 10 }}>
                  <div className="section-title" style={{ marginBottom: 0, fontSize: 15 }}>
                    Фасовка
                  </div>
                  {variants.map((v) => {
                    const soldOut = v.stock !== null && v.stock <= 0;
                    const value = byVariant[v.id] ?? 0;
                    return (
                      <div key={v.id} className="row row--between" style={{ gap: 8 }}>
                        <div style={{ flex: 1, minWidth: 0 }}>
                          <div style={{ fontWeight: 600, opacity: soldOut ? 0.5 : 1 }}>
                            {v.label}
                          </div>
                          <div className="muted" style={{ fontSize: 13 }}>
                            {formatMoney(v.price)}
                            {v.stock !== null
                              ? soldOut ? " · нет в наличии" : ` · осталось ${v.stock}`
                              : ""}
                          </div>
                        </div>
                        <Stepper
                          value={value}
                          onChange={(next) => setVariantQty(v.id, next)}
                          min={0}
                          max={v.stock ?? 999}
                          disabled={soldOut}
                        />
                      </div>
                    );
                  })}
                </div>
              </>
            )}
          </div>
        </div>
      </div>

      <div className="sticky-cta">
        <div className="sticky-cta__inner">
          <Button
            block
            size="lg"
            disabled={pending || nothingPicked}
            loading={pending}
            icon={<ShoppingCart size={20} weight="bold" />}
            onClick={onAdd}
          >
            {hasVariants
              ? pickedCount === 0
                ? "Выберите фасовку"
                : `В корзину · ${pickedCount} шт · ${formatMoney(String(pickedTotal))}`
              : outOfStock
                ? "Нет в наличии"
                : `В корзину · ${formatMoney(product.price)}`}
          </Button>
        </div>
      </div>
    </>
  );
}
