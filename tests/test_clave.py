"""Clave de acceso propia del operador."""
import pytest

from mexcsim.__main__ import main
from mexcsim.config import load_or_create_token, set_token


def test_custom_password_is_used(paths):
    set_token(paths, "MiClave2026")
    assert load_or_create_token(paths) == "MiClave2026"


def test_notepad_bom_and_newline_tolerated(paths):
    paths.token.write_bytes("﻿MiClave2026\r\n".encode("utf-8"))
    assert load_or_create_token(paths) == "MiClave2026"


def test_short_password_rejected(paths):
    with pytest.raises(ValueError):
        set_token(paths, "corta")


def test_cli_sets_password(paths, monkeypatch):
    monkeypatch.setenv("MEXCSIM_DATA_DIR", str(paths.data))  # se restaura al terminar la prueba
    assert main(["--data-dir", str(paths.data), "--nueva-clave", "OtraClave99"]) == 0
    assert load_or_create_token(paths) == "OtraClave99"
    assert main(["--data-dir", str(paths.data), "--nueva-clave", "abc"]) == 5
    assert load_or_create_token(paths) == "OtraClave99"
