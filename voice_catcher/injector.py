"""Вставка текста в активное окно чужого приложения (Windows).

ТЕОРИЯ. Наше приложение — отдельный процесс. Оно физически не может записать
текст в поле ввода Word или браузера напрямую: у каждого процесса своя память.
Есть три подхода:

  а) UI Automation (COM-интерфейс IUIAutomation). Именно этим пользуется
     FluidVoice на macOS через Accessibility API. Мощно — можно прочитать
     содержимое поля и подвинуть курсор. Но код на COM громоздкий, а половина
     приложений (Electron, игры, старый Win32) реализует UIA криво. Не берём.

  б) Симуляция набора. Win32-функция SendInput с флагом KEYEVENTF_UNICODE
     кладёт в системную очередь ввода событие «пришёл символ U+0416».
     Для приложения это неотличимо от настоящей клавиатуры, поэтому работает
     буквально везде. Минус: символы идут по одному, абзац «печатается»
     заметно долго.

  в) Буфер обмена + Ctrl+V. Мгновенно независимо от длины текста.
     Минус: затираем то, что у пользователя было в буфере.

Мы используем (в) с восстановлением буфера, а (б) держим как запасной вариант.

ПРО ГОНКУ ПРИ ВОССТАНОВЛЕНИИ БУФЕРА. Ctrl+V асинхронна: мы кладём событие
в очередь и сразу возвращаемся, а приложение-получатель прочитает буфер
когда-то потом. Если вернуть старое содержимое слишком рано — вставится
старое, а не наш текст. Отсюда пауза paste_restore_delay_ms (~120 мс).
Это классический race condition, и универсально «правильного» числа тут нет —
только эмпирический компромисс, поэтому оно вынесено в конфиг.
"""

from __future__ import annotations

import ctypes
import logging
import time
from ctypes import wintypes

log = logging.getLogger(__name__)

user32 = ctypes.WinDLL("user32", use_last_error=True)

# ----------------------------------------------------------------------
# Константы Win32 (из winuser.h)
# ----------------------------------------------------------------------

INPUT_KEYBOARD = 1

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12      # это Alt, историческое название
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_RETURN = 0x0D
VK_V = 0x56

# ULONG_PTR — целое размером с указатель: 8 байт на 64-битной системе, 4 на 32-битной.
# Если ошибиться и написать c_ulong (всегда 4 байта), структура INPUT окажется
# короче нужного, SendInput вернёт 0 и МОЛЧА ничего не сделает. Это самая
# коварная ошибка в работе с ctypes — никакого исключения, просто тишина.
if ctypes.sizeof(ctypes.c_void_p) == 8:
    ULONG_PTR = ctypes.c_uint64
else:
    ULONG_PTR = ctypes.c_uint32


# ----------------------------------------------------------------------
# Описание C-структур на языке ctypes
# ----------------------------------------------------------------------


class KEYBDINPUT(ctypes.Structure):
    """Событие клавиатуры.

    wVk    — virtual key code (VK_V и т.п.). Ноль, если шлём юникод-символ.
    wScan  — scan code, либо код символа UTF-16 при KEYEVENTF_UNICODE.
    dwFlags— комбинация KEYEVENTF_*.
    time   — метка времени, 0 = система проставит сама.
    """

    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class MOUSEINPUT(ctypes.Structure):
    """Мышь нам не нужна, но структура обязана быть описана.

    INPUT содержит union из трёх вариантов, и его размер равен размеру
    самого большого из них. Пропустишь MOUSEINPUT — union окажется меньше,
    чем ожидает Windows, и SendInput отвергнет данные.
    """

    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _InputUnion(ctypes.Union):
    """Union — все три поля лежат по одному адресу, занят всегда ровно один."""

    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _InputUnion)]


# Объявляем сигнатуру SendInput. Без argtypes ctypes будет угадывать типы
# аргументов, и на 64 бит указатель может «поехать».
user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.SendInput.restype = wintypes.UINT

user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
user32.GetAsyncKeyState.restype = ctypes.c_short


# ----------------------------------------------------------------------
# Помощники для сборки событий
# ----------------------------------------------------------------------


def _key_event(vk: int = 0, scan: int = 0, flags: int = 0) -> INPUT:
    """Собрать одну структуру INPUT для события клавиатуры."""
    event = INPUT()
    event.type = INPUT_KEYBOARD
    event.union.ki = KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0)
    return event


def _send(events: list[INPUT]) -> int:
    """Отправить пачку событий в очередь ввода системы.

    Отправлять пачкой, а не по одному, важно: Windows гарантирует, что события
    из одного вызова SendInput не будут перемешаны с настоящим вводом
    пользователя. Если слать Ctrl-down и V-down разными вызовами, между ними
    может вклиниться реальное нажатие клавиши и комбинация развалится.
    """
    if not events:
        return 0
    array = (INPUT * len(events))(*events)
    sent = user32.SendInput(len(events), array, ctypes.sizeof(INPUT))
    if sent != len(events):
        err = ctypes.get_last_error()
        log.error("SendInput отправил %d из %d событий, GetLastError=%d", sent, len(events), err)
    return sent


def _is_key_down(vk: int) -> bool:
    """Нажата ли клавиша прямо сейчас.

    GetAsyncKeyState возвращает short; старший бит (0x8000) означает
    «клавиша нажата в данный момент».
    """
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


# ----------------------------------------------------------------------
# Буфер обмена
# ----------------------------------------------------------------------


def _read_clipboard_text(retries: int = 10) -> str | None:
    """Прочитать текст из буфера. None, если там не текст или буфер занят.

    Windows выдаёт монопольный доступ к буферу: пока его держит другой процесс,
    OpenClipboard падает. Поэтому пробуем несколько раз с паузой.
    """
    import win32clipboard  # noqa: PLC0415  (импорт здесь, чтобы модуль импортировался на не-Windows)
    import win32con

    for _ in range(retries):
        try:
            win32clipboard.OpenClipboard()
        except Exception:
            time.sleep(0.02)
            continue
        try:
            if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
                return win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
            return None
        finally:
            win32clipboard.CloseClipboard()
    log.warning("Не удалось открыть буфер обмена для чтения")
    return None


def _write_clipboard_text(text: str, retries: int = 10) -> bool:
    """Положить текст в буфер. False, если не получилось."""
    import win32clipboard  # noqa: PLC0415
    import win32con

    for _ in range(retries):
        try:
            win32clipboard.OpenClipboard()
        except Exception:
            time.sleep(0.02)
            continue
        try:
            # EmptyClipboard обязателен перед SetClipboardData — так требует WinAPI.
            # Побочный эффект: содержимое других форматов (картинка, файлы)
            # уничтожается безвозвратно. Восстановить мы умеем только текст.
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
            return True
        finally:
            win32clipboard.CloseClipboard()
    log.warning("Не удалось открыть буфер обмена для записи")
    return False


# ----------------------------------------------------------------------
# Основной класс
# ----------------------------------------------------------------------


class TextInjector:
    """Вставляет готовый текст туда, где сейчас стоит курсор."""

    def __init__(self, settings) -> None:
        self._settings = settings

    def insert(self, text: str) -> int:
        """Вставить текст. Возвращает затраченное время в миллисекундах."""
        if not text:
            return 0

        if self._settings.append_space:
            text = text + " "

        t0 = time.perf_counter()

        # Push-to-talk оставляет модификатор физически нажатым в момент,
        # когда мы уже начинаем вставку. Если сейчас послать Ctrl+V, пока
        # система считает Ctrl зажатым, получится каша. Ждём и отпускаем явно.
        time.sleep(self._settings.modifier_settle_delay_ms / 1000.0)
        self._release_stuck_modifiers()

        if self._settings.insert_method == "type":
            ok = self._insert_by_typing(text)
        else:
            ok = self._insert_via_clipboard(text)
            if not ok:
                log.warning("Вставка через буфер не удалась, печатаю посимвольно")
                ok = self._insert_by_typing(text)

        return int((time.perf_counter() - t0) * 1000)

    # ------------------------------------------------------------------

    def _release_stuck_modifiers(self) -> None:
        """Послать key-up для всех модификаторов, которые система считает нажатыми.

        Отправлять key-up для НЕнажатой клавиши безвредно, но проверка через
        GetAsyncKeyState избавляет от лишних событий в очереди ввода.
        """
        events = []
        for vk in (VK_CONTROL, VK_MENU, VK_SHIFT, VK_LWIN, VK_RWIN):
            if _is_key_down(vk):
                events.append(_key_event(vk=vk, flags=KEYEVENTF_KEYUP))
        if events:
            _send(events)
            time.sleep(0.01)

    def _insert_via_clipboard(self, text: str) -> bool:
        """Способ (в): подменить буфер, нажать Ctrl+V, вернуть буфер."""
        old_text = _read_clipboard_text()

        if not _write_clipboard_text(text):
            return False

        # Ctrl вниз → V вниз → V вверх → Ctrl вверх, одной пачкой.
        _send([
            _key_event(vk=VK_CONTROL),
            _key_event(vk=VK_V),
            _key_event(vk=VK_V, flags=KEYEVENTF_KEYUP),
            _key_event(vk=VK_CONTROL, flags=KEYEVENTF_KEYUP),
        ])

        # Ждём, пока приложение-получатель заберёт данные из буфера.
        time.sleep(self._settings.paste_restore_delay_ms / 1000.0)

        # Возвращаем то, что было. Если раньше в буфере был не текст
        # (картинка, файлы) — восстановить нечего, оно уже уничтожено
        # вызовом EmptyClipboard. Оставляем наш текст, это меньшее зло.
        if old_text is not None:
            _write_clipboard_text(old_text)

        return True

    def _insert_by_typing(self, text: str) -> bool:
        """Способ (б): послать каждый символ как юникод-событие.

        Медленнее, зато не трогает буфер обмена и работает там, где
        Ctrl+V перехвачен приложением под свои нужды.
        """
        events: list[INPUT] = []

        for char in text:
            if char == "\n":
                # Перевод строки как юникод-символ многие поля игнорируют.
                # Правильно — послать настоящий Enter.
                events.append(_key_event(vk=VK_RETURN))
                events.append(_key_event(vk=VK_RETURN, flags=KEYEVENTF_KEYUP))
                continue
            if char == "\r":
                continue

            code = ord(char)
            if code > 0xFFFF:
                # Windows работает с UTF-16. Символы за пределами базовой
                # плоскости (эмодзи и т.п.) кодируются суррогатной парой —
                # двумя 16-битными значениями, которые надо послать подряд.
                code -= 0x10000
                units = [0xD800 + (code >> 10), 0xDC00 + (code & 0x3FF)]
            else:
                units = [code]

            for unit in units:
                # wVk=0 и флаг UNICODE: «это не клавиша, это символ».
                events.append(_key_event(scan=unit, flags=KEYEVENTF_UNICODE))
                events.append(_key_event(scan=unit, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))

        # Шлём кусками: у очереди ввода Windows есть предел, и пачка
        # на несколько тысяч событий может быть отвергнута целиком.
        chunk_size = 200
        for i in range(0, len(events), chunk_size):
            _send(events[i:i + chunk_size])

        return True
