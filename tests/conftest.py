"""Opção --sem-banco: roda só o que não depende do banco nem do login de quem executa.

Útil em máquina sem SQL Server: qualquer tentativa de abrir conexão vira skip.
"""

import pytest


def pytest_addoption(parser):
    parser.addoption("--sem-banco", action="store_true", default=False,
                     help="pula os testes que abrem conexão com o SQL Server")


@pytest.fixture(autouse=True)
def _sem_banco(request, monkeypatch):
    if not request.config.getoption("--sem-banco"):
        return

    def _pular(*_a, **_k):
        pytest.skip("precisa do banco (--sem-banco)")

    from catalogo import db
    monkeypatch.setattr(db, "conectar", _pular)
    monkeypatch.setattr(db.pyodbc, "connect", _pular)
