"""Permissão por pessoa sem revarrer (spec 2026-10-15, Fase 1): o login de outra pessoa
pode ler menos tabelas; o montador não pode propor tabela que esse login não lê."""

import json

from catalogo import acesso, montador


def _schema():
    return {
        "dbo.A": {"tipo": "tabela", "pode_select": True},
        "dbo.B": {"tipo": "tabela", "pode_select": False},
        "dbo.V": {"tipo": "view", "pode_select": False},
    }


def test_comparar_detecta_negada_liberada_e_fora_do_catalogo():
    r = acesso.comparar(_schema(), {"dbo.B": True, "dbo.V": True, "dbo.NOVA": True})
    assert r["negadas"] == ["dbo.A"]          # ausente de sys.objects = sem acesso
    assert r["liberadas"] == ["dbo.B"]        # view não é liberada sem SELECT real
    assert r["fora_do_catalogo"] == 1         # só dbo.NOVA; dbo.V já está no catálogo


def test_aplicar_sem_arquivo_nao_muda_nada(monkeypatch, tmp_path):
    monkeypatch.setattr(acesso, "arquivo", lambda banco=None: tmp_path / "nao_existe.json")
    s = _schema()
    assert acesso.aplicar(s) == _schema()


def test_aplicar_sobrepoe_em_memoria(monkeypatch, tmp_path):
    arq = tmp_path / "_acesso_local.json"
    arq.write_text(json.dumps({"conferido_em": "2026-10-15T10:00:00", "negadas": ["dbo.A"],
                               "liberadas": ["dbo.B", "dbo.V"]}), encoding="utf-8")
    monkeypatch.setattr(acesso, "arquivo", lambda banco=None: arq)
    s = acesso.aplicar(_schema())
    assert s["dbo.A"]["pode_select"] is False and "Seu login" in s["dbo.A"]["acesso_negado_motivo"]
    assert s["dbo.B"]["pode_select"] is True
    assert s["dbo.V"]["pode_select"] is False




def test_arquivo_local_fica_fora_do_git():
    from pathlib import Path
    gi = (Path(__file__).resolve().parent.parent / ".gitignore").read_text(encoding="utf-8")
    assert "_acesso_local.json" in gi
