import { useState } from "react";
import { Plus, Pencil, Trash } from "@phosphor-icons/react";
import { api } from "../../lib/api";
import { useApi } from "../../hooks/useApi";
import { hapticNotify } from "../../lib/host";
import { AdminShell } from "./AdminShell";
import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import { SelectField } from "../../components/SelectField";
import { ListRow } from "../../components/ListRow";
import { Modal } from "../../components/Modal";
import { ScreenState } from "../../components/ScreenState";
import { SkeletonList } from "../../components/Skeleton";
import { EmptyState } from "../../components/EmptyState";
import type { Category } from "../../lib/types";
import { t } from "../../lib/i18n";

/** Плоский список дерева с глубиной — для отступов и выбора родителя. */
function flatten(cats: Category[], depth = 0): { c: Category; depth: number }[] {
  const out: { c: Category; depth: number }[] = [];
  for (const c of cats) {
    out.push({ c, depth });
    if (c.children?.length) out.push(...flatten(c.children, depth + 1));
  }
  return out;
}

/** «N товаров» для подзаголовка строки (0 → пустая строка, не грузим глаз). */
function countLabel(n: number): string {
  const last2 = n % 100;
  const last1 = n % 10;
  let word = t("app.admin_categories_screen.185");
  if (last2 >= 11 && last2 <= 14) word = t("app.admin_categories_screen.185");
  else if (last1 === 1) word = t("app.admin_categories_screen.186");
  else if (last1 >= 2 && last1 <= 4) word = t("app.admin_categories_screen.187");
  return n > 0 ? `${n} ${word}` : "";
}

type Editing =
  | { mode: "create"; parentId: string | null }
  | { mode: "edit"; cat: Category };

export function AdminCategoriesScreen() {
  const { data, loading, error, reload } = useApi(() => api.ownerCategories(), []);
  const [editing, setEditing] = useState<Editing | null>(null);

  const askDelete = async (c: Category) => {
    const n = c.product_count ?? 0;
    const warning = n > 0
      ? t("app.admin_categories_screen.188", { "0": n })
      : t("app.admin_categories_screen.189");
    if (!confirm(t("app.admin_categories_screen.190", { "0": c.name, "1": warning }))) return;
    try {
      const res = await api.ownerDeleteCategory(c.id);
      hapticNotify("success");
      alert(res.deleted_products > 0
        ? t("app.admin_categories_screen.191", { "0": res.deleted_products })
        : t("app.admin_categories_screen.192"));
      reload();
    } catch (e) {
      hapticNotify("error");
      alert(e instanceof Error ? e.message : t("app.errors.55"));
    }
  };

  return (
    <AdminShell title={t("app.admin_categories_screen.193")}
      right={<Button size="sm" icon={<Plus size={18} />} onClick={() => setEditing({ mode: "create", parentId: null })} style={{ marginRight: 8 }}>{t("app.admin_categories_screen.194")}</Button>}>
      <ScreenState loading={loading} error={error} data={data} reload={reload}
        skeleton={<SkeletonList count={3} />}
        isEmpty={(list) => list.length === 0}
        empty={() => <EmptyState title={t("app.admin_categories_screen.195")} description={t("app.admin_categories_screen.196")} />}
        content={(list) => (
          <div className="card" style={{ overflow: "hidden" }}>
            {flatten(list).map(({ c, depth }, idx, arr) => (
              <ListRow key={c.id}
                onClick={() => setEditing({ mode: "edit", cat: c })}
                title={<span style={{ paddingLeft: depth * 16 }}>{c.emoji ? `${c.emoji} ` : ""}{c.name}</span>}
                subtitle={countLabel(c.product_count ?? 0) || undefined}
                right={
                  <div className="row" style={{ gap: 4 }} onClick={(e) => e.stopPropagation()}>
                    <button type="button" aria-label={t("app.admin_categories_screen.197")} className="pressable"
                      style={{ width: 44, height: 44, border: 0, background: "transparent", color: "var(--text-muted)", cursor: "pointer" }}
                      onClick={() => setEditing({ mode: "create", parentId: c.id })}>
                      <Plus size={20} />
                    </button>
                    <button type="button" aria-label={t("app.admin_categories_screen.198")} className="pressable"
                      style={{ width: 44, height: 44, border: 0, background: "transparent", color: "var(--text-muted)", cursor: "pointer" }}
                      onClick={() => setEditing({ mode: "edit", cat: c })}>
                      <Pencil size={18} />
                    </button>
                    <button type="button" aria-label={t("app.admin_categories_screen.199")} className="pressable"
                      style={{ width: 44, height: 44, border: 0, background: "transparent", color: "var(--danger)", cursor: "pointer" }}
                      onClick={() => void askDelete(c)}>
                      <Trash size={20} />
                    </button>
                  </div>
                }
                style={{ borderBottom: idx === arr.length - 1 ? "none" : "1px solid var(--border)", borderRadius: 0 }}
              />
            ))}
          </div>
        )} />
      {editing ? (
        <CatModal
          all={data ?? []}
          editing={editing}
          onClose={() => setEditing(null)}
          onDone={() => { setEditing(null); reload(); }}
        />
      ) : null}
    </AdminShell>
  );
}

function CatModal({
  all,
  editing,
  onClose,
  onDone,
}: {
  all: Category[];
  editing: Editing;
  onClose: () => void;
  onDone: () => void;
}) {
  const isEdit = editing.mode === "edit";
  const [name, setName] = useState(isEdit ? editing.cat.name : "");
  const [emoji, setEmoji] = useState(isEdit ? editing.cat.emoji : "");
  // для «создать» родитель предзаполнен кнопкой «+» на строке; для правки
  // родителя НЕ меняем (перенос разделов — вне решения владелицы)
  const [parentId, setParentId] = useState<string | null>(
    isEdit ? editing.cat.parent_id : editing.parentId,
  );
  const [busy, setBusy] = useState(false);

  const options = flatten(all)
    // родителем не может быть ни сам раздел, ни его потомки (защита от цикла —
    // на случай, если перенос появится позже)
    .filter(({ c }) => !(isEdit && isDescendantOrSelf(all, c.id, editing.cat.id)))
    .map(({ c, depth }) => ({ value: c.id, label: `${"— ".repeat(depth)}${c.emoji ? `${c.emoji} ` : ""}${c.name}` }));

  const valid = name.trim().length >= 2;

  const submit = async () => {
    if (!valid || busy) return;
    setBusy(true);
    try {
      if (isEdit) {
        await api.ownerPatchCategory(editing.cat.id, { name: name.trim(), emoji: emoji.trim() });
      } else {
        await api.ownerCreateCategory({ name: name.trim(), parent_id: parentId, emoji: emoji.trim() });
      }
      hapticNotify("success");
      onDone();
    } catch (e) {
      hapticNotify("error");
      alert(e instanceof Error ? e.message : t("app.errors.55"));
    } finally {
      setBusy(false);
    }
  };

  const parentName = (() => {
    const found = flatten(all).find(({ c }) => c.id === parentId);
    return found ? `${found.c.emoji ? `${found.c.emoji} ` : ""}${found.c.name}` : "";
  })();

  return (
    <Modal open onClose={onClose} title={isEdit ? t("app.admin_categories_screen.200") : parentId ? t("app.admin_categories_screen.201", { "0": parentName }) : t("app.admin_categories_screen.202")}>
      <div className="stack" style={{ gap: 12 }}>
        <Field label={t("app.admin_categories_screen.203")} required value={name} onChange={setName} />
        <Field label={t("app.admin_categories_screen.204")} value={emoji} onChange={setEmoji} />
        {!isEdit ? (
          <SelectField
            label={t("app.admin_categories_screen.205")}
            value={parentId ?? ""}
            onChange={(v) => setParentId(v === "" ? null : v)}
            options={options}
            emptyLabel={t("app.admin_categories_screen.206")}
            hint={t("app.admin_categories_screen.207")}
          />
        ) : null}
        <Button block disabled={!valid || busy} loading={busy} onClick={() => void submit()}>
          {isEdit ? t("app.admin_categories_screen.208") : t("app.admin_categories_screen.209")}
        </Button>
      </div>
    </Modal>
  );
}

/** candidate — сам node или его потомок в дереве all? */
function isDescendantOrSelf(all: Category[], candidate: string, node: string): boolean {
  const find = (list: Category[]): Category | null => {
    for (const c of list) {
      if (c.id === node) return c;
      const deep = find(c.children ?? []);
      if (deep) return deep;
    }
    return null;
  };
  const walk = (c: Category): boolean => {
    if (c.id === candidate) return true;
    return (c.children ?? []).some(walk);
  };
  const root = find(all);
  return root ? walk(root) : false;
}
