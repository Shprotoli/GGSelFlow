import shutil
import subprocess
import sys
from pathlib import Path


def test_package_imports_from_clean_directory(tmp_path):
    """
    Что тестирует:
        Импорт публичного API ggselflow из чистого каталога без локального контекста проекта.
    Порядок действий:
        Копирует пакет без служебных каталогов, запускает отдельный Python-процесс и импортирует ключевые объекты.
    Ожидаемый результат:
        Процесс завершается успешно и печатает OK.
    Что предотвращает:
        Скрытые относительные импорты и зависимость пакета от текущей рабочей директории.
    """
    source = Path(__file__).resolve().parents[1] / "ggselflow"
    shutil.copytree(
        source, tmp_path / "ggselflow",
        ignore=shutil.ignore_patterns("__pycache__", "my_test", ".idea"),
    )
    result = subprocess.run(
        [sys.executable, "-c", (
            "from ggselflow import Bot; "
            "from ggselflow.handlers import Handler, ChatHandler, OrderHandler; "
            "from ggselflow.other.models import MessageHandlerResult; "
            "from ggselflow.other.models.api import UniqueCodeData; "
            "from ggselflow.other.typing import EmptyList; "
            "from ggselflow.other.tool import Date; print('OK')"
        )],
        cwd=tmp_path, capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "OK"
