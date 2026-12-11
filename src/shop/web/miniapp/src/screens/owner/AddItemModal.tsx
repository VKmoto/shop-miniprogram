import { useMemo, useState } from "react";
import { Check, MagnifyingGlass } from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { useApi } from "../../hooks/useApi";
import { formatMoney } from "../../lib/format";
import { hapticImpact, hapticNotify } from "../../lib/host";
import { Button } from "../../components/Button";
import { Modal } from "../../components/Modal";
import { Stepper } from "../../components/Stepper";
import type { OwnerProduct } from "../../lib/types";
import { t } from "../../lib/i18n";

/** Окно «Добавить позицию» в существующий заказ.

    Оформлено как остальные экраны приложения (карточки + поиск), а не системным
    выпадающим списком: в вебвью мессенджеров он выглядит чужеродно и на телефоне
    неудобен.
*/
export function AddItemModal({
  orderNumber,
  onClose,
  onAdded,
}: {
  orderNumber: string;
  onClose: () => void;
  onAdded: () => void;
}) {
  const { data } = useApi(() => api.ownerProducts(), []);
  const [query, setQuery] = useState("");
  const [product, setProduct] = useState<OwnerProduct | null>(null);
  const [variantId, setVariantId] = useState("");
  const [qty, setQty] = useState(1);
  const [busy, setBusy] = useState(false);

  const products = useMemo(() => {
    const list = (data ?? []).filter((p) => p.is_active !== false);
    const q = query.trim().toLowerCase();
    if (!q) return list;
    return list.filter((p) => p.title.toLowerCase().includes(q));
  }, [data, query]);

  const variants = (product?.variants ?? []).filter((v) => v.is_active !== false);
  const chosen = variants.find((v) => v.id === variantId);
  const price = chosen?.price ?? product?.price ?? "";
  const canAdd = !!product && (variants.length === 0 || !!variantId) && qty >= 1;

  const pickProduct = (p: OwnerProduct) => {
    hapticImpact("light");
    setProduct(p);
    setVariantId("");
  };

  const add = async () => {
    if (!product || !canAdd || busy) return;
    setBusy(true);
    try {
      await api.ownerOrderAddItem(orderNumber, {
        product_id: product.id,
        variant_id: variantId || undefined,
        qty,
      });
      hapticNotify("success");
      onAdded();
    } catch (e) {
      hapticNotify("error");
      alert(e instanceof Error ? e.message : t("app.add_item_modal.178"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal open onClose={onClose} title={t("app.add_item_modal.179")}>
      <div className="stack" style={{ gap: 12 }}>
        {product === null ? (
          <>
            <label
              style={{
                display: "flex", alignItems: "center", gap: 8,
                padding: "10px 12px", minHeight: 48,
                border: "1px solid var(--border)", borderRadius: "var(--radius-sm)",
                background: "var(--surface)",
              }}
            >
              <MagnifyingGlass size={18} color="var(--text-muted)" />
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder={t("app.add_item_modal.180")}
                style={{
                  border: 0, outline: "none", background: "transparent",
                  color: "var(--text)", fontSize: 16, width: "100%",
                }}
              />
            </label>

            <div style={{ maxHeight: "52vh", overflowY: "auto" }} className="stack">
              {data === undefined ? (
                <div className="muted" style={{ fontSize: 14, padding: 8 }}>{t("app.profile_screen.157")}</div>
              ) : products.length === 0 ? (
                <div className="muted" style={{ fontSize: 14, padding: 8 }}>
                  {t("app.add_item_modal.181")}
                </div>
              ) : (
                products.map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    className="pressable"
                    onClick={() => pickProduct(p)}
                    style={{
                      display: "flex", alignItems: "center", gap: 10, width: "100%",
                      padding: "10px 8px", border: 0, background: "transparent",
                      borderBottom: "1px solid var(--border)", color: "var(--text)",
                      textAlign: "left", cursor: "pointer",
                    }}
                  >
                    <div
                      style={{
                        width: 44, height: 44, flex: "0 0 auto",
                        borderRadius: "var(--radius-sm)", overflow: "hidden",
                        background: "var(--surface-2)",
                      }}
                    >
                      {p.media?.[0]?.url ? (
                        <img
                          src={p.media[0].url}
                          alt=""
                          style={{ width: "100%", height: "100%", objectFit: "cover" }}
                        />
                      ) : null}
                    </div>
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div style={{ fontWeight: 600, fontSize: 15, lineHeight: 1.3 }}>
                        {p.title}
                      </div>
                      <div className="muted" style={{ fontSize: 13 }}>
                        {p.has_variants ? t("app.product_card.39", { "0": formatMoney(p.price) }) : formatMoney(p.price)}
                        {p.stock !== null && p.stock <= 0 ? t("app.product_screen.152") : ""}
                      </div>
                    </div>
                  </button>
                ))
              )}
            </div>
          </>
        ) : (
          <>
            <button
              type="button"
              className="pressable"
              onClick={() => { setProduct(null); setVariantId(""); }}
              style={{
                border: 0, background: "transparent", color: "var(--primary)",
                fontWeight: 700, fontSize: 14, textAlign: "left",
                padding: "2px 0", cursor: "pointer",
              }}
            >
              {t("app.add_item_modal.182")}
            </button>
            <div style={{ fontWeight: 700, fontSize: 17 }}>{product.title}</div>

            {variants.length > 0 ? (
              <div className="stack" style={{ gap: 6 }}>
                <div className="muted" style={{ fontSize: 13, fontWeight: 600 }}>{t("app.product_screen.151")}</div>
                {variants.map((v) => {
                  const active = v.id === variantId;
                  const soldOut = v.stock !== null && v.stock <= 0;
                  return (
                    <button
                      key={v.id}
                      type="button"
                      className="pressable"
                      disabled={soldOut}
                      onClick={() => { hapticImpact("light"); setVariantId(v.id); }}
                      style={{
                        display: "flex", alignItems: "center", gap: 10, width: "100%",
                        padding: "10px 12px", textAlign: "left", cursor: soldOut ? "default" : "pointer",
                        borderRadius: "var(--radius-sm)",
                        border: `1px solid ${active ? "var(--primary)" : "var(--border)"}`,
                        background: "var(--surface)", color: "var(--text)",
                        opacity: soldOut ? 0.55 : 1,
                      }}
                    >
                      <div style={{ flex: 1, minWidth: 0 }}>
                        <div style={{ fontWeight: 600 }}>{v.label}</div>
                        <div className="muted" style={{ fontSize: 13 }}>
                          {formatMoney(v.price)}
                          {v.stock !== null ? soldOut ? t("app.product_screen.152") : t("app.product_screen.153", { "0": v.stock }) : ""}
                        </div>
                      </div>
                      {active ? <Check size={18} weight="bold" color="var(--primary)" /> : null}
                    </button>
                  );
                })}
              </div>
            ) : null}

            <div className="row row--between" style={{ alignItems: "center" }}>
              <span style={{ fontWeight: 600 }}>{t("app.stepper.41")}</span>
              <Stepper value={qty} onChange={setQty} min={1} max={999} />
            </div>

            {price ? (
              <div className="muted" style={{ fontSize: 13 }}>
                {t("app.add_item_modal.183")}{formatMoney(price)} × {qty}
              </div>
            ) : null}

            <Button block disabled={!canAdd || busy} loading={busy} onClick={() => void add()}>
              {t("app.add_item_modal.184")}
            </Button>
          </>
        )}
      </div>
    </Modal>
  );
}
