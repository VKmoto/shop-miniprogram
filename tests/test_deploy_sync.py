"""app и worker ОБНОВЛЯЮТСЯ ОДНОВРЕМЕННО (регрессия прод-бага «приветствие»).

Прод-баг: админка → Настройки → «Приветствие бота» сохраняло текст (app писал
его в БД, PATCH → 200), но покупатель получал стандартный текст из ru.json.
Причина: в мультитенантном режиме вебхуки ботов обрабатывает контейнер
`worker` (shop-worker), а DEPLOY_VPS.md предписывал `docker compose ... up -d
--build` БЕЗ `--profile tenant` — worker оставался на старом образе.

Закрепляем три уровня:
1. CI (docker.yml) гоняет smoke-запуск ОБЕИХ сервисов одним вызовом;
2. этот тест проверяет, что compose-файл и CI-воркфлоу устроены так, что
   worker не может отстать от app;
3. AGENTS.md и DEPLOY_VPS.md фиксируют правило для агентов.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_vps_compose_worker_same_image_as_app():
    """Оба сервиса строятся из одного контекста и одного тега — образ общий,
    рассинхрон версий при пересборке невозможен."""
    text = _read("docker-compose.vps.yml")
    # Оба сервиса используют один и тот же image-тег.
    assert text.count("image: shop-miniapp:latest") >= 2
    # И один и тот же build-контекст.
    assert text.count("context: .") >= 2


def test_worker_command_is_module():
    """worker — отдельный процесс `python -m shop.worker` (не копия app)."""
    text = _read("docker-compose.vps.yml")
    assert 'command: ["python", "-m", "shop.worker"]' in text


def test_ci_smoke_starts_both_services_with_one_command():
    """CI-смод должен поднимать app и worker ОДНИМ вызовом compose.

    Именно «одним вызовом с --profile tenant» — отдельный вызов app и потом
    worker допускает рассинхрон: app пересобран, worker нет.
    """
    text = _read(".github/workflows/docker.yml")
    assert "docker compose --profile tenant up -d --build" in text
    assert "--profile tenant" in text


def test_deploy_doc_requires_profile_tenant():
    """DEPLOY_VPS.md запрещает обновлять только app."""
    text = _read("DEPLOY_VPS.md")
    assert "--profile tenant up -d --build" in text
    # Раздел «Обновление» должен содержать команду с профилем.
    idx = text.find("## 4. Обновление")
    assert idx != -1
    section = text[idx:text.find("## 5.", idx)]
    assert "--profile tenant up -d --build" in section


def test_agents_doc_mentions_worker_sync():
    """AGENTS.md фиксирует ловушку для агентов."""
    text = _read("AGENTS.md")
    assert "shop-worker" in text or "worker" in text
    assert "--profile tenant" in text