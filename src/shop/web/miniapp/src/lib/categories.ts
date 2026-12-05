import type { Category } from "./types";

/** Плоский список дерева разделов → опции селекта с отступами уровня. */
export function categoryOptions(cats: Category[]): { value: string; label: string }[] {
  const out: { value: string; label: string }[] = [];
  const walk = (list: Category[], depth: number) => {
    for (const c of list) {
      out.push({ value: c.id, label: `${"— ".repeat(depth)}${c.emoji ? `${c.emoji} ` : ""}${c.name}` });
      walk(c.children ?? [], depth + 1);
    }
  };
  walk(cats, 0);
  return out;
}
