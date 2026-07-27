"""Тесты автозапуска.

Реестр не подменяем: тесты работают с настоящей веткой HKCU, но пишут
в отдельное имя значения, чтобы не задеть реальную запись приложения.
Фикстура убирает за собой в любом случае, даже если тест упал.
"""

from __future__ import annotations

import sys
import winreg

import pytest

from voice_catcher import autostart

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="только Windows")


@pytest.fixture
def isolated_value(monkeypatch):
    """Подменить имя значения в реестре на тестовое и подчистить после."""
    name = "VoiceCatcherTest"
    monkeypatch.setattr(autostart, "VALUE_NAME", name)
    yield name
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, autostart.RUN_KEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.DeleteValue(key, name)
    except OSError:
        pass


def test_disabled_by_default(isolated_value):
    assert autostart.is_enabled() is False


def test_enable_then_disable(isolated_value):
    assert autostart.enable() is True
    assert autostart.is_enabled() is True

    assert autostart.disable() is True
    assert autostart.is_enabled() is False


def test_disable_is_idempotent(isolated_value):
    """Выключение того, что и так выключено, — не ошибка."""
    assert autostart.disable() is True
    assert autostart.disable() is True


def test_stale_path_counts_as_disabled(isolated_value, monkeypatch):
    """Приложение переехало — старая запись ведёт в никуда.

    Windows в таком случае молча ничего не запустит, поэтому честнее
    показать пользователю, что автозапуск выключен, чем врать галочкой.
    """
    autostart.enable()
    assert autostart.is_enabled() is True

    monkeypatch.setattr(autostart, "startup_command", lambda: '"C:\\other\\path.exe"')
    assert autostart.is_enabled() is False


def test_command_is_quoted():
    """Без кавычек путь с пробелом развалится на несколько аргументов."""
    command = autostart.startup_command()
    assert command.startswith('"')
    assert command.count('"') >= 2
