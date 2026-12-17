import json
import pathlib

OUT = pathlib.Path(r"C:\Users\vkmot\Documents")

# ---------------- WCAG ----------------

def _lin(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

def lum(h: str) -> float:
    h = h.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)

def contrast(a: str, b: str) -> float:
    la, lb = lum(a), lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)

# ---------------- Палитры (финальный набор) ----------------
# Токены: bg, surface, surface2, text, muted, border, primary, onPrimary,
#         heroA, heroB, successBg, successFg

PALETTES = [
    ("warm", "1 — Тёплая натуральная",
     "Текущая медово-кремовая палитра магазина. Остаётся по умолчанию; подходит тёплому магазину: еда, подарки, рукоделие.",
     dict(bg="#faf7f2", surface="#ffffff", surface2="#f1ebe0", text="#2a2119", muted="#6e6255",
          border="#e7decf", primary="#b45309", onPrimary="#ffffff", heroA="#b45309", heroB="#7c2d12",
          successBg="#dcfce7", successFg="#166534"),
     dict(bg="#191510", surface="#221d17", surface2="#2c261e", text="#f3ece0", muted="#a99c8b",
          border="#3a3227", primary="#b45309", onPrimary="#ffffff", heroA="#92400e", heroB="#451a03",
          successBg="#052e16", successFg="#86efac")),

    ("lavender", "2 — Лаванда",
     "Женственная сиреневая. Для бьюти, цветов, товаров handmade и свечей.",
     dict(bg="#faf5ff", surface="#ffffff", surface2="#f3e8ff", text="#3b0764", muted="#7c6a94",
          border="#ead9f7", primary="#7c3aed", onPrimary="#ffffff", heroA="#7c3aed", heroB="#4c1d95",
          successBg="#dcfce7", successFg="#166534"),
     dict(bg="#1a1025", surface="#241633", surface2="#2e1d42", text="#ede9fe", muted="#b3a4cf",
          border="#3f2d55", primary="#a78bfa", onPrimary="#1a1025", heroA="#6d28d9", heroB="#3b0764",
          successBg="#052e16", successFg="#86efac")),

    ("rose", "3 — Роза",
     "Мягкая розовая с лавандовым характером (из библиотеки: Beauty/Spa «Soft pink + lavender»). "
     "Для цветочных, бьюти, подарков и всей женской аудитории.",
     dict(bg="#fdf2f8", surface="#ffffff", surface2="#fce7f3", text="#831843", muted="#9d174d",
          border="#fbcfe8", primary="#db2777", onPrimary="#ffffff", heroA="#db2777", heroB="#831843",
          successBg="#dcfce7", successFg="#166534"),
     dict(bg="#34091e", surface="#431029", surface2="#521733", text="#fce7f3", muted="#e7a6c5",
          border="#63203f", primary="#f472b6", onPrimary="#4a0d2b", heroA="#be185d", heroB="#500724",
          successBg="#052e16", successFg="#86efac")),

    ("silver", "4 — Серебро",
     "Чёрный с холодным серебристо-белым акцентом (из библиотеки: «Pure black + white», Photography Studio). "
     "Для строгого премиума: техника, украшения, аксессуары, минимализм.",
     dict(bg="#fafafa", surface="#ffffff", surface2="#f4f4f5", text="#09090b", muted="#52525b",
          border="#e4e4e7", primary="#18181b", onPrimary="#ffffff", heroA="#3f3f46", heroB="#09090b",
          successBg="#dcfce7", successFg="#166534"),
     dict(bg="#000000", surface="#0c0c0c", surface2="#181818", text="#fafafa", muted="#a1a1aa",
          border="#27272a", primary="#e4e4e7", onPrimary="#09090b", heroA="#52525b", heroB="#09090b",
          successBg="#052e16", successFg="#86efac")),

    ("mint", "5 — Свежая мята",
     "Прохладная зелёно-голубая. Для здравниц, эко-товаров, спорта и свежих продуктов.",
     dict(bg="#f0fdfa", surface="#ffffff", surface2="#ccfbf1", text="#134e4a", muted="#3f7268",
          border="#99f6e4", primary="#0f766e", onPrimary="#ffffff", heroA="#0f766e", heroB="#134e4a",
          successBg="#dcfce7", successFg="#166534"),
     dict(bg="#042f2e", surface="#134e4a", surface2="#115e59", text="#ccfbf1", muted="#8fd6cb",
          border="#1d6b62", primary="#2dd4bf", onPrimary="#042f2e", heroA="#0f766e", heroB="#134e4a",
          successBg="#052e16", successFg="#86efac")),
]

# ---------------- Отчёт по контрасту ----------------

CHECKS = [
    ("Текст на фоне", "text", "bg", 4.5),
    ("Текст на поверхности", "text", "surface", 4.5),
    ("Текст на поверхности-2", "text", "surface2", 4.5),
    ("Приглушённый текст на фоне", "muted", "bg", 4.5),
    ("Приглушённый текст на поверхности", "muted", "surface", 4.5),
    ("Текст на акценте (кнопки)", "onPrimary", "primary", 4.5),
    ("Акцент на поверхности (вкладки/чипы)", "primary", "surface", 3.0),
    ("Успех: текст на фоне плашки", "successFg", "successBg", 4.5),
    ("Белый текст на герое (тёмный край)", None, "heroB", 4.5),
    ("Белый текст на герое (акцентный край)", None, "heroA", 3.0),
]

lines = []
failures = []
for pid, title, desc, light, dark in PALETTES:
    for tname, t in (("светлая", light), ("тёмная", dark)):
        lines.append(f"=== {title} — {tname} ===")
        for label, fk, tk, need in CHECKS:
            if fk is None:
                fg = "#ffffff"
            else:
                fg = t[fk]
            bg = t[tk]
            ratio = contrast(fg, bg)
            ok = ratio >= need
            mark = "OK " if ok else "FAIL"
            lines.append(f"  [{mark}] {label}: {ratio:.2f} (нужно ≥{need})")
            if not ok:
                failures.append(f"{title} / {tname}: {label} {ratio:.2f} < {need}")
        lines.append("")

report = "\n".join(lines)
if failures:
    report += "\n!!! ПРОВАЛЫ КОНТРАСТА:\n" + "\n".join(failures) + "\n"
else:
    report += "\nВсе проверки контраста пройдены.\n"
(OUT / "palette-contrast-report.txt").write_text(report, encoding="utf-8")

if failures:
    raise SystemExit("контраст не прошёл — страницы не генерируются")

# ---------------- Генерация страниц ----------------

TOKEN_NAMES = {
    "bg": "Фон", "surface": "Поверхность", "surface2": "Поверхность-2", "text": "Текст",
    "muted": "Приглушённый текст", "border": "Границы", "primary": "Акцент (кнопки)",
    "onPrimary": "Текст на акценте", "successBg": "Успех (фон)", "successFg": "Успех (текст)",
}

TPL = """<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body { height: 100%; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    background: #111318; color: #e8e8ea; padding: 16px;
  }
  .head { max-width: 1100px; margin: 0 auto 18px; display: flex; flex-wrap: wrap; gap: 12px; align-items: center; }
  .head h1 { font-size: 18px; font-weight: 700; }
  .head .desc { color: #9aa0ac; font-size: 13px; flex: 1; min-width: 260px; line-height: 1.45; }
  .theme-toggle { margin-left: auto; display: flex; border: 1px solid #3a3d46; border-radius: 999px; overflow: hidden; }
  .theme-toggle button { border: 0; background: #1c1f26; color: #c9ccd4; padding: 9px 18px; font-size: 13px; font-weight: 600; cursor: pointer; min-height: 40px; }
  .theme-toggle button[data-active="true"] { background: #f5f5f7; color: #111318; }
  .stage { max-width: 1100px; margin: 0 auto; display: flex; gap: 24px; flex-wrap: wrap; align-items: flex-start; }

  .phone { width: 400px; max-width: 100%; border-radius: 28px; border: 1px solid #33363e; overflow: hidden;
    background: __BG__; color: __TEXT__; box-shadow: 0 12px 40px rgba(0,0,0,.45); transition: background .25s ease, color .25s ease; }
  .phone__inner { display: flex; flex-direction: column; min-height: 640px; }

  .appbar { display: flex; align-items: center; gap: 8px; padding: 12px 14px; background: __SURFACE__; border-bottom: 1px solid __BORDER__; }
  .appbar__back { width: 36px; height: 36px; border-radius: 50%; border: 1px solid __BORDER__; background: __SURFACE__; color: __TEXT__;
    display: inline-flex; align-items: center; justify-content: center; font-size: 16px; cursor: pointer; flex: 0 0 auto; }
  .appbar__title { font-size: 17px; font-weight: 700; flex: 1; }
  .appbar__cart { position: relative; width: 36px; height: 36px; border-radius: 50%; border: 1px solid __BORDER__; background: __SURFACE__;
    display: inline-flex; align-items: center; justify-content: center; font-size: 16px; cursor: pointer; flex: 0 0 auto; }
  .appbar__badge { position: absolute; top: -4px; right: -4px; min-width: 17px; height: 17px; padding: 0 4px; border-radius: 9px;
    background: __PRIMARY__; color: __ONPRIMARY__; font-size: 10px; line-height: 17px; text-align: center; font-weight: 700; }

  .hero { position: relative; height: 120px; overflow: hidden; background: linear-gradient(135deg, __HEROA__, __HEROB__); }
  .hero__scrim { position: absolute; inset: 0; background: linear-gradient(180deg, rgba(0,0,0,.30) 0%, rgba(0,0,0,.10) 45%, rgba(0,0,0,.55) 100%); }
  .hero__text { position: absolute; left: 16px; bottom: 12px; color: #fff; text-shadow: 0 1px 6px rgba(0,0,0,.6); }
  .hero__name { font-size: 19px; font-weight: 800; }
  .hero__sub { font-size: 12px; opacity: .92; margin-top: 2px; }

  .content { flex: 1; padding: 14px; display: flex; flex-direction: column; gap: 14px; }
  .chips { display: flex; gap: 8px; overflow-x: auto; }
  .chip { flex: 0 0 auto; padding: 7px 13px; border-radius: 999px; border: 1px solid __BORDER__; background: __SURFACE__;
    color: __MUTED__; font-size: 13px; font-weight: 600; cursor: pointer; }
  .chip[data-active="true"] { background: __PRIMARY__; color: __ONPRIMARY__; border-color: __PRIMARY__; }

  .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
  .card { background: __SURFACE__; border: 1px solid __BORDER__; border-radius: 14px; overflow: hidden;
    box-shadow: 0 1px 2px rgba(0,0,0,.06), 0 4px 14px rgba(0,0,0,.05); display: flex; flex-direction: column; }
  .card__photo { height: 96px; display: flex; align-items: center; justify-content: center; font-size: 40px; background: __SURFACE2__; }
  .card__body { padding: 10px 12px 12px; display: flex; flex-direction: column; gap: 8px; flex: 1; }
  .card__title { font-size: 13.5px; font-weight: 650; line-height: 1.3; }
  .card__foot { display: flex; align-items: center; justify-content: space-between; margin-top: auto; }
  .card__price { font-size: 15px; font-weight: 800; font-variant-numeric: tabular-nums; }
  .card__add { width: 34px; height: 34px; border-radius: 10px; border: 0; background: __PRIMARY__; color: __ONPRIMARY__;
    font-size: 18px; font-weight: 700; cursor: pointer; display: inline-flex; align-items: center; justify-content: center; }
  .pill { align-self: flex-start; font-size: 11px; font-weight: 700; padding: 3px 8px; border-radius: 999px;
    background: __SUCCESFBG__; color: __SUCCESSFG__; }

  .cta { border: 0; border-radius: 14px; background: __PRIMARY__; color: __ONPRIMARY__; font-size: 15px; font-weight: 700;
    min-height: 50px; cursor: pointer; }

  .tabbar { display: flex; border-top: 1px solid __BORDER__; background: __SURFACE__; padding-bottom: 6px; }
  .tabbar__item { flex: 1; display: flex; flex-direction: column; align-items: center; gap: 2px; padding: 8px 0 4px;
    border: 0; background: transparent; color: __MUTED__; font-size: 10.5px; font-weight: 600; cursor: pointer; position: relative; }
  .tabbar__item[data-active="true"] { color: __PRIMARY__; }
  .tabbar__icon { font-size: 19px; }
  .tabbar__badge { position: absolute; top: 2px; right: calc(50% - 20px); min-width: 16px; height: 16px; padding: 0 4px; border-radius: 8px;
    background: __PRIMARY__; color: __ONPRIMARY__; font-size: 10px; line-height: 16px; text-align: center; font-weight: 700; }

  .legend { flex: 1; min-width: 300px; background: #1c1f26; border: 1px solid #33363e; border-radius: 16px; padding: 18px; font-size: 13px; }
  .legend h2 { font-size: 16px; margin-bottom: 10px; }
  .swatches { display: grid; grid-template-columns: repeat(auto-fill, minmax(160px, 1fr)); gap: 10px; }
  .swatch { display: flex; align-items: center; gap: 10px; background: #14161c; border: 1px solid #2a2d35; border-radius: 10px; padding: 8px 10px; }
  .swatch__color { width: 34px; height: 34px; border-radius: 8px; border: 1px solid rgba(255,255,255,.14); flex: 0 0 auto; }
  .swatch__name { font-weight: 650; font-size: 12px; }
  .swatch__hex { color: #9aa0ac; font-size: 11px; font-family: ui-monospace, Consolas, monospace; }
  .legend .note { margin-top: 14px; color: #9aa0ac; line-height: 1.5; font-size: 12px; }
</style>
</head>
<body>
  <div class="head">
    <h1>__TITLE__</h1>
    <div class="desc">__DESC__</div>
    <div class="theme-toggle">
      <button data-theme="light" data-active="true">Светлая</button>
      <button data-theme="dark">Тёмная</button>
    </div>
  </div>

  <div class="stage">
    <div class="phone" id="phone">
      <div class="phone__inner">
        <div class="appbar">
          <span class="appbar__back">‹</span>
          <span class="appbar__title">Магазин</span>
          <span class="appbar__cart">🛍<span class="appbar__badge">2</span></span>
        </div>
        <div class="hero">
          <div class="hero__scrim"></div>
          <div class="hero__text">
            <div class="hero__name">Мой магазин</div>
            <div class="hero__sub">Доставка по городу · самовывоз</div>
          </div>
        </div>
        <div class="content">
          <div class="chips">
            <span class="chip" data-active="true">Всё</span>
            <span class="chip">Хиты</span>
            <span class="chip">Новинки</span>
            <span class="chip">Подарки</span>
            <span class="chip">Скидки</span>
          </div>
          <div class="grid">
            <div class="card">
              <div class="card__photo">🕯️</div>
              <div class="card__body">
                <span class="pill">Хит</span>
                <div class="card__title">Аромасвеча «Лаванда», 200 мл</div>
                <div class="card__foot"><span class="card__price">690 ₽</span><button class="card__add">+</button></div>
              </div>
            </div>
            <div class="card">
              <div class="card__photo">🧴</div>
              <div class="card__body">
                <div class="card__title">Мыло ручной работы, 100 г</div>
                <div class="card__foot"><span class="card__price">320 ₽</span><button class="card__add">+</button></div>
              </div>
            </div>
            <div class="card">
              <div class="card__photo">☕</div>
              <div class="card__body">
                <div class="card__title">Кружка керамическая, 350 мл</div>
                <div class="card__foot"><span class="card__price">850 ₽</span><button class="card__add">+</button></div>
              </div>
            </div>
            <div class="card">
              <div class="card__photo">🍫</div>
              <div class="card__body">
                <div class="card__title">Шоколад крафтовый, 70%</div>
                <div class="card__foot"><span class="card__price">410 ₽</span><button class="card__add">+</button></div>
              </div>
            </div>
          </div>
          <button class="cta">Перейти в корзину</button>
        </div>
        <nav class="tabbar">
          <button class="tabbar__item" data-active="true"><span class="tabbar__icon">🏠</span>Каталог</button>
          <button class="tabbar__item"><span class="tabbar__icon">🛒</span><span class="tabbar__badge">2</span>Корзина</button>
          <button class="tabbar__item"><span class="tabbar__icon">📋</span>Заказы</button>
          <button class="tabbar__item"><span class="tabbar__icon">👤</span>Профиль</button>
        </nav>
      </div>
    </div>

    <div class="legend">
      <h2>Токены (светлая тема)</h2>
      <div class="swatches">__SWATCHES_LIGHT__</div>
      <h2 style="margin-top:16px">Токены (тёмная тема)</h2>
      <div class="swatches">__SWATCHES_DARK__</div>
      <div class="note">Контраст текста и кнопок проверен по WCAG AA (≥ 4.5:1).
      Фото шапки и белый текст поверх него не ломаются: подложка затемняется градиентом.
      В реальном мини-аппе палитра применяется слоем <code>data-palette</code> до первой отрисовки.</div>
    </div>
  </div>

<script>
const LIGHT = __LIGHTJSON__;
const DARK = __DARKJSON__;
let theme = "light";
const phone = document.getElementById("phone");

function apply() {
  const t = theme === "light" ? LIGHT : DARK;
  const map = {
    "--bg": t.bg, "--surface": t.surface, "--surface-2": t.surface2, "--text": t.text,
    "--text-muted": t.muted, "--border": t.border, "--primary": t.primary,
    "--primary-contrast": t.onPrimary, "--success-bg": t.successBg, "--success-fg": t.successFg,
    "--hero-a": t.heroA, "--hero-b": t.heroB,
  };
  for (const [k, v] of Object.entries(map)) phone.style.setProperty(k, v);
  document.querySelectorAll(".theme-toggle button").forEach((b) => b.dataset.active = String(b.dataset.theme === theme));
}
document.querySelectorAll(".theme-toggle button").forEach((b) => b.addEventListener("click", () => { theme = b.dataset.theme; apply(); }));
apply();
</script>
</body>
</html>
"""

def swatches(t):
    parts = []
    for key, name in TOKEN_NAMES.items():
        parts.append(
            '<div class="swatch"><div class="swatch__color" style="background:' + t[key] + '"></div>'
            '<div><div class="swatch__name">' + name + '</div>'
            '<div class="swatch__hex">' + t[key] + '</div></div></div>'
        )
    return "\n".join(parts)

for idx, (pid, title, desc, light, dark) in enumerate(PALETTES, 1):
    html = (TPL
        .replace("__TITLE__", title)
        .replace("__DESC__", desc)
        .replace("__BG__", light["bg"]).replace("__TEXT__", light["text"])
        .replace("__SURFACE__", light["surface"]).replace("__SURFACE2__", light["surface2"])
        .replace("__BORDER__", light["border"]).replace("__MUTED__", light["muted"])
        .replace("__PRIMARY__", light["primary"]).replace("__ONPRIMARY__", light["onPrimary"])
        .replace("__HEROA__", light["heroA"]).replace("__HEROB__", light["heroB"])
        .replace("__SUCCESFBG__", light["successBg"]).replace("__SUCCESSFG__", light["successFg"])
        .replace("__SWATCHES_LIGHT__", swatches(light))
        .replace("__SWATCHES_DARK__", swatches(dark))
        .replace("__LIGHTJSON__", json.dumps(light, ensure_ascii=False))
        .replace("__DARKJSON__", json.dumps(dark, ensure_ascii=False)))
    path = OUT / f"palette-{idx}.html"
    path.write_text(html, encoding="utf-8")
    print(path.name)

print("done")