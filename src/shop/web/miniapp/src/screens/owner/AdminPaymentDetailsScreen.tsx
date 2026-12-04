import { useState } from "react";
import { Plus, Trash } from "@phosphor-icons/react";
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

export function AdminPaymentDetailsScreen() {
  const { data, loading, error, reload } = useApi(() => api.ownerPaymentDetails(), []);
  const [adding, setAdding] = useState(false);

  return (
    <AdminShell title="Реквизиты оплаты"
      right={<Button size="sm" icon={<Plus size={18} />} onClick={() => setAdding(true)} style={{ marginRight: 8 }}>Добавить</Button>}>
      <ScreenState loading={loading} error={error} data={data} reload={reload}
        skeleton={<SkeletonList count={2} />}
        isEmpty={(list) => list.length === 0}
        empty={() => <EmptyState title="Реквизитов нет" description="Добавьте карту или кошелёк." />}
        content={(list) => (
          <div className="card" style={{ overflow: "hidden" }}>
            {list.map((d, idx) => (
              <div key={d.id} style={{ borderBottom: idx === list.length - 1 ? "none" : "1px solid var(--border)" }}>
                <ListRow title={d.value} subtitle={d.label}
                  style={{ borderRadius: 0 }}
                  right={
                    <div className="row" style={{ gap: 4 }}>
                      <button type="button" aria-label="Вкл/выкл" className="pressable"
                        onClick={async () => { try { await api.ownerPatchPaymentDetail(d.id, { is_active: !d.is_active }); reload(); } catch { hapticNotify("error"); } }}
                        style={{ minWidth: 44, minHeight: 44, padding: "0 10px", border: "1px solid var(--border)", borderRadius: 8, background: d.is_active ? "var(--brand-leaf)" : "var(--surface-2)", color: d.is_active ? "#fff" : "var(--text-muted)", cursor: "pointer", fontWeight: 600 }}>
                        {d.is_active ? "Активен" : "Скрыт"}
                      </button>
                      <button type="button" aria-label="Удалить" className="pressable"
                        onClick={async () => { try { await api.ownerDeletePaymentDetail(d.id); reload(); } catch { hapticNotify("error"); } }}
                        style={{ width: 44, height: 44, border: 0, background: "transparent", color: "var(--danger)", cursor: "pointer" }}>
                        <Trash size={20} />
                      </button>
                    </div>
                  }
                />
              </div>
            ))}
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
