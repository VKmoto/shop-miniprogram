import { useMemo, useState } from "react";
import { api } from "../../lib/api";
import { useApi } from "../../hooks/useApi";
import { formatMoney } from "../../lib/format";
import { hapticNotify } from "../../lib/host";
import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import { Modal } from "../../components/Modal";
import { Stepper } from "../../components/Stepper";
import type { OwnerProduct } from "../../lib/types";

/** Окно «Добавить позицию» в существующий заказ.

    Покупатель в чате попросил дослать что-то к заказу — владелица выбирает
    товар (и фасовку, если их несколько) и количество. Цена фиксируется в
    строке заказа на момент добавления.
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
  const products = useMemo(
    () => (data ?? []).filter((p) => p.is_active !== false),
    [data],
  );

  const [productId, setProductId] = useState("");
  const [variantId, setVariantId] = useState("");
  const [qty, setQty] = useState(1);
  const [busy, setBusy] = useState(false);

  const product: OwnerProduct | undefined = products.find((p) => p.id === productId);
  const variants = (product?.variants ?? []).filter((v) => v.is_active !== false);
  const chosen = variants.find((v) => v.id === variantId);
  const price = chosen?.price ?? product?.price ?? "";
  const canAdd = !!productId && (variants.length === 0 || !!variantId) && qty >= 1;

  const add = async () => {
    if (!canAdd || busy) return;
    setBusy(true);
    try {
      await api.ownerOrderAddItem(orderNumber, {
        product_id: productId,
        variant_id: variantId || undefined,
        qty,
      });
      hapticNotify("success");
      onAdded();
    } catch (e) {
      hapticNotify("error");
      alert(e instanceof Error ? e.message : "Не удалось добавить");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal open onClose={onClose} title="Добавить позицию">
      <div className="stack" style={{ gap: 12 }}>
        <label style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          <span style={{ fontSize: 13, fontWeight: 600, color: "var(--text-muted)" }}>
            Товар
          </span>
          <select
            value={productId}
            onChange={(e) => { setProductId(e.target.value); setVariantId(""); }}
            style={{
              minHeight: 48, padding: "10px 12px", fontSize: 16,
              borderRadius: "var(--radius-sm)", border: "1px solid var(--border)",
              background: "var(--surface)", color: "var(--text)",
            }}
          >
            <option value="">{data ? "Выберите товар" : "Загрузка…"}</option>
            {products.map((p) => (
              <option key={p.id} value={p.id}>{p.title}</option>
            ))}
          </select>
        </label>

        {variants.length > 0 ? (
          <label style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            <span style={{ fontSize: 13, fontWeight: 600, color: "var(--text-muted)" }}>
              Фасовка
            </span>
            <select
              value={variantId}
              onChange={(e) => setVariantId(e.target.value)}
              style={{
                minHeight: 48, padding: "10px 12px", fontSize: 16,
                borderRadius: "var(--radius-sm)", border: "1px solid var(--border)",
                background: "var(--surface)", color: "var(--text)",
              }}
            >
              <option value="">Выберите фасовку</option>
              {variants.map((v) => (
                <option key={v.id} value={v.id}>
                  {v.label} — {formatMoney(v.price)}
                  {v.stock !== null ? ` (осталось ${v.stock})` : ""}
                </option>
              ))}
            </select>
          </label>
        ) : null}

        <div className="row row--between" style={{ alignItems: "center" }}>
          <span style={{ fontWeight: 600 }}>Количество</span>
          <Stepper value={qty} onChange={setQty} min={1} max={999} />
        </div>

        {price ? (
          <div className="muted" style={{ fontSize: 13 }}>
            Цена: {formatMoney(price)} · к заказу +{formatMoney(price)} × {qty}
          </div>
        ) : null}

        <Button block disabled={!canAdd || busy} loading={busy} onClick={() => void add()}>
          Добавить в заказ
        </Button>
      </div>
    </Modal>
  );
}
