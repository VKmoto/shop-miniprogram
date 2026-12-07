import { useRef, useState } from "react";
import { Upload, Trash, Camera } from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { useApi } from "../../hooks/useApi";
import { hapticNotify } from "../../lib/host";
import { showToast } from "../../lib/toast";
import { useRouter } from "../../router";
import { AdminShell } from "./AdminShell";
import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import { SelectField } from "../../components/SelectField";
import { ScreenState } from "../../components/ScreenState";
import { SkeletonText } from "../../components/Skeleton";
import { categoryOptions } from "../../lib/categories";
import type { OwnerProduct } from "../../lib/types";

export function AdminProductEditScreen({ id }: { id: string }) {
  const { data, loading, error, reload } = useApi<OwnerProduct>(async () => {
    const list = await api.ownerProducts();
    const found = list.find((p) => p.id === id);
    if (!found) throw Object.assign(new Error("Товар не найден"), { status: 404 });
    return found;
  }, [id]);

  return (
    <AdminShell title="Товар" back>
      <ScreenState
        loading={loading}
        error={error}
        data={data}
        reload={reload}
        skeleton={<SkeletonText lines={6} />}
        empty={() => <div className="muted">Товар не найден</div>}
        content={(product) => {
          // key by id so editing a different product remounts local state
          return <EditBody key={product.id} id={product.id} initial={product} onSaved={reload} />;
        }}
      />
    </AdminShell>
  );
}

function EditBody({
  id,
  initial,
  onSaved,
}: {
  id: string;
  initial: { title: string; description: string; price: string; stock: number | null; media: { id: string; kind: string; url: string }[]; category_id: string };
  onSaved: () => void;
}) {
  const [title, setTitle] = useState(initial.title);
  const [description, setDescription] = useState(initial.description);
  const [price, setPrice] = useState(initial.price);
  const [stock, setStock] = useState(initial.stock === null ? "" : String(initial.stock));
  const [categoryId, setCategoryId] = useState(initial.category_id);
  const [busy, setBusy] = useState(false);
  // Фото, которое не открылось (сервер не смог отдать картинку). Показываем
  // значок вместо «битой» картинки и подсказку — иначе человек видит пустое
  // место и не понимает, что случилось.
  const [broken, setBroken] = useState<string[]>([]);
  const fileRef = useRef<HTMLInputElement>(null);
  const router = useRouter();
  const { data: categories } = useApi(() => api.ownerCategories(), []);

  const priceOk = /^\d+(\.\d{1,2})?$/.test(price.trim());
  const valid = title.trim().length >= 2 && priceOk;

  const save = async () => {
    if (!valid || busy) return;
    setBusy(true);
    try {
      await api.ownerPatchProduct(id, {
        title: title.trim(),
        description: description.trim(),
        price: price.trim(),
        stock: stock.trim() === "" ? null : Number(stock.trim()),
        category_id: categoryId,
      });
      hapticNotify("success");
      // Сохранение закончено — возвращаемся в список товаров и подтверждаем
      // действие сообщением: иначе непонятно, применилось ли изменение.
      showToast("Товар сохранён");
      router.navigate("/admin/products");
    } catch (e) {
      hapticNotify("error");
      alert(e instanceof Error ? e.message : "Ошибка");
    } finally {
      setBusy(false);
    }
  };

  const upload = async (file: File) => {
    setBusy(true);
    try {
      await api.ownerUploadMedia(id, file);
      hapticNotify("success");
      showToast("Фото добавлено");
      onSaved();
    } catch (e) {
      hapticNotify("error");
      alert(e instanceof Error ? e.message : "Ошибка загрузки");
    } finally {
      setBusy(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  };

  return (
    <div className="stack" style={{ gap: 16 }}>
      <div className="card stack" style={{ padding: 14, gap: 12 }}>
        <Field label="Название" required value={title} onChange={setTitle} />
        <SelectField
          label="Раздел"
          value={categoryId}
          onChange={setCategoryId}
          options={categories ? categoryOptions(categories) : []}
          emptyLabel={categories === undefined ? "Загрузка…" : "Без раздела"}
        />
        <Field label="Описание" value={description} onChange={setDescription} multiline />
        <Field label="Цена, ₽" required inputMode="decimal" value={price} onChange={setPrice}
          error={price && !priceOk ? "Формат: 450.00" : undefined}
          validate={(v) => (/^\d+(\.\d{1,2})?$/.test(v.trim()) ? null : "Формат: 450.00")} />
        <Field label="Остаток (пусто = под заказ)" inputMode="numeric" value={stock} onChange={setStock} />
        <Button block disabled={!valid || busy} loading={busy} onClick={() => void save()}>Сохранить</Button>
      </div>

      <div className="card stack" style={{ padding: 14, gap: 10 }}>
        <div className="section-title" style={{ marginBottom: 0 }}>Медиа</div>
        {initial.media.length === 0 ? <div className="muted" style={{ fontSize: 14 }}>Нет фото</div> : null}
        <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
          {initial.media.map((m) => (
            <div key={m.id} style={{ position: "relative", width: 84, height: 84, borderRadius: "var(--radius-sm)", overflow: "hidden", background: "var(--surface-2)" }}>
              {m.kind === "photo" ? (
                <img src={m.url} alt="" style={{ width: "100%", height: "100%", objectFit: "cover" }}
                  onError={() => setBroken((prev) => (prev.includes(m.id) ? prev : [...prev, m.id]))} />
              ) : (
                <div style={{ width: "100%", height: "100%", display: "flex", alignItems: "center", justifyContent: "center" }}>
                  <Camera size={24} color="var(--text-muted)" />
                </div>
              )}
              {broken.includes(m.id) ? (
                <div style={{ position: "absolute", inset: 0, display: "flex", alignItems: "center", justifyContent: "center", background: "var(--surface-2)", color: "var(--text-muted)" }}>
                  <Camera size={24} />
                </div>
              ) : null}
              <button type="button" aria-label="Удалить медиа" className="pressable"
                onClick={async () => { try { await api.ownerDeleteMedia(m.id); onSaved(); } catch { hapticNotify("error"); } }}
                style={{ position: "absolute", top: 2, right: 2, width: 28, height: 28, border: 0, borderRadius: 6, background: "rgba(0,0,0,0.55)", color: "#fff", cursor: "pointer", display: "flex", alignItems: "center", justifyContent: "center" }}>
                <Trash size={16} />
              </button>
            </div>
          ))}
          <button type="button" aria-label="Загрузить фото" className="pressable" disabled={busy}
            onClick={() => fileRef.current?.click()}
            style={{ width: 84, height: 84, borderRadius: "var(--radius-sm)", border: "1px dashed var(--border)", background: "var(--surface)", color: "var(--text-muted)", cursor: "pointer", display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: 4 }}>
            <Upload size={22} />
            <span style={{ fontSize: 11 }}>Фото</span>
          </button>
        </div>
        <input ref={fileRef} type="file" accept="image/*,video/*" hidden
          onChange={(e) => { const f = e.target.files?.[0]; if (f) void upload(f); }} />
        {broken.length > 0 ? (
          <div style={{ fontSize: 13, color: "var(--text-muted)" }}>
            Одно из фото не открывается. Удалите его (корзина) и загрузите заново.
          </div>
        ) : null}
      </div>
    </div>
  );
}
