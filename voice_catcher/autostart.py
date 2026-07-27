"""Автозапуск при входе в Windows.

ТЕОРИЯ. Способов автозапуска в Windows несколько, и они не равнозначны:

1. **Ключ реестра `HKCU\\...\\CurrentVersion\\Run`** — то, что используем мы.
   Работает для текущего пользователя, не требует прав администратора,
   удаляется одной строкой. Диспетчер задач показывает такие записи
   на вкладке «Автозагрузка», и пользователь может отключить их сам.

2. Папка «Автозагрузка» в меню «Пуск» — то же самое, но ярлыком.
   Ярлык надо создавать через COM, а это лишняя возня ради того же результата.

3. Служба Windows или запланированная задача — требуют прав администратора.
   Для приложения, живущего в трее у конкретного человека, это перебор:
   служба стартует до входа в систему, когда никакого трея ещё нет.

Ветка HKCU, а не HKLM: HKLM прописывает автозапуск всем пользователям машины
и требует администратора. Нам нужен только текущий.

ОГРАНИЧЕНИЕ. В реестре хранится абсолютный путь. Перенесёшь папку
с приложением — запись протухнет, и Windows молча ничего не запустит.
Поэтому `is_enabled()` сверяет не только наличие записи, но и совпадение пути.
"""

from __future__ import annotations

import logging
import sys
import winreg
from pathlib import Path

log = logging.getLogger(__name__)

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "VoiceCatcher"


def is_frozen() -> bool:
    """Запущены ли мы из собранного PyInstaller приложения.

    Атрибут sys.frozen существует только в собранном виде — по нему
    и отличают .exe от обычного запуска через интерпретатор.
    """
    return getattr(sys, "frozen", False)


def startup_command() -> str:
    """Строка, которую Windows выполнит при входе в систему.

    Пути обязательно в кавычках: без них команда с пробелом
    (`C:\\Program Files\\...`) будет разобрана как несколько аргументов.
    """
    if is_frozen():
        return f'"{sys.executable}"'

    # Режим разработки: запускаем через pythonw.exe — это тот же интерпретатор,
    # но без консольного окна. С обычным python.exe при каждом входе в систему
    # вылезало бы чёрное окно консоли.
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    interpreter = pythonw if pythonw.exists() else Path(sys.executable)
    entry_point = Path(__file__).resolve().parent.parent / "main.py"
    return f'"{interpreter}" "{entry_point}"'


def is_enabled() -> bool:
    """Прописан ли автозапуск именно на этот экземпляр приложения."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, VALUE_NAME)
    except FileNotFoundError:
        return False
    except OSError:
        log.exception("Не удалось прочитать реестр")
        return False

    # Сравниваем с текущей командой: если приложение переехало,
    # старая запись ведёт в никуда, и честнее считать автозапуск выключенным.
    return value == startup_command()


def enable() -> bool:
    try:
        # CreateKey открывает существующий ключ или создаёт новый.
        # Ветка Run есть в любой Windows, но так безопаснее.
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, startup_command())
        log.info("Автозапуск включён: %s", startup_command())
        return True
    except OSError:
        log.exception("Не удалось включить автозапуск")
        return False


def disable() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, VALUE_NAME)
        log.info("Автозапуск выключен")
        return True
    except FileNotFoundError:
        return True  # записи и так не было — цель достигнута
    except OSError:
        log.exception("Не удалось выключить автозапуск")
        return False


def set_enabled(enabled: bool) -> bool:
    return enable() if enabled else disable()
