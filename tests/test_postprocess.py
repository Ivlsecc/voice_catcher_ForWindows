"""Тесты словаря замен."""

from __future__ import annotations

import pytest

from voice_catcher.postprocess import apply_replacements, tidy

RULES = {"питон": "Python", "питом": "Python", "комит": "коммит"}


def test_replaces_whole_word():
    assert apply_replacements("я пишу на питон", RULES) == "я пишу на Python"


def test_is_case_insensitive_on_input():
    assert apply_replacements("Пишу на ПИТОН", RULES) == "Пишу на Python"


def test_preserves_leading_capital():
    """Слово в начале предложения должно остаться с большой буквы."""
    assert apply_replacements("Комит готов", RULES) == "Коммит готов"


def test_does_not_touch_substrings():
    """Главная ловушка наивной замены: 'комитет' не должен стать 'коммитет'."""
    assert apply_replacements("собрался комитет", RULES) == "собрался комитет"
    assert apply_replacements("питонический стиль", RULES) == "питонический стиль"


def test_longer_keys_win():
    """Иначе длинный вариант никогда не совпадёт — его перехватит короткий."""
    rules = {"visual studio": "VS", "visual studio code": "VS Code"}
    assert apply_replacements("открой visual studio code", rules) == "открой VS Code"


def test_handles_punctuation_around_word():
    assert apply_replacements("на питон, потом дальше", RULES) == "на Python, потом дальше"


@pytest.mark.parametrize("text", ["", "обычный текст без замен"])
def test_leaves_text_alone_when_nothing_matches(text):
    assert apply_replacements(text, RULES) == text


def test_multiword_key_replaced_as_phrase():
    """Реальный случай: Whisper слышит «препинания» как два слова.

    Ключ из нескольких слов должен срабатывать целиком.
    """
    rules = {"при пинании": "препинания"}
    assert apply_replacements("знаков при пинании", rules) == "знаков препинания"


def test_default_rules_fix_real_model_output():
    """Замер на живой записи: small + словарь даёт то же, что turbo + словарь.

    Строки взяты из реального вывода моделей, не выдуманы.
    """
    from voice_catcher.config import Settings

    rules = Settings().replacements
    small = "как работает трансклибатор, знаков при пинании"
    turbo = "как работает транскрибатор, знаков при пинании"
    assert apply_replacements(small, rules) == apply_replacements(turbo, rules)
    assert "транскрибатор" in apply_replacements(small, rules)
    assert "препинания" in apply_replacements(small, rules)


def test_empty_rules_is_noop():
    assert apply_replacements("любой текст", {}) == "любой текст"


def test_tidy_collapses_spaces_and_fixes_punctuation():
    assert tidy("привет   мир , как дела ?") == "привет мир, как дела?"
