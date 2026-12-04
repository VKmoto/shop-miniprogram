import { useMemo, useRef, useState, type ReactNode } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import { MagnifyingGlass, X } from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { useApi } from "../../hooks/useApi";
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
import type { Category } from "../../lib/types";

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

export function CatalogScreen() {
  const router = useRouter();
  const { cart, add, pending } = useCart();
  const [query, setQuery] = useState("");
  const [activeCategory, setActiveCategory] = useState<string | null>(null);
  const debouncedQuery = useDebounce(query, 300);

  const { data, loading, error, reload } = useApi(() => api.catalog(), []);

  const allCategories = useMemo(
    () => (data ? flattenCategories(data.categories) : []),
    [data],
  );

  const products = useMemo(() => {
    if (!data) return [];
    const q = debouncedQuery.trim().toLowerCase();
    return data.products.filter((p) => {
      if (activeCategory && p.category_id !== activeCategory) return false;
      if (q && !p.title.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [data, debouncedQuery, activeCategory]);

  const gridRef = useRef<HTMLDivElement>(null);
  const count = products.length;
  // Virtualize only for larger lists (>50 items per spec).
  const virtualize = count > 50;
  const virtualizer = useVirtualizer({
    count: virtualize ? count : 0,
    getScrollElement: () => gridRef.current,
    estimateSize: () => 240,
    overscan: 6,
  });

  return (
    <div className="screen screen--with-nav">
      <TopBar title="Каталог" />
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
            placeholder="Поиск: мёд, чай, пастила…"
            aria-label="Поиск по каталогу"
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
              aria-label="Очистить"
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
              Все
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

        <div ref={gridRef} style={{ overflowY: "auto", maxHeight: "calc(100dvh - 220px)" }}>
          <ScreenState
            loading={loading}
            error={error}
            data={products}
            reload={reload}
            skeleton={<SkeletonList count={6} />}
            isEmpty={() => products.length === 0}
            empty={() => (
              <EmptyState
                icon={<MagnifyingGlass size={36} weight="duotone" />}
                title="Ничего не нашлось"
                description="Попробуйте другие слова или сбросьте фильтр."
              />
            )}
            content={() =>
              virtualize ? (
                <div
                  style={{
                    position: "relative",
                    height: virtualizer.getTotalSize(),
                  }}
                >
                  {virtualizer.getVirtualItems().map((vi) => {
                    const product = products[vi.index];
                    return (
                      <div
                        key={product.id}
                        data-index={vi.index}
                        ref={virtualizer.measureElement}
                        style={{
                          position: "absolute",
                          top: 0,
                          left: 0,
                          width: "100%",
                          transform: `translateY(${vi.start}px)`,
                          paddingBottom: 12,
                        }}
                      >
                        <ProductCard
                          product={product}
                          inCart={cart.items.find((i) => i.product_id === product.id)?.qty ?? 0}
                          disabled={pending}
                          onAdd={(id) => void add(id)}
                          onOpen={(id) => router.navigate(`/product/${id}`)}
                        />
                      </div>
                    );
                  })}
                </div>
              ) : (
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
                  {products.map((product) => (
                    <ProductCard
                      key={product.id}
                      product={product}
                      inCart={cart.items.find((i) => i.product_id === product.id)?.qty ?? 0}
                      disabled={pending}
                      onAdd={(id) => {
                        void add(id);
                        hapticNotify("success");
                      }}
                      onOpen={(id) => router.navigate(`/product/${id}`)}
                    />
                  ))}
                </div>
              )
            }
          />
        </div>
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
