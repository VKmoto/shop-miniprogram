import { useRef, useState } from "react";
import { Camera, ArrowCounterClockwise } from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { hapticNotify } from "../../lib/host";
import { showToast } from "../../lib/toast";
import { useHeaderPhoto } from "../../state/header";
import { Button } from "../../components/Button";
import { t } from "../../lib/i18n";

/** Блок «Фото шапки»: владелица сама меняет фотографию, которая стоит
    в верхней части каждой страницы магазина.

    Внутри — превью в том же кадре, что и на экранах, поэтому видно, как
    снимок обрежется. Кнопки: загрузить/заменить и убрать фото; встроенного
    фото по умолчанию нет — без загрузки шапка остаётся без снимка.

    Режим `embedded`: блок стоит внутри секции-гармошки настроек — тогда
    собственная карточка и заголовок не нужны (их заменяет заголовок секции). */
export function HeaderPhotoBlock({ embedded = false }: { embedded?: boolean }) {
  const { url, refresh } = useHeaderPhoto();
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const upload = async (file: File) => {
    setBusy(true);
    try {
      await api.ownerSetHeaderPhoto(file);
      await refresh();
      hapticNotify("success");
      showToast(t("app.header_photo_block.400"));
    } catch (e) {
      hapticNotify("error");
      showToast(e instanceof Error ? e.message : t("app.header_photo_block.401"));
    } finally {
      setBusy(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  };

  const reset = async () => {
    setBusy(true);
    try {
      await api.ownerResetHeaderPhoto();
      await refresh();
      hapticNotify("success");
      showToast(t("app.header_photo_block.402"));
    } catch (e) {
      hapticNotify("error");
      showToast(e instanceof Error ? e.message : t("app.header_photo_block.403"));
    } finally {
      setBusy(false);
    }
  };

  const body = (
    <>
      <div
        style={{
          position: "relative",
          height: 132,
          borderRadius: "var(--radius-sm)",
          overflow: "hidden",
          background: "var(--surface-2)",
        }}
      >
        {url ? (
          <img
            src={url}
            alt={t("app.header_photo_block.404")}
            style={{ width: "100%", height: "100%", objectFit: "cover", objectPosition: "center 38%" }}
          />
        ) : (
          <div
            className="muted"
            style={{
              width: "100%", height: "100%",
              display: "flex", alignItems: "center", justifyContent: "center",
              fontSize: 13, textAlign: "center", padding: 12,
            }}
          >
            {t("app.header_photo_block.406")}
          </div>
        )}
        <div
          aria-hidden
          style={{
            position: "absolute", inset: 0,
            background: "linear-gradient(180deg, rgba(0,0,0,.35) 0%, rgba(0,0,0,.1) 45%, rgba(0,0,0,.7) 100%)",
          }}
        />
        <span
          style={{
            position: "absolute", left: 12, bottom: 10,
            color: "#fff", fontWeight: 800, fontSize: 17,
            textShadow: "0 1px 6px rgba(0,0,0,.6)",
          }}
        >
          {t("app.bottom_nav.5")}
        </span>
      </div>

      {busy ? (
        <div className="muted" style={{ fontSize: 13 }}>{t("app.header_photo_block.407")}</div>
      ) : null}

      <div className="row" style={{ gap: 8 }}>
        <Button
          block
          variant="secondary"
          disabled={busy}
          icon={<Camera size={18} weight="bold" />}
          onClick={() => fileRef.current?.click()}
        >
          {t("app.header_photo_block.408")}
        </Button>
        {url ? (
          <Button
            variant="ghost"
            disabled={busy}
            icon={<ArrowCounterClockwise size={18} weight="bold" />}
            onClick={() => void reset()}
          >
            {t("app.header_photo_block.409")}
          </Button>
        ) : null}
      </div>

      <input
        ref={fileRef}
        type="file"
        accept="image/*"
        hidden
        onChange={(e) => {
          const file = e.target.files?.[0];
          if (file) void upload(file);
        }}
      />
    </>
  );

  if (embedded) {
    return <div className="stack" style={{ gap: 10 }}>{body}</div>;
  }

  return (
    <div className="card stack" style={{ padding: 14, gap: 10 }}>
      <div className="row" style={{ gap: 8, alignItems: "center" }}>
        <Camera size={18} weight="duotone" color="var(--brand-leaf)" />
        <div className="section-title" style={{ marginBottom: 0 }}>{t("app.header_photo_block.404")}</div>
      </div>
      <div className="muted" style={{ fontSize: 13, marginTop: -4 }}>
        {t("app.header_photo_block.405")}
      </div>
      {body}
    </div>
  );
}