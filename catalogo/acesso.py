"""Permissões do login de quem usa o catálogo, sem revarrer o schema.

O catálogo versionado (`schema.json`) foi gerado com o login do autor. Outra pessoa da
equipe pode enxergar menos (ou mais) tabelas. Este módulo faz UMA consulta por banco
(`HAS_PERMS_BY_NAME` nas tabelas), compara com o catálogo e grava
`data/catalogo*/_acesso_local.json` (fora do git). O montador aplica essa sobreposição em
memória; o `schema.json` nunca é alterado.

- negadas: tabela que o catálogo marca como legível, mas o login atual não lê.
- liberadas: tabela do catálogo antes negada que o login atual lê. Views não entram: todas
  dependem de outros bancos e só um SELECT real comprova o acesso (ver extrair.py).
- fora_do_catalogo: tabelas que o login enxerga e o catálogo não tem (sinal para rodar
  `python -m catalogo.extrair --incremental`).

Uso:
    python -m catalogo.acesso                 # todos os bancos configurados
    python -m catalogo.acesso --banco NOME
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from catalogo import bancos, db, extrair

NOME_ARQUIVO = "_acesso_local.json"

SQL_PERMISSOES = """
SELECT s.name AS esquema, o.name AS nome,
       HAS_PERMS_BY_NAME(QUOTENAME(s.name) + '.' + QUOTENAME(o.name), 'OBJECT', 'SELECT') AS pode_select
FROM sys.objects o JOIN sys.schemas s ON s.schema_id = o.schema_id
WHERE o.type = 'U' AND o.is_ms_shipped = 0
"""


def arquivo(banco: str | None = None) -> Path:
    return bancos.caminhos(banco).dir / NOME_ARQUIVO


def comparar(schema: dict[str, dict], permissoes: dict[str, bool]) -> dict:
    """Compara o catálogo com as permissões lidas do banco (tabela ausente = sem acesso:
    o SQL Server não mostra em sys.objects o que o login não pode ver)."""
    negadas, liberadas = [], []
    for q, t in schema.items():
        if t.get("tipo") != "tabela":
            continue
        pode = permissoes.get(q, False)
        if t.get("pode_select") and not pode:
            negadas.append(q)
        elif not t.get("pode_select") and pode:
            liberadas.append(q)
    fora = sorted(q for q, ok in permissoes.items() if ok and q not in schema)
    return {"negadas": sorted(negadas), "liberadas": sorted(liberadas),
            "fora_do_catalogo": len(fora), "exemplos_fora_do_catalogo": fora[:20]}


def conferir(banco: str | None = None, conexao=None) -> dict:
    """Lê as permissões do login atual, grava o arquivo local e devolve o resumo."""
    banco = bancos.nome_valido(banco)
    schema = extrair.carregar_schema_salvo(banco)
    if not schema:
        raise FileNotFoundError(f"Catálogo do {banco} ausente em {bancos.caminhos(banco).dir}.")
    linhas = db.executar_select(SQL_PERMISSOES, top=None, conexao=conexao, banco=banco).linhas
    permissoes = {f"{esq}.{nome}": bool(ok) for esq, nome, ok in linhas}
    resumo = {
        "banco": banco,
        "conferido_em": datetime.now().isoformat(timespec="seconds"),
        "catalogo_varrido_em": extrair.carregar_meta(banco).get("ultima_varredura"),
        "tabelas_legiveis_no_login": sum(permissoes.values()),
        **comparar(schema, permissoes),
    }
    arq = arquivo(banco)
    arq.write_text(json.dumps(resumo, ensure_ascii=False, indent=1), encoding="utf-8")
    return resumo


def carregar(banco: str | None = None) -> dict | None:
    arq = arquivo(banco)
    if not arq.exists():
        return None
    try:
        return json.loads(arq.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def aplicar(schema: dict[str, dict], banco: str | None = None) -> dict[str, dict]:
    """Sobrepõe em memória o acesso do login atual (sem arquivo local, nada muda)."""
    local = carregar(banco)
    if not local:
        return schema
    quando = (local.get("conferido_em") or "")[:10]
    for q in local.get("negadas", []):
        if q in schema:
            schema[q]["pode_select"] = False
            schema[q]["acesso_negado_motivo"] = f"Seu login não tem SELECT nesta tabela (conferido em {quando})."
    for q in local.get("liberadas", []):
        if q in schema and schema[q].get("tipo") == "tabela":
            schema[q]["pode_select"] = True
            schema[q]["acesso_negado_motivo"] = None
    return schema


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Confere as permissões do seu login contra o catálogo.")
    ap.add_argument("--banco", help="nome do banco (padrão: todos os configurados)")
    args = ap.parse_args(argv)
    alvos = [bancos.nome_valido(args.banco)] if args.banco else list(bancos.BANCOS)
    codigo = 0
    for banco in alvos:
        try:
            r = conferir(banco)
        except Exception as exc:  # noqa: BLE001 - CLI reporta qualquer falha com contexto
            print(f"{banco}: não foi possível conferir ({exc})")
            codigo = 1
            continue
        print(f"{banco}: {r['tabelas_legiveis_no_login']} tabelas legíveis no seu login | "
              f"{len(r['negadas'])} do catálogo negadas | {len(r['liberadas'])} liberadas | "
              f"{r['fora_do_catalogo']} fora do catálogo")
    return codigo


if __name__ == "__main__":
    sys.exit(main())
