import { useMemo, useRef, useState } from "react";
import { Plus, Trash, Upload } from "@phosphor-icons/react";
import { api, MEDIA_LIMITS_MB, uploadProductMedia } from "../../lib/api";
import { useApi } from "../../hooks/useApi";
import { hapticNotify } from "../../lib/host";
import { showToast } from "../../lib/toast";
import { useRouter } from "../../router";
import { AdminShell } from "./AdminShell";
import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import { SelectField } from "../../components/SelectField";
import type { Category } from "../../lib/types";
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

interface NewVariant {
  key: string;
  label: string;
  price: string;
  stock: string;
  photo?: File;
}

const PRICE_RE = /^\d+(\.\d{1,2})?$/;

/**
 * Создание товара со ВСЕМ тем же, что есть в редактировании: фото/видео,
 * фасовки (с фото), раздел, цена, остаток. Сначала всё собирается локально,
 * а при «Создать» товар создаётся, затем в него загружаются файлы и фасовки.
 */
export function AdminProductCreateScreen() {
  const router = useRouter();
  const { data: categories } = useApi(() => api.ownerCategories(), []);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [price, setPrice] = useState("");
  const [stock, setStock] = useState("");
  const [categoryId, setCategoryId] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [variants, setVariants] = useState<NewVariant[]>([]);
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState<number | null>(null);
  const [status, setStatus] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);

  const priceOk = PRICE_RE.test(price.trim());
  const variantsOk = variants.every((v) => v.label.trim().length > 0 && PRICE_RE.test(v.price.trim()));
  // Если есть фасовки — цена и остаток задаются у них (как в редактировании),
  // цену товара берём минимальную. Без фасовок цена обязательна, остаток — нет:
  // пустое поле означает «под заказ».
  const valid =
    title.trim().length >= 2 && categoryId !== "" && variantsOk
    && (variants.length > 0 || priceOk);

  const previews = useMemo(
    () => files.map((f) => ({ file: f, url: f.type.startsWith("image/") ? URL.createObjectURL(f) : "" })),
    [files],
  );

  const addFiles = (picked: File[]) => {
    const accepted: File[] = [];
    for (const file of picked) {
      const video = file.type.startsWith("video/") || /\.(mp4|mov|webm|mkv)$/i.test(file.name);
      const limit = (video ? MEDIA_LIMITS_MB.video : MEDIA_LIMITS_MB.photo) * 1024 * 1024;
      if (file.size > limit) {
        alert(t("app.admin_product_create.too_big", { "0": file.name }));
        continue;
      }
      accepted.push(file);
    }
    if (accepted.length) setFiles((prev) => [...prev, ...accepted]);
  };

  const addVariant = () => {
    setVariants((prev) => [
      ...prev,
      { key: `${Date.now()}-${prev.length}`, label: "", price: price.trim(), stock: "" },
    ]);
  };

  const submit = async () => {
    if (!valid || busy) return;
    setBusy(true);
    setProgress(0);
    try {
      const variantPrices = variants.map((v) => Number(v.price.trim()));
      const basePrice = variants.length > 0
        ? String(Math.min(...variantPrices))
        : price.trim();
      const created = await api.ownerCreateProduct({
        title: title.trim(),
        description: description.trim(),
        price: basePrice,
        category_id: categoryId,
        // Остаток необязателен: пусто — товар «под заказ» (stock = null).
        stock: variants.length > 0 || stock.trim() === "" ? null : Number(stock.trim()),
      });
      const pid = created.id;

      // Файлы товара — по очереди, как в редакторе (≤8 МБ одним запросом,
      // больше — кусками; так делает uploadProductMedia).
      setStatus(t("app.admin_product_create.uploading_media"));
      for (let i = 0; i < files.length; i += 1) {
        await uploadProductMedia(pid, files[i], (p) =>
          setProgress(Math.round(((i + p / 100) / Math.max(1, files.length)) * 100)),
        );
      }

      // Фасовки создаём после товара: им нужен его id. Сначала сама фасовка,
      // потом (если выбрано) её фото.
      if (variants.length) setStatus(t("app.admin_product_create.uploading_variants"));
      for (const v of variants) {
        const res = await api.ownerAddVariant(pid, {
          label: v.label.trim(),
          price: v.price.trim(),
          stock: v.stock.trim() === "" ? null : Number(v.stock.trim()),
        });
        if (v.photo) await api.ownerVariantPhoto(res.id, v.photo);
      }

      hapticNotify("success");
      showToast(t("app.admin_product_create.created"));
      // Всё сохранено при создании: закрываем экран и возвращаемся в список
      // товаров. Не в карточку — там кнопка «Сохранить» дублировала бы уже
      // выполненное действие.
      router.navigate("/admin/products");
    } catch (e) {
      hapticNotify("error");
      // Товар мог успеть создаться: не теряем его — открываем редактор.
      alert(e instanceof Error ? e.message : t("app.errors.55"));
    } finally {
      setBusy(false);
      setProgress(null);
      setStatus("");
    }
  };

  return (
    <AdminShell title={t("app.admin_products_screen.330")} back>
      <div className="stack" style={{ gap: 16 }}>
        <div className="card stack" style={{ padding: 14, gap: 12 }}>
          <Field label={t("app.admin_categories_screen.203")} required value={title} onChange={setTitle} />
          <SelectField
            label={t("app.admin_categories_screen.200")}
            required
            value={categoryId}
            onChange={setCategoryId}
            options={categories ? categoryOptions(categories) : []}
            emptyLabel={categories === undefined ? t("app.profile_screen.157") : t("app.admin_product_edit_screen.choose_category")}
            hint={categories && categories.length === 0 ? t("app.admin_product_create.no_categories") : undefined}
          />
          <Field label={t("app.admin_product_edit_screen.296")} value={description} onChange={setDescription} multiline />
          {variants.length === 0 ? (
            <>
              <Field label={t("app.admin_product_edit_screen.297")} required inputMode="decimal" value={price} onChange={setPrice}
                error={price && !priceOk ? t("app.admin_product_edit_screen.298") : undefined} />
              <Field
                label={t("app.admin_product_edit_screen.299")}
                hint={t("app.admin_product_create.stock_optional")}
                inputMode="numeric"
                value={stock}
                onChange={setStock}
              />
            </>
          ) : (
            <div className="muted" style={{ fontSize: 13 }}>
              {t("app.admin_product_edit_screen.300")}
            </div>
          )}
        </div>

        <div className="card stack" style={{ padding: 14, gap: 10 }}>
          <div className="section-title" style={{ marginBottom: 0 }}>{t("app.admin_product_edit_screen.313")}</div>
          <div className="muted" style={{ fontSize: 13 }}>{t("app.admin_product_edit_screen.variants_hint")}</div>
          {variants.map((v) => (
            <div key={v.key} className="card stack" style={{ padding: 10, gap: 8, background: "var(--surface-2)" }}>
              <div className="row row--between" style={{ gap: 8 }}>
                <div style={{ flex: 1 }}>
                  <Field
                    label={t("app.admin_categories_screen.203")}
                    value={v.label}
                    onChange={(next) => setVariants((prev) => prev.map((x) => (x.key === v.key ? { ...x, label: next } : x)))}
                  />
                </div>
                <button
                  type="button"
                  aria-label={t("app.admin_product_create.variant_remove")}
                  className="pressable"
                  onClick={() => setVariants((prev) => prev.filter((x) => x.key !== v.key))}
                  style={{ width: 44, height: 44, border: 0, background: "transparent", color: "var(--danger)", cursor: "pointer" }}
                >
                  <Trash size={18} />
                </button>
              </div>
              <div className="row" style={{ gap: 8 }}>
                <div style={{ flex: 1 }}>
                  <Field
                    label={t("app.admin_product_edit_screen.297")}
                    inputMode="decimal"
                    value={v.price}
                    onChange={(next) => setVariants((prev) => prev.map((x) => (x.key === v.key ? { ...x, price: next } : x)))}
                  />
                </div>
                <div style={{ flex: 1 }}>
                  <Field
                    label={t("app.admin_product_edit_screen.299")}
                    inputMode="numeric"
                    value={v.stock}
                    onChange={(next) => setVariants((prev) => prev.map((x) => (x.key === v.key ? { ...x, stock: next } : x)))}
                  />
                </div>
              </div>
              <label
                className="pressable"
                style={{
                  display: "flex", alignItems: "center", gap: 8, minHeight: 44,
                  padding: "8px 12px", borderRadius: "var(--radius-sm)",
                  border: "1px dashed var(--border)", cursor: "pointer", fontSize: 14,
                }}
              >
                <Upload size={18} />
                <span style={{ flex: 1, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  {v.photo ? v.photo.name : t("app.admin_product_create.variant_photo")}
                </span>
                <input
                  type="file"
                  accept="image/*"
                  hidden
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (!f) return;
                    setVariants((prev) => prev.map((x) => (x.key === v.key ? { ...x, photo: f } : x)));
                  }}
                />
              </label>
            </div>
          ))}
          <Button variant="secondary" icon={<Plus size={18} />} onClick={addVariant}>
            {t("app.admin_product_create.variant_add")}
          </Button>
        </div>

        <div className="card stack" style={{ padding: 14, gap: 10 }}>
          <div className="section-title" style={{ marginBottom: 0 }}>{t("app.admin_product_edit_screen.301")}</div>
          <div className="muted" style={{ fontSize: 12 }}>{t("app.admin_product_edit_screen.limits_hint")}</div>
          {previews.length === 0 ? (
            <div className="muted" style={{ fontSize: 14 }}>{t("app.admin_product_create.media_empty")}</div>
          ) : null}
          <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
            {previews.map((p, i) => (
              <div
                key={`${p.file.name}-${i}`}
                style={{ position: "relative", width: 84, height: 84, borderRadius: "var(--radius-sm)", overflow: "hidden", background: "var(--surface-2)" }}
              >
                {p.url ? (
                  <img src={p.url} alt="" style={{ width: "100%", height: "100%", objectFit: "cover" }} />
                ) : (
                  <div style={{ width: "100%", height: "100%", display: "flex", alignItems: "center", justifyContent: "center", flexDirection: "column", gap: 2 }}>
                    <span style={{ fontSize: 10, color: "var(--text-muted)" }}>{t("app.admin_product_edit_screen.303")}</span>
                    <span style={{ fontSize: 9, color: "var(--text-muted)", maxWidth: 76, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {p.file.name}
                    </span>
                  </div>
                )}
                <button
                  type="button"
                  aria-label={t("app.admin_product_edit_screen.304")}
                  className="pressable"
                  onClick={() => setFiles((prev) => prev.filter((_, j) => j !== i))}
                  style={{
                    position: "absolute", top: 2, right: 2, width: 28, height: 28, border: 0,
                    borderRadius: 6, background: "rgba(0,0,0,0.55)", color: "#fff",
                    cursor: "pointer", display: "flex", alignItems: "center", justifyContent: "center",
                  }}
                >
                  <Trash size={16} />
                </button>
              </div>
            ))}
            <button
              type="button"
              aria-label={t("app.admin_product_create.media_add")}
              className="pressable"
              disabled={busy}
              onClick={() => fileRef.current?.click()}
              style={{
                position: "relative", width: 84, height: 84, borderRadius: "var(--radius-sm)",
                border: "1px dashed var(--border)", background: "var(--surface)",
                color: "var(--text-muted)", cursor: busy ? "default" : "pointer",
                display: "flex", flexDirection: "column", alignItems: "center",
                justifyContent: "center", gap: 4,
              }}
            >
              <Upload size={22} />
              <span style={{ fontSize: 11 }}>{t("app.chat_thread.19")}</span>
            </button>
          </div>
          <input
            ref={fileRef}
            type="file"
            accept="image/*,video/*"
            multiple
            hidden
            onChange={(e) => {
              addFiles(Array.from(e.target.files ?? []));
              e.target.value = "";
            }}
          />
          {busy ? (
            <div className="muted" style={{ fontSize: 13 }}>
              {status} {progress !== null ? `${progress}%` : ""}
            </div>
          ) : null}
        </div>

        <Button block size="lg" disabled={!valid || busy} loading={busy} icon={<Plus size={18} />} onClick={() => void submit()}>
          {t("app.admin_product_create.submit")}
        </Button>
      </div>
    </AdminShell>
  );
}
