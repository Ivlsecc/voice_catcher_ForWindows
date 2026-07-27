# PyInstaller spec — сборка voice_catcher в .exe
#
# Запуск:
#     pyinstaller build.spec
#
# Результат: dist/VoiceCatcher/VoiceCatcher.exe
#
# ПОЧЕМУ --onedir, А НЕ --onefile.
# onefile склеивает всё в один .exe, но при каждом запуске распаковывает
# содержимое во временную папку. Для нашего проекта это ~200 МБ (PySide6 +
# ctranslate2 + onnxruntime) — старт замедлится на несколько секунд, и антивирус
# будет проверять распакованное каждый раз. onedir стартует мгновенно.
#
# ПРО collect_all.
# PyInstaller ищет зависимости, разбирая инструкции import в коде. Библиотеки
# с динамической загрузкой (ctranslate2 подгружает .dll, onnxruntime — модель VAD,
# tokenizers — .json) он так найти не может: этих имён нет ни в одном import.
# collect_all забирает пакет целиком — данные, бинарники и подмодули.

from PyInstaller.utils.hooks import collect_all

# Иконка нужна и снаружи (в самом .exe), и внутри — приложение читает
# её через resources.app_icon_path() для заголовка окна и панели задач.
datas = [("assets/icon.ico", "assets")]
binaries = []
hiddenimports = []

for package in ("faster_whisper", "ctranslate2", "onnxruntime", "av", "tokenizers"):
    pkg_datas, pkg_binaries, pkg_hidden = collect_all(package)
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden

# pywin32 грузит модули через importlib, PyInstaller их не видит
hiddenimports += ["win32clipboard", "win32con", "win32api"]

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    # Выкидываем то, что тянется транзитивно, но нам не нужно.
    # Каждая строка здесь — десятки мегабайт в итоговой папке.
    excludes=["tkinter", "matplotlib", "pytest", "PIL", "scipy", "pandas"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="VoiceCatcher",
    debug=False,
    strip=False,
    upx=False,          # UPX ломает подписи DLL и злит антивирусы
    # console=False — окно консоли не появляется. При отладке поставь True,
    # иначе не увидишь traceback, если приложение упадёт на старте.
    console=False,
    # Иконка самого .exe — то, что видно в Проводнике и на панели задач.
    # Собирается скриптом tools/make_icon.py.
    icon="assets/icon.ico",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="VoiceCatcher",
)
