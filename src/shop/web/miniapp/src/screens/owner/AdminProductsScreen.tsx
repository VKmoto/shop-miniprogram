import { useState } from "react";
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
import type { Category } from "../../lib/types";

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
  const [adding, setAdding] = useState(false);
  const [stockOpen, setStockOpen] = useState(false);

  return (
    <AdminShell title="Товары"
      right={
        <div className="row" style={{ gap: 6, marginRight: 8 }}>
          {/* Остатки — рядом с «Добавить»: владелица ищет их именно в товарах */}
          <Button size="sm" variant="secondary" icon={<ClipboardText size={16} />}
            onClick={() => setStockOpen(true)}>
            Остатки
          </Button>
          <Button size="sm" icon={<Plus size={18} />} onClick={() => setAdding(true)}>
            Добавить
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
        empty={() => <EmptyState title="Товаров нет" description="Добавьте первый товар." />}
        content={(list) => (
          <div className="card" style={{ overflow: "hidden" }}>
            {list.map((p, idx) => (
              <div key={p.id} style={{ borderBottom: idx === list.length - 1 ? "none" : "1px solid var(--border)" }}>
                <ListRow
                  onClick={() => router.navigate(`/admin/product/${p.id}`)}
                  title={<span style={{ opacity: p.is_active ? 1 : 0.5 }}>{p.title}</span>}
                  subtitle={`${formatMoney(p.price)} · ${p.stock === null ? "под заказ" : `в наличии ${p.stock}`}${p.is_active ? "" : " · скрыт"}`}
                  right={
                    <div className="row" style={{ gap: 4 }} onClick={(e) => e.stopPropagation()}>
                      <button type="button" aria-label={p.is_active ? "Скрыть" : "Показать"} className="pressable"
                        style={{ width: 44, height: 44, border: 0, background: "transparent", color: "var(--text-muted)", cursor: "pointer" }}
                        onClick={async (e) => {
                          e.stopPropagation();
                          try { p.is_active ? await api.ownerHideProduct(p.id) : await api.ownerShowProduct(p.id); reload(); } catch { hapticNotify("error"); }
                        }}>
                        {p.is_active ? <EyeSlash size={20} /> : <Eye size={20} />}
                      </button>
                      <button type="button" aria-label="Удалить" className="pressable"
                        style={{ width: 44, height: 44, border: 0, background: "transparent", color: "var(--danger)", cursor: "pointer" }}
                        onClick={async (e) => {
                          e.stopPropagation();
                          if (!confirm(`Удалить «${p.title}»?`)) return;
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
        )}
      />
      {adding ? <AddProductModal onClose={() => setAdding(false)} onCreated={() => { setAdding(false); reload(); }} /> : null}
      {stockOpen ? <StockModal onClose={() => setStockOpen(false)} /> : null}
    </AdminShell>
  );
}

function AddProductModal({ onClose, onCreated }: { onClose: () => void; onCreated: () => void }) {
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
      await api.ownerCreateProduct({
        title: title.trim(),
        description: description.trim(),
        price: price.trim(),
        category_id: categoryId,
        stock: stock.trim() === "" ? null : Number(stock.trim()),
      });
      hapticNotify("success");
      onCreated();
    } catch (e) {
      hapticNotify("error");
      alert(e instanceof Error ? e.message : "Ошибка");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal open onClose={onClose} title="Новый товар">
      <div className="stack" style={{ gap: 12 }}>
        <Field label="Название" required value={title} onChange={setTitle} />
        <SelectField
          label="Раздел"
          value={categoryId}
          onChange={setCategoryId}
          options={categories ? categoryOptions(categories) : []}
          emptyLabel={categories === null ? "Загрузка…" : "Без раздела"}
          hint="Разделы создают во вкладке «Разделы»."
        />
        <Field label="Описание" value={description} onChange={setDescription} multiline />
        <Field label="Цена, ₽" required inputMode="decimal" value={price} onChange={setPrice}
          error={price && !priceOk ? "Формат: 450.00" : undefined} validate={(v) => (/^\d+(\.\d{1,2})?$/.test(v.trim()) ? null : "Формат: 450.00")} hint="Например 450.00" />
        <Field label="Остаток (пусто = под заказ)" inputMode="numeric" value={stock} onChange={setStock} />
        <Button block disabled={!valid || busy} loading={busy} onClick={() => void submit()}>Создать</Button>
      </div>
    </Modal>
  );
}
