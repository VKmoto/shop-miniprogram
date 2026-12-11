import { useEffect, useMemo, useRef, useState, type CSSProperties, type TouchEvent } from "react";
import { ShoppingCart, Package, SpeakerHigh } from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { useApi } from "../../hooks/useApi";
import { formatMoney } from "../../lib/format";
import { useRouter } from "../../router";
import { useCart } from "../../state/cart";
import { reportScreenOpen } from "../../lib/perf";
import {
  activateVideo, deactivateVideo, releaseAllVideos, unregisterVideo,
} from "../../lib/videoManager";
import { TopBar } from "../../components/TopBar";
import { Button } from "../../components/Button";
import { Stepper } from "../../components/Stepper";
import { ScreenState } from "../../components/ScreenState";
import { Skeleton } from "../../components/Skeleton";
import { EmptyState } from "../../components/EmptyState";
import type { Product } from "../../lib/types";
import { t } from "../../lib/i18n";

/** Карточка товара. Товар может продаваться в нескольких ФАСОВКАХ («100 г»,
    «1 кг», «250 мл»): у каждой своя цена и остаток, и покупатель набирает
    количество по каждой отдельно — за один заход можно взять несколько. */
/** Видео-слайд карточки товара: активный играет, остальные ждут своего часа. */
function ProductSlideVideo({
  id, url, poster, active, soundOn, onSoundBlocked, onError,
}: {
  id: string;
  url: string;
  poster?: string;
  active: boolean;
  soundOn: boolean;
  onSoundBlocked: () => void;
  onError: () => void;
}) {
  const ref = useRef<HTMLVideoElement | null>(null);

  // Звук выставляем ДО запуска: браузер решает про автоплей по muted.
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.muted = !soundOn;
  }, [soundOn]);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (!active) {
      deactivateVideo(id);
      return;
    }
    activateVideo(id, el, url);
    // Если звук включён, но браузер запретил автоплей со звуком — уходим в mute
    // и показываем кнопку «Звук» (один тап — и играет со звуком).
    if (soundOn) {
      const played = el.play();
      if (played && typeof played.catch === "function") {
        played.catch(() => {
          el.muted = true;
          onSoundBlocked();
        });
      }
    }
  }, [active, url, id, soundOn, onSoundBlocked]);

  useEffect(() => () => unregisterVideo(id), [id]);

  return (
    <video
      ref={ref}
      poster={poster}
            loop
      playsInline
      preload="none"
      disablePictureInPicture
      controls={false}
      onError={onError}
      style={{ width: "100%", height: "100%", objectFit: "cover", display: "block" }}
    />
  );
}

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

  // Замер «тап → экран»: отправляем, когда данные уже пришли и компонент
  // отрисован (время видно в логах сервера).
  useEffect(() => {
    if (!data) return;
    const frame = requestAnimationFrame(() => reportScreenOpen(String(data.id)));
    return () => cancelAnimationFrame(frame);
  }, [data]);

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
      <TopBar title={data?.title ?? t("app.product_screen.143")} back />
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
            title={t("app.product_screen.144")}
            description={t("app.product_screen.145")}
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

  // Карусель: свайп по большому кадру листает медиа, тап по превьюшке — тоже.
  const [drag, setDrag] = useState(0);
  const [dragging, setDragging] = useState(false);
  // Звук видео: браузер не даёт автозапуск со звуком без действия пользователя.
  const [soundOn, setSoundOn] = useState(true); // сначала пробуем со звуком
  useEffect(() => () => releaseAllVideos(), []);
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
                    // Видео-слайд всегда в DOM: при возврате к нему продолжаем
                    // с того места, где остановились (позицию хранит менеджер).
                    <div style={{ position: "relative", width: "100%", height: "100%" }}>
                      <ProductSlideVideo
                        id={m.id}
                        url={m.url}
                        poster={m.poster}
                        active={i === active}
                        soundOn={soundOn}
                        onSoundBlocked={() => setSoundOn(false)}
                        onError={() => setFailed((prev) => (prev.includes(m.id) ? prev : [...prev, m.id]))}
                      />
                      {i === active && !soundOn ? (
                        <button
                          type="button"
                          onClick={() => setSoundOn(true)}
                          aria-label={t("app.product_screen.sound_on")}
                          className="pressable"
                          style={{
                            position: "absolute", right: 10, bottom: 10,
                            display: "flex", alignItems: "center", gap: 6,
                            padding: "8px 12px", borderRadius: 999, border: 0,
                            background: "rgba(0,0,0,0.55)", color: "#fff",
                            fontSize: 13, fontWeight: 600, cursor: "pointer",
                          }}
                        >
                          <SpeakerHigh size={16} weight="fill" />
                          {t("app.product_screen.sound_label")}
                        </button>
                      ) : null}
                    </div>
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
                aria-label={t("app.product_screen.146", { "0": i + 1 })}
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
                {/* у видео превью — кадр от мессенджера (poster), у фото — само фото */}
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
                    {t("app.product_screen.147")}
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
                    {outOfStock ? t("app.product_screen.148") : t("app.product_screen.149", { "0": product.stock })}
                  </div>
                ) : (
                  <div className="muted" style={{ fontSize: 14 }}>{t("app.product_screen.150")}</div>
                )}
                {product.description ? (
                  <p style={{ color: "var(--text)", fontSize: 15, lineHeight: 1.55, margin: 0 }}>
                    {product.description}
                  </p>
                ) : null}
                <div className="row row--between" style={{ paddingTop: 8 }}>
                  <span style={{ fontWeight: 600 }}>{t("app.stepper.41")}</span>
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
                    {t("app.product_screen.151")}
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
                              ? soldOut ? t("app.product_screen.152") : t("app.product_screen.153", { "0": v.stock })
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
                ? t("app.product_screen.154")
                : t("app.product_screen.155", { "0": pickedCount, "1": formatMoney(String(pickedTotal)) })
              : outOfStock
                ? t("app.product_screen.148")
                : t("app.product_screen.156", { "0": formatMoney(product.price) })}
          </Button>
        </div>
      </div>
    </>
  );
}

