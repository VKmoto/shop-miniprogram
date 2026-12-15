import { useEffect, useRef, useState, type CSSProperties, type TouchEvent } from "react";
import { ShoppingBag } from "@phosphor-icons/react";
import { formatMoney } from "../lib/format";
import { hapticImpact } from "../lib/host";
import { api } from "../lib/api";
import { markTap } from "../lib/perf";
import { activateVideo, deactivateVideo, unregisterVideo } from "../lib/videoManager";
import type { CatalogProduct } from "../lib/types";
import { t } from "../lib/i18n";

interface ProductCardProps {
  product: CatalogProduct;
  onOpen: (id: string) => void;
  /** variantId — самая дешёвая фасовка (если у товара есть фасовки). */
  onAdd: (id: string, variantId?: string) => void;
  inCart: number;
  disabled?: boolean;
}

/** Обложка = первое медиа из списка (фото товара + фото/видео фасовок).
    Если медиа несколько — по обложке можно свайпать (карусель). */
interface Slide {
  id: string;
  url: string;
  kind: "photo" | "video";
  poster?: string;
}

function slideList(product: CatalogProduct): Slide[] {
  return (product.media ?? [])
    .map((m) => ({
      id: m.id,
      url: m.thumbnail_url || `/media/${m.id}`,
      kind: m.kind === "video" ? ("video" as const) : ("photo" as const),
      poster: m.poster_url,
    }))
    .filter((s) => Boolean(s.url))
    .slice(0, 5);
}

/** Видео слайда каталога: явно ставим/снимаем источник при смене слайда. */
function CatalogVideo({
  id, url, poster, active, focusTick, onError,
}: {
  id: string;
  focusTick: number;
  url: string;
  poster?: string;
  active: boolean;
  onError: () => void;
}) {
  const ref = useRef<HTMLVideoElement | null>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (active) activateVideo(id, el, url);
    else deactivateVideo(id);
  }, [active, url, id, focusTick]);

  useEffect(() => () => unregisterVideo(id), [id]);

  return (
    <video
      ref={ref}
      poster={poster}
      muted
      loop
      playsInline
      preload="none"
      disablePictureInPicture
      controls={false}
      controlsList="nodownload noplaybackrate noremoteplayback"
      draggable={false}
      onError={onError}
      style={{
        width: "100%", height: "100%", objectFit: "cover",
        display: "block", pointerEvents: "none",
      }}
    />
  );
}

export function ProductCard({ product, onOpen, onAdd, inCart, disabled }: ProductCardProps) {
  const slides = slideList(product);
  const [index, setIndex] = useState(0);
  // Битое фото (сервер не отдал картинку) — показываем значок, а не пустое место.
  const [failed, setFailed] = useState<string[]>([]);
  const startX = useRef<number | null>(null);
  const swiped = useRef(false);
  // Сдвиг ленты во время перетаскивания (px). 0 — лента стоит на слайде index.
  const [drag, setDrag] = useState(0);
  const [dragging, setDragging] = useState(false);
  // «Последний запрошенный» ролик: касание карточки делает её текущей.
  const [focusTick, setFocusTick] = useState(0);

  const shown = slides.filter((s) => !failed.includes(s.id));
  // Видео-обложка грузится только когда карточка видна: иначе лента каталога
  // тянула бы все ролики сразу (трафик и подвисания при прокрутке).
  const cardRef = useRef<HTMLElement | null>(null);
  const [inView, setInView] = useState(false);
  useEffect(() => {
    const node = cardRef.current;
    if (!node || typeof IntersectionObserver === "undefined") {
      setInView(true);
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => setInView(entries.some((e) => e.isIntersecting)),
      { rootMargin: "200px" },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  // Полную предзагрузку видео НЕ делаем: на телефоне это выкачивало все ролики
  // видимых карточек (до десятков мегабайт) и из-за этого карточка товара
  // открывалась десятками секунд. Видео грузится потоком в момент показа.
  // если какое-то фото не открылось, список короче — не уезжаем в пустоту
  const current = Math.min(index, Math.max(shown.length - 1, 0));

  const go = (delta: number) => {
    if (shown.length < 2) return;
    setIndex((prev) => (prev + delta + shown.length) % shown.length);
    hapticImpact("light");
  };

  const onTouchStart = (e: TouchEvent) => {
    setFocusTick((n) => n + 1);
    startX.current = e.touches[0]?.clientX ?? null;
    swiped.current = false;
    setDragging(true);
  };

  const onTouchMove = (e: TouchEvent) => {
    const start = startX.current;
    if (start === null) return;
    const now = e.touches[0]?.clientX ?? start;
    // «резинка»: за краями ленты сдвиг идёт вполсилы
    const atEdge =
      (index === 0 && now > start) ||
      (index === shown.length - 1 && now < start);
    setDrag((now - start) * (atEdge ? 0.35 : 1));
  };

  const onTouchEnd = (e: TouchEvent) => {
    const start = startX.current;
    startX.current = null;
    setDragging(false);
    setDrag(0);
    if (start === null) return;
    const end = e.changedTouches[0]?.clientX ?? start;
    const dx = end - start;
    if (Math.abs(dx) < 30) return;      // это тап, а не свайп
    swiped.current = true;
    go(dx < 0 ? 1 : -1);
  };

  // Лента слайдов: translate(-index*100% + drag). CSS-transition даёт плавный
  // «уезд» одной фотографии и приезд следующей; во время перетаскивания
  // transition выключен, чтобы лента шла точно за пальцем.
  const trackStyle: CSSProperties = {
    display: "flex",
    width: "100%",
    height: "100%",
    transform: `translateX(calc(${-current * 100}% + ${drag}px))`,
    transition: dragging ? "none" : "transform 320ms cubic-bezier(0.22, 0.61, 0.36, 1)",
    willChange: "transform",
  };

  return (
    <article
      ref={cardRef}
      className="card"
      style={{
        padding: 0, overflow: "hidden", display: "flex", flexDirection: "column",
        // браузер может пропускать отрисовку карточек вне экрана — дешевле скролл
        contentVisibility: "auto",
        containIntrinsicSize: "320px",
      }}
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
          // карточка товара начнёт грузиться ещё до перехода — откроется сразу
          api.prefetchProduct(product.id);
          markTap(product.id);
          onOpen(product.id);
        }}
        className="pressable"
        aria-label={t("app.product_card.38", { "0": product.title })}
        style={{
          border: 0,
          background: "var(--surface-2)",
          aspectRatio: "1 / 1",
          width: "100%",
          padding: 0,
          display: "block",
          cursor: "pointer",
          position: "relative",
          overflow: "hidden",
          touchAction: "pan-y",   // вертикальную прокрутку страницы не ломаем
        }}
        onTouchStart={onTouchStart}
        onTouchMove={onTouchMove}
        onTouchEnd={onTouchEnd}
      >
        {shown.length > 0 ? (
          <div style={trackStyle}>
            {shown.map((s, i) => (
              <div
                key={s.id}
                style={{
                  flex: "0 0 100%",
                  width: "100%",
                  height: "100%",
                  position: "relative",
                }}
              >
                {s.kind === "video" ? (
                  // Видео-обложка: играет только текущий слайд. Предыдущий при
                  // свайпе останавливаем и ОТПУСКАЕМ (сбрасываем источник) —
                  // иначе он продолжал качать байты и занимал очередь стримов,
                  // из-за чего следующее видео не стартовало.
                  <CatalogVideo
                    id={s.id}
                    focusTick={focusTick}
                    url={s.url}
                    poster={s.poster}
                    active={inView && i === current}
                    onError={() => setFailed((prev) => (prev.includes(s.id) ? prev : [...prev, s.id]))}
                  />
                ) : (
                  <img
                    src={s.url}
                    alt=""
                    loading="lazy"
                    draggable={false}
                    onError={() => setFailed((prev) => (prev.includes(s.id) ? prev : [...prev, s.id]))}
                    style={{ width: "100%", height: "100%", objectFit: "cover", display: "block" }}
                  />
                )}
                {/* тонкий разделитель между кадрами ленты */}
                {i < shown.length - 1 ? (
                  <span
                    aria-hidden
                    style={{
                      position: "absolute", right: 0, top: 0, bottom: 0, width: 1,
                      background: "rgba(255,255,255,0.7)",
                      boxShadow: "0 0 4px rgba(0,0,0,0.25)",
                    }}
                  />
                ) : null}
              </div>
            ))}
          </div>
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
          // только точки: листается свайпом (люди заходят с телефонов,
          // стрелки на обложке оказались лишними и мешали нажимать)
          <div
            aria-hidden
            style={{
              position: "absolute", left: 0, right: 0, bottom: 6,
              display: "flex", gap: 4, justifyContent: "center",
            }}
          >
            {shown.map((s, i) => (
              <span
                key={s.id}
                style={{
                  width: 6, height: 6, borderRadius: "50%",
                  background: i === current ? "var(--primary)" : "rgba(255,255,255,0.75)",
                  boxShadow: "0 0 2px rgba(0,0,0,0.4)",
                }}
              />
            ))}
          </div>
        ) : null}
      </button>
      <div style={{ padding: "10px 12px 12px", display: "flex", flexDirection: "column", gap: 8, flex: 1 }}>
        <button
          type="button"
          onClick={() => {
            api.prefetchProduct(product.id);
          markTap(product.id);
            onOpen(product.id);
          }}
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
            {product.has_variants ? t("app.product_card.39", { "0": formatMoney(product.price) }) : formatMoney(product.price)}
          </span>
          <button
            type="button"
            className="pressable"
            disabled={disabled}
            onClick={() => {
              hapticImpact("light");
              onAdd(product.id, product.default_variant_id || undefined);
            }}
            aria-label={t("app.product_card.40", { "0": product.title })}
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
