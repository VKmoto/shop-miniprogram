import { useEffect, useRef, useState, type CSSProperties } from "react";
import { Upload, Trash, Camera, Plus, PlayCircle } from "@phosphor-icons/react";
import { api, MEDIA_LIMITS_MB, uploadProductMedia } from "../../lib/api";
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
import { t } from "../../lib/i18n";

/** Крутящийся индикатор загрузки (используется на плитках фото). */
export const spinnerStyle: CSSProperties = {
  width: 22,
  height: 22,
  borderRadius: "50%",
  border: "3px solid var(--text-muted)",
  borderTopColor: "transparent",
  display: "inline-block",
  animation: "spin 0.7s linear infinite",
};

export function AdminProductEditScreen({ id }: { id: string }) {
  const { data, loading, error, reload } = useApi<OwnerProduct>(
    () => api.ownerProduct(id),
    [id],
  );

  return (
    <AdminShell title={t("app.product_screen.143")} back>
      <ScreenState
        loading={loading}
        error={error}
        data={data}
        reload={reload}
        skeleton={<SkeletonText lines={6} />}
        empty={() => <div className="muted">{t("app.handlers.89")}</div>}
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
  initial: OwnerProduct;
  onSaved: () => void;
}) {
  const [title, setTitle] = useState(initial.title);
  const [description, setDescription] = useState(initial.description);
  const [price, setPrice] = useState(initial.price);
  const [stock, setStock] = useState(initial.stock === null ? "" : String(initial.stock));
  const [categoryId, setCategoryId] = useState(initial.category_id);
  const [busy, setBusy] = useState(false);
  // Прогресс загрузки в процентах: видео идёт кусками, и человеку нужно видеть,
  // что процесс жив (иначе кажется, что приложение зависло).
  const [progress, setProgress] = useState<number | null>(null);
  // «2/5» — сколько файлов из очереди уже загружено (множественная загрузка)
  const [queue, setQueue] = useState("");
  // Фасовки: локальная копия, чтобы правки применялись сразу
  const [variants, setVariants] = useState(initial.variants ?? []);
  // Фото, которое не открылось (сервер не смог отдать картинку). Показываем
  // значок вместо «битой» картинки и подсказку — иначе человек видит пустое
  // место и не понимает, что случилось.
  const [broken, setBroken] = useState<string[]>([]);
  const fileRef = useRef<HTMLInputElement>(null);
  // Порядок медиа: долгое нажатие + перетаскивание. Порядок сохраняется на
  // сервере (sort_order) и применяется в каталоге/карточке (там уже сортировка
  // по sort_order). Первое медиа — обложка.
  const [media, setMedia] = useState(initial.media);
  useEffect(() => {
    setMedia(initial.media);
  }, [initial]);
  const mediaRef = useRef(media);
  mediaRef.current = media;
  const [mediaDragId, setMediaDragId] = useState<string | null>(null);
  const mediaDragRef = useRef<string | null>(null);
  const mediaPressRef = useRef<{ timer: number; x: number; y: number } | null>(null);
  const mediaMovedRef = useRef(false);

  const cancelMediaPress = () => {
    if (mediaPressRef.current) {
      window.clearTimeout(mediaPressRef.current.timer);
      mediaPressRef.current = null;
    }
  };

  const blockMediaTouch = (ev: TouchEvent) => {
    if (mediaDragRef.current) ev.preventDefault();
  };

  const onMediaMove = (ev: PointerEvent) => {
    const press = mediaPressRef.current;
    if (!mediaDragRef.current) {
      if (press && Math.abs(ev.clientY - press.y) > 10) cancelMediaPress();
      return;
    }
    ev.preventDefault();
    mediaMovedRef.current = true;
    const el = document.elementFromPoint(ev.clientX, ev.clientY) as HTMLElement | null;
    const targetId = el?.closest("[data-media-id]")?.getAttribute("data-media-id") ?? null;
    const list = mediaRef.current;
    const id = mediaDragRef.current;
    if (!list || !targetId || targetId === id) return;
    const from = list.findIndex((m) => m.id === id);
    const to = list.findIndex((m) => m.id === targetId);
    if (from < 0 || to < 0 || from === to) return;
    const next = [...list];
    const [moved] = next.splice(from, 1);
    next.splice(to, 0, moved);
    mediaRef.current = next;
    setMedia(next);
  };

  const onMediaUp = async () => {
    window.removeEventListener("pointermove", onMediaMove);
    window.removeEventListener("pointerup", onMediaUp);
    window.removeEventListener("pointercancel", onMediaUp);
    window.removeEventListener("touchmove", blockMediaTouch);
    cancelMediaPress();
    const draggedId = mediaDragRef.current;
    const wasDragging = Boolean(draggedId) && mediaMovedRef.current;
    mediaDragRef.current = null;
    setMediaDragId(null);
    if (!wasDragging || !draggedId) return;
    try {
      // Первый аргумент — id ТОВАРА (владелец медиа), а не id перетаскиваемой
      // плитки; раньше сюда уходил mediaId → 404 и порядок «откатывался».
      await api.ownerReorderMedia(id, (mediaRef.current ?? []).map((m) => m.id));
      hapticNotify("success");
      onSaved();
    } catch {
      hapticNotify("error");
      onSaved();
    }
  };

  const beginMediaPress = (ev: React.PointerEvent, mediaId: string) => {
    if (ev.pointerType === "mouse" && ev.button !== 0) return;
    cancelMediaPress();
    mediaMovedRef.current = false;
    const x = ev.clientX;
    const y = ev.clientY;
    const timer = window.setTimeout(() => {
      mediaPressRef.current = null;
      mediaDragRef.current = mediaId;
      setMediaDragId(mediaId);
      hapticNotify("warning");
    }, 450);
    mediaPressRef.current = { timer, x, y };
    window.addEventListener("pointermove", onMediaMove, { passive: false });
    window.addEventListener("pointerup", onMediaUp);
    window.addEventListener("pointercancel", onMediaUp);
    window.addEventListener("touchmove", blockMediaTouch, { passive: false });
  };

  const router = useRouter();
  const { data: categories } = useApi(() => api.ownerCategories(), []);

  const priceOk = /^\d+(\.\d{1,2})?$/.test(price.trim());
  const valid = title.trim().length >= 2 && priceOk && categoryId !== "";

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
      showToast(t("app.admin_product_edit_screen.287"));
      router.navigate("/admin/products");
    } catch (e) {
      hapticNotify("error");
      alert(e instanceof Error ? e.message : t("app.errors.55"));
    } finally {
      setBusy(false);
    }
  };

  const upload = async (files: File[]) => {
    if (files.length === 0) return;
    setBusy(true);
    setQueue(files.length > 1 ? t("app.admin_product_edit_screen.288", { "0": files.length }) : "");
    const errors: string[] = [];
    const progressByIndex = new Map<number, number>();
    let done = 0;
    let started = 0;

    const refreshProgress = () => {
      if (files.length === 0) return;
      const sum = Array.from(progressByIndex.values()).reduce((a, b) => a + b, 0);
      setProgress(Math.min(100, Math.round(sum / files.length)));
    };

    // Параллельно, но не больше двух файлов: телефон и канал не захлёбываются,
    // а очередь всё равно движется заметно быстрее последовательной.
    const CONCURRENCY = Math.min(2, files.length);
    const runOne = async (index: number, file: File) => {
      const video = file.type.startsWith("video/") || /\.(mp4|mov|webm|mkv)$/i.test(file.name);
      const limitMb = video ? MEDIA_LIMITS_MB.video : MEDIA_LIMITS_MB.photo;
      if (file.size > limitMb * 1024 * 1024) {
        errors.push(
          t("app.admin_product_edit_screen.289", { "0": file.name, "1": (file.size / 1024 / 1024).toFixed(1), "2": limitMb }),
        );
        progressByIndex.set(index, 100);
        refreshProgress();
        return;
      }
      progressByIndex.set(index, 1);
      refreshProgress();
      try {
        await uploadProductMedia(id, file, (p) => {
          progressByIndex.set(index, p);
          refreshProgress();
        });
        done += 1;
        progressByIndex.set(index, 100);
      } catch (e) {
        errors.push(t("app.admin_product_edit_screen.290", { "0": file.name, "1": e instanceof Error ? e.message : t("app.admin_product_edit_screen.291") }));
        progressByIndex.set(index, 100);
      }
      refreshProgress();
      setQueue(files.length > 1 ? t("app.admin_product_edit_screen.292", { "0": Math.min(done + 1, files.length), "1": files.length }) : "");
    };

    const nextIndex = { value: 0 };
    const worker = async () => {
      while (true) {
        const index = nextIndex.value++;
        if (index >= files.length) return;
        started += 1;
        await runOne(index, files[index]);
      }
    };
    await Promise.all(Array.from({ length: CONCURRENCY }, () => worker()));
    void started;

    setBusy(false);
    setProgress(null);
    setQueue("");
    if (fileRef.current) fileRef.current.value = "";
    if (errors.length) {
      hapticNotify("error");
      alert(errors.join("\n"));
    } else {
      hapticNotify("success");
      showToast(files.length > 1 ? t("app.admin_product_edit_screen.293", { "0": done }) : t("app.admin_product_edit_screen.294"));
    }
    if (done > 0) onSaved();
  };

  return (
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
        />
        <Field label={t("app.admin_product_edit_screen.296")} value={description} onChange={setDescription} multiline />
        {variants.length === 0 ? (
          <>
            <Field label={t("app.admin_product_edit_screen.297")} required inputMode="decimal" value={price} onChange={setPrice}
              error={price && !priceOk ? t("app.admin_product_edit_screen.298") : undefined}
              validate={(v) => (/^\d+(\.\d{1,2})?$/.test(v.trim()) ? null : t("app.admin_product_edit_screen.298"))} />
            <Field label={t("app.admin_product_edit_screen.299")} inputMode="numeric" value={stock} onChange={setStock} />
          </>
        ) : (
          <div className="muted" style={{ fontSize: 13 }}>
            {t("app.admin_product_edit_screen.300")}
          </div>
        )}
        <Button block disabled={!valid || busy} loading={busy} onClick={() => void save()}>{t("app.admin_categories_screen.208")}</Button>
      </div>

      {/* Фасовки: «100 г», «1 кг», «250 мл» — каждая со своей ценой и остатком */}
      <VariantsBlock
        productId={id}
        variants={variants}
        onChange={(next) => setVariants(next)}
        onReload={() => onSaved()}
      />

      <div className="card stack" style={{ padding: 14, gap: 10 }}>
        <div className="section-title" style={{ marginBottom: 0 }}>{t("app.admin_product_edit_screen.301")}</div>
        <div className="muted" style={{ fontSize: 12 }}>{t("app.admin_product_edit_screen.limits_hint")}        </div>
        {media.length === 0 ? <div className="muted" style={{ fontSize: 14 }}>{t("app.admin_product_edit_screen.302")}</div> : null}
        <div className="muted" style={{ fontSize: 12 }}>{t("app.admin_product_edit_screen.reorder_hint")}</div>
        <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
          {media.map((m) => {
            const variantLabel = (m as { variant_label?: string }).variant_label;
            return (
              <div
                key={m.id}
                data-media-id={m.id}
                onPointerDown={(e) => beginMediaPress(e, m.id)}
                style={{
                  position: "relative", width: 84, height: 84,
                  borderRadius: "var(--radius-sm)", overflow: "hidden",
                  background: "var(--surface-2)",
                  opacity: mediaDragId === m.id ? 0.55 : 1,
                  transform: mediaDragId === m.id ? "scale(1.05)" : undefined,
                  transition: "transform 120ms ease, opacity 120ms ease",
                  touchAction: mediaDragId === m.id ? "none" : "pan-y",
                }}
              >
                {m.kind === "photo" ? (
                  <img src={m.url} alt="" style={{ width: "100%", height: "100%", objectFit: "cover" }}
                    onError={() => setBroken((prev) => (prev.includes(m.id) ? prev : [...prev, m.id]))} />
                ) : (m as { poster_url?: string }).poster_url ? (
                  // у видео есть первый кадр — показываем его, а не пустую плитку
                  <div style={{ position: "relative", width: "100%", height: "100%" }}>
                    <img
                      src={(m as { poster_url?: string }).poster_url}
                      alt=""
                      style={{ width: "100%", height: "100%", objectFit: "cover" }}
                      onError={() => setBroken((prev) => (prev.includes(m.id) ? prev : [...prev, m.id]))}
                    />
                    <PlayCircle
                      size={20}
                      color="#fff"
                      style={{ position: "absolute", left: 4, top: 4, filter: "drop-shadow(0 1px 3px rgba(0,0,0,.6))" }}
                    />
                  </div>
                ) : (
                  <div style={{ width: "100%", height: "100%", display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: 2 }}>
                    <PlayCircle size={24} color="var(--text-muted)" />
                    <span style={{ fontSize: 10, color: "var(--text-muted)" }}>{t("app.admin_product_edit_screen.303")}</span>
                  </div>
                )}
                {variantLabel ? (
                  <span style={{
                    position: "absolute", left: 2, bottom: 2, maxWidth: 80,
                    padding: "2px 6px", borderRadius: 6, fontSize: 10, fontWeight: 700,
                    background: "rgba(0,0,0,0.6)", color: "#fff", overflow: "hidden",
                    textOverflow: "ellipsis", whiteSpace: "nowrap",
                  }}>
                    {variantLabel}
                  </span>
                ) : null}
                {broken.includes(m.id) ? (
                  <div style={{ position: "absolute", inset: 0, display: "flex", alignItems: "center", justifyContent: "center", background: "var(--surface-2)", color: "var(--text-muted)" }}>
                    <Camera size={24} />
                  </div>
                ) : null}
                <button type="button" aria-label={t("app.admin_product_edit_screen.304")} className="pressable"
                  onPointerDown={(e) => e.stopPropagation()}
                  onClick={async () => { try { await api.ownerDeleteMedia(m.id); onSaved(); } catch { hapticNotify("error"); } }}
                  style={{ position: "absolute", top: 2, right: 2, width: 28, height: 28, border: 0, borderRadius: 6, background: "rgba(0,0,0,0.55)", color: "#fff", cursor: "pointer", display: "flex", alignItems: "center", justifyContent: "center" }}>
                  <Trash size={16} />
                </button>
              </div>
            );
          })}
          <button type="button" aria-label={t("app.admin_product_edit_screen.305")} className="pressable" disabled={busy}
            onClick={() => fileRef.current?.click()}
            style={{ position: "relative", width: 84, height: 84, borderRadius: "var(--radius-sm)", border: "1px dashed var(--border)", background: "var(--surface)", color: "var(--text-muted)", cursor: busy ? "default" : "pointer", display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: 4 }}>
            {busy ? (
              <>
                <span style={spinnerStyle} aria-label={t("app.admin_product_edit_screen.306")} />
                {progress !== null ? (
                  <span style={{ fontSize: 11, color: "var(--text-muted)" }}>{progress}%</span>
                ) : null}
                {queue ? (
                  <span style={{ fontSize: 10, color: "var(--text-muted)" }}>{queue}</span>
                ) : null}
              </>
            ) : (
              <>
                <Upload size={22} />
                <span style={{ fontSize: 11 }}>{t("app.chat_thread.19")}</span>
              </>
            )}
          </button>
        </div>
        <input ref={fileRef} type="file" accept="image/*,video/*" multiple hidden
          onChange={(e) => {
            const files = Array.from(e.target.files ?? []);
            if (files.length) void upload(files);
          }} />
        {broken.length > 0 ? (
          <div style={{ fontSize: 13, color: "var(--text-muted)" }}>
            {t("app.admin_product_edit_screen.307")}
          </div>
        ) : null}
      </div>
    </div>
  );
}

/** Блок «Фасовки»: добавить/изменить/удалить + фото на каждую.
    Фото необязательно — если его нет, витрина показывает фото товара. */
function VariantsBlock({
  productId,
  variants,
  onChange,
  onReload,
}: {
  productId: string;
  variants: NonNullable<OwnerProduct["variants"]>;
  onChange: (next: NonNullable<OwnerProduct["variants"]>) => void;
  onReload: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [label, setLabel] = useState("");
  const [price, setPrice] = useState("");
  const [stock, setStock] = useState("");
  const [photoFor, setPhotoFor] = useState<string | null>(null);
  const [photoBusy, setPhotoBusy] = useState<string | null>(null);
  const photoRef = useRef<HTMLInputElement>(null);

  const priceOk = /^\d+(\.\d{1,2})?$/.test(price.trim());
  const canAdd = label.trim().length > 0 && priceOk;

  const add = async () => {
    if (!canAdd || busy) return;
    setBusy(true);
    try {
      await api.ownerAddVariant(productId, {
        label: label.trim(),
        price: price.trim(),
        stock: stock.trim() === "" ? null : Number(stock.trim()),
      });
      hapticNotify("success");
      showToast(t("app.admin_product_edit_screen.308"));
      setLabel("");
      setPrice("");
      setStock("");
      onReload();
    } catch (e) {
      hapticNotify("error");
      alert(e instanceof Error ? e.message : t("app.errors.55"));
    } finally {
      setBusy(false);
    }
  };

  const remove = async (variantId: string) => {
    try {
      await api.ownerDeleteVariant(variantId);
      hapticNotify("success");
      onChange(variants.filter((v) => v.id !== variantId));
    } catch (e) {
      hapticNotify("error");
      alert(e instanceof Error ? e.message : t("app.admin_product_edit_screen.309"));
    }
  };

  const patch = async (variantId: string, payload: { label?: string; price?: string; stock?: number | null }) => {
    try {
      await api.ownerPatchVariant(variantId, payload);
      hapticNotify("success");
    } catch (e) {
      hapticNotify("error");
      alert(e instanceof Error ? e.message : t("app.admin_product_edit_screen.310"));
    }
  };

  const uploadPhoto = async (variantId: string, file: File) => {
    setPhotoBusy(variantId);
    try {
      await api.ownerVariantPhoto(variantId, file);
      hapticNotify("success");
      showToast(t("app.admin_product_edit_screen.311"));
      onReload();
    } catch (e) {
      hapticNotify("error");
      alert(e instanceof Error ? e.message : t("app.admin_product_edit_screen.312"));
    } finally {
      setPhotoBusy(null);
      if (photoRef.current) photoRef.current.value = "";
    }
  };

  const addButtonStyle: CSSProperties = {
    width: 48, height: 48, flex: "0 0 auto",
    borderRadius: "var(--radius-sm)", border: "1px dashed var(--border)",
    background: "var(--surface)", color: "var(--text-muted)", cursor: "pointer",
    display: "flex", flexDirection: "column", alignItems: "center",
    justifyContent: "center", gap: 2,
  };

  return (
    <div className="card stack" style={{ padding: 14, gap: 10 }}>
      <div className="section-title" style={{ marginBottom: 0 }}>{t("app.admin_product_edit_screen.313")}</div>
      <div className="muted" style={{ fontSize: 13 }}>{t("app.admin_product_edit_screen.variants_hint")}      </div>

      {variants.map((v) => {
        const photo = (v.media ?? [])[0];
        return (
          <div key={v.id} className="card stack" style={{ padding: 10, gap: 8, background: "var(--surface-2)" }}>
            <div className="row" style={{ gap: 8, alignItems: "flex-end" }}>
              <div
                role="button"
                tabIndex={0}
                onClick={() => { setPhotoFor(v.id); photoRef.current?.click(); }}
                onKeyDown={(e) => { if (e.key === "Enter") { setPhotoFor(v.id); photoRef.current?.click(); } }}
                title={t("app.admin_product_edit_screen.314")}
                style={{ width: 52, height: 52, flex: "0 0 auto", borderRadius: "var(--radius-sm)", overflow: "hidden", background: "var(--surface)", cursor: "pointer", display: "flex", alignItems: "center", justifyContent: "center" }}>
                {photoBusy === v.id ? (
                  <span style={spinnerStyle} aria-label={t("app.admin_product_edit_screen.315")} />
                ) : photo && "url" in photo && photo.url ? (
                  <img src={photo.url} alt="" style={{ width: "100%", height: "100%", objectFit: "cover" }} />
                ) : (
                  <Camera size={20} color="var(--text-muted)" />
                )}
              </div>
              <div style={{ flex: 1 }}>
                <Field label={t("app.admin_categories_screen.203")} value={v.label}
                  onChange={(next) => {
                    onChange(variants.map((x) => (x.id === v.id ? { ...x, label: next } : x)));
                  }}
                  onBlur={() => void patch(v.id, { label: v.label })} />
              </div>
            </div>
            <div className="row" style={{ gap: 8 }}>
              <div style={{ flex: 1 }}>
                <Field label={t("app.admin_product_edit_screen.297")} inputMode="decimal" value={v.price}
                  onChange={(next) => {
                    onChange(variants.map((x) => (x.id === v.id ? { ...x, price: next } : x)));
                  }}
                  onBlur={() => void patch(v.id, { price: v.price })} />
              </div>
              <div style={{ flex: 1 }}>
                <Field label={t("app.admin_product_edit_screen.316")} inputMode="numeric"
                  value={v.stock === null ? "" : String(v.stock)}
                  onChange={(next) => {
                    const parsed = next.trim() === "" ? null : Number(next.trim());
                    onChange(variants.map((x) => (x.id === v.id ? { ...x, stock: parsed } : x)));
                  }}
                  onBlur={() => void patch(v.id, { stock: v.stock })} />
              </div>
              <button type="button" aria-label={t("app.admin_product_edit_screen.317")} className="pressable"
                onClick={() => void remove(v.id)}
                style={{ ...addButtonStyle, borderStyle: "solid", color: "var(--danger)", width: 44, height: 44, alignSelf: "center" }}>
                <Trash size={18} />
              </button>
            </div>
          </div>
        );
      })}

      <div className="row" style={{ gap: 8, alignItems: "flex-end" }}>
        <div style={{ flex: 1 }}>
          <Field label={t("app.admin_product_edit_screen.318")} value={label} onChange={setLabel} placeholder={t("app.admin_product_edit_screen.319")} />
        </div>
        <div style={{ width: 110 }}>
          <Field label={t("app.admin_product_edit_screen.297")} inputMode="decimal" value={price} onChange={setPrice}
            error={price && !priceOk ? "450.00" : undefined} />
        </div>
        <div style={{ width: 84 }}>
          <Field label={t("app.admin_product_edit_screen.316")} inputMode="numeric" value={stock} onChange={setStock} />
        </div>
        <button type="button" aria-label={t("app.admin_product_edit_screen.320")} className="pressable"
          disabled={!canAdd || busy} onClick={() => void add()}
          style={{ ...addButtonStyle, opacity: canAdd ? 1 : 0.5, marginBottom: price && !priceOk ? 22 : 0 }}>
          <Plus size={18} />
        </button>
      </div>

      <input ref={photoRef} type="file" accept="image/*" hidden
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f && photoFor) void uploadPhoto(photoFor, f);
        }} />
    </div>
  );
}
