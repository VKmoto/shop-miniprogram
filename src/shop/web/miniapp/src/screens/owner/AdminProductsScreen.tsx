import { useEffect, useRef, useState } from "react";
import { EyeSlash, Eye, Plus, Trash, ClipboardText } from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { useApi } from "../../hooks/useApi";
import { formatMoney } from "../../lib/format";
import { hapticNotify } from "../../lib/host";
import { useRouter } from "../../router";
import { AdminShell } from "./AdminShell";
import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import { SelectField } from "../../components/SelectField";
import { ListRow } from "../../components/ListRow";
import { Modal } from "../../components/Modal";
import { ScreenState } from "../../components/ScreenState";
import { SkeletonList } from "../../components/Skeleton";
import { EmptyState } from "../../components/EmptyState";
import { StockModal } from "./StockModal";
import type { Category, OwnerProduct } from "../../lib/types";
import { t } from "../../lib/i18n";

/** Плоский список дерева → опции селекта с отступами уровня. */
function categoryOptions(cats: Category[]): { value: string; label: string }[] {
  const out: { value: string; label: string }[] = [];
  const walk = (list: Category[], depth: number) => {
    for (const c of list) {
      out.push({ value: c.id, label: `${"— ".repeat(depth)}${c.emoji ? `${c.emoji} ` : ""}${c.name}` });
      walk(c.children ?? [], depth + 1);
    }
  };
  walk(cats, 0);
  return out;
}

export function AdminProductsScreen() {
  const router = useRouter();
  const { data, loading, error, reload } = useApi(() => api.ownerProducts(), []);
  const [stockOpen, setStockOpen] = useState(false);

  // Порядок товаров: локальная копия списка, которую меняем при перетаскивании,
  // и сохраняем на сервере (position). Каталог сортируется по тому же полю.
  const [ordered, setOrdered] = useState<OwnerProduct[] | null>(null);
  const orderedRef = useRef<OwnerProduct[] | null>(null);
  const [dragId, setDragId] = useState<string | null>(null);
  const dragIdRef = useRef<string | null>(null);
  const pressRef = useRef<{ timer: number; x: number; y: number } | null>(null);
  const didDragRef = useRef(false);

  useEffect(() => {
    if (data) {
      orderedRef.current = data;
      setOrdered(data);
    }
  }, [data]);

  const cancelPress = () => {
    if (pressRef.current) {
      window.clearTimeout(pressRef.current.timer);
      pressRef.current = null;
    }
  };

  const blockTouch = (ev: TouchEvent) => {
    if (dragIdRef.current) ev.preventDefault();
  };

  const onGlobalMove = (ev: PointerEvent) => {
    const press = pressRef.current;
    if (!dragIdRef.current) {
      // Ещё не долгое нажатие: если палец сдвинулся — человек листает список.
      if (press && Math.abs(ev.clientY - press.y) > 10) cancelPress();
      return;
    }
    ev.preventDefault();
    didDragRef.current = true;
    const el = document.elementFromPoint(ev.clientX, ev.clientY) as HTMLElement | null;
    const targetId = el?.closest("[data-product-id]")?.getAttribute("data-product-id") ?? null;
    const list = orderedRef.current;
    const id = dragIdRef.current;
    if (!list || !targetId || targetId === id) return;
    const from = list.findIndex((item) => item.id === id);
    const to = list.findIndex((item) => item.id === targetId);
    if (from < 0 || to < 0 || from === to) return;
    const next = [...list];
    const [moved] = next.splice(from, 1);
    next.splice(to, 0, moved);
    orderedRef.current = next;
    setOrdered(next);
  };

  const onGlobalUp = async () => {
    window.removeEventListener("pointermove", onGlobalMove);
    window.removeEventListener("pointerup", onGlobalUp);
    window.removeEventListener("pointercancel", onGlobalUp);
    window.removeEventListener("touchmove", blockTouch);
    cancelPress();
    const wasDragging = Boolean(dragIdRef.current) && didDragRef.current;
    dragIdRef.current = null;
    setDragId(null);
    if (wasDragging) {
      const ids = (orderedRef.current ?? []).map((item) => item.id);
      try {
        await api.ownerReorderProducts(ids);
        hapticNotify("success");
      } catch {
        hapticNotify("error");
        reload();
      }
      window.setTimeout(() => { didDragRef.current = false; }, 350);
    } else {
      window.setTimeout(() => { didDragRef.current = false; }, 50);
    }
  };

  const beginPress = (ev: React.PointerEvent, id: string) => {
    if (ev.pointerType === "mouse" && ev.button !== 0) return;
    cancelPress();
    didDragRef.current = false;
    const x = ev.clientX;
    const y = ev.clientY;
    const timer = window.setTimeout(() => {
      pressRef.current = null;
      dragIdRef.current = id;
      setDragId(id);
      hapticNotify("warning");
    }, 450);
    pressRef.current = { timer, x, y };
    window.addEventListener("pointermove", onGlobalMove, { passive: false });
    window.addEventListener("pointerup", onGlobalUp);
    window.addEventListener("pointercancel", onGlobalUp);
    window.addEventListener("touchmove", blockTouch, { passive: false });
  };

  return (
    <AdminShell title={t("app.admin_new_order_screen.232")}
      right={
        <div className="row" style={{ gap: 6, marginRight: 8 }}>
          {/* Остатки — рядом с «Добавить»: владелица ищет их именно в товарах */}
          <Button size="sm" variant="secondary" icon={<ClipboardText size={16} />}
            onClick={() => setStockOpen(true)}>
            {t("app.admin_products_screen.321")}
          </Button>
          <Button size="sm" icon={<Plus size={18} />} onClick={() => router.navigate("/admin/products/new")}>
            {t("app.admin_categories_screen.194")}
          </Button>
        </div>
      }>
      <ScreenState
        loading={loading}
        error={error}
        data={data}
        reload={reload}
        skeleton={<SkeletonList />}
        isEmpty={(list) => list.length === 0}
        empty={() => <EmptyState title={t("app.admin_products_screen.322")} description={t("app.admin_products_screen.323")} />}
        content={(list) => {
          const rows = ordered && ordered.length === list.length ? ordered : list;
          return (
          <div className="card" style={{ overflow: "hidden" }}>
            <div className="muted" style={{ fontSize: 12, padding: "10px 12px 0" }}>
              {t("app.admin_products_screen.reorder_hint")}
            </div>
            {rows.map((p, idx) => (
              <div
                key={p.id}
                data-product-id={p.id}
                onPointerDown={(e) => beginPress(e, p.id)}
                onClickCapture={(e) => {
                  if (didDragRef.current) {
                    e.preventDefault();
                    e.stopPropagation();
                  }
                }}
                style={{
                  borderBottom: idx === rows.length - 1 ? "none" : "1px solid var(--border)",
                  opacity: dragId === p.id ? 0.55 : 1,
                  transform: dragId === p.id ? "scale(1.02)" : undefined,
                  transition: "transform 120ms ease, opacity 120ms ease",
                  background: dragId === p.id ? "var(--surface-2)" : undefined,
                  touchAction: dragId === p.id ? "none" : "pan-y",
                }}
              >
                <ListRow
                  onClick={() => router.navigate(`/admin/product/${p.id}`)}
                  title={<span style={{ opacity: p.is_active ? 1 : 0.5 }}>{p.title}</span>}
                  subtitle={t("app.admin_orders_screen.273", { "0": formatMoney(p.price), "1": p.stock === null ? t("app.admin_products_screen.324") : t("app.admin_products_screen.325", { "0": p.stock }), "2": p.is_active ? "" : t("app.admin_products_screen.326") })}
                  right={
                    <div className="row" style={{ gap: 4 }} onClick={(e) => e.stopPropagation()}>
                      <button type="button" aria-label={p.is_active ? t("app.admin_products_screen.327") : t("app.admin_products_screen.328")} className="pressable"
                        style={{ width: 44, height: 44, border: 0, background: "transparent", color: "var(--text-muted)", cursor: "pointer" }}
                        onClick={async (e) => {
                          e.stopPropagation();
                          try { p.is_active ? await api.ownerHideProduct(p.id) : await api.ownerShowProduct(p.id); reload(); } catch { hapticNotify("error"); }
                        }}>
                        {p.is_active ? <Eye size={20} /> : <EyeSlash size={20} />}
                      </button>
                      <button type="button" aria-label={t("app.admin_payment_details_screen.282")} className="pressable"
                        style={{ width: 44, height: 44, border: 0, background: "transparent", color: "var(--danger)", cursor: "pointer" }}
                        onClick={async (e) => {
                          e.stopPropagation();
                          if (!confirm(t("app.admin_products_screen.329", { "0": p.title }))) return;
                          try { await api.ownerDeleteProduct(p.id); hapticNotify("success"); reload(); } catch { hapticNotify("error"); }
                        }}>
                        <Trash size={20} />
                      </button>
                    </div>
                  }
                  style={{ borderRadius: 0 }}
                />
              </div>
            ))}
          </div>
          );
        }}
      />
            {stockOpen ? <StockModal onClose={() => setStockOpen(false)} /> : null}
    </AdminShell>
  );
}

function AddProductModal({ onClose, onCreated }: { onClose: () => void; onCreated: (id: string) => void }) {
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [price, setPrice] = useState("");
  const [stock, setStock] = useState("");
  const [categoryId, setCategoryId] = useState("");
  const [busy, setBusy] = useState(false);

  // дерево разделов тянем один раз при открытии — владелица выбирает сама
  // (раньше товар молча попадал в первый попавшийся раздел)
  const { data: categories } = useApi(() => api.ownerCategories(), []);

  const priceOk = /^\d+(\.\d{1,2})?$/.test(price.trim());
  const valid = title.trim().length >= 2 && priceOk;

  const submit = async () => {
    if (!valid || busy) return;
    setBusy(true);
    try {
      const created = await api.ownerCreateProduct({
        title: title.trim(),
        description: description.trim(),
        price: price.trim(),
        category_id: categoryId,
        stock: stock.trim() === "" ? null : Number(stock.trim()),
      });
      hapticNotify("success");
      onCreated(created.id);
    } catch (e) {
      hapticNotify("error");
      alert(e instanceof Error ? e.message : t("app.errors.55"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal open onClose={onClose} title={t("app.admin_products_screen.330")}>
      <div className="stack" style={{ gap: 12 }}>
        <Field label={t("app.admin_categories_screen.203")} required value={title} onChange={setTitle} />
        <SelectField
          label={t("app.admin_categories_screen.200")}
          value={categoryId}
          onChange={setCategoryId}
          options={categories ? categoryOptions(categories) : []}
          emptyLabel={categories === null ? t("app.profile_screen.157") : t("app.admin_product_edit_screen.295")}
          hint={t("app.admin_products_screen.331")}
        />
        <Field label={t("app.admin_product_edit_screen.296")} value={description} onChange={setDescription} multiline />
        <Field label={t("app.admin_product_edit_screen.297")} required inputMode="decimal" value={price} onChange={setPrice}
          error={price && !priceOk ? t("app.admin_product_edit_screen.298") : undefined} validate={(v) => (/^\d+(\.\d{1,2})?$/.test(v.trim()) ? null : t("app.admin_product_edit_screen.298"))} hint={t("app.admin_products_screen.332")} />
        <Field label={t("app.admin_product_edit_screen.299")} inputMode="numeric" value={stock} onChange={setStock} />
        <Button block disabled={!valid || busy} loading={busy} onClick={() => void submit()}>{t("app.admin_categories_screen.209")}</Button>
      </div>
    </Modal>
  );
}
