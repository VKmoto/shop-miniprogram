import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { MagnifyingGlass, X } from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { useDebounce } from "../../hooks/useDebounce";
import { useRouter } from "../../router";
import { useCart } from "../../state/cart";
import { TopBar } from "../../components/TopBar";
import { BottomNav } from "../../components/BottomNav";
import { ProductCard } from "../../components/ProductCard";
import { ScreenState } from "../../components/ScreenState";
import { EmptyState } from "../../components/EmptyState";
import { SkeletonList } from "../../components/Skeleton";
import { hapticNotify } from "../../lib/host";
import type { CatalogProduct, Category } from "../../lib/types";
import { t } from "../../lib/i18n";

const PAGE_SIZE = 12;

function flattenCategories(cats: Category[]): Category[] {
  const out: Category[] = [];
  const walk = (list: Category[]) => {
    for (const c of list) {
      out.push(c);
      if (c.children?.length) walk(c.children);
    }
  };
  walk(cats);
  return out;
}

/** Каталог грузится порциями, как в маркетплейсах:
    сначала первый экран (12 карточек), следующие — когда прокрутка подходит
    к концу. Поиск и раздел считаются на сервере, поэтому находят товар,
    который ещё не загружен. */
export function CatalogScreen() {
  const router = useRouter();
  const { cart, add, pending } = useCart();
  const [query, setQuery] = useState("");
  const [activeCategory, setActiveCategory] = useState<string | null>(null);
  const debouncedQuery = useDebounce(query, 300);

  const [products, setProducts] = useState<CatalogProduct[]>([]);
  const [categories, setCategories] = useState<Category[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [hasMore, setHasMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [nonce, setNonce] = useState(0);

  // offset и защита от гонок: при смене фильтра старые ответы игнорируем
  const offsetRef = useRef(0);
  const seqRef = useRef(0);
  const busyRef = useRef(false);

  const loadFirst = useCallback(async () => {
    const mySeq = ++seqRef.current;
    busyRef.current = false;
    offsetRef.current = 0;
    setLoading(true);
    setError(null);
    try {
      const res = await api.catalog({
        limit: PAGE_SIZE, offset: 0,
        q: debouncedQuery.trim() || undefined,
        category_id: activeCategory ?? undefined,
      });
      if (mySeq !== seqRef.current) return;
      setProducts(res.products);
      if (res.categories.length) setCategories(res.categories);
      offsetRef.current = res.products.length;
      setHasMore(Boolean(res.has_more));
    } catch (e) {
      if (mySeq === seqRef.current) {
        setError(e instanceof Error ? e.message : t("app.catalog_screen.103"));
      }
    } finally {
      if (mySeq === seqRef.current) setLoading(false);
    }
  }, [debouncedQuery, activeCategory]);

  useEffect(() => {
    void loadFirst();
  }, [loadFirst, nonce]);

  const loadMore = useCallback(async () => {
    if (busyRef.current || !hasMore || loading || loadingMore) return;
    busyRef.current = true;
    const mySeq = seqRef.current;
    setLoadingMore(true);
    try {
      const res = await api.catalog({
        limit: PAGE_SIZE, offset: offsetRef.current,
        q: debouncedQuery.trim() || undefined,
        category_id: activeCategory ?? undefined,
      });
      if (mySeq !== seqRef.current) return;
      setProducts((prev) => [...prev, ...res.products]);
      offsetRef.current += res.products.length;
      setHasMore(Boolean(res.has_more));
    } catch {
      /* тихо: повторим при следующей прокрутке */
    } finally {
      busyRef.current = false;
      setLoadingMore(false);
    }
  }, [hasMore, loading, loadingMore, debouncedQuery, activeCategory]);

  // «Догрузить, когда до конца списка осталось ~два экрана»
  const sentinelRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const node = sentinelRef.current;
    if (!node) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) void loadMore();
      },
      { rootMargin: "600px 0px" },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [loadMore]);

  const allCategories = flattenCategories(categories);

  return (
    <div className="screen screen--with-nav">
      <TopBar title={t("app.bottom_nav.5")} />
      <div className="screen__inner stack" style={{ gap: 16, paddingTop: 12 }}>
        <div style={{ position: "relative" }}>
          <span
            style={{
              position: "absolute",
              left: 12,
              top: "50%",
              transform: "translateY(-50%)",
              color: "var(--text-muted)",
            }}
          >
            <MagnifyingGlass size={20} />
          </span>
          <input
            type="search"
            inputMode="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={t("app.catalog_screen.104")}
            aria-label={t("app.catalog_screen.105")}
            style={{
              width: "100%",
              minHeight: 48,
              padding: "12px 44px",
              fontSize: 16,
              borderRadius: "var(--radius)",
              border: "1px solid var(--border)",
              background: "var(--surface)",
              color: "var(--text)",
            }}
          />
          {query ? (
            <button
              type="button"
              onClick={() => setQuery("")}
              aria-label={t("app.catalog_screen.106")}
              className="pressable"
              style={{
                position: "absolute",
                right: 6,
                top: "50%",
                transform: "translateY(-50%)",
                width: 40,
                height: 40,
                border: 0,
                background: "transparent",
                color: "var(--text-muted)",
                cursor: "pointer",
              }}
            >
              <X size={18} />
            </button>
          ) : null}
        </div>

        {allCategories.length > 0 ? (
          <div
            className="row"
            style={{ gap: 8, overflowX: "auto", paddingBottom: 4, WebkitOverflowScrolling: "touch" }}
          >
            <Chip active={activeCategory === null} onClick={() => setActiveCategory(null)}>
              {t("app.catalog_screen.107")}
            </Chip>
            {allCategories.map((c) => (
              <Chip
                key={c.id}
                active={activeCategory === c.id}
                onClick={() => setActiveCategory(activeCategory === c.id ? null : c.id)}
              >
                {c.emoji ? `${c.emoji} ` : ""}
                {c.name}
              </Chip>
            ))}
          </div>
        ) : null}

        <ScreenState
          loading={loading}
          error={error ? { title: t("app.errors.55"), message: error } : null}
          data={products}
          reload={() => setNonce((n) => n + 1)}
          skeleton={<SkeletonList count={6} />}
          isEmpty={() => products.length === 0}
          empty={() => (
            <EmptyState
              icon={<MagnifyingGlass size={36} weight="duotone" />}
              title={t("app.catalog_screen.108")}
              description={t("app.catalog_screen.109")}
            />
          )}
          content={() => (
            <>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
                {products.map((product) => (
                  <ProductCard
                    key={product.id}
                    product={product}
                    inCart={cart.items
                      .filter((i) => i.product_id === product.id)
                      .reduce((sum, i) => sum + i.qty, 0)}
                    disabled={pending}
                    onAdd={(id, variantId) => {
                      void add(id, 1, variantId);
                      hapticNotify("success");
                    }}
                    onOpen={(id) => router.navigate(`/product/${id}`)}
                  />
                ))}
              </div>
              {/* маячок: когда он попадает в зону видимости, грузим следующую порцию */}
              <div ref={sentinelRef} style={{ height: 1 }} />
              {loadingMore ? (
                <div className="muted" style={{ textAlign: "center", padding: "12px 0", fontSize: 13 }}>
                  {t("app.catalog_screen.110")}
                </div>
              ) : null}
            </>
          )}
        />
      </div>
      <BottomNav />
    </div>
  );
}

function Chip({
  active,
  onClick,
  children,
}: {
  active: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="pressable"
      style={{
        flex: "0 0 auto",
        minHeight: 40,
        padding: "0 14px",
        borderRadius: 999,
        fontSize: 14,
        fontWeight: 600,
        whiteSpace: "nowrap",
        border: `1px solid ${active ? "var(--primary)" : "var(--border)"}`,
        background: active ? "var(--primary)" : "var(--surface)",
        color: active ? "var(--primary-contrast)" : "var(--text)",
        cursor: "pointer",
      }}
    >
      {children}
    </button>
  );
}
