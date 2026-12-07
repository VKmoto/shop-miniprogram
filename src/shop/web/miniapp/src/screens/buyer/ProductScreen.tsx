import { useState } from "react";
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

export function ProductScreen({ id }: { id: string }) {
  const router = useRouter();
  const { add, pending } = useCart();
  const [qty, setQty] = useState(1);
  const [active, setActive] = useState(0);
  // Какие вложения не открылись: показываем значок вместо битой картинки.
  const [failed, setFailed] = useState<string[]>([]);

  const { data, loading, error, reload } = useApi(() => api.product(id), [id]);

  const addAndBack = async () => {
    await add(id, qty);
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
        content={(product) => {
          const media = product.media ?? [];
          const current = media[active];
          const outOfStock = product.stock !== null && product.stock <= 0;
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
                      <video src={current.url} controls style={{ width: "100%", height: "100%" }} />
                    ) : (
                      <img
                        src={current.url}
                        alt={product.title}
                        onError={() => setFailed((prev) => (prev.includes(current.id) ? prev : [...prev, current.id]))}
                        style={{ width: "100%", height: "100%", objectFit: "cover" }}
                      />
                    )
                  ) : (
                    <Package size={48} weight="duotone" color="var(--text-muted)" />
                  )}
                </div>

                {media.length > 1 ? (
                  <div className="row" style={{ gap: 8, overflowX: "auto" }}>
                    {media.map((m, i) => (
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
                    <div className="row row--between">
                      <h2 style={{ margin: 0, fontSize: 22, fontWeight: 800 }}>{product.title}</h2>
                    </div>
                    <div className="price" style={{ fontSize: 24 }}>
                      {formatMoney(product.price)}
                    </div>
                    {product.stock !== null ? (
                      <div className="muted" style={{ fontSize: 14 }}>
                        {outOfStock ? "Нет в наличии" : `В наличии: ${product.stock} шт`}
                      </div>
                    ) : (
                      <div className="muted" style={{ fontSize: 14 }}>
                        Под заказ
                      </div>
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
                  </div>
                </div>
              </div>

              <div className="sticky-cta">
                <div className="sticky-cta__inner">
                  <Button
                    block
                    size="lg"
                    disabled={pending || outOfStock}
                    loading={pending}
                    icon={<ShoppingCart size={20} weight="bold" />}
                    onClick={() => void addAndBack()}
                  >
                    {outOfStock ? "Нет в наличии" : `В корзину · ${formatMoney(product.price)}`}
                  </Button>
                </div>
              </div>
            </>
          );
        }}
      />
    </div>
  );
}
