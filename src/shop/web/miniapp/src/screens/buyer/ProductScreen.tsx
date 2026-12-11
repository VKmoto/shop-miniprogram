import { useMemo, useRef, useState, type CSSProperties, type TouchEvent } from "react";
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

/** РљР°СЂС‚РѕС‡РєР° С‚РѕРІР°СЂР°. РўРѕРІР°СЂ РјРѕР¶РµС‚ РїСЂРѕРґР°РІР°С‚СЊСЃСЏ РІ РЅРµСЃРєРѕР»СЊРєРёС… Р¤РђРЎРћР’РљРђРҐ (В«100 РіВ»,
    В«1 РєРіВ», В«250 РјР»В»): Сѓ РєР°Р¶РґРѕР№ СЃРІРѕСЏ С†РµРЅР° Рё РѕСЃС‚Р°С‚РѕРє, Рё РїРѕРєСѓРїР°С‚РµР»СЊ РЅР°Р±РёСЂР°РµС‚
    РєРѕР»РёС‡РµСЃС‚РІРѕ РїРѕ РєР°Р¶РґРѕР№ РѕС‚РґРµР»СЊРЅРѕ вЂ” Р·Р° РѕРґРёРЅ Р·Р°С…РѕРґ РјРѕР¶РЅРѕ РІР·СЏС‚СЊ РЅРµСЃРєРѕР»СЊРєРѕ. */
export function ProductScreen({ id }: { id: string }) {
  const router = useRouter();
  const { addMany, pending } = useCart();
  const [qty, setQty] = useState(1);
  const [active, setActive] = useState(0);
  // РљР°РєРёРµ РІР»РѕР¶РµРЅРёСЏ РЅРµ РѕС‚РєСЂС‹Р»РёСЃСЊ: РїРѕРєР°Р·С‹РІР°РµРј Р·РЅР°С‡РѕРє РІРјРµСЃС‚Рѕ Р±РёС‚РѕР№ РєР°СЂС‚РёРЅРєРё.
  const [failed, setFailed] = useState<string[]>([]);
  // РљРѕР»РёС‡РµСЃС‚РІРѕ РїРѕ С„Р°СЃРѕРІРєР°Рј: РєР»СЋС‡ вЂ” id С„Р°СЃРѕРІРєРё ("" = С‚РѕРІР°СЂ Р±РµР· С„Р°СЃРѕРІРѕРє).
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
      <TopBar title={data?.title ?? "РўРѕРІР°СЂ"} back />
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
            title="РўРѕРІР°СЂ РЅРµРґРѕСЃС‚СѓРїРµРЅ"
            description="Р’РѕР·РјРѕР¶РЅРѕ, РµРіРѕ СЃРЅСЏР»Рё СЃ РїСЂРѕРґР°Р¶Рё."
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
  // РџРѕРєР°Р·С‹РІР°РµРј С„РѕС‚Рѕ РІС‹Р±СЂР°РЅРЅРѕР№ С„Р°СЃРѕРІРєРё РїРµСЂРІС‹РјРё, РґР°Р»СЊС€Рµ вЂ” РІСЃРµ РѕСЃС‚Р°Р»СЊРЅС‹Рµ С„РѕС‚Рѕ
  // С‚РѕРІР°СЂР° (РІРєР»СЋС‡Р°СЏ С„РѕС‚Рѕ РґСЂСѓРіРёС… С„Р°СЃРѕРІРѕРє): С‚РѕРІР°СЂ РЅРµ РґРѕР»Р¶РµРЅ РѕСЃС‚Р°РІР°С‚СЊСЃСЏ В«Р±РµР· С„РѕС‚РѕВ».
  const firstPicked = variants.find((v) => (byVariant[v.id] ?? 0) > 0) ?? variants[0];
  const variantMedia = (firstPicked?.media ?? []) as {
    id: string; kind: string; url: string; poster_url?: string;
  }[];
  const gallery = (() => {
    const seen = new Set<string>();
    const out: { id: string; kind: string; url: string; poster?: string }[] = [];
    for (const m of [...variantMedia, ...media]) {
      const url = m.url ?? (m as { thumbnail_url?: string }).thumbnail_url ?? "";
      if (!url || seen.has(m.id)) continue;
      seen.add(m.id);
      out.push({
        id: m.id, kind: m.kind, url,
        poster: m.poster_url ?? (m as { poster_url?: string }).poster_url,
      });
    }
    return out;
  })();
  const current = gallery[active] ?? gallery[0];

  // РљР°СЂСѓСЃРµР»СЊ: СЃРІР°Р№Рї РїРѕ Р±РѕР»СЊС€РѕРјСѓ РєР°РґСЂСѓ Р»РёСЃС‚Р°РµС‚ РјРµРґРёР°, С‚Р°Рї РїРѕ РїСЂРµРІСЊСЋС€РєРµ вЂ” С‚РѕР¶Рµ.
  const [drag, setDrag] = useState(0);
  const [dragging, setDragging] = useState(false);
  const startX = useRef<number | null>(null);
  const go = (delta: number) => {
    if (gallery.length < 2) return;
    setActive((Math.min(Math.max(active + delta, 0), gallery.length - 1)));
  };
  const onTouchStart = (e: TouchEvent) => {
    startX.current = e.touches[0]?.clientX ?? null;
    setDragging(true);
  };
  const onTouchMove = (e: TouchEvent) => {
    const start = startX.current;
    if (start === null) return;
    const now = e.touches[0]?.clientX ?? start;
    const dx = now - start;
    const edge = (active === 0 && dx > 0) || (active === gallery.length - 1 && dx < 0);
    setDrag(dx * (edge ? 0.35 : 1));
  };
  const onTouchEnd = (e: TouchEvent) => {
    const start = startX.current;
    startX.current = null;
    setDragging(false);
    setDrag(0);
    if (start === null) return;
    const dx = (e.changedTouches[0]?.clientX ?? start) - start;
    if (Math.abs(dx) < 30) return;
    go(dx < 0 ? 1 : -1);
  };

  const outOfStock = product.stock !== null && product.stock <= 0;
  const nothingPicked = hasVariants
    ? pickedCount === 0
    : outOfStock;
  const trackStyle: CSSProperties = {
    display: "flex",
    width: "100%",
    height: "100%",
    transform: `translateX(calc(${-active * 100}% + ${drag}px))`,
    transition: dragging ? "none" : "transform 300ms cubic-bezier(0.22, 0.61, 0.36, 1)",
    willChange: "transform",
  };

  return (
    <>
      <div className="stack" style={{ gap: 16, padding: "0 0 16px" }}>
        <div
          onTouchStart={onTouchStart}
          onTouchMove={onTouchMove}
          onTouchEnd={onTouchEnd}
          style={{
            background: "var(--surface-2)",
            aspectRatio: "4 / 3",
            width: "100%",
            borderRadius: "var(--radius)",
            overflow: "hidden",
            touchAction: "pan-y",
          }}
        >
          {gallery.length > 0 ? (
            <div style={trackStyle}>
              {gallery.map((m, i) => (
                <div key={m.id} style={{ flex: "0 0 100%", width: "100%", height: "100%" }}>
                  {failed.includes(m.id) ? (
                    <div style={{ width: "100%", height: "100%", display: "flex", alignItems: "center", justifyContent: "center" }}>
                      <Package size={40} weight="duotone" color="var(--text-muted)" />
                    </div>
                  ) : m.kind === "video" ? (
                    i === active ? (
                      // Р±РµР· РёРЅС‚РµСЂС„РµР№СЃР° РїР»РµРµСЂР°: Р°РІС‚РѕРїР»РµР№ Р±РµР· Р·РІСѓРєР°, РїРѕ РєСЂСѓРіСѓ
                      <video
                        src={m.url}
                        poster={m.poster}
                        autoPlay
                        muted
                        loop
                        playsInline
                        disablePictureInPicture
                        controls={false}
                        preload="auto"
                        onError={() => setFailed((prev) => (prev.includes(m.id) ? prev : [...prev, m.id]))}
                        style={{ width: "100%", height: "100%", objectFit: "cover", display: "block" }}
                      />
                    ) : (
                      // РЅРµР°РєС‚РёРІРЅС‹Р№ СЃР»Р°Р№Рґ: РїРѕРєР°Р·С‹РІР°РµРј РєР°РґСЂ-РїРѕСЃС‚РµСЂ, РІРёРґРµРѕ РЅРµ РіСЂСѓР·РёРј
                      m.poster || m.url ? (
                        <img
                          src={m.poster ?? m.url}
                          alt=""
                          loading="lazy"
                          style={{ width: "100%", height: "100%", objectFit: "cover", display: "block" }}
                        />
                      ) : null
                    )
                  ) : (
                    <img
                      src={m.url}
                      alt={product.title}
                      loading={i === 0 ? "eager" : "lazy"}
                      onError={() => setFailed((prev) => (prev.includes(m.id) ? prev : [...prev, m.id]))}
                      style={{ width: "100%", height: "100%", objectFit: "cover", display: "block" }}
                    />
                  )}
                </div>
              ))}
            </div>
          ) : (
            <div style={{ width: "100%", height: "100%", display: "flex", alignItems: "center", justifyContent: "center" }}>
              <Package size={48} weight="duotone" color="var(--text-muted)" />
            </div>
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
                aria-label={`РљР°РґСЂ ${i + 1}`}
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
                  position: "relative",
                }}
              >
                {/* Сѓ РІРёРґРµРѕ РїСЂРµРІСЊСЋ вЂ” РєР°РґСЂ РѕС‚ РјРµСЃСЃРµРЅРґР¶РµСЂР° (poster), Сѓ С„РѕС‚Рѕ вЂ” СЃР°РјРѕ С„РѕС‚Рѕ */}
                <img
                  src={m.kind === "video" ? (m.poster ?? m.url) : m.url}
                  alt=""
                  loading="lazy"
                  style={{ width: "100%", height: "100%", objectFit: "cover" }}
                />
                {m.kind === "video" ? (
                  <span
                    aria-hidden
                    style={{
                      position: "absolute", right: 2, bottom: 2, width: 16, height: 16,
                      borderRadius: "50%", background: "rgba(0,0,0,0.55)", color: "#fff",
                      fontSize: 9, display: "flex", alignItems: "center", justifyContent: "center",
                    }}
                  >
                    в–¶
                  </span>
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
                    {outOfStock ? "РќРµС‚ РІ РЅР°Р»РёС‡РёРё" : `Р’ РЅР°Р»РёС‡РёРё: ${product.stock} С€С‚`}
                  </div>
                ) : (
                  <div className="muted" style={{ fontSize: 14 }}>РџРѕРґ Р·Р°РєР°Р·</div>
                )}
                {product.description ? (
                  <p style={{ color: "var(--text)", fontSize: 15, lineHeight: 1.55, margin: 0 }}>
                    {product.description}
                  </p>
                ) : null}
                <div className="row row--between" style={{ paddingTop: 8 }}>
                  <span style={{ fontWeight: 600 }}>РљРѕР»РёС‡РµСЃС‚РІРѕ</span>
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
                    Р¤Р°СЃРѕРІРєР°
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
                              ? soldOut ? " В· РЅРµС‚ РІ РЅР°Р»РёС‡РёРё" : ` В· РѕСЃС‚Р°Р»РѕСЃСЊ ${v.stock}`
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
                ? "Р’С‹Р±РµСЂРёС‚Рµ С„Р°СЃРѕРІРєСѓ"
                : `Р’ РєРѕСЂР·РёРЅСѓ В· ${pickedCount} С€С‚ В· ${formatMoney(String(pickedTotal))}`
              : outOfStock
                ? "РќРµС‚ РІ РЅР°Р»РёС‡РёРё"
                : `Р’ РєРѕСЂР·РёРЅСѓ В· ${formatMoney(product.price)}`}
          </Button>
        </div>
      </div>
    </>
  );
}

