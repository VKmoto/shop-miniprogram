import { useMemo, useRef, useState } from "react";
import {
  Megaphone,
  PencilSimple,
  PaperPlaneTilt,
  PushPin,
  Trash,
  Plus,
  Upload,
  Image as ImageIcon,
  ToggleRight,
  ToggleLeft,
  CheckCircle,
  XCircle,
  Package,
  X,
} from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { useApi } from "../../hooks/useApi";
import { hapticNotify } from "../../lib/host";
import { AdminShell } from "./AdminShell";
import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import { SelectField } from "../../components/SelectField";
import { Modal } from "../../components/Modal";
import { ScreenState } from "../../components/ScreenState";
import { SkeletonList } from "../../components/Skeleton";
import { EmptyState } from "../../components/EmptyState";
import type { MediaFull, OwnerProduct, PromoMessage, PromoTarget } from "../../lib/types";
import { t as tr } from "../../lib/i18n";

/** URL обложки промо для <img> (тот же раздатчик /media/{id}, что и у товаров). */
function coverUrl(coverMediaId: string | null): string | null {
  return coverMediaId ? `/media/${encodeURIComponent(coverMediaId)}` : null;
}

export function AdminPromoScreen() {
  const { data, loading, error, reload } = useApi(
    () => api.ownerPromoList().then((r) => r.promo),
    [],
  );
  // null = закрыто; "new" = создание; объект = правка.
  const [editing, setEditing] = useState<PromoMessage | "new" | null>(null);

  return (
    <AdminShell
      title={tr("app.admin_promo_screen.333")}
      right={
        <Button size="sm" icon={<Plus size={18} weight="bold" />}
          onClick={() => setEditing("new")} style={{ marginRight: 8 }}>
          {tr("app.admin_categories_screen.209")}
        </Button>
      }
    >
      <ScreenState
        loading={loading}
        error={error}
        data={data}
        reload={reload}
        skeleton={<SkeletonList count={3} />}
        isEmpty={(list) => list.length === 0}
        empty={() => (
          <EmptyState
            title={tr("app.admin_promo_screen.334")}
            description={tr("app.admin_promo_screen.335")}
            action={
              <Button icon={<Megaphone size={18} />} onClick={() => setEditing("new")}>
                {tr("app.admin_promo_screen.336")}
              </Button>
            }
          />
        )}
        content={(list) => (
          <div className="stack" style={{ gap: 12 }}>
            <div className="muted" style={{ fontSize: 13 }}>{tr("app.admin_promo_screen.intro_hint")}</div>
            {list.map((p) => (
              <PromoCard key={p.id} promo={p} onEdit={() => setEditing(p)} onChanged={reload} />
            ))}
          </div>
        )}
      />
      {editing !== null ? (
        <PromoEditor
          initial={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
          onSaved={() => { setEditing(null); reload(); }}
        />
      ) : null}
    </AdminShell>
  );
}

function PromoCard({
  promo,
  onEdit,
  onChanged,
}: {
  promo: PromoMessage;
  onEdit: () => void;
  onChanged: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ ok: boolean; text: string } | null>(null);
  const url = coverUrl(promo.cover_media_id);
  const isProduct = promo.product_id !== null && promo.product_id !== undefined;

  const run = async (fn: () => Promise<void>) => {
    if (busy) return;
    setBusy(true);
    try {
      await fn();
    } catch (e) {
      hapticNotify("error");
      setFeedback({ ok: false, text: e instanceof Error ? e.message : tr("app.errors.55") });
    } finally {
      setBusy(false);
    }
  };

  const sendMe = () =>
    run(async () => {
      const r = await api.ownerPromoSendMe(promo.id);
      hapticNotify("success");
      setFeedback(
        r.delivered
          ? { ok: true, text: tr("app.admin_promo_screen.337") }
          : { ok: false, text: tr("app.admin_promo_screen.338") },
      );
    });

  const publish = () =>
    run(async () => {
      const r = await api.ownerPromoPublish(promo.id);
      hapticNotify("success");
      const tail = r.errors.length ? tr("app.admin_promo_screen.339", { "0": r.errors.length }) : "";
      setFeedback({ ok: r.sent > 0, text: tr("app.admin_promo_screen.340", { "0": r.sent, "1": r.pinned, "2": tail }) });
    });

  const toggleActive = () =>
    run(async () => {
      await api.ownerPromoPatch(promo.id, { is_active: !promo.is_active });
      onChanged();
    });

  const remove = () =>
    run(async () => {
      if (!window.confirm(tr("app.admin_promo_screen.341"))) return;
      await api.ownerPromoDelete(promo.id);
      hapticNotify("success");
      onChanged();
    });

  const chats = promo.targets.filter((t) => (t.platform || "max") === "max");

  return (
    <div className="card" style={{ padding: 14, display: "flex", flexDirection: "column", gap: 10 }}>
      <div className="row" style={{ gap: 10, alignItems: "flex-start" }}>
        {url ? (
          <img src={url} alt="" style={{ width: 60, height: 60, borderRadius: "var(--radius-sm)", objectFit: "cover", background: "var(--surface-2)", flex: "0 0 auto" }} />
        ) : (
          <div style={{ width: 60, height: 60, borderRadius: "var(--radius-sm)", background: "var(--surface-2)", display: "flex", alignItems: "center", justifyContent: "center", flex: "0 0 auto" }}>
            <ImageIcon size={22} color="var(--text-muted)" />
          </div>
        )}
        <div style={{ flex: 1, minWidth: 0 }}>
          <div className="row" style={{ gap: 8, alignItems: "center" }}>
            <span style={{ fontWeight: 700 }}>
              {promo.is_active ? tr("app.admin_promo_screen.342") : tr("app.admin_promo_screen.343")}
            </span>
            {isProduct ? (
              <span
                style={{
                  padding: "2px 8px", borderRadius: 999, fontSize: 12, fontWeight: 600,
                  background: "color-mix(in srgb, var(--primary) 16%, transparent)",
                  color: "var(--primary)",
                }}
              >
                {tr("app.admin_promo_screen.product_mode")}
              </span>
            ) : null}
            <span
              style={{
                padding: "2px 8px", borderRadius: 999, fontSize: 12, fontWeight: 600,
                background: promo.is_active ? "color-mix(in srgb, var(--brand-leaf) 18%, transparent)" : "var(--surface-2)",
                color: promo.is_active ? "var(--brand-leaf)" : "var(--text-muted)",
              }}
            >
              {promo.is_active ? tr("app.admin_promo_screen.344") : tr("app.admin_promo_screen.345")}
            </span>
          </div>
          <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>{tr("app.admin_promo_screen.346")} {promo.code}</div>
          <div style={{ marginTop: 6, whiteSpace: "pre-wrap", fontSize: 14, maxHeight: 72, overflow: "hidden" }}>
            {promo.text}
          </div>
          {chats.length > 0 ? (
            <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
              {tr("app.admin_promo_screen.347")} {chats.length}
            </div>
          ) : null}
        </div>
      </div>

      {feedback ? (
        <div className="row" style={{ gap: 6, alignItems: "center", fontSize: 13, color: feedback.ok ? "var(--success)" : "var(--danger)" }}>
          {feedback.ok ? <CheckCircle size={16} /> : <XCircle size={16} />}
          <span>{feedback.text}</span>
        </div>
      ) : null}

      <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
        <Button size="sm" variant="secondary" icon={<PencilSimple size={16} />} disabled={busy} onClick={onEdit}>
          {tr("app.admin_promo_screen.348")}
        </Button>
        <Button size="sm" variant="secondary" icon={<PaperPlaneTilt size={16} />} disabled={busy} onClick={() => void sendMe()}>
          {tr("app.admin_promo_screen.349")}
        </Button>
        {chats.length > 0 ? (
          <Button size="sm" variant="brand" icon={<PushPin size={16} />} disabled={busy} onClick={() => void publish()}>
            {tr("app.admin_promo_screen.350")}
          </Button>
        ) : null}
        <Button size="sm" variant="ghost" icon={promo.is_active ? <ToggleRight size={18} /> : <ToggleLeft size={18} />} disabled={busy} onClick={() => void toggleActive()}>
          {promo.is_active ? tr("app.admin_promo_screen.351") : tr("app.admin_promo_screen.352")}
        </Button>
        <Button size="sm" variant="danger" icon={<Trash size={16} />} disabled={busy} onClick={() => void remove()}>
          {tr("app.admin_payment_details_screen.282")}
        </Button>
      </div>
    </div>
  );
}

function PromoEditor({
  initial,
  onClose,
  onSaved,
}: {
  initial: PromoMessage | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const isCreate = initial === null;
  const isProductInit = initial != null && initial.product_id !== null;
  // Режим: товарное промо (медиа+описание из товара) или свой текст.
  const [productMode, setProductMode] = useState(isProductInit);
  const [text, setText] = useState(initial?.text ?? "");
  const [code, setCode] = useState(initial?.code ?? "");
  const [isActive, setIsActive] = useState(initial?.is_active ?? true);
  const [targets, setTargets] = useState<PromoTarget[]>(
    (initial?.targets ?? []).map((t) => ({ ...t, platform: "max" })),
  );
  const [coverFile, setCoverFile] = useState<File | null>(null);
  const [coverPreview, setCoverPreview] = useState<string | null>(coverUrl(initial?.cover_media_id ?? null));
  const [removeCover, setRemoveCover] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  // ---- товарное промо ----
  const { data: products } = useApi(() => api.ownerProducts(), []);
  const [productId, setProductId] = useState<string>(initial?.product_id ?? "");
  const [description, setDescription] = useState(initial?.description_override ?? "");
  const [sections, setSections] = useState<string[]>(
    initial?.sections?.length ? initial.sections : ["media", "description", "phone", "link"],
  );
  const [excluded, setExcluded] = useState<string[]>(initial?.excluded_media_ids ?? []);

  const product: OwnerProduct | undefined = useMemo(
    () => (products ?? []).find((p) => p.id === productId),
    [products, productId],
  );
  const productMedia: MediaFull[] = useMemo(
    () => (product?.media ?? []).filter((m) => m.kind === "photo" || m.kind === "video"),
    [product],
  );

  // Телефон для связи — из настроек магазина (подстановка в блок «телефон»).
  const { data: settings } = useApi(() => api.ownerSettings(), []);
  const phoneMissing = productMode && sections.includes("phone") && !(settings?.contact_phone ?? "").trim();

  const valid = productMode ? !!productId : text.trim().length >= 2;

  const pickCover = (file: File) => {
    setCoverFile(file);
    setRemoveCover(false);
    setCoverPreview(URL.createObjectURL(file));
  };

  const toggleSection = (key: string) =>
    setSections((s) => (s.includes(key) ? s.filter((x) => x !== key) : [...s, key]));
  const toggleExcluded = (mediaId: string) =>
    setExcluded((e) => (e.includes(mediaId) ? e.filter((x) => x !== mediaId) : [...e, mediaId]));

  const addChat = () => setTargets((t) => [...t, { platform: "max", chat_id: "", pinned: true }]);
  const updateChat = (i: number, patch: Partial<PromoTarget>) =>
    setTargets((list) => list.map((t, j) => (j === i ? { ...t, ...patch } : t)));
  const removeChat = (i: number) => setTargets((list) => list.filter((_, j) => j !== i));

  const save = async () => {
    if (!valid || busy) return;
    setBusy(true);
    setErr(null);
    // Чистим пустые chat_id; platform фиксирован «max».
    const cleanTargets = targets
      .filter((t) => t.chat_id.trim())
      .map((t) => ({ ...t, chat_id: t.chat_id.trim(), platform: "max", title: t.title?.trim() || undefined }));
    try {
      let id: string;
      if (isCreate) {
        const created = await api.ownerPromoCreate(productMode
          ? {
              text: "",
              product_id: productId,
              sections,
              excluded_media_ids: excluded,
              description_override: description.trim(),
              code: code.trim() || undefined,
              is_active: isActive,
              targets: cleanTargets,
            }
          : {
              text: text.trim(),
              code: code.trim() || undefined,
              is_active: isActive,
              targets: cleanTargets,
            });
        id = created.id;
      } else {
        id = initial!.id;
        await api.ownerPromoPatch(id, productMode
          ? {
              product_id: productId,
              sections,
              excluded_media_ids: excluded,
              description_override: description.trim(),
              ...(code.trim() ? { code: code.trim() } : {}),
              is_active: isActive,
            }
          : {
              text: text.trim(),
              ...(code.trim() ? { code: code.trim() } : {}),
              is_active: isActive,
            });
        await api.ownerPromoSetTargets(id, cleanTargets);
      }
      // Обложка (только в режиме своего текста): новый файл → загрузить; «убрать» → снять.
      if (!productMode) {
        if (coverFile) {
          await api.ownerPromoUploadCover(id, coverFile);
        } else if (removeCover && initial?.cover_media_id) {
          await api.ownerPromoPatch(id, { cover_media_id: null });
        }
      }
      hapticNotify("success");
      onSaved();
    } catch (e) {
      hapticNotify("error");
      setErr(e instanceof Error ? e.message : tr("app.admin_promo_screen.353"));
    } finally {
      setBusy(false);
    }
  };

  const sectionRow = (key: string, label: string) => (
    <button
      key={key}
      type="button"
      role="switch"
      aria-checked={sections.includes(key)}
      onClick={() => toggleSection(key)}
      className="pressable"
      style={{ display: "flex", alignItems: "center", gap: 8, minHeight: 44, padding: 0, border: 0, background: "transparent", color: "var(--text)", fontWeight: 600, fontSize: 14, cursor: "pointer" }}
    >
      {sections.includes(key)
        ? <ToggleRight size={24} color="var(--brand-leaf)" />
        : <ToggleLeft size={24} color="var(--text-muted)" />}
      {label}
    </button>
  );

  return (
    <Modal open onClose={onClose} title={isCreate ? tr("app.admin_promo_screen.354") : tr("app.admin_promo_screen.355")}>
      <div className="stack" style={{ gap: 14 }}>
        {/* Переключатель режима: товарное промо или свой текст. */}
        <div className="row" style={{ gap: 8 }}>
          <Button
            size="sm"
            variant={productMode ? "brand" : "secondary"}
            icon={<Package size={16} />}
            onClick={() => setProductMode(true)}
            style={{ flex: 1 }}
          >
            {tr("app.admin_promo_screen.product_mode")}
          </Button>
          <Button
            size="sm"
            variant={!productMode ? "brand" : "secondary"}
            icon={<PencilSimple size={16} />}
            onClick={() => setProductMode(false)}
            style={{ flex: 1 }}
          >
            {tr("app.admin_promo_screen.text_mode")}
          </Button>
        </div>

        {productMode ? (
          <>
            {(products ?? []).length === 0 ? (
              <div className="muted" style={{ fontSize: 13 }}>{tr("app.admin_promo_screen.no_products")}</div>
            ) : (
              <SelectField
                label={tr("app.admin_promo_screen.choose_product")}
                value={productId}
                onChange={setProductId}
                options={(products ?? []).map((p) => ({ value: p.id, label: p.title }))}
                required
                hint={tr("app.admin_promo_screen.choose_product_hint")}
              />
            )}

            {product ? (
              <>
                <div>
                  <span style={{ fontSize: 13, fontWeight: 600, color: "var(--text-muted)" }}>
                    {tr("app.admin_promo_screen.product_media")}
                  </span>
                  {productMedia.length === 0 ? (
                    <div className="muted" style={{ fontSize: 13, marginTop: 6 }}>{tr("app.admin_promo_screen.no_media")}</div>
                  ) : (
                    <>
                      <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>{tr("app.admin_promo_screen.product_media_hint")}</div>
                      <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 8, marginTop: 8 }}>
                        {productMedia.map((m) => {
                          const off = excluded.includes(m.id);
                          return (
                            <button
                              key={m.id}
                              type="button"
                              onClick={() => toggleExcluded(m.id)}
                              aria-pressed={!off}
                              className="pressable"
                              style={{ position: "relative", aspectRatio: "1", borderRadius: "var(--radius-sm)", overflow: "hidden", border: off ? "1px dashed var(--border)" : "1px solid var(--border)", background: "var(--surface-2)", cursor: "pointer", padding: 0 }}
                            >
                              {m.kind === "photo" ? (
                                <img src={m.url} alt="" style={{ width: "100%", height: "100%", objectFit: "cover", opacity: off ? 0.35 : 1 }} />
                              ) : (
                                <div style={{ width: "100%", height: "100%", display: "flex", alignItems: "center", justifyContent: "center", opacity: off ? 0.35 : 1 }}>
                                  <ImageIcon size={24} color="var(--text-muted)" />
                                </div>
                              )}
                              {off ? (
                                <span style={{ position: "absolute", top: 4, right: 4, width: 22, height: 22, borderRadius: "50%", background: "var(--danger)", color: "#fff", display: "flex", alignItems: "center", justifyContent: "center" }}>
                                  <X size={13} weight="bold" />
                                </span>
                              ) : null}
                            </button>
                          );
                        })}
                      </div>
                      {excluded.length > 0 ? (
                        <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>
                          {tr("app.admin_promo_screen.excluded")}: {excluded.length}
                        </div>
                      ) : null}
                    </>
                  )}
                </div>

                <Field
                  label={tr("app.admin_promo_screen.description")}
                  multiline
                  rows={3}
                  value={description}
                  onChange={setDescription}
                  placeholder={product.description || undefined}
                  hint={tr("app.admin_promo_screen.description_hint")}
                />

                <div className="card stack" style={{ padding: 12, gap: 6, background: "var(--surface-2)" }}>
                  <span style={{ fontSize: 13, fontWeight: 600 }}>{tr("app.admin_promo_screen.sections")}</span>
                  {sectionRow("media", tr("app.admin_promo_screen.section_media"))}
                  {sectionRow("description", tr("app.admin_promo_screen.section_description"))}
                  {sectionRow("phone", tr("app.admin_promo_screen.section_phone"))}
                  {sectionRow("link", tr("app.admin_promo_screen.section_link"))}
                  {phoneMissing ? (
                    <div style={{ fontSize: 12, color: "var(--danger)" }}>{tr("app.admin_promo_screen.phone_missing")}</div>
                  ) : null}
                </div>
              </>
            ) : null}
          </>
        ) : (
          <>
            <Field
              label={tr("app.chat_thread.17")}
              required
              multiline
              rows={4}
              value={text}
              onChange={setText}
              placeholder={tr("app.admin_promo_screen.356")}
              hint={tr("app.admin_promo_screen.357")}
            />
            <div>
              <span style={{ fontSize: 13, fontWeight: 600, color: "var(--text-muted)" }}>{tr("app.admin_promo_screen.361")}</span>
              <div className="row" style={{ gap: 10, alignItems: "center", marginTop: 6 }}>
                <button
                  type="button"
                  aria-label={tr("app.admin_promo_screen.362")}
                  className="pressable"
                  onClick={() => fileRef.current?.click()}
                  style={{ width: 84, height: 84, borderRadius: "var(--radius-sm)", border: "1px dashed var(--border)", background: "var(--surface)", color: "var(--text-muted)", cursor: "pointer", display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: 4, overflow: "hidden" }}
                >
                  {coverPreview ? (
                    <img src={coverPreview} alt="" style={{ width: "100%", height: "100%", objectFit: "cover" }} />
                  ) : (
                    <>
                      <Upload size={22} />
                      <span style={{ fontSize: 11 }}>{tr("app.chat_thread.19")}</span>
                    </>
                  )}
                </button>
                {coverPreview ? (
                  <button type="button" className="pressable" onClick={() => { setCoverPreview(null); setCoverFile(null); setRemoveCover(true); if (fileRef.current) fileRef.current.value = ""; }}
                    style={{ border: 0, background: "transparent", color: "var(--danger)", fontWeight: 600, fontSize: 13, cursor: "pointer", display: "inline-flex", alignItems: "center", gap: 4, minHeight: 44 }}>
                    <Trash size={16} /> {tr("app.admin_new_order_screen.233")}
                  </button>
                ) : null}
              </div>
              <input ref={fileRef} type="file" accept="image/*" hidden
                onChange={(e) => { const f = e.target.files?.[0]; if (f) pickCover(f); }} />
            </div>
          </>
        )}

        <Field
          label={tr("app.admin_promo_screen.358")}
          value={code}
          onChange={setCode}
          placeholder={tr("app.admin_promo_screen.359")}
          hint={tr("app.admin_promo_screen.360")}
        />

        <button
          type="button"
          role="switch"
          aria-checked={isActive}
          onClick={() => setIsActive((v) => !v)}
          className="pressable"
          style={{ display: "inline-flex", alignItems: "center", gap: 8, minHeight: 44, padding: 0, border: 0, background: "transparent", color: "var(--text)", fontWeight: 650, fontSize: 15, cursor: "pointer" }}
        >
          {isActive ? <ToggleRight size={26} color="var(--brand-leaf)" /> : <ToggleLeft size={26} color="var(--text-muted)" />}
          {tr("app.admin_promo_screen.363")}
        </button>

        <div className="card stack" style={{ padding: 12, gap: 8, background: "var(--surface-2)" }}>
          <div className="row row--between">
            <span style={{ fontSize: 13, fontWeight: 600 }}>{tr("app.admin_promo_screen.364")}</span>
            <Button size="sm" variant="secondary" icon={<Plus size={14} />} onClick={addChat}>{tr("app.admin_promo_screen.365")}</Button>
          </div>
          {targets.length === 0 ? (
            <div className="muted" style={{ fontSize: 13 }}>
              {tr("app.admin_promo_screen.366")}
            </div>
          ) : null}
          {targets.map((t, i) => (
            <div key={i} className="stack" style={{ gap: 6 }}>
              <Field label={tr("app.admin_promo_screen.367", { "0": i + 1 })} value={t.chat_id} onChange={(v) => updateChat(i, { chat_id: v })}
                placeholder="-1001234567890" />
              <div className="row" style={{ gap: 10, alignItems: "center" }}>
                <button type="button" role="switch" aria-checked={t.pinned ?? true} onClick={() => updateChat(i, { pinned: !(t.pinned ?? true) })}
                  className="pressable" style={{ display: "inline-flex", alignItems: "center", gap: 6, minHeight: 40, padding: 0, border: 0, background: "transparent", color: "var(--text)", fontWeight: 600, fontSize: 13, cursor: "pointer" }}>
                  <PushPin size={16} color={t.pinned ?? true ? "var(--brand-leaf)" : "var(--text-muted)"} />
                  {tr("app.admin_promo_screen.368")}
                </button>
                <button type="button" onClick={() => removeChat(i)} aria-label={tr("app.admin_promo_screen.369")}
                  className="pressable" style={{ marginLeft: "auto", border: 0, background: "transparent", color: "var(--danger)", cursor: "pointer", minHeight: 40, display: "inline-flex", alignItems: "center" }}>
                  <Trash size={16} />
                </button>
              </div>
            </div>
          ))}
        </div>

        {err ? <div style={{ color: "var(--danger)", fontSize: 13 }}>{err}</div> : null}

        <div className="row" style={{ gap: 10 }}>
          <Button variant="secondary" onClick={onClose} disabled={busy} style={{ flex: 1 }}>{tr("app.admin_promo_screen.370")}</Button>
          <Button block disabled={!valid || busy} loading={busy} onClick={() => void save()} style={{ flex: 2 }}>
            {isCreate ? tr("app.admin_categories_screen.209") : tr("app.admin_categories_screen.208")}
          </Button>
        </div>
      </div>
    </Modal>
  );
}
