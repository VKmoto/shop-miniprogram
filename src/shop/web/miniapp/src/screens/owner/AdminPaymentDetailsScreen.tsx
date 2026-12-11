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
import { t } from "../../lib/i18n";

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
    <AdminShell title={t("app.admin_payment_details_screen.275")}
      right={<Button size="sm" icon={<Plus size={18} />} onClick={() => setAdding(true)} style={{ marginRight: 8 }}>{t("app.admin_categories_screen.194")}</Button>}>
      <ScreenState loading={loading} error={error} data={data} reload={reload}
        skeleton={<SkeletonList count={2} />}
        isEmpty={(list) => list.length === 0}
        empty={() => <EmptyState title={t("app.admin_payment_details_screen.276")} description={t("app.admin_payment_details_screen.277")} />}
        content={(list) => (
          <div className="stack" style={{ gap: 12 }}>
            <div className="muted" style={{ fontSize: 13 }}>
              {t("app.admin_payment_details_screen.278")}
            </div>
            <div className="card" style={{ overflow: "hidden" }}>
              {list.map((d, idx) => (
                <div key={d.id} style={{ borderBottom: idx === list.length - 1 ? "none" : "1px solid var(--border)" }}>
                  <ListRow title={d.value} subtitle={d.label || undefined}
                    style={{ borderRadius: 0 }}
                    left={
                      d.is_active ? (
                        <CheckCircle size={22} weight="fill" color="var(--success)" aria-label={t("app.admin_payment_details_screen.279")} />
                      ) : (
                        <Circle size={22} weight="regular" color="var(--border)" aria-hidden />
                      )
                    }
                    right={
                      <div className="row" style={{ gap: 4 }}>
                        {d.is_active ? (
                          <span style={{ color: "var(--success)", fontWeight: 700, fontSize: 13, paddingRight: 6 }}>
                            {t("app.admin_payment_details_screen.279")}
                          </span>
                        ) : (
                          <button type="button" aria-label={t("app.admin_payment_details_screen.280", { "0": d.label || d.value })} className="pressable"
                            onClick={() => void activate(d)}
                            style={{ minWidth: 44, minHeight: 44, padding: "0 10px", border: "1px solid var(--border)", borderRadius: 8, background: "var(--surface)", color: "var(--primary)", cursor: "pointer", fontWeight: 600 }}>
                            {t("app.admin_payment_details_screen.281")}
                          </button>
                        )}
                        <button type="button" aria-label={t("app.admin_payment_details_screen.282")} className="pressable"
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
    catch (e) { hapticNotify("error"); alert(e instanceof Error ? e.message : t("app.errors.55")); }
    finally { setBusy(false); }
  };
  return (
    <Modal open onClose={onClose} title={t("app.admin_payment_details_screen.283")}>
      <div className="stack" style={{ gap: 12 }}>
        <Field label={t("app.admin_payment_details_screen.284")} required value={label} onChange={setLabel} placeholder={t("app.admin_payment_details_screen.285")} />
        <Field label={t("app.admin_payment_details_screen.286")} required value={value} onChange={setValue} placeholder="2202 …" />
        <Button block disabled={busy} loading={busy} onClick={() => void submit()}>{t("app.admin_categories_screen.194")}</Button>
      </div>
    </Modal>
  );
}
