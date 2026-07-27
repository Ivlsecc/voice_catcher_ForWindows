"""Глобальная горячая клавиша в режиме push-to-talk.

ТЕОРИЯ. «Глобальная» значит, что клавишу мы ловим, даже когда наше окно
неактивно. Для этого нужен низкоуровневый хук клавиатуры — Windows-функция
SetWindowsHookEx(WH_KEYBOARD_LL). pynput ставит такой хук и крутит цикл
сообщений в отдельном потоке.

Почему pynput, а не Win32 RegisterHotKey: RegisterHotKey сообщает только
о НАЖАТИИ. Для push-to-talk нужно знать и момент отпускания, а этого
RegisterHotKey не даёт. pynput отдаёт on_press и on_release раздельно.

ВАЖНО ПРО КОЛБЭКИ. Наши on_press/on_release выполняются внутри системного
хука клавиатуры. Пока функция не вернулась, обработка нажатия НЕ ПРОДОЛЖИТСЯ
ВО ВСЕЙ СИСТЕМЕ. Задержишься на секунду — вся Windows будет секунду тормозить
на каждой клавише. Поэтому колбэки обязаны быть мгновенными: только сменить
флаг и разбудить другой поток.

ВАЖНО ПРО АВТОПОВТОР. Пока клавиша зажата, Windows шлёт on_press многократно
(так работает автоповтор символов). Без защиты запись стартовала бы 30 раз
в секунду. Отсюда флаг self._is_down.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from pynput import keyboard

log = logging.getLogger(__name__)


def resolve_key(name: str) -> keyboard.Key | keyboard.KeyCode:
    """Превратить строку из конфига в объект клавиши pynput.

    Понимает специальные клавиши по имени ('ctrl_r', 'f9', 'alt_l')
    и обычные символы ('a', '`').
    """
    name = name.strip().lower()
    special = getattr(keyboard.Key, name, None)
    if isinstance(special, keyboard.Key):
        return special
    if len(name) == 1:
        return keyboard.KeyCode.from_char(name)
    raise ValueError(
        f"Не понимаю клавишу {name!r}. Примеры: ctrl_r, ctrl_l, alt_r, f9, scroll_lock"
    )


class PushToTalkHotkey:
    """Следит за одной клавишей: зажали — вызвали on_press, отпустили — on_release."""

    def __init__(
        self,
        key_name: str,
        on_press: Callable[[], None],
        on_release: Callable[[], None],
    ) -> None:
        self._key = resolve_key(key_name)
        self._key_name = key_name
        self._on_press = on_press
        self._on_release = on_release

        # Защита от автоповтора: True между нажатием и отпусканием.
        self._is_down = False
        self._listener: keyboard.Listener | None = None

    # ------------------------------------------------------------------

    def start(self) -> None:
        """Поставить хук. pynput сам создаст поток."""
        if self._listener is not None:
            return
        self._listener = keyboard.Listener(
            on_press=self._handle_press,
            on_release=self._handle_release,
            # suppress=False — клавиша продолжает работать как обычно.
            # True «съело» бы её у всех остальных приложений.
            suppress=False,
        )
        self._listener.start()
        log.info("Горячая клавиша: %s (держать для записи)", self._key_name)

    def stop(self) -> None:
        if self._listener is not None:
            self._listener.stop()
            self._listener = None
        self._is_down = False

    # ------------------------------------------------------------------

    def _matches(self, key) -> bool:
        """Совпадает ли пришедшая клавиша с нашей.

        Сравнение объектов pynput не всегда прямое: для KeyCode важен
        именно символ, а не сам объект.
        """
        if key == self._key:
            return True
        if isinstance(key, keyboard.KeyCode) and isinstance(self._key, keyboard.KeyCode):
            return key.char == self._key.char
        return False

    def _handle_press(self, key) -> None:
        if not self._matches(key):
            return
        if self._is_down:
            return  # автоповтор — игнорируем
        self._is_down = True
        try:
            self._on_press()
        except Exception:
            # Исключение внутри хука убьёт listener и клавиша перестанет работать.
            # Логируем и продолжаем жить.
            log.exception("Ошибка в обработчике нажатия")

    def _handle_release(self, key) -> None:
        if not self._matches(key):
            return
        if not self._is_down:
            return
        self._is_down = False
        try:
            self._on_release()
        except Exception:
            log.exception("Ошибка в обработчике отпускания")
