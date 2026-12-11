import { useState } from "react";
import { Plus, Trash } from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { useApi } from "../../hooks/useApi";
import { formatMoney } from "../../lib/format";
import { hapticNotify } from "../../lib/host";
import { useRouter } from "../../router";
import { AdminShell } from "./AdminShell";
import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import { SkeletonText } from "../../components/Skeleton";
import type { CatalogProduct } from "../../lib/types";
import { t } from "../../lib/i18n";

export function AdminNewOrderScreen() {
  const router = useRouter();
  const { data: catalog, loading } = useApi(() => api.catalog(), []);
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");
  const [address, setAddress] = useState("");
  const [comment, setComment] = useState("");
  const [source, setSource] = useState<"phone" | "other">("phone");
  const [lines, setLines] = useState<{ product_id: string; qty: number }[]>([]);
  const [submitting, setSubmitting] = useState(false);

  const valid = name.trim().length >= 2 && phone.replace(/\D/g, "").length >= 10 && lines.length > 0;

  const submit = async () => {
    if (!valid || submitting) return;
    setSubmitting(true);
    try {
      const res = await api.ownerManualOrder({
        customer_name: name.trim(),
        customer_phone: phone.trim(),
        platform: "other",
        source,
        items: lines,
        delivery: { name: name.trim(), phone: phone.trim(), address: address.trim(), comment: comment.trim() },
      });
      hapticNotify("success");
      router.navigate(`/admin/order/${encodeURIComponent(res.order_number)}`, { replace: true });
    } catch (e) {
      hapticNotify("error");
      alert(e instanceof Error ? e.message : t("app.errors.55"));
    } finally {
      setSubmitting(false);
    }
  };

  const productById = (id: string): CatalogProduct | undefined =>
    catalog?.products.find((p) => p.id === id);

  return (
    <AdminShell title={t("app.admin_new_order_screen.229")} back>
      <div className="stack" style={{ gap: 16 }}>
        <div className="card stack" style={{ padding: 14, gap: 12 }}>
          <Field label={t("app.admin_new_order_screen.230")} required value={name} onChange={setName} />
          <Field label={t("app.checkout_screen.119")} required inputMode="tel" value={phone} onChange={setPhone} />
          <Field label={t("app.admin_new_order_screen.231")} value={address} onChange={setAddress} />
          <Field label={t("app.checkout_screen.120")} value={comment} onChange={setComment} multiline />
          <div className="row" style={{ gap: 8 }}>
            {(["phone", "other"] as const).map((s) => (
              <button key={s} type="button" className="pressable" onClick={() => setSource(s)}
                style={{ flex: 1, minHeight: 44, borderRadius: "var(--radius-sm)", fontWeight: 600, cursor: "pointer",
                  border: `1px solid ${source === s ? "var(--primary)" : "var(--border)"}`,
                  background: source === s ? "var(--primary)" : "var(--surface)",
                  color: source === s ? "var(--primary-contrast)" : "var(--text)" }}>
                {s === "phone" ? t("app.checkout_screen.119") : t("app.checkout_screen.123")}
              </button>
            ))}
          </div>
        </div>

        <div className="card stack" style={{ padding: 14, gap: 10 }}>
          <div className="section-title" style={{ marginBottom: 0 }}>{t("app.admin_new_order_screen.232")}</div>
          {loading ? <SkeletonText lines={2} /> : null}
          {lines.map((ln, i) => {
            const p = productById(ln.product_id);
            return (
              <div key={i} className="row row--between">
                <span style={{ flex: 1 }}>{p?.title ?? ln.product_id} × {ln.qty}</span>
                <span className="muted">{p ? formatMoney(p.price) : ""}</span>
                <button type="button" aria-label={t("app.admin_new_order_screen.233")} className="pressable"
                  onClick={() => setLines((ls) => ls.filter((_, j) => j !== i))}
                  style={{ width: 44, height: 44, border: 0, background: "transparent", color: "var(--danger)", cursor: "pointer" }}>
                  <Trash size={18} />
                </button>
              </div>
            );
          })}
          <select
            aria-label={t("app.admin_new_order_screen.234")}
            value=""
            onChange={(e) => {
              const id = e.target.value;
              if (!id) return;
              setLines((ls) => {
                const existing = ls.find((l) => l.product_id === id);
                if (existing) return ls.map((l) => (l.product_id === id ? { ...l, qty: l.qty + 1 } : l));
                return [...ls, { product_id: id, qty: 1 }];
              });
            }}
            style={{ minHeight: 48, borderRadius: "var(--radius-sm)", border: "1px solid var(--border)", background: "var(--surface)", color: "var(--text)", padding: "0 12px" }}
          >
            <option value="">{t("app.admin_new_order_screen.235")}</option>
            {catalog?.products.map((p) => (
              <option key={p.id} value={p.id}>{p.title} · {formatMoney(p.price)}</option>
            ))}
          </select>
        </div>

        <Button block size="lg" disabled={!valid || submitting} loading={submitting}
          icon={<Plus size={18} />} onClick={() => void submit()}>
          {t("app.admin_new_order_screen.236")}
        </Button>
      </div>
    </AdminShell>
  );
}
