"""Точка входа для Amvera (amvera.yml: scriptName: main.py).

Запуск модуля из src/ без установки пакета: добавляем src в sys.path.
Локально можно и так: python -m shop.main (с PYTHONPATH=src).
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / "src"))

from shop.main import main  # noqa: E402

if __name__ == "__main__":
    main()
