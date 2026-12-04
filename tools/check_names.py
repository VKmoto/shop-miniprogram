"""Проверка неопределённых имён без импорта модуля.

Зачем: `NameError` в редко выполняемой ветке (миграция в `init_db`, заполнение
истории платежей) не видит ни компилятор, ни обычные тесты — она всплывает только
в проде. Этот скрипт разбирает AST и ищет имена, которых нет ни в области
видимости, ни в модуле, ни в builtins.

Использование:
    python tools/check_names.py            # все файлы проекта
    python tools/check_names.py database.py
Возвращает код 1, если что-то найдено.
"""
import ast
import builtins
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {
    ".git", "venv", "__pycache__", "tests", ".pytest_cache", "legal", "static",
    ".tmp_check_names",  # временные файлы самих тестов проверки
}
NESTED_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)

BUILTINS = set(dir(builtins)) | {
    "__file__", "__name__", "__doc__", "__package__", "__builtins__",
}


def _target_names(target) -> set[str]:
    if isinstance(target, ast.Name):
        return {target.id}
    if isinstance(target, (ast.Tuple, ast.List)):
        names: set[str] = set()
        for element in target.elts:
            names |= _target_names(element)
        return names
    if isinstance(target, ast.Starred):
        return _target_names(target.value)
    return set()


def _expr_bindings(node: ast.AST) -> set[str]:
    """Имена, связываемые внутри выражения: цели comprehension и walrus."""
    names: set[str] = set()
    stack = [node]
    while stack:
        current = stack.pop()
        for child in ast.iter_child_nodes(current):
            if isinstance(child, NESTED_SCOPES):
                continue
            if isinstance(child, ast.comprehension):
                names |= _target_names(child.target)
            elif isinstance(child, ast.NamedExpr):
                names |= _target_names(child.target)
            stack.append(child)
    return names


def _collect_statements(stmts) -> set[str]:
    """Имена, которые блок операторов связывает в текущей области."""
    names: set[str] = set()
    for node in stmts:
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.add((alias.asname or alias.name).split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name != "*":
                    names.add(alias.asname or alias.name)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)  # тело — отдельная область
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                names |= _target_names(target)
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
            names |= _target_names(node.target)
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            names |= _target_names(node.target)
            names |= _collect_statements(node.body)
            names |= _collect_statements(node.orelse)
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if item.optional_vars is not None:
                    names |= _target_names(item.optional_vars)
            names |= _collect_statements(node.body)
        elif isinstance(node, ast.Try):
            for handler in node.handlers:
                if handler.name:
                    names.add(handler.name)
                names |= _collect_statements(handler.body)
            names |= _collect_statements(node.body)
            names |= _collect_statements(node.orelse)
            names |= _collect_statements(node.finalbody)
        elif isinstance(node, (ast.If, ast.While)):
            names |= _collect_statements(node.body)
            names |= _collect_statements(node.orelse)
        elif isinstance(node, ast.Global):
            names |= set(node.names)
        # Выражения: comprehension-цели и walrus
        for child in ast.iter_child_nodes(node):
            names |= _expr_bindings(child)
    return names


def _params(args: ast.arguments) -> set[str]:
    names = {a.arg for a in list(args.posonlyargs) + list(args.args) + list(args.kwonlyargs)}
    if args.vararg:
        names.add(args.vararg.arg)
    if args.kwarg:
        names.add(args.kwarg.arg)
    return names


def _check_loads(node, known: set[str], problems: list, path: Path, scope: str) -> None:
    """Проверить загрузку имён в поддереве (выражение или оператор), не заходя в
    тела вложенных def/class. Lambda — своя область (параметры + тело), её дефолты
    проверяем в ТЕКУЩЕЙ области."""
    if node is None:
        return
    if isinstance(node, ast.Lambda):
        for d in list(node.args.defaults) + [x for x in node.args.kw_defaults if x]:
            _check_loads(d, known, problems, path, scope)
        _check_loads(node.body, known | _params(node.args), problems, path, scope)
        return
    if isinstance(node, NESTED_SCOPES):
        return  # тело def/class — отдельный проход
    if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
        if node.id not in known:
            problems.append((path, node.lineno, node.id, scope))
    for child in ast.iter_child_nodes(node):
        _check_loads(child, known, problems, path, scope)


def _check_signature(node, known: set[str], problems: list, path: Path, scope: str) -> None:
    """Загрузки, вычисляемые в РОДИТЕЛЬСКОЙ области def/class: декораторы,
    аннотации, дефолты параметров, базовые классы. Тело — не трогаем."""
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        argnodes = (list(node.args.posonlyargs) + list(node.args.args) +
                    list(node.args.kwonlyargs))
        if node.args.vararg:
            argnodes.append(node.args.vararg)
        if node.args.kwarg:
            argnodes.append(node.args.kwarg)
        defaults = list(node.args.defaults) + [d for d in node.args.kw_defaults if d]
        for ann in ([a.annotation for a in argnodes] + [node.returns] +
                    list(node.decorator_list) + defaults):
            _check_loads(ann, known, problems, path, scope)
    elif isinstance(node, ast.ClassDef):
        for base in list(node.bases) + list(node.keywords):
            _check_loads(base, known, problems, path, scope)
        for dec in node.decorator_list:
            _check_loads(dec, known, problems, path, scope)


def _func_def_blocks(stmt):
    """Функции-операторы, где надо открыть новую область, None для обычных."""
    return isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef))


def _walk_body(stmts, local: set[str], module_names: set[str], problems: list,
               path: Path, scope: str) -> None:
    """Обойти блок операторов в области local.

    Лексические области: вложенный def/class получает областью local родителя +
    свои параметры/свои присваивания. Составные операторы (if/for/while/try/with)
    новой области НЕ создают — их ветки обходим рекурсивно в ТОЙ ЖЕ local, иначе
    def внутри if/for выпал бы из проверки (регресс покрытия)."""
    known = local | module_names | BUILTINS
    for stmt in stmts:
        if _func_def_blocks(stmt):
            _check_signature(stmt, known, problems, path, scope)
            child_local = local | _params(stmt.args) | _collect_statements(stmt.body)
            _walk_body(stmt.body, child_local, module_names, problems, path, stmt.name)
        elif isinstance(stmt, ast.ClassDef):
            _check_signature(stmt, known, problems, path, scope)
            _walk_class(stmt, module_names | local, problems, path)
        elif isinstance(stmt, (ast.If, ast.While)):
            _check_loads(stmt.test, known, problems, path, scope)
            _walk_body(stmt.body, local, module_names, problems, path, scope)
            _walk_body(stmt.orelse, local, module_names, problems, path, scope)
        elif isinstance(stmt, (ast.For, ast.AsyncFor)):
            _check_loads(stmt.iter, known, problems, path, scope)
            _walk_body(stmt.body, local, module_names, problems, path, scope)
            _walk_body(stmt.orelse, local, module_names, problems, path, scope)
        elif isinstance(stmt, ast.Try):
            _walk_body(stmt.body, local, module_names, problems, path, scope)
            for h in stmt.handlers:
                _check_loads(h.type, known, problems, path, scope)
                _walk_body(h.body, local, module_names, problems, path, scope)
            _walk_body(stmt.orelse, local, module_names, problems, path, scope)
            _walk_body(stmt.finalbody, local, module_names, problems, path, scope)
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            for item in stmt.items:
                _check_loads(item.context_expr, known, problems, path, scope)
            _walk_body(stmt.body, local, module_names, problems, path, scope)
        else:
            # обычный оператор (Assign/Return/Expr/...): все загрузки, вкл. лямбды
            _check_loads(stmt, known, problems, path, scope)


def _walk_function(func, outer: set[str], module_names: set[str], problems: list,
                   path: Path) -> None:
    """Проверить тело функции, сохраняя ЛЕКСИЧЕСКУЮ вложенность областей.

    Каждая вложенная def/lambda наследует область непосредственного родителя.
    Раньше рекурсия шла через ast.walk(func) и «перепаривала» двойные замыкания
    (def _fn внутри def _make_fn внутри цикла) областью деда → ссылки _fn на
    параметры _make_fn ошибочно считались неопределёнными (ложняк на CI,
    промо-сервис)."""
    local = set(outer) | _params(func.args) | _collect_statements(func.body)
    _walk_body(func.body, local, module_names, problems, path, func.name)


def _walk_class(cls, module_names: set[str], problems: list, path: Path) -> None:
    """Класс: методы проверяем как функции (видят имена модуля), остальные
    операторы — в области класса."""
    class_names = module_names | _collect_statements(cls.body)
    for item in cls.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _walk_function(item, set(), class_names, problems, path)
        elif isinstance(item, ast.ClassDef):
            _walk_class(item, class_names, problems, path)
        else:
            _check_loads(item, class_names | BUILTINS, problems, path, cls.name)


def check_file(path: Path) -> list[tuple[Path, int, str, str]]:
    """Возвращает список (файл, строка, имя, область) для неопределённых имён."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except SyntaxError as exc:
        return [(path, exc.lineno or 0, f"SyntaxError: {exc.msg}", "<module>")]
    module_names = _collect_statements(tree.body)
    problems: list[tuple[Path, int, str, str]] = []

    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _walk_function(stmt, set(), module_names, problems, path)
        elif isinstance(stmt, ast.ClassDef):
            _walk_class(stmt, module_names, problems, path)
        else:
            _check_loads(stmt, module_names | BUILTINS, problems, path, "<module>")
    return problems


def iter_sources(root: Path):
    for path in sorted(root.rglob("*.py")):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        yield path


def main(argv: list[str]) -> int:
    targets = [Path(arg) for arg in argv[1:]] or list(iter_sources(PROJECT_ROOT))
    total = 0
    for path in targets:
        for problem_path, line, name, scope in check_file(path):
            total += 1
            try:
                shown = problem_path.relative_to(PROJECT_ROOT)
            except ValueError:
                shown = problem_path
            print(f"{shown}:{line}: '{name}' не определено (область {scope})")
    if total:
        print(f"\nВсего проблем: {total}")
        return 1
    print("Неопределённых имён не найдено")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
