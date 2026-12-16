import { useEffect, type ReactNode } from "react";
import { CaretLeft } from "@phosphor-icons/react";
import { getBackButton, hapticImpact } from "../lib/host";
import { useRouter } from "../router";
import { useHeaderPhoto } from "../state/header";
import { t } from "../lib/i18n";

interface TopBarProps {
  title: string;
  /** Show a back chevron (and hook the host back button to history). */
  back?: boolean;
  right?: ReactNode;
  subtitle?: ReactNode;
}

/** Шапка экрана: фотография владелицы с товаром + название раздела поверх.

    Фото под тёмной подложкой (градиент снизу), поэтому белый заголовок и
    иконка «назад» читаются на любом участке снимка — даже на светлом платье
    и белом шатре.
*/
export function TopBar({ title, back, right, subtitle }: TopBarProps) {
  const router = useRouter();
  // Фото шапки — только загруженное владелицей. Пока его нет (или пока не
  // загрузилось), показываем тёмную шапку без картинки: встроенного фото
  // больше нет, поэтому нет и «мелькания» старой фотографии.
  const { url } = useHeaderPhoto();
  const photo = url;

  useEffect(() => {
    const bb = getBackButton();
    if (!back) {
      bb.hide();
      return;
    }
    bb.show();
    const off = bb.onClick(() => router.back());
    return () => {
      off();
      bb.hide();
    };
  }, [back, router]);

  return (
    <header className="appbar appbar--hero">
      {photo ? <img className="appbar__photo" src={photo} alt="" aria-hidden /> : null}
      {photo ? <div className="appbar__scrim" aria-hidden /> : null}
      <div className="appbar__inner">
        {back ? (
          <button
            type="button"
            className="pressable appbar__back"
            aria-label={t("app.top_bar.44")}
            onClick={() => {
              hapticImpact("light");
              router.back();
            }}
          >
            <CaretLeft size={22} weight="bold" />
          </button>
        ) : null}
        <div style={{ minWidth: 0, flex: 1 }}>
          <h1 className="appbar__title appbar__title--hero">{title}</h1>
          {subtitle ? <div className="appbar__subtitle">{subtitle}</div> : null}
        </div>
        {right ? <div className="appbar__right">{right}</div> : null}
      </div>
    </header>
  );
}

