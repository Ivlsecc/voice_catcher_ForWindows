"""Сборка assets/icon.ico — многоразмерной иконки приложения.

Запуск:
    python tools/make_icon.py                  # нарисовать встроенный логотип
    python tools/make_icon.py logo.png         # собрать из своей картинки

Своя картинка должна быть квадратной, минимум 512x512, с прозрачным фоном
(PNG или SVG). Всё остальное скрипт сделает сам.

ТЕОРИЯ ПРО .ICO. Это контейнер: внутри лежит одна и та же картинка
в нескольких размерах, и Windows берёт подходящий под ситуацию —
16 px для трея и заголовка окна, 32 для панели задач, 256 для крупной
плитки в Проводнике. Если положить только 256 и дать системе ужимать
его самой, в трее получится мыло: масштабирование в четыре раза
не сохраняет тонкие детали.

Формат простой: заголовок ICONDIR, затем по 16 байт описания на каждый
размер, затем сами картинки. Начиная с Windows Vista картинки внутри
можно хранить как PNG, чем мы и пользуемся — иначе пришлось бы писать
BMP с отдельной маской прозрачности.

Поэтому здесь нет Pillow: формат достаточно прост, чтобы собрать его
модулем struct, и это на одну зависимость меньше в проекте.
"""

from __future__ import annotations

import struct
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QApplication

# Размеры, которые Windows реально запрашивает.
SIZES = (16, 24, 32, 48, 64, 128, 256)

# До какого размера включительно рисуется упрощённый силуэт вместо
# подробного знака. Проверено глазами: на 32 подробная волна ещё читается,
# на 24 уже нет.
SIMPLE_BELOW = 24

OUT_PATH = Path(__file__).resolve().parent.parent / "assets" / "icon.ico"


def draw_logo(size: int) -> QImage:
    """Нарисовать логотип: микрофон на скруглённом синем квадрате.

    Все координаты заданы долями от размера, поэтому рисунок одинаково
    корректен и на 16, и на 256 пикселях. Если задать их в пикселях,
    на маленьких размерах толщины линий поедут.
    """
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)

    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    s = float(size)

    # Подложка — скруглённый квадрат с небольшим отступом от края,
    # чтобы иконка не сливалась с соседними в панели задач.
    margin = s * 0.06
    box = QRectF(margin, margin, s - 2 * margin, s - 2 * margin)
    radius = box.width() * 0.235  # пропорция скругления как у иконок macOS

    gradient = QLinearGradient(box.topLeft(), box.bottomRight())
    gradient.setColorAt(0.0, QColor("#3AA0FF"))
    gradient.setColorAt(1.0, QColor("#0062DF"))

    path = QPainterPath()
    path.addRoundedRect(box, radius, radius)
    painter.fillPath(path, gradient)

    # Микрофон белым поверх.
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(255, 255, 255))

    capsule_w = s * 0.20
    capsule_h = s * 0.34
    capsule = QRectF((s - capsule_w) / 2, s * 0.22, capsule_w, capsule_h)
    painter.drawRoundedRect(capsule, capsule_w / 2, capsule_w / 2)

    # Дужка и ножка — линиями. Толщина тоже в долях от размера.
    stroke = max(1.0, s * 0.062)
    pen = QPen(QColor(255, 255, 255))
    pen.setWidthF(stroke)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    arc_w = s * 0.38
    arc = QRectF((s - arc_w) / 2, s * 0.42, arc_w, s * 0.30)
    painter.drawArc(arc, 180 * 16, 180 * 16)  # нижняя половина окружности

    painter.drawLine(QPointF(s / 2, s * 0.72), QPointF(s / 2, s * 0.82))

    painter.end()
    return image


def extract_glyph(path: Path) -> QImage:
    """Вырезать светлый знак из картинки, сделав фон прозрачным.

    Зачем это нужно. Картинки из графических генераторов приходят без
    альфа-канала: фон залит почти чёрным, а не прозрачностью. Если такую
    отмасштабировать как есть, получится квадрат с еле заметной плашкой
    внутри — на тёмной панели задач он сольётся, на светлой будет чёрным
    пятном с прямыми углами.

    Поэтому мы берём из исходника только сам знак, а плашку рисуем заново
    в compose() — уже с настоящей прозрачностью по углам.

    Как определяем знак: по яркости. Альфа каждого пикселя становится равной
    его яркости, то есть белое остаётся белым и непрозрачным, чёрный фон
    полностью исчезает, а полутона на сглаженных краях дают мягкую границу.
    Отдельный порог не нужен — яркость сама работает как маска.
    """
    source = QImage(str(path))
    if source.isNull():
        raise SystemExit(f"Не могу прочитать {path}")
    source = source.convertToFormat(QImage.Format.Format_ARGB32)

    w, h = source.width(), source.height()
    glyph = QImage(w, h, QImage.Format.Format_ARGB32)
    glyph.fill(Qt.GlobalColor.transparent)

    # Границы знака ищем попутно, чтобы потом обрезать пустые поля.
    min_x, min_y, max_x, max_y = w, h, -1, -1

    for y in range(h):
        for x in range(w):
            c = source.pixelColor(x, y)
            # Яркость по восприятию: глаз чувствительнее к зелёному.
            alpha = int(0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue())
            if alpha < 24:
                continue  # фон и шум генератора отбрасываем
            glyph.setPixelColor(x, y, QColor(255, 255, 255, alpha))
            min_x, max_x = min(min_x, x), max(max_x, x)
            min_y, max_y = min(min_y, y), max(max_y, y)

    if max_x < 0:
        raise SystemExit("В картинке не нашлось светлого знака на тёмном фоне")

    # Обрезаем до квадрата вокруг знака: так он окажется точно по центру
    # плашки независимо от того, как был размещён в исходнике.
    side = max(max_x - min_x, max_y - min_y) + 1
    cx, cy = (min_x + max_x) // 2, (min_y + max_y) // 2
    return glyph.copy(cx - side // 2, cy - side // 2, side, side)


def compose(glyph: QImage, size: int) -> QImage:
    """Собрать иконку: скруглённая плашка плюс знак по центру."""
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)

    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

    s = float(size)
    margin = s * 0.05
    box = QRectF(margin, margin, s - 2 * margin, s - 2 * margin)

    path = QPainterPath()
    path.addRoundedRect(box, box.width() * 0.235, box.width() * 0.235)
    painter.fillPath(path, QColor("#0B0B0D"))

    # Знак занимает 62% плашки — остальное поля. Знак впритык к краям
    # выглядит тесно и хуже читается на мелких размерах.
    glyph_side = box.width() * 0.62
    scaled = glyph.scaled(
        int(glyph_side),
        int(glyph_side),
        Qt.AspectRatioMode.KeepAspectRatio,
        # SmoothTransformation — билинейное сглаживание. Без него уменьшение
        # в несколько раз даёт рваные края.
        Qt.TransformationMode.SmoothTransformation,
    )
    painter.drawImage(
        QPointF((s - scaled.width()) / 2, (s - scaled.height()) / 2), scaled
    )
    painter.end()
    return image


def draw_simple_wave(size: int) -> QImage:
    """Упрощённый знак для мелких размеров: пять толстых столбиков.

    Зачем. Подробная звуковая волна из одиннадцати тонких столбиков
    прекрасно выглядит на 256 пикселях и превращается в пятно на 16:
    там на каждый столбик приходится меньше пикселя.

    16 px — это иконка в трее, то есть основное место, где её видят.
    Поэтому для мелких размеров рисуется тот же по смыслу знак,
    но из пяти столбиков вместо одиннадцати. Так поступают во всех
    качественных наборах иконок: это не другой логотип, а его силуэт.
    """
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)

    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = float(size)

    margin = s * 0.05
    box = QRectF(margin, margin, s - 2 * margin, s - 2 * margin)
    path = QPainterPath()
    path.addRoundedRect(box, box.width() * 0.235, box.width() * 0.235)
    painter.fillPath(path, QColor("#0B0B0D"))

    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#FFFFFF"))

    heights = (0.30, 0.62, 0.92, 0.62, 0.30)  # силуэт волны: центр выше краёв
    area = s * 0.56
    slot = area / len(heights)
    bar_w = slot * 0.52
    cx, cy = s / 2, s / 2

    for i, factor in enumerate(heights):
        bar_h = factor * s * 0.46
        x = cx - area / 2 + i * slot + (slot - bar_w) / 2
        radius = bar_w / 2
        painter.drawRoundedRect(
            QRectF(x, cy - bar_h / 2, bar_w, bar_h), radius, radius
        )

    painter.end()
    return image


def image_to_png_bytes(image: QImage) -> bytes:
    """Сохранить QImage в PNG прямо в память, без временного файла.

    QBuffer создаём без аргументов, со своим внутренним хранилищем.
    Вариант QBuffer(QByteArray()) выглядит естественнее, но роняет процесс:
    временный QByteArray живёт только до конца строки, Python его удаляет,
    а C++ продолжает писать по освободившемуся адресу.
    """
    buffer = QBuffer()
    buffer.open(QBuffer.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    data = bytes(buffer.data())
    buffer.close()
    return data


def write_ico(images: list[bytes], sizes: tuple[int, ...], out_path: Path) -> None:
    """Собрать .ico из готовых PNG."""
    count = len(images)

    # ICONDIR: reserved=0, type=1 (иконка, не курсор), количество картинок
    header = struct.pack("<HHH", 0, 1, count)

    # Данные начинаются сразу после заголовка и таблицы описаний.
    offset = len(header) + count * 16

    entries = b""
    for size, data in zip(sizes, images):
        entries += struct.pack(
            "<BBBBHHII",
            # 256 не влезает в байт, и формат договорился кодировать его нулём
            0 if size >= 256 else size,
            0 if size >= 256 else size,
            0,          # палитра не используется
            0,          # зарезервировано
            1,          # цветовых плоскостей
            32,         # бит на пиксель
            len(data),
            offset,
        )
        offset += len(data)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(header + entries + b"".join(images))


def main() -> None:
    # QApplication нужен даже без окон: QPainter и загрузка изображений
    # требуют инициализированной графической подсистемы Qt.
    # Результат обязательно присвоить переменной: без ссылки Python удалит
    # объект сразу после строки, и следующий же вызов Qt уронит процесс.
    app = QApplication(sys.argv[:1])  # noqa: F841 — ссылка нужна, пока живёт main()

    source = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else None

    glyph = None
    if source:
        print(f"Источник: {source}")
        glyph = extract_glyph(source)
        print(f"Знак вырезан: {glyph.width()}x{glyph.height()}, фон стал прозрачным")
    else:
        print("Источник: встроенный логотип (передай путь к PNG, чтобы взять свой)")

    images = []
    for size in SIZES:
        if size <= SIMPLE_BELOW:
            # На мелких размерах подробный знак не читается — берём силуэт.
            image = draw_simple_wave(size) if glyph is not None else draw_logo(size)
        elif glyph is not None:
            image = compose(glyph, size)
        else:
            image = draw_logo(size)
        images.append(image_to_png_bytes(image))

    write_ico(images, SIZES, OUT_PATH)

    total_kb = OUT_PATH.stat().st_size / 1024
    print(f"Готово: {OUT_PATH}")
    print(f"Размеров внутри: {', '.join(str(s) for s in SIZES)}")
    print(f"Размер файла: {total_kb:.1f} КБ")


if __name__ == "__main__":
    main()
