"""ЭТАП 3 — проверка вставки текста.

Запуск:
    python scratch/stage3_inject.py
    python scratch/stage3_inject.py type     # проверить запасной способ (посимвольно)

Что делает: даёт 5 секунд, чтобы переключиться в Блокнот, потом вставляет
тестовую фразу и восстанавливает буфер обмена.

Что проверяем:
    1. Текст появился в Блокноте целиком, кириллица не превратилась в «????».
    2. После этого нажми Ctrl+V вручную — должна вставиться КОНТРОЛЬНАЯ СТРОКА,
       которую скрипт положил в буфер перед вставкой. Значит восстановление работает.
    3. Если ничего не вставилось — смотри вывод про SendInput в консоли.
       Почти всегда причина в размере структуры INPUT.
"""

import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from voice_catcher.config import Settings
from voice_catcher.injector import INPUT, TextInjector, _read_clipboard_text, _write_clipboard_text

SENTINEL = "КОНТРОЛЬНАЯ СТРОКА (была в буфере до вставки)"
TEST_TEXT = "Привет! Это тест вставки: русский, English, 123, знаки — «кавычки»."


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    settings = Settings()
    if len(sys.argv) > 1 and sys.argv[1] == "type":
        settings.insert_method = "type"

    import ctypes

    # Диагностика структур: на 64-битной Windows INPUT должен быть ровно 40 байт.
    # Если число другое — где-то ошибка в описании полей, и SendInput промолчит.
    size = ctypes.sizeof(INPUT)
    print(f"sizeof(INPUT) = {size} байт (на 64-битной Windows ожидается 40)")
    if size != 40:
        print("!! Неверный размер структуры — SendInput ничего не сделает.")

    print(f"Способ вставки: {settings.insert_method}")
    print("\nКладу в буфер контрольную строку и жду 5 секунд.")
    print("ПЕРЕКЛЮЧИСЬ В БЛОКНОТ И ПОСТАВЬ КУРСОР В ТЕКСТОВОЕ ПОЛЕ.")
    print()
    print("  Очисти Блокнот перед стартом (Ctrl+A, Delete) — иначе непонятно,")
    print("  что вставил скрипт, а что осталось от прошлого раза.")
    print("  И НЕ НАЖИМАЙ Ctrl+V во время отсчёта: твоя вставка попадёт")
    print("  в Блокнот раньше скрипта, и получится склейка двух строк.")
    print()

    _write_clipboard_text(SENTINEL)

    for i in range(5, 0, -1):
        print(f"\r  {i}...", end="", flush=True)
        time.sleep(1)
    print()

    injector = TextInjector(settings)

    # Диагностика: смотрим, что лежит в буфере на каждом шаге.
    # Без этого невозможно отличить ошибку скрипта от постороннего вмешательства.
    before = _read_clipboard_text()
    print(f"\nбуфер перед вставкой: {before!r}")
    if before != SENTINEL:
        print("  !! Ожидалась контрольная строка. Кто-то ещё трогал буфер обмена.")

    elapsed_ms = injector.insert(TEST_TEXT)

    # Даём буферу устояться и проверяем, что восстановление сработало.
    time.sleep(0.3)
    restored = _read_clipboard_text()

    print(f"\nВставка заняла: {elapsed_ms} мс")
    print(f"В буфере сейчас: {restored!r}")
    if restored == SENTINEL:
        print("OK — старое содержимое буфера восстановлено.")
    elif settings.insert_method == "type":
        print("OK — режим 'type' буфер не трогает.")
    else:
        print("!! Буфер не восстановился. Увеличь paste_restore_delay_ms в config.py.")

    print("\nТеперь посмотри в Блокнот. Там должна быть РОВНО эта строка:")
    print(f"  {TEST_TEXT}")
    print("\nЕсли перед ней оказалась контрольная строка — значит Ctrl+V")
    print("сработал дважды: один раз твой, один раз скриптовый. Это не ошибка кода.")


if __name__ == "__main__":
    main()
