"""Conceitos de negócio e sinônimos de coluna.

A SEMENTE vem de config/dominio.json (chave "conceitos"). O script expande cada conceito
para as colunas reais que existem no catálogo e grava data/catalogo/conceitos.json.
Entradas com `revisado_por` preenchido no JSON são preservadas em execuções seguintes.

Uso: python -m catalogo.conceitos [--banco NOME]
"""

from __future__ import annotations

import json
import re
import sys
from datetime import date

from catalogo import bancos, dominio, extrair

ARQ_CONCEITOS = extrair.DIR_CATALOGO / "conceitos.json"


def arquivo(banco: str | None = None):
    return ARQ_CONCEITOS if bancos.nome_valido(banco) == bancos.PADRAO else bancos.caminhos(banco).conceitos

# nome do conceito -> definição (config/dominio.json, chave "conceitos")
SEMENTE: dict[str, dict] = dominio.CONCEITOS

GENERICAS_NAO_JUNTAR = {"ID", "NOME", "DESCRICAO", "VALOR", "QUANTIDADE", "DATA", "STATUS", "HISTORICO",
                        "RECCREATEDON", "RECCREATEDBY", "RECMODIFIEDON", "RECMODIFIEDBY", "ANO", "MES"}


def expandir(schema: dict[str, dict]) -> dict[str, dict]:
    saida: dict[str, dict] = {}
    for nome, c in SEMENTE.items():
        sin = {s.upper() for s in c["sinonimos"]}
        padroes = [re.compile(p, re.IGNORECASE) for p in c.get("padroes", [])]
        cond = {k.upper(): v for k, v in c.get("colunas_condicionais", {}).items()}
        colunas: list[dict] = []
        for qual, t in schema.items():
            for col in t["colunas"]:
                n = col["nome"].upper()
                como = None
                if n in sin:
                    como = "sinonimo"
                elif n in cond:
                    como = f"condicional: {cond[n]}"
                elif any(p.search(col["nome"]) for p in padroes):
                    como = "padrao"
                if como:
                    colunas.append({
                        "coluna": f"{qual}.{col['nome']}",
                        "tipo": col["tipo"],
                        "descricao_ddic": col["descricao"],
                        "match": como,
                        "acessivel": t["pode_select"],
                    })
        saida[nome] = {
            "descricao": c["descricao"],
            "sinonimos": c["sinonimos"],
            "formato": c.get("formato"),
            "exemplo_real": c.get("exemplo_real"),
            "observacao": c.get("observacao"),
            "colunas": sorted(colunas, key=lambda x: x["coluna"]),
            "revisado_por": None,
            "revisado_em": None,
        }
    return saida


def executar(banco: str | None = None) -> dict:
    arq = arquivo(banco)
    schema = extrair.carregar_schema_salvo(banco)
    if not schema:
        raise SystemExit("schema.json não encontrado; rode `python -m catalogo.extrair` antes.")
    novo = expandir(schema)
    if arq.exists():
        atual = json.loads(arq.read_text(encoding="utf-8")).get("conceitos", {})
        for k, v in atual.items():
            if v.get("revisado_por"):
                novo[k] = v
    saida = {
        "gerado_em": date.today().isoformat(),
        "fonte": "schema.json + dicionário de dados + config/dominio.json",
        "regra_de_uso": "Para cada termo do pedido, localizar o conceito, listar as colunas acessíveis e preferir tabelas que não sejam cópias históricas.",
        "genericas_nao_juntar": sorted(GENERICAS_NAO_JUNTAR),
        "conceitos": novo,
    }
    arq.write_text(json.dumps(saida, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"conceitos.json: {len(novo)} conceitos, {sum(len(v['colunas']) for v in novo.values())} colunas mapeadas")
    return saida


if __name__ == "__main__":
    executar(sys.argv[sys.argv.index("--banco") + 1] if "--banco" in sys.argv else None)
    sys.exit(0)
