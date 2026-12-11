import { useEffect, type ReactNode } from "react";
import { CaretLeft } from "@phosphor-icons/react";
import { getBackButton, hapticImpact } from "../lib/host";
import { useRouter } from "../router";
import { useHeaderPhoto } from "../state/header";
import headerPhoto from "../assets/header.webp";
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
  // Фото из настроек, если владелица его меняла; иначе встроенное.
  const { url } = useHeaderPhoto();
  const photo = url ?? headerPhoto;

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
      <img className="appbar__photo" src={photo} alt="" aria-hidden />
      <div className="appbar__scrim" aria-hidden />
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

