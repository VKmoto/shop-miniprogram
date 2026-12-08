import { useEffect, useState } from "react";
import { DownloadSimple, PaperPlaneRight, Warning } from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { formatMoney } from "../../lib/format";
import { hapticNotify } from "../../lib/host";
import { showToast } from "../../lib/toast";
import { Button } from "../../components/Button";
import { Modal } from "../../components/Modal";
import type { StockRow } from "../../lib/types";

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
        if (alive) setError(e instanceof Error ? e.message : "Не удалось загрузить остатки");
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
      showToast("Файл сохраняется…");
    } catch {
      hapticNotify("error");
      showToast("Браузер не дал сохранить — отправьте файл в бота");
    }
  };

  const sendToBot = async () => {
    if (busy) return;
    setBusy(true);
    try {
      await api.ownerStockSend();
      hapticNotify("success");
      showToast("Файл отправлен в чат с ботом");
    } catch (e) {
      hapticNotify("error");
      showToast(e instanceof Error ? e.message : "Не удалось отправить");
    } finally {
      setBusy(false);
    }
  };

  const total = rows?.length ?? 0;
  const out = rows?.filter((r) => r.stock !== null && r.stock <= 0).length ?? 0;

  return (
    <Modal open onClose={onClose} title="Остатки">
      <div className="stack" style={{ gap: 12 }}>
        <div className="muted" style={{ fontSize: 13 }}>
          {rows === null && !error
            ? "Считаем остатки…"
            : error
              ? error
              : `${total} позиций${out ? `, ${out} закончились` : ""}`}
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
                      {!r.is_active ? " · скрыт" : ""}
                    </div>
                  </div>
                  <span
                    style={{
                      fontSize: 14, fontWeight: 700,
                      color: empty ? "var(--danger)" : "var(--text)",
                      whiteSpace: "nowrap",
                    }}
                  >
                    {r.stock === null ? "под заказ" : empty ? "нет" : `${r.stock} шт`}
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
          Отправить файл в бота
        </Button>
        <Button
          block
          variant="secondary"
          icon={<DownloadSimple size={18} weight="bold" />}
          disabled={busy || !rows || rows.length === 0}
          onClick={download}
        >
          Скачать файл (CSV)
        </Button>
      </div>
    </Modal>
  );
}
