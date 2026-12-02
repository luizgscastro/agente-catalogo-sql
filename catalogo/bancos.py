"""Bancos atendidos pelo catálogo e onde fica o conhecimento salvo de cada um.

A lista vem de config/bancos.json (copie config/bancos.example.json). Sem esse arquivo,
o catálogo atende um único banco: o SQL_DATABASE do .env.

Cada banco pode declarar:
- "rotulo" e "descricao": textos mostrados na plataforma;
- "dicionario": SELECT que devolve (TABELA, COLUNA, DESCRICAO), se o banco tiver um
  dicionário de dados próprio; omita quando não tiver;
- "modulos": prefixo do nome da tabela -> [rótulo, assunto] (ajuda a ler bancos de ERP);
- "relevancia": prefixo -> peso na busca (positivo sobe, negativo desce).

O banco padrão grava em data/catalogo/; os demais em data/catalogo_<nome em minúsculas>/.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent
ARQ_CONFIG = RAIZ / "config" / "bancos.json"
load_dotenv(RAIZ / ".env")


def _carregar() -> tuple[str, dict[str, dict]]:
    if ARQ_CONFIG.exists():
        cfg = json.loads(ARQ_CONFIG.read_text(encoding="utf-8"))
        brutos = cfg.get("bancos") or {}
        if not brutos:
            raise ValueError(f"{ARQ_CONFIG} não lista nenhum banco em \"bancos\".")
        padrao = cfg.get("padrao") or next(iter(brutos))
    else:
        padrao = os.getenv("SQL_DATABASE") or "MeuBanco"
        brutos = {padrao: {}}
    saida: dict[str, dict] = {}
    for nome, b in brutos.items():
        b = b or {}
        dic = b.get("dicionario")
        pasta = "catalogo" if nome == padrao else f"catalogo_{nome.lower()}"
        saida[nome] = {
            "dir": RAIZ / "data" / pasta,
            "rotulo": b.get("rotulo") or nome,
            "descricao": b.get("descricao") or "",
            "dicionario": dic.get("sql") if isinstance(dic, dict) else dic,
            "modulos": {k.upper(): tuple(v) for k, v in (b.get("modulos") or {}).items()},
            "relevancia": {k.upper(): int(v) for k, v in (b.get("relevancia") or {}).items()},
        }
    return padrao, saida


PADRAO, BANCOS = _carregar()


@dataclass(frozen=True)
class Caminhos:
    banco: str
    dir: Path
    schema: Path
    meta: Path
    log: Path
    conceitos: Path
    juncoes: Path
    sensiveis: Path


def nome_valido(banco: str | None) -> str:
    """Normaliza o nome do banco (sem diferenciar maiúsculas); rejeita bancos não configurados."""
    if not banco:
        return PADRAO
    for nome in BANCOS:
        if nome.upper() == str(banco).strip().upper():
            return nome
    raise ValueError(f"Banco '{banco}' não configurado. Opções: {', '.join(BANCOS)}.")


def caminhos(banco: str | None = None) -> Caminhos:
    banco = nome_valido(banco)
    d = BANCOS[banco]["dir"]
    return Caminhos(banco, d, d / "schema.json", d / "_meta.json", d / "log",
                    d / "conceitos.json", d / "juncoes.json", d / "sensiveis.json")


def modulo(banco: str, tabela: str) -> dict | None:
    """Módulo provável da tabela pelo prefixo do nome (só bancos com "modulos" configurado)."""
    mods = BANCOS[nome_valido(banco)]["modulos"]
    if not mods:
        return None
    p = tabela.split(".", 1)[-1][:1].upper()
    if p in mods:
        rotulo, assunto = mods[p]
        return {"prefixo": p, "rotulo": rotulo, "assunto": assunto}
    return None


def relevancia(banco: str, prefixo: str) -> int:
    """Peso do prefixo da tabela na busca (0 quando não configurado)."""
    return BANCOS[nome_valido(banco)]["relevancia"].get(prefixo.upper(), 0)
