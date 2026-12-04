import { useState } from "react";
import { Plus } from "@phosphor-icons/react";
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
import type { Category } from "../../lib/types";

function flatten(cats: Category[], depth = 0): { c: Category; depth: number }[] {
  const out: { c: Category; depth: number }[] = [];
  for (const c of cats) {
    out.push({ c, depth });
    if (c.children?.length) out.push(...flatten(c.children, depth + 1));
  }
  return out;
}

export function AdminCategoriesScreen() {
  const { data, loading, error, reload } = useApi(() => api.ownerCategories(), []);
  const [adding, setAdding] = useState(false);

  return (
    <AdminShell title="Разделы"
      right={<Button size="sm" icon={<Plus size={18} />} onClick={() => setAdding(true)} style={{ marginRight: 8 }}>Добавить</Button>}>
      <ScreenState loading={loading} error={error} data={data} reload={reload}
        skeleton={<SkeletonList count={3} />}
        isEmpty={(list) => list.length === 0}
        empty={() => <EmptyState title="Разделов нет" />}
        content={(list) => (
          <div className="card" style={{ overflow: "hidden" }}>
            {flatten(list).map(({ c, depth }, idx, arr) => (
              <ListRow key={c.id}
                title={<span style={{ paddingLeft: depth * 16 }}>{c.emoji ? `${c.emoji} ` : ""}{c.name}</span>}
                style={{ borderBottom: idx === arr.length - 1 ? "none" : "1px solid var(--border)", borderRadius: 0 }}
              />
            ))}
          </div>
        )} />
      {adding ? <AddCat onClose={() => setAdding(false)} onCreated={() => { setAdding(false); reload(); }} /> : null}
    </AdminShell>
  );
}

function AddCat({ onClose, onCreated }: { onClose: () => void; onCreated: () => void }) {
  const [name, setName] = useState("");
  const [emoji, setEmoji] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async () => {
    if (name.trim().length < 2 || busy) return;
    setBusy(true);
    try { await api.ownerCreateCategory({ name: name.trim(), parent_id: null, emoji: emoji.trim() }); hapticNotify("success"); onCreated(); }
    catch (e) { hapticNotify("error"); alert(e instanceof Error ? e.message : "Ошибка"); }
    finally { setBusy(false); }
  };
  return (
    <Modal open onClose={onClose} title="Новый раздел">
      <div className="stack" style={{ gap: 12 }}>
        <Field label="Название" required value={name} onChange={setName} />
        <Field label="Эмодзи (необязательно)" value={emoji} onChange={setEmoji} />
        <Button block disabled={name.trim().length < 2 || busy} loading={busy} onClick={() => void submit()}>Создать</Button>
      </div>
    </Modal>
  );
}
