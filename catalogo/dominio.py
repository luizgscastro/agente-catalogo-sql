"""Conhecimento de negócio do SEU banco: conceitos, termos, chaves e formatos de valor.

Lido de config/dominio.json. Sem esse arquivo, usa config/dominio.example.json (um exemplo
genérico de vendas). O motor funciona com qualquer domínio: sem conceitos, ele ainda acha
colunas pelo nome e junta tabelas por colunas de mesmo nome e por chaves estrangeiras.

Chaves do arquivo (todas opcionais):
- "conceitos": nome -> {descricao, sinonimos [nomes de coluna], padroes [regex], formato,
  exemplo_real, observacao, colunas_condicionais {COLUNA: "condição"}}
- "termos": conceito -> [como as pessoas chamam essa informação]
- "preferidas": conceito -> [colunas preferidas quando a tabela tem várias]
- "chaves_juncao": conceitos que servem de chave entre tabelas, na ordem de preferência
- "prioridade_filtro": conceitos preferidos para o filtro WHERE
- "padroes_valor": [{nome, regex, conceitos, regex_coluna}] -> reconhece o conceito pelo formato do valor
- "sufixo_historico": regex de nomes de tabelas que são cópias históricas (perdem pontos na busca)
"""

from __future__ import annotations

import json
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
ARQ_DOMINIO = RAIZ / "config" / "dominio.json"
ARQ_EXEMPLO = RAIZ / "config" / "dominio.example.json"


def _ler() -> dict:
    for arq in (ARQ_DOMINIO, ARQ_EXEMPLO):
        if arq.exists():
            return json.loads(arq.read_text(encoding="utf-8"))
    return {}


_D = _ler()

CONCEITOS: dict[str, dict] = _D.get("conceitos", {})
TERMOS: dict[str, list[str]] = _D.get("termos", {})
PREFERIDAS: dict[str, list[str]] = _D.get("preferidas", {})
CHAVES_JUNCAO: list[str] = _D.get("chaves_juncao", [])
PRIORIDADE_FILTRO: list[str] = _D.get("prioridade_filtro", CHAVES_JUNCAO)
SUFIXO_HISTORICO = re.compile(_D.get("sufixo_historico", r"_(19|20)\d{2}$"), re.IGNORECASE)
PADROES_VALOR: list[tuple[str, re.Pattern, list[str], str | None]] = [
    (p["nome"], re.compile(p["regex"], re.IGNORECASE), list(p.get("conceitos", [])), p.get("regex_coluna"))
    for p in _D.get("padroes_valor", [])
]
