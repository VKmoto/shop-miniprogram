// Перенос всех пользовательских строк мини-аппа в ЕДИНЫЙ словарь проекта
// `src/shop/i18n/ru.json` (тот же файл, что используют бот и API).
//
// Работаем через AST TypeScript: различаем строки, JSX-текст, шаблоны с
// подстановками и комментарии. После замены файл перепроверяется парсером —
// если появились синтаксические ошибки, файл пропускается (лучше оставить
// строку, чем сломать сборку).
//
//   node tools/migrate_i18n.mjs --dry
//   node tools/migrate_i18n.mjs
import fs from "node:fs";
import path from "node:path";
import ts from "typescript";

const APP_ROOT = path.resolve(".");
const SRC = path.join(APP_ROOT, "src");
// словарь всего проекта (backend + мини-апп)
const DICT_PATH = path.resolve(APP_ROOT, "../../i18n/ru.json");
const I18N_MODULE = path.join(SRC, "lib", "i18n");
const DRY = process.argv.includes("--dry");
const CYRILLIC = /[А-Яа-яЁё]/;

const dict = fs.existsSync(DICT_PATH)
  ? JSON.parse(fs.readFileSync(DICT_PATH, "utf8"))
  : {};
const byText = new Map();
let keyCounter = Object.keys(dict).filter((k) => k.startsWith("app.")).length;

function makeKey(file, text) {
  if (byText.has(text)) return byText.get(text);
  for (const [k, v] of Object.entries(dict)) {
    if (v === text && k.startsWith("app.")) {
      byText.set(text, k);
      return k;
    }
  }
  const stem = path
    .basename(file, path.extname(file))
    .replace(/([a-z0-9])([A-Z])/g, "$1_$2")
    .toLowerCase();
  const key = `app.${stem}.${++keyCounter}`;
  byText.set(text, key);
  dict[key] = text;
  return key;
}

function walkFiles(dir, out = []) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === "i18n" || entry.name === "assets") continue;
      walkFiles(full, out);
    } else if (/\.(ts|tsx)$/.test(entry.name) && entry.name !== "i18n.ts") {
      out.push(full);
    }
  }
  return out;
}

function isInsideImport(node) {
  let cur = node;
  while (cur) {
    if (ts.isImportDeclaration(cur)) return true;
    cur = cur.parent;
  }
  return false;
}

function isObjectKey(node) {
  const p = node.parent;
  if (!p) return false;
  if (ts.isPropertyAssignment(p) && p.name === node) return true;
  if (ts.isCaseClause(p) || ts.isSwitchStatement(p)) return true;
  return false;
}

function relativeImport(fromFile) {
  let rel = path.relative(path.dirname(fromFile), I18N_MODULE).replace(/\\/g, "/");
  if (!rel.startsWith(".")) rel = "./" + rel;
  return rel;
}

function parseErrors(text, file) {
  const sf = ts.createSourceFile(
    file, text, ts.ScriptTarget.Latest, true,
    file.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
  );
  return sf.parseDiagnostics ?? [];
}

let totalReplacements = 0;
const changedFiles = [];
const skipped = [];

for (const file of walkFiles(SRC)) {
  const original = fs.readFileSync(file, "utf8");
  if (original.includes("lib/i18n") && !process.argv.includes("--force")) continue; // уже переведён
  // если в файле есть своя переменная t (например, параметр колбэка), берём alias
  const alias = /\(t\)\s*=>|const\s+t\s*=|let\s+t\s*=|\bt\s*:\s*PromoTarget/.test(original);
  const fn = alias ? "tr" : "t";
  const source = ts.createSourceFile(
    file, original, ts.ScriptTarget.Latest, true,
    file.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
  );
  const edits = [];

  const visit = (node) => {
    if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) {
      const text = node.text;
      if (CYRILLIC.test(text) && !isInsideImport(node) && !isObjectKey(node)) {
        const raw = original.slice(node.getStart(source), node.getEnd());
        if (raw.startsWith("'") || raw.startsWith('"')) {
          const key = makeKey(file, text);
          const attr = node.parent && ts.isJsxAttribute(node.parent);
          edits.push({
            start: node.getStart(source), end: node.getEnd(),
            text: attr ? `{${fn}(${JSON.stringify(key)})}` : `${fn}(${JSON.stringify(key)})`,
          });
        }
      }
    }

    if (ts.isTemplateExpression(node)) {
      const full = original.slice(node.getStart(source), node.getEnd());
      if (CYRILLIC.test(full)) {
        let template = node.head.text;
        const params = [];
        node.templateSpans.forEach((span, i) => {
          params.push(`${JSON.stringify(String(i))}: ${span.expression.getText(source)}`);
          template += `{${i}}` + span.literal.text;
        });
        const key = makeKey(file, template);
        edits.push({
          start: node.getStart(source), end: node.getEnd(),
          text: `${fn}(${JSON.stringify(key)}, { ${params.join(", ")} })`,
        });
      }
    }

    if (ts.isJsxText(node)) {
      const raw = node.getText(source);
      const trimmed = raw.trim();
      if (trimmed && CYRILLIC.test(trimmed) && !/[{}]/.test(trimmed) && !trimmed.includes("\n")) {
        const key = makeKey(file, trimmed);
        const start = node.getStart(source) + raw.indexOf(trimmed);
        edits.push({ start, end: start + trimmed.length, text: `{${fn}(${JSON.stringify(key)})}` });
      }
    }

    ts.forEachChild(node, visit);
  };
  visit(source);

  if (edits.length === 0) continue;

  // Вложенные шаблоны (`${a ? `x ${b}` : ""}`) дают пересекающиеся замены:
  // оставляем только внешнюю, внутренние уже вошли в её параметры.
  edits.sort((a, b) => a.start - b.start || b.end - a.end);
  const kept = [];
  let lastEnd = -1;
  for (const e of edits) {
    if (e.start >= lastEnd) {
      kept.push(e);
      lastEnd = e.end;
    }
  }
  kept.sort((a, b) => b.start - a.start);
  edits.length = 0;
  edits.push(...kept);

  let out = original;
  for (const e of edits) {
    out = out.slice(0, e.start) + e.text + out.slice(e.end);
  }
  if (!/\bfrom\s+["'][^"']*lib\/i18n["']/.test(out)) {
    const names = fn === "t" ? "t" : "t as tr";
    const importLine = `\nimport { ${names} } from "${relativeImport(file)}";`;
    // вставляем сразу после ПЕРВОГО import (искать lastIndexOf опасно: строка
    // вида "\nimport " может встретиться внутри текстового литерала)
    const firstImport = source.statements.find((st) => ts.isImportDeclaration(st));
    if (firstImport) {
      const at = firstImport.getEnd();
      out = out.slice(0, at) + importLine + out.slice(at);
    } else {
      out = importLine.trimStart() + "\n" + out;
    }
  }

  const errs = parseErrors(out, file);
  if (errs.length) {
    skipped.push(`${path.relative(APP_ROOT, file)}: ${errs.length} ошибок разбора`);
    continue; // файл не трогаем
  }

  totalReplacements += edits.length;
  changedFiles.push(file);
  if (!DRY) fs.writeFileSync(file, out, "utf8");
}

if (!DRY) {
  fs.writeFileSync(DICT_PATH, JSON.stringify(dict, null, 2) + "\n", "utf8");
}

console.log(DRY ? "DRY-RUN" : "APPLIED", "files:", changedFiles.length, "strings:", totalReplacements);
if (skipped.length) console.log("SKIPPED:\n" + skipped.join("\n"));
