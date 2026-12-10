import { useRef, useState } from "react";
import { Camera, ArrowCounterClockwise } from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { hapticNotify } from "../../lib/host";
import { showToast } from "../../lib/toast";
import { useHeaderPhoto } from "../../state/header";
import { Button } from "../../components/Button";

/** Блок «Фото шапки»: владелица сама меняет фотографию, которая стоит
    в верхней части каждой страницы магазина.

    Внутри — превью в том же кадре, что и на экранах, поэтому видно, как
    снимок обрежется. Кнопки: заменить и вернуть стандартное фото.
*/
export function HeaderPhotoBlock() {
  const { url, refresh } = useHeaderPhoto();
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const upload = async (file: File) => {
    setBusy(true);
    try {
      await api.ownerSetHeaderPhoto(file);
      await refresh();
      hapticNotify("success");
      showToast("Фото шапки обновлено");
    } catch (e) {
      hapticNotify("error");
      showToast(e instanceof Error ? e.message : "Не удалось загрузить фото");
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
      showToast("Вернули стандартное фото");
    } catch (e) {
      hapticNotify("error");
      showToast(e instanceof Error ? e.message : "Не удалось вернуть фото");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="card stack" style={{ padding: 14, gap: 10 }}>
      <div className="row" style={{ gap: 8, alignItems: "center" }}>
        <Camera size={18} weight="duotone" color="var(--brand-leaf)" />
        <div className="section-title" style={{ marginBottom: 0 }}>Фото шапки</div>
      </div>
      <div className="muted" style={{ fontSize: 13, marginTop: -4 }}>
        Это фотография в верхней части каждой страницы магазина.
      </div>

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
            alt="Фото шапки"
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
            Стоит стандартное фото магазина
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
          Каталог
        </span>
      </div>

      {busy ? (
        <div className="muted" style={{ fontSize: 13 }}>Загружаем фото…</div>
      ) : null}

      <div className="row" style={{ gap: 8 }}>
        <Button
          block
          variant="secondary"
          disabled={busy}
          icon={<Camera size={18} weight="bold" />}
          onClick={() => fileRef.current?.click()}
        >
          Заменить фото
        </Button>
        {url ? (
          <Button
            variant="ghost"
            disabled={busy}
            icon={<ArrowCounterClockwise size={18} weight="bold" />}
            onClick={() => void reset()}
          >
            Стандартное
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
    </div>
  );
}
