import { useRef, useState } from "react";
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
} from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { useApi } from "../../hooks/useApi";
import { hapticNotify } from "../../lib/host";
import { AdminShell } from "./AdminShell";
import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import { Modal } from "../../components/Modal";
import { ScreenState } from "../../components/ScreenState";
import { SkeletonList } from "../../components/Skeleton";
import { EmptyState } from "../../components/EmptyState";
import type { PromoMessage, PromoTarget } from "../../lib/types";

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
      title="Промо"
      right={
        <Button size="sm" icon={<Plus size={18} weight="bold" />}
          onClick={() => setEditing("new")} style={{ marginRight: 8 }}>
          Создать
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
            title="Промо-сообщений ещё нет"
            description="Создайте первое: текст с эмодзи, обложку и код. Владелица отправит его покупателям, а заказы придут с пометкой источника."
            action={
              <Button icon={<Megaphone size={18} />} onClick={() => setEditing("new")}>
                Создать промо
              </Button>
            }
          />
        )}
        content={(list) => (
          <div className="stack" style={{ gap: 12 }}>
            <div className="muted" style={{ fontSize: 13 }}>
              Готовьте тексты заранее. «Отправить мне» пришлёт сообщение вам — перешлите
              его покупателям. Для MAX-каналов можно опубликовать автоматически.
            </div>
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

  const run = async (fn: () => Promise<void>) => {
    if (busy) return;
    setBusy(true);
    try {
      await fn();
    } catch (e) {
      hapticNotify("error");
      setFeedback({ ok: false, text: e instanceof Error ? e.message : "Ошибка" });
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
          ? { ok: true, text: "Отправила вам в мессенджер — перешлите покупателям." }
          : { ok: false, text: "Не удалось поставить в очередь (нет включённой платформы)." },
      );
    });

  const publish = () =>
    run(async () => {
      const r = await api.ownerPromoPublish(promo.id);
      hapticNotify("success");
      const tail = r.errors.length ? ` · ошибок: ${r.errors.length}` : "";
      setFeedback({ ok: r.sent > 0, text: `Опубликовано: ${r.sent} · закреплено: ${r.pinned}${tail}` });
    });

  const toggleActive = () =>
    run(async () => {
      await api.ownerPromoPatch(promo.id, { is_active: !promo.is_active });
      onChanged();
    });

  const remove = () =>
    run(async () => {
      if (!window.confirm("Удалить это промо-сообщение?")) return;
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
              {promo.is_active ? "Активно" : "Выключено"}
            </span>
            <span
              style={{
                padding: "2px 8px", borderRadius: 999, fontSize: 12, fontWeight: 600,
                background: promo.is_active ? "color-mix(in srgb, var(--brand-leaf) 18%, transparent)" : "var(--surface-2)",
                color: promo.is_active ? "var(--brand-leaf)" : "var(--text-muted)",
              }}
            >
              {promo.is_active ? "считается" : "не считается"}
            </span>
          </div>
          <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>код: {promo.code}</div>
          <div style={{ marginTop: 6, whiteSpace: "pre-wrap", fontSize: 14, maxHeight: 72, overflow: "hidden" }}>
            {promo.text}
          </div>
          {chats.length > 0 ? (
            <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
              MAX-каналов: {chats.length}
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
          Изменить
        </Button>
        <Button size="sm" variant="secondary" icon={<PaperPlaneTilt size={16} />} disabled={busy} onClick={() => void sendMe()}>
          Отправить мне
        </Button>
        {chats.length > 0 ? (
          <Button size="sm" variant="brand" icon={<PushPin size={16} />} disabled={busy} onClick={() => void publish()}>
            Опубликовать в MAX
          </Button>
        ) : null}
        <Button size="sm" variant="ghost" icon={promo.is_active ? <ToggleRight size={18} /> : <ToggleLeft size={18} />} disabled={busy} onClick={() => void toggleActive()}>
          {promo.is_active ? "Выключить" : "Включить"}
        </Button>
        <Button size="sm" variant="danger" icon={<Trash size={16} />} disabled={busy} onClick={() => void remove()}>
          Удалить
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

  const valid = text.trim().length >= 2;

  const pickCover = (file: File) => {
    setCoverFile(file);
    setRemoveCover(false);
    setCoverPreview(URL.createObjectURL(file));
  };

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
        const created = await api.ownerPromoCreate({
          text: text.trim(),
          code: code.trim() || undefined,
          is_active: isActive,
          targets: cleanTargets,
        });
        id = created.id;
      } else {
        id = initial!.id;
        await api.ownerPromoPatch(id, {
          text: text.trim(),
          ...(code.trim() ? { code: code.trim() } : {}),
          is_active: isActive,
        });
        await api.ownerPromoSetTargets(id, cleanTargets);
      }
      // Обложка: новый файл → загрузить; пометка «убрать» → снять.
      if (coverFile) {
        await api.ownerPromoUploadCover(id, coverFile);
      } else if (removeCover && initial?.cover_media_id) {
        await api.ownerPromoPatch(id, { cover_media_id: null });
      }
      hapticNotify("success");
      onSaved();
    } catch (e) {
      hapticNotify("error");
      setErr(e instanceof Error ? e.message : "Не удалось сохранить");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal open onClose={onClose} title={isCreate ? "Новое промо" : "Изменить промо"}>
      <div className="stack" style={{ gap: 14 }}>
        <Field
          label="Текст сообщения"
          required
          multiline
          rows={4}
          value={text}
          onChange={setText}
          placeholder="🍯 Свежий мёд этого розлива! Заказ в один тап 👇"
          hint="Эмодзи и переносы строк сохранятся. Кнопка «Открыть магазин» добавится сама."
        />

        <Field
          label="Код источника"
          value={code}
          onChange={setCode}
          placeholder="лето (сгенерируем сам, если оставить пустым)"
          hint="По нему в «Обзоре» видно, сколько заказов пришло из этой рассылки."
        />

        <div>
          <span style={{ fontSize: 13, fontWeight: 600, color: "var(--text-muted)" }}>Обложка (необязательно)</span>
          <div className="row" style={{ gap: 10, alignItems: "center", marginTop: 6 }}>
            <button
              type="button"
              aria-label="Загрузить обложку"
              className="pressable"
              onClick={() => fileRef.current?.click()}
              style={{ width: 84, height: 84, borderRadius: "var(--radius-sm)", border: "1px dashed var(--border)", background: "var(--surface)", color: "var(--text-muted)", cursor: "pointer", display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: 4, overflow: "hidden" }}
            >
              {coverPreview ? (
                <img src={coverPreview} alt="" style={{ width: "100%", height: "100%", objectFit: "cover" }} />
              ) : (
                <>
                  <Upload size={22} />
                  <span style={{ fontSize: 11 }}>Фото</span>
                </>
              )}
            </button>
            {coverPreview ? (
              <button type="button" className="pressable" onClick={() => { setCoverPreview(null); setCoverFile(null); setRemoveCover(true); if (fileRef.current) fileRef.current.value = ""; }}
                style={{ border: 0, background: "transparent", color: "var(--danger)", fontWeight: 600, fontSize: 13, cursor: "pointer", display: "inline-flex", alignItems: "center", gap: 4, minHeight: 44 }}>
                <Trash size={16} /> Убрать
              </button>
            ) : null}
          </div>
          <input ref={fileRef} type="file" accept="image/*" hidden
            onChange={(e) => { const f = e.target.files?.[0]; if (f) pickCover(f); }} />
        </div>

        <button
          type="button"
          role="switch"
          aria-checked={isActive}
          onClick={() => setIsActive((v) => !v)}
          className="pressable"
          style={{ display: "inline-flex", alignItems: "center", gap: 8, minHeight: 44, padding: 0, border: 0, background: "transparent", color: "var(--text)", fontWeight: 650, fontSize: 15, cursor: "pointer" }}
        >
          {isActive ? <ToggleRight size={26} color="var(--brand-leaf)" /> : <ToggleLeft size={26} color="var(--text-muted)" />}
          Считать заказы из этой рассылки
        </button>

        <div className="card stack" style={{ padding: 12, gap: 8, background: "var(--surface-2)" }}>
          <div className="row row--between">
            <span style={{ fontSize: 13, fontWeight: 600 }}>MAX-каналы (бот сам опубликует и закрепляет)</span>
            <Button size="sm" variant="secondary" icon={<Plus size={14} />} onClick={addChat}>Канал</Button>
          </div>
          {targets.length === 0 ? (
            <div className="muted" style={{ fontSize: 13 }}>
              Не обязательно. Для Telegram достаточно «Отправить мне». Бот должен быть админом канала.
            </div>
          ) : null}
          {targets.map((t, i) => (
            <div key={i} className="stack" style={{ gap: 6 }}>
              <Field label={`chat_id канала ${i + 1}`} value={t.chat_id} onChange={(v) => updateChat(i, { chat_id: v })}
                placeholder="-1001234567890" />
              <div className="row" style={{ gap: 10, alignItems: "center" }}>
                <button type="button" role="switch" aria-checked={t.pinned ?? true} onClick={() => updateChat(i, { pinned: !(t.pinned ?? true) })}
                  className="pressable" style={{ display: "inline-flex", alignItems: "center", gap: 6, minHeight: 40, padding: 0, border: 0, background: "transparent", color: "var(--text)", fontWeight: 600, fontSize: 13, cursor: "pointer" }}>
                  <PushPin size={16} color={t.pinned ?? true ? "var(--brand-leaf)" : "var(--text-muted)"} />
                  Закрепить
                </button>
                <button type="button" onClick={() => removeChat(i)} aria-label="Удалить канал"
                  className="pressable" style={{ marginLeft: "auto", border: 0, background: "transparent", color: "var(--danger)", cursor: "pointer", minHeight: 40, display: "inline-flex", alignItems: "center" }}>
                  <Trash size={16} />
                </button>
              </div>
            </div>
          ))}
        </div>

        {err ? <div style={{ color: "var(--danger)", fontSize: 13 }}>{err}</div> : null}

        <div className="row" style={{ gap: 10 }}>
          <Button variant="secondary" onClick={onClose} disabled={busy} style={{ flex: 1 }}>Отмена</Button>
          <Button block disabled={!valid || busy} loading={busy} onClick={() => void save()} style={{ flex: 2 }}>
            {isCreate ? "Создать" : "Сохранить"}
          </Button>
        </div>
      </div>
    </Modal>
  );
}
