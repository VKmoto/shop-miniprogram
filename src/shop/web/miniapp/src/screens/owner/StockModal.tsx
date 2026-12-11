import { useEffect, useState } from "react";
import { DownloadSimple, PaperPlaneRight, Warning } from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { formatMoney } from "../../lib/format";
import { hapticNotify } from "../../lib/host";
import { showToast } from "../../lib/toast";
import { Button } from "../../components/Button";
import { Modal } from "../../components/Modal";
import type { StockRow } from "../../lib/types";
import { t } from "../../lib/i18n";

/** Окно «Остатки»: все товары и фасовки с остатками в одном месте.

    Две кнопки:
    - «Скачать файл» — CSV для Excel (в вебвью мессенджера скачивание иногда
      блокируется, поэтому есть второй путь);
    - «Отправить в бота» — файл придёт в личный чат с ботом, откуда его можно
      открыть или переслать. Это основной путь на телефоне.
*/
export function StockModal({ onClose }: { onClose: () => void }) {
  const [rows, setRows] = useState<StockRow[] | null>(null);
  const [csv, setCsv] = useState("");
  const [filename, setFilename] = useState("stock.csv");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let alive = true;
    api
      .ownerStock()
      .then((res) => {
        if (!alive) return;
        setRows(res.rows);
        setCsv(res.csv);
        setFilename(res.filename);
      })
      .catch((e: unknown) => {
        if (alive) setError(e instanceof Error ? e.message : t("app.stock_modal.410"));
      });
    return () => {
      alive = false;
    };
  }, []);

  const download = () => {
    try {
      const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 2000);
      showToast(t("app.stock_modal.411"));
    } catch {
      hapticNotify("error");
      showToast(t("app.stock_modal.412"));
    }
  };

  const sendToBot = async () => {
    if (busy) return;
    setBusy(true);
    try {
      await api.ownerStockSend();
      hapticNotify("success");
      showToast(t("app.stock_modal.413"));
    } catch (e) {
      hapticNotify("error");
      showToast(e instanceof Error ? e.message : t("app.stock_modal.414"));
    } finally {
      setBusy(false);
    }
  };

  const total = rows?.length ?? 0;
  const out = rows?.filter((r) => r.stock !== null && r.stock <= 0).length ?? 0;

  return (
    <Modal open onClose={onClose} title={t("app.admin_products_screen.321")}>
      <div className="stack" style={{ gap: 12 }}>
        <div className="muted" style={{ fontSize: 13 }}>
          {rows === null && !error
            ? t("app.stock_modal.415")
            : error
              ? error
              : t("app.stock_modal.416", { "0": total, "1": out ? t("app.stock_modal.417", { "0": out }) : "" })}
        </div>

        {rows && rows.length > 0 ? (
          <div style={{ maxHeight: "48vh", overflowY: "auto", border: "1px solid var(--border)", borderRadius: "var(--radius-sm)" }}>
            {rows.map((r, i) => {
              const empty = r.stock !== null && r.stock <= 0;
              return (
                <div
                  key={`${r.product_id}:${r.variant}:${i}`}
                  className="row row--between"
                  style={{
                    gap: 8, padding: "8px 10px", alignItems: "flex-start",
                    borderTop: i === 0 ? "none" : "1px solid var(--border)",
                    opacity: r.is_active ? 1 : 0.55,
                  }}
                >
                  <div style={{ flex: 1, minWidth: 0 }}>
                    {/* название переносится по словам, а не обрезается: длинные
                        названия с фасовкой иначе не прочитать («Шоколад ручной
                        работы с …»). Фасовка — отдельной строкой. */}
                    <div style={{ fontSize: 14, fontWeight: 600, lineHeight: 1.3, wordBreak: "break-word" }}>
                      {r.title}
                    </div>
                    {r.variant ? (
                      <div className="muted" style={{ fontSize: 13, lineHeight: 1.3 }}>
                        {r.variant}
                      </div>
                    ) : null}
                    <div className="muted" style={{ fontSize: 12 }}>
                      {formatMoney(r.price)}
                      {!r.is_active ? t("app.admin_products_screen.326") : ""}
                    </div>
                  </div>
                  <span
                    style={{
                      fontSize: 14, fontWeight: 700,
                      color: empty ? "var(--danger)" : "var(--text)",
                      whiteSpace: "nowrap",
                    }}
                  >
                    {r.stock === null ? t("app.admin_products_screen.324") : empty ? t("app.stock_modal.418") : t("app.stock_modal.419", { "0": r.stock })}
                  </span>
                </div>
              );
            })}
          </div>
        ) : null}

        {error ? (
          <div className="row" style={{ gap: 6, color: "var(--danger)", fontSize: 13 }}>
            <Warning size={16} /> {error}
          </div>
        ) : null}

        <Button
          block
          icon={<PaperPlaneRight size={18} weight="bold" />}
          disabled={busy || !rows || rows.length === 0}
          loading={busy}
          onClick={() => void sendToBot()}
        >
          {t("app.stock_modal.420")}
        </Button>
        <Button
          block
          variant="secondary"
          icon={<DownloadSimple size={18} weight="bold" />}
          disabled={busy || !rows || rows.length === 0}
          onClick={download}
        >
          {t("app.stock_modal.421")}
        </Button>
      </div>
    </Modal>
  );
}
