import { useState } from "react";
import { Plus, Trash, CheckCircle, Circle } from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { useApi } from "../../hooks/useApi";
import { hapticNotify } from "../../lib/host";
import { AdminShell } from "./AdminShell";
import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import { ListRow } from "../../components/ListRow";
import { Modal } from "../../components/Modal";
import { ScreenState } from "../../components/ScreenState";
import { SkeletonList } from "../../components/Skeleton";
import { EmptyState } from "../../components/EmptyState";
import type { PaymentDetail } from "../../lib/types";

/** Справочник реквизитов: показываем ВСЕ (а не только актуальный) и выбираем ровно
 *  один «актуальный» — он уходит покупателю кнопкой «Отправить реквизиты» в чате. */
export function AdminPaymentDetailsScreen() {
  const { data, loading, error, reload } = useApi(() => api.ownerPaymentDetails(), []);
  const [adding, setAdding] = useState(false);

  const activate = async (d: PaymentDetail) => {
    if (d.is_active) return;
    try {
      await api.ownerPatchPaymentDetail(d.id, { is_active: true });
      hapticNotify("success");
      reload();
    } catch {
      hapticNotify("error");
    }
  };

  const remove = async (d: PaymentDetail) => {
    try {
      await api.ownerDeletePaymentDetail(d.id);
      hapticNotify("success");
      reload();
    } catch {
      hapticNotify("error");
    }
  };

  return (
    <AdminShell title="Реквизиты оплаты"
      right={<Button size="sm" icon={<Plus size={18} />} onClick={() => setAdding(true)} style={{ marginRight: 8 }}>Добавить</Button>}>
      <ScreenState loading={loading} error={error} data={data} reload={reload}
        skeleton={<SkeletonList count={2} />}
        isEmpty={(list) => list.length === 0}
        empty={() => <EmptyState title="Реквизитов нет" description="Добавьте карту или кошелёк — потом выберите актуальный." />}
        content={(list) => (
          <div className="stack" style={{ gap: 12 }}>
            <div className="muted" style={{ fontSize: 13 }}>
              Актуальный реквизит отправляется покупателю в чате. Он может быть только один.
            </div>
            <div className="card" style={{ overflow: "hidden" }}>
              {list.map((d, idx) => (
                <div key={d.id} style={{ borderBottom: idx === list.length - 1 ? "none" : "1px solid var(--border)" }}>
                  <ListRow title={d.value} subtitle={d.label || undefined}
                    style={{ borderRadius: 0 }}
                    left={
                      d.is_active ? (
                        <CheckCircle size={22} weight="fill" color="var(--success)" aria-label="Актуальный" />
                      ) : (
                        <Circle size={22} weight="regular" color="var(--border)" aria-hidden />
                      )
                    }
                    right={
                      <div className="row" style={{ gap: 4 }}>
                        {d.is_active ? (
                          <span style={{ color: "var(--success)", fontWeight: 700, fontSize: 13, paddingRight: 6 }}>
                            Актуальный
                          </span>
                        ) : (
                          <button type="button" aria-label={`Сделать ${d.label || d.value} актуальным`} className="pressable"
                            onClick={() => void activate(d)}
                            style={{ minWidth: 44, minHeight: 44, padding: "0 10px", border: "1px solid var(--border)", borderRadius: 8, background: "var(--surface)", color: "var(--primary)", cursor: "pointer", fontWeight: 600 }}>
                            Сделать актуальным
                          </button>
                        )}
                        <button type="button" aria-label="Удалить" className="pressable"
                          onClick={() => void remove(d)}
                          style={{ width: 44, height: 44, border: 0, background: "transparent", color: "var(--danger)", cursor: "pointer" }}>
                          <Trash size={20} />
                        </button>
                      </div>
                    }
                  />
                </div>
              ))}
            </div>
          </div>
        )} />
      {adding ? <Add onClose={() => setAdding(false)} onCreated={() => { setAdding(false); reload(); }} /> : null}
    </AdminShell>
  );
}

function Add({ onClose, onCreated }: { onClose: () => void; onCreated: () => void }) {
  const [label, setLabel] = useState("");
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async () => {
    if (label.trim().length < 2 || value.trim().length < 2 || busy) return;
    setBusy(true);
    try { await api.ownerCreatePaymentDetail({ label: label.trim(), value: value.trim() }); hapticNotify("success"); onCreated(); }
    catch (e) { hapticNotify("error"); alert(e instanceof Error ? e.message : "Ошибка"); }
    finally { setBusy(false); }
  };
  return (
    <Modal open onClose={onClose} title="Новый реквизит">
      <div className="stack" style={{ gap: 12 }}>
        <Field label="Подпись" required value={label} onChange={setLabel} placeholder="Карта / Сбер" />
        <Field label="Значение" required value={value} onChange={setValue} placeholder="2202 …" />
        <Button block disabled={busy} loading={busy} onClick={() => void submit()}>Добавить</Button>
      </div>
    </Modal>
  );
}
