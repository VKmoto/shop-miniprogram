import { useState } from "react";
import { Copy, Plus, Trash } from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { useApi } from "../../hooks/useApi";
import { hapticNotify } from "../../lib/host";
import { showToast } from "../../lib/toast";
import { AdminShell } from "./AdminShell";
import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import { ScreenState } from "../../components/ScreenState";
import { SkeletonText } from "../../components/Skeleton";
import type { AgentCreated, AgentEntry, AgentSettings, AgentsResponse } from "../../lib/types";
import { t } from "../../lib/i18n";

function Toggle({
  checked,
  label,
  hint,
  disabled,
  onToggle,
}: {
  checked: boolean;
  label: string;
  hint: string;
  disabled?: boolean;
  onToggle: () => void;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={onToggle}
      style={{
        display: "flex", alignItems: "center", gap: 12, width: "100%",
        padding: 0, border: 0, background: "transparent", color: "var(--text)",
        textAlign: "left", cursor: disabled ? "default" : "pointer",
      }}
    >
      <span style={{ flex: 1, minWidth: 0 }}>
        <span style={{ display: "block", fontWeight: 600, fontSize: 14 }}>{label}</span>
        <span style={{ display: "block", fontSize: 12, color: "var(--text-muted)", marginTop: 2 }}>
          {hint}
        </span>
      </span>
      <span
        aria-hidden
        style={{
          flex: "0 0 auto", width: 46, height: 28, borderRadius: 999,
          background: checked ? "var(--primary)" : "var(--border)",
          position: "relative", transition: "background 140ms ease",
          opacity: disabled ? 0.6 : 1,
        }}
      >
        <span
          style={{
            position: "absolute", top: 3, left: checked ? 21 : 3,
            width: 22, height: 22, borderRadius: "50%", background: "#fff",
            transition: "left 140ms ease", boxShadow: "0 1px 3px rgba(0,0,0,.25)",
          }}
        />
      </span>
    </button>
  );
}

export function AdminAgentsScreen() {
  const { data, loading, error, reload } = useApi(() => api.ownerAgents(), []);
  return (
    <AdminShell title={t("app.agents_screen.title")} back>
      <ScreenState
        loading={loading}
        error={error}
        data={data}
        reload={reload}
        skeleton={<SkeletonText lines={8} />}
        empty={() => <div className="muted">{t("app.agents_screen.intro")}</div>}
        content={(initial) => <Body initial={initial} />}
      />
    </AdminShell>
  );
}

function Body({ initial }: { initial: AgentsResponse }) {
  const [settings, setSettings] = useState<AgentSettings>(initial.settings);
  const [agents, setAgents] = useState<AgentEntry[]>(initial.agents);
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState("");
  const [kind, setKind] = useState<"buyer" | "owner">("buyer");
  const [created, setCreated] = useState<AgentCreated | null>(null);
  const [ordersLimit, setOrdersLimit] = useState(String(initial.settings.max_orders_per_hour));
  const [msgsLimit, setMsgsLimit] = useState(String(initial.settings.max_messages_per_minute));

  const limitsOk = /^\d+$/.test(ordersLimit) && Number(ordersLimit) > 0
    && /^\d+$/.test(msgsLimit) && Number(msgsLimit) > 0;

  const toggle = async (patch: Partial<AgentSettings>) => {
    if (busy) return;
    setBusy(true);
    try {
      const next = await api.ownerPatchAgentSettings(patch);
      setSettings(next);
      hapticNotify("success");
    } catch (e) {
      hapticNotify("error");
      alert(e instanceof Error ? e.message : t("app.errors.55"));
    } finally {
      setBusy(false);
    }
  };

  const saveLimits = async () => {
    if (busy || !limitsOk) return;
    setBusy(true);
    try {
      const next = await api.ownerPatchAgentSettings({
        max_orders_per_hour: Number(ordersLimit),
        max_messages_per_minute: Number(msgsLimit),
      });
      setSettings(next);
      hapticNotify("success");
      showToast(t("app.agents_screen.saved"));
    } catch (e) {
      hapticNotify("error");
      alert(e instanceof Error ? e.message : t("app.errors.55"));
    } finally {
      setBusy(false);
    }
  };

  const create = async () => {
    if (busy) return;
    setBusy(true);
    try {
      const res = await api.ownerCreateAgent({
        name: name.trim() || t("app.agents_screen.default_name"),
        kind,
      });
      setCreated(res);
      setName("");
      setAgents((prev) => [
        {
          id: res.id,
          name: res.name,
          kind: res.kind,
          hint: `${res.token.slice(0, 8)}…${res.token.slice(-4)}`,
          is_active: true,
        },
        ...prev,
      ]);
      hapticNotify("success");
      showToast(t("app.agents_screen.token_created"));
    } catch (e) {
      hapticNotify("error");
      alert(e instanceof Error ? e.message : t("app.errors.55"));
    } finally {
      setBusy(false);
    }
  };

  const revoke = async (agent: AgentEntry) => {
    if (busy) return;
    if (!window.confirm(t("app.agents_screen.revoke_confirm", { "0": agent.name }))) return;
    setBusy(true);
    try {
      await api.ownerDeleteAgent(agent.id);
      setAgents((prev) => prev.map((a) => (a.id === agent.id ? { ...a, is_active: false } : a)));
      hapticNotify("success");
      showToast(t("app.agents_screen.revoke_done"));
    } catch (e) {
      hapticNotify("error");
      alert(e instanceof Error ? e.message : t("app.errors.55"));
    } finally {
      setBusy(false);
    }
  };

  const copyToken = async () => {
    if (!created) return;
    try {
      await navigator.clipboard.writeText(created.token);
      hapticNotify("success");
      showToast(t("app.agents_screen.copied"));
    } catch {
      hapticNotify("error");
    }
  };

  const kindLabel = (k: "buyer" | "owner") =>
    k === "owner" ? t("app.agents_screen.agent_kind_owner") : t("app.agents_screen.agent_kind_buyer");

  return (
    <div className="stack" style={{ gap: 16 }}>
      <div className="card stack" style={{ padding: 14, gap: 6 }}>
        <div className="muted" style={{ fontSize: 13 }}>{t("app.agents_screen.intro")}</div>
        <div className="muted" style={{ fontSize: 12 }}>{t("app.agents_screen.api_docs")}</div>
      </div>

      <div className="card stack" style={{ padding: 14, gap: 12 }}>
        <div className="section-title" style={{ marginBottom: 0 }}>
          {t("app.agents_screen.settings_title")}
        </div>
        <Toggle
          checked={settings.enabled}
          label={t("app.agents_screen.enabled")}
          hint={t("app.agents_screen.enabled_hint")}
          disabled={busy}
          onToggle={() => void toggle({ enabled: !settings.enabled })}
        />
        <Toggle
          checked={settings.owner_enabled}
          label={t("app.agents_screen.owner_enabled")}
          hint={t("app.agents_screen.owner_hint")}
          disabled={busy}
          onToggle={() => void toggle({ owner_enabled: !settings.owner_enabled })}
        />
        <Toggle
          checked={settings.buyer_enabled}
          label={t("app.agents_screen.buyer_enabled")}
          hint={t("app.agents_screen.buyer_hint")}
          disabled={busy}
          onToggle={() => void toggle({ buyer_enabled: !settings.buyer_enabled })}
        />
        <Toggle
          checked={settings.require_confirmation}
          label={t("app.agents_screen.confirmation")}
          hint={t("app.agents_screen.confirmation_hint")}
          disabled={busy}
          onToggle={() => void toggle({ require_confirmation: !settings.require_confirmation })}
        />
        <Toggle
          checked={settings.sandbox}
          label={t("app.agents_screen.sandbox")}
          hint={t("app.agents_screen.sandbox_hint")}
          disabled={busy}
          onToggle={() => void toggle({ sandbox: !settings.sandbox })}
        />
      </div>

      <div className="card stack" style={{ padding: 14, gap: 10 }}>
        <div className="section-title" style={{ marginBottom: 0 }}>
          {t("app.agents_screen.limits_title")}
        </div>
        <div className="row" style={{ gap: 8 }}>
          <div style={{ flex: 1 }}>
            <Field
              label={t("app.agents_screen.orders_per_hour")}
              inputMode="numeric"
              value={ordersLimit}
              onChange={setOrdersLimit}
              error={limitsOk ? undefined : t("app.agents_screen.bad_limit")}
            />
          </div>
          <div style={{ flex: 1 }}>
            <Field
              label={t("app.agents_screen.messages_per_minute")}
              inputMode="numeric"
              value={msgsLimit}
              onChange={setMsgsLimit}
              error={limitsOk ? undefined : t("app.agents_screen.bad_limit")}
            />
          </div>
        </div>
        <Button variant="secondary" disabled={busy || !limitsOk} onClick={() => void saveLimits()}>
          {t("app.agents_screen.save_limits")}
        </Button>
      </div>

      <div className="card stack" style={{ padding: 14, gap: 10 }}>
        <div className="section-title" style={{ marginBottom: 0 }}>
          {t("app.agents_screen.agents_title")}
        </div>
        {agents.length === 0 ? (
          <div className="muted" style={{ fontSize: 14 }}>{t("app.agents_screen.no_agents")}</div>
        ) : null}
        {agents.map((agent) => (
          <div key={agent.id} className="card stack" style={{ padding: 12, gap: 6, background: "var(--surface-2)" }}>
            <div className="row row--between" style={{ gap: 8 }}>
              <div style={{ minWidth: 0 }}>
                <div style={{ fontWeight: 700 }}>{agent.name}</div>
                <div className="muted" style={{ fontSize: 12 }}>
                  {kindLabel(agent.kind)} · {agent.is_active ? t("app.agents_screen.active") : t("app.agents_screen.revoked")}
                </div>
              </div>
              {agent.is_active ? (
                <Button
                  size="sm"
                  variant="secondary"
                  icon={<Trash size={16} />}
                  disabled={busy}
                  onClick={() => void revoke(agent)}
                >
                  {t("app.agents_screen.revoke")}
                </Button>
              ) : null}
            </div>
            <div className="muted" style={{ fontSize: 12 }}>
              {t("app.agents_screen.hint_label")} {agent.hint}
            </div>
          </div>
        ))}
      </div>

      {created ? (
        <div className="card stack" style={{ padding: 14, gap: 8, border: "1px solid var(--primary)" }}>
          <div style={{ fontWeight: 700 }}>{t("app.agents_screen.token_title")}</div>
          <div className="muted" style={{ fontSize: 12 }}>{t("app.agents_screen.token_hint")}</div>
          <code
            style={{
              display: "block", padding: 10, borderRadius: "var(--radius-sm)",
              background: "var(--surface-2)", wordBreak: "break-all", fontSize: 13,
            }}
          >
            {created.token}
          </code>
          <Button variant="secondary" icon={<Copy size={16} />} onClick={() => void copyToken()}>
            {t("app.agents_screen.copy")}
          </Button>
        </div>
      ) : null}

      <div className="card stack" style={{ padding: 14, gap: 10 }}>
        <div className="section-title" style={{ marginBottom: 0 }}>
          {t("app.agents_screen.create_title")}
        </div>
        <Field
          label={t("app.agents_screen.name")}
          value={name}
          onChange={setName}
          placeholder={t("app.agents_screen.name_placeholder")}
        />
        <div className="section-title" style={{ marginBottom: 0, fontSize: 13 }}>
          {t("app.agents_screen.kind")}
        </div>
        <div className="row" style={{ gap: 8 }}>
          {(["buyer", "owner"] as const).map((k) => (
            <button
              key={k}
              type="button"
              className="pressable"
              onClick={() => setKind(k)}
              style={{
                flex: 1, minHeight: 44, borderRadius: "var(--radius-sm)", fontWeight: 600, cursor: "pointer",
                border: `1px solid ${kind === k ? "var(--primary)" : "var(--border)"}`,
                background: kind === k ? "var(--primary)" : "var(--surface)",
                color: kind === k ? "var(--primary-contrast)" : "var(--text)",
              }}
            >
              {k === "buyer" ? t("app.agents_screen.kind_buyer") : t("app.agents_screen.kind_owner")}
            </button>
          ))}
        </div>
        <div className="muted" style={{ fontSize: 12 }}>{t("app.agents_screen.kind_hint")}</div>
        <Button block icon={<Plus size={18} />} disabled={busy} onClick={() => void create()}>
          {t("app.agents_screen.create")}
        </Button>
      </div>
    </div>
  );
}
