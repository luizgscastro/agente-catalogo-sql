"""Extrator do catálogo de schema (vários bancos, ver config/bancos.json).

Uso:
    python -m catalogo.extrair                          # banco padrão, varredura completa
    python -m catalogo.extrair --incremental            # só tabelas novas/alteradas
    python -m catalogo.extrair --banco NOME             # outro banco de config/bancos.json

Saída em data/catalogo/ (banco padrão) ou data/catalogo_<nome>/ (demais bancos):
    schema.json    - uma entrada por tabela/view: colunas (tipo, chave, descrição, rótulo
                     legível), linhas, tamanho em MB, chaves estrangeiras, acesso, hash
    _meta.json     - data da varredura, contagens, versão do extrator
    log/<data>.txt - adicionadas / alteradas / removidas

Só lê metadados (sys.objects, sys.columns, sys.partitions, sys.allocation_units,
sys.foreign_keys) e o dicionário de dados quando configurado. Nenhuma linha de dado é copiada.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from catalogo import bancos, db
from catalogo.rotulos import legivel

VERSAO_EXTRATOR = "2.0.0"
RAIZ = Path(__file__).resolve().parent.parent
# caminhos do banco padrão; os demais vêm de catalogo.bancos
DIR_CATALOGO = RAIZ / "data" / "catalogo"
ARQ_SCHEMA = DIR_CATALOGO / "schema.json"
ARQ_META = DIR_CATALOGO / "_meta.json"
DIR_LOG = DIR_CATALOGO / "log"

SQL_OBJETOS = """
SELECT s.name AS esquema, o.name AS nome,
       CASE o.type WHEN 'U' THEN 'tabela' WHEN 'V' THEN 'view' END AS tipo,
       o.object_id,
       (SELECT SUM(p.rows) FROM sys.partitions p
         WHERE p.object_id = o.object_id AND p.index_id IN (0,1)) AS linhas,
       HAS_PERMS_BY_NAME(QUOTENAME(s.name) + '.' + QUOTENAME(o.name), 'OBJECT', 'SELECT') AS pode_select
FROM sys.objects o JOIN sys.schemas s ON s.schema_id = o.schema_id
WHERE o.type IN ('U','V') AND o.is_ms_shipped = 0
ORDER BY s.name, o.name
"""

SQL_COLUNAS = """
SELECT c.object_id, c.column_id, c.name AS coluna, st.name AS tipo,
       c.max_length, c.precision, c.scale, c.is_nullable,
       CASE WHEN EXISTS (
            SELECT 1 FROM sys.index_columns ic JOIN sys.indexes i
              ON i.object_id = ic.object_id AND i.index_id = ic.index_id
            WHERE ic.object_id = c.object_id AND ic.column_id = c.column_id
              AND (i.is_primary_key = 1 OR i.is_unique = 1)) THEN 1 ELSE 0 END AS chave
       , CASE WHEN ty.is_user_defined = 1 THEN ty.name END AS tipo_usuario
FROM sys.columns c
JOIN sys.types ty ON ty.user_type_id = c.user_type_id      -- tipo declarado (pode ser tipo de usuário)
JOIN sys.types st ON st.user_type_id = c.system_type_id    -- tipo base do SQL Server (datetime, varchar...)
ORDER BY c.object_id, c.column_id
"""

SQL_TAMANHOS = """
SELECT p.object_id, SUM(a.total_pages) * 8 / 1024.0 AS total_mb
FROM sys.partitions p JOIN sys.allocation_units a ON a.container_id = p.partition_id
GROUP BY p.object_id
"""

SQL_FKS = """
SELECT fk.object_id, fk.name, fk.parent_object_id,
       SCHEMA_NAME(ro.schema_id) AS ref_esquema, ro.name AS ref_tabela,
       pc.name AS coluna, rc.name AS ref_coluna
FROM sys.foreign_keys fk
JOIN sys.foreign_key_columns fkc ON fkc.constraint_object_id = fk.object_id
JOIN sys.columns pc ON pc.object_id = fkc.parent_object_id AND pc.column_id = fkc.parent_column_id
LEFT JOIN sys.objects ro ON ro.object_id = fk.referenced_object_id
LEFT JOIN sys.columns rc ON rc.object_id = fkc.referenced_object_id AND rc.column_id = fkc.referenced_column_id
ORDER BY fk.object_id, fkc.constraint_column_id
"""



def _caminhos(banco: str | None) -> tuple[str, Path, Path, Path, Path]:
    """(banco, dir, schema, meta, log). O padrão lê as constantes do módulo na hora da chamada."""
    banco = bancos.nome_valido(banco)
    if banco == bancos.PADRAO:
        return banco, DIR_CATALOGO, ARQ_SCHEMA, ARQ_META, DIR_LOG
    c = bancos.caminhos(banco)
    return banco, c.dir, c.schema, c.meta, c.log


def _tipo_legivel(tipo: str, max_length: int, precision: int, scale: int) -> str:
    t = tipo.lower()
    if t in ("varchar", "char", "varbinary", "binary"):
        return f"{t}({'max' if max_length == -1 else max_length})"
    if t in ("nvarchar", "nchar"):
        return f"{t}({'max' if max_length == -1 else max_length // 2})"
    if t in ("decimal", "numeric"):
        return f"{t}({precision},{scale})"
    return t


def _hash_colunas(colunas: list[dict]) -> str:
    base = "|".join(f"{c['nome']}:{c['tipo']}:{int(c['nulavel'])}" for c in colunas)
    return hashlib.sha1(base.encode("utf-8")).hexdigest()[:12]


def _descricoes_emprestadas() -> dict[str, str]:
    """Descrição mais comum por NOME de coluna no dicionário do banco padrão.

    Banco sem dicionário próprio pega emprestada a descrição de colunas de mesmo nome do
    banco padrão (útil quando um banco é cópia tratada do outro).
    """
    if not ARQ_SCHEMA.exists():
        return {}
    contagem: dict[str, Counter] = defaultdict(Counter)
    for t in json.loads(ARQ_SCHEMA.read_text(encoding="utf-8")).values():
        for c in t["colunas"]:
            if c.get("descricao") and c.get("origem_descricao", "DDIC") == "DDIC":
                contagem[c["nome"].upper()][c["descricao"]] += 1
    return {nome: cnt.most_common(1)[0][0] for nome, cnt in contagem.items()}


def ler_schema_do_banco(banco: str | None = None) -> dict[str, dict]:
    """Lê objetos, colunas, tamanhos, chaves estrangeiras e dicionário; devolve {qualificado: entrada}."""
    banco = bancos.nome_valido(banco)
    sql_dicionario = bancos.BANCOS[banco]["dicionario"]
    tem_ddic = bool(sql_dicionario)
    cn = db.conectar(banco)
    try:
        sel = lambda sql: db.executar_select(sql, top=None, conexao=cn, banco=banco).linhas  # noqa: E731
        objetos = sel(SQL_OBJETOS)
        colunas = sel(SQL_COLUNAS)
        tamanhos = {oid: float(mb or 0) for oid, mb in sel(SQL_TAMANHOS)}
        fks_brutas = sel(SQL_FKS)
        ddic = sel(sql_dicionario) if tem_ddic else []
        # HAS_PERMS_BY_NAME não enxerga dependências em outros bancos,
        # então o acesso às views é testado de verdade com SELECT TOP 0.
        acesso_real: dict[int, tuple[bool, str | None]] = {}
        for esquema, nome, tipo, object_id, _l, _p in objetos:
            if tipo != "view":
                continue
            try:
                db.executar_select(f"SELECT TOP 0 * FROM [{esquema}].[{nome}]", top=None, conexao=cn, banco=banco)
                acesso_real[object_id] = (True, None)
            except RuntimeError as exc:
                motivo = str(exc).split("SQL:")[0]
                motivo = motivo[motivo.rfind("[SQL Server]") + 12:].strip()[:160] if "[SQL Server]" in motivo else motivo[:160]
                acesso_real[object_id] = (False, motivo)
    finally:
        cn.close()

    descricoes: dict[tuple[str, str], str] = {}
    for tabela, coluna, descricao in ddic:
        if tabela and coluna:
            descricoes[(tabela.strip().upper(), coluna.strip().upper())] = (descricao or "").strip()
    emprestadas = {} if tem_ddic else _descricoes_emprestadas()

    cols_por_obj: dict[int, list[dict]] = {}
    for object_id, _cid, coluna, tipo, max_len, prec, scale, nulavel, chave, tipo_usuario in colunas:
        cols_por_obj.setdefault(object_id, []).append({
            "nome": coluna,
            "tipo": _tipo_legivel(tipo, max_len, prec, scale),
            "tipo_base": tipo.lower(),
            "nulavel": bool(nulavel),
            "chave": bool(chave),
            "descricao": None,
            "origem_descricao": None,
            "rotulo": legivel(coluna),
            "tipo_rm": tipo_usuario,
        })

    fks_por_obj: dict[int, dict[int, dict]] = defaultdict(dict)
    for fk_id, fk_nome, pai, ref_esq, ref_tab, col, ref_col in fks_brutas:
        fk = fks_por_obj[pai].setdefault(fk_id, {
            "nome": fk_nome,
            "ref_tabela": f"{ref_esq}.{ref_tab}" if ref_tab else None,  # None = tabela invisível ao login
            "colunas": [], "ref_colunas": [],
        })
        fk["colunas"].append(col)
        fk["ref_colunas"].append(ref_col)

    schema: dict[str, dict] = {}
    for esquema, nome, tipo, object_id, linhas, pode_select in objetos:
        cols = cols_por_obj.get(object_id, [])
        for c in cols:
            d = descricoes.get((nome.upper(), c["nome"].upper()))
            if d:
                c["descricao"], c["origem_descricao"] = d, "DDIC"
            elif c["nome"].upper() in emprestadas:
                c["descricao"], c["origem_descricao"] = emprestadas[c["nome"].upper()], "dicionário do banco padrão (coluna de mesmo nome)"
        qualificado = f"{esquema}.{nome}"
        ok_real, motivo = acesso_real.get(object_id, (bool(pode_select), None))
        schema[qualificado] = {
            "esquema": esquema,
            "nome": nome,
            "tipo": tipo,
            "pode_select": bool(pode_select) and ok_real,
            "acesso_negado_motivo": motivo,
            "linhas_aprox": int(linhas) if linhas is not None else None,
            "tamanho_mb": round(tamanhos.get(object_id, 0.0), 2),
            "colunas": cols,
            "fks": list(fks_por_obj.get(object_id, {}).values()),
            "hash": _hash_colunas(cols),
            "prefixo": _prefixo(nome),
            "modulo": bancos.modulo(banco, nome),
        }
    return schema


def _prefixo(nome: str) -> str | None:
    partes = nome.split("_")
    return "_".join(partes[:3]) + "_" if len(partes) >= 4 and partes[0] in ("P", "H") else None


def _escrever_atomico(arq: Path, texto: str) -> None:
    tmp = arq.with_suffix(arq.suffix + ".tmp")
    tmp.write_text(texto, encoding="utf-8")
    tmp.replace(arq)


def carregar_schema_salvo(banco: str | None = None) -> dict[str, dict]:
    _, _, arq_schema, _, _ = _caminhos(banco)
    if arq_schema.exists():
        return json.loads(arq_schema.read_text(encoding="utf-8"))
    return {}


def carregar_meta(banco: str | None = None) -> dict:
    _, _, _, arq_meta, _ = _caminhos(banco)
    return json.loads(arq_meta.read_text(encoding="utf-8")) if arq_meta.exists() else {}


def comparar(antigo: dict[str, dict], novo: dict[str, dict]) -> dict[str, list[str]]:
    adicionadas = sorted(k for k in novo if k not in antigo)
    removidas = sorted(k for k in antigo if k not in novo)
    alteradas = sorted(k for k in novo if k in antigo and antigo[k]["hash"] != novo[k]["hash"])
    return {"adicionadas": adicionadas, "alteradas": alteradas, "removidas": removidas}


CAMPOS_VIVOS = ("linhas_aprox", "pode_select", "acesso_negado_motivo", "tamanho_mb", "fks", "modulo")


def mesclar_incremental(antigo: dict[str, dict], novo: dict[str, dict], diff: dict[str, list[str]]) -> dict[str, dict]:
    """Mantém as entradas antigas e só substitui as novas/alteradas; metadados vivos sempre atualizam."""
    resultado = {k: v for k, v in antigo.items() if k not in diff["removidas"]}
    for k in diff["adicionadas"] + diff["alteradas"]:
        resultado[k] = novo[k]
    # linhas, tamanho, permissão e FKs mudam sem alterar o schema; atualizamos sem contar como "alterada"
    for k, v in resultado.items():
        if k in novo:
            for campo in CAMPOS_VIVOS:
                if campo in novo[k]:
                    v[campo] = novo[k][campo]
            meta_nova = {c["nome"]: c for c in novo[k]["colunas"]}
            for c in v["colunas"]:
                if c["nome"] in meta_nova:
                    for campo in ("chave", "descricao", "origem_descricao", "rotulo", "tipo", "tipo_base", "tipo_rm"):
                        if campo in meta_nova[c["nome"]]:
                            c[campo] = meta_nova[c["nome"]][campo]
    return dict(sorted(resultado.items()))


def gerar_meta(schema: dict[str, dict], modo: str, diff: dict[str, list[str]], banco: str | None = None) -> dict:
    banco = bancos.nome_valido(banco)
    colunas = [c for t in schema.values() for c in t["colunas"]]
    cs = db.connection_string(banco)
    return {
        "servidor": cs.split("SERVER=")[1].split(";")[0],
        "banco": cs.split("DATABASE=")[1].split(";")[0],
        "ultima_varredura": datetime.now().isoformat(timespec="seconds"),
        "modo": modo,
        "versao_extrator": VERSAO_EXTRATOR,
        "tabelas": sum(1 for t in schema.values() if t["tipo"] == "tabela"),
        "views": sum(1 for t in schema.values() if t["tipo"] == "view"),
        "colunas": len(colunas),
        "colunas_com_descricao": sum(1 for c in colunas if c["descricao"]),
        "tabelas_com_select": sum(1 for t in schema.values() if t.get("pode_select")),
        "tamanho_total_mb": round(sum(t.get("tamanho_mb") or 0 for t in schema.values()), 1),
        "chaves_estrangeiras": sum(len(t.get("fks") or []) for t in schema.values()),
        "ultimo_diff": {k: len(v) for k, v in diff.items()},
    }


def escrever_log(modo: str, diff: dict[str, list[str]], dir_log: Path | None = None) -> Path:
    dir_log = dir_log or DIR_LOG
    dir_log.mkdir(parents=True, exist_ok=True)
    arq = dir_log / f"{datetime.now():%Y-%m-%d_%H%M%S}.txt"
    linhas = [
        f"modo: {modo}",
        f"{len(diff['adicionadas'])} adicionadas, {len(diff['alteradas'])} alteradas, {len(diff['removidas'])} removidas",
    ]
    for chave in ("adicionadas", "alteradas", "removidas"):
        linhas += [f"  [{chave}] {k}" for k in diff[chave]]
    arq.write_text("\n".join(linhas) + "\n", encoding="utf-8")
    return arq


def executar(incremental: bool = False, banco: str | None = None) -> dict:
    banco, dir_cat, arq_schema, arq_meta, dir_log = _caminhos(banco)
    novo = ler_schema_do_banco(banco)
    if not novo:
        raise RuntimeError("Varredura retornou 0 objetos; catálogo atual preservado. Verifique permissão e banco.")
    antigo = carregar_schema_salvo(banco)
    diff = comparar(antigo, novo)
    if incremental and antigo:
        schema = mesclar_incremental(antigo, novo, diff)
        modo = "incremental"
    else:
        schema = dict(sorted(novo.items()))
        modo = "completo"
    dir_cat.mkdir(parents=True, exist_ok=True)
    _escrever_atomico(arq_schema, json.dumps(schema, ensure_ascii=False, indent=1))
    meta = gerar_meta(schema, modo, diff, banco)
    _escrever_atomico(arq_meta, json.dumps(meta, ensure_ascii=False, indent=2))
    log = escrever_log(modo, diff, dir_log)
    try:
        log_txt = log.relative_to(RAIZ)
    except ValueError:
        log_txt = log
    print(
        f"[{banco} · {modo}] tabelas={meta['tabelas']} views={meta['views']} colunas={meta['colunas']} "
        f"com_descricao={meta['colunas_com_descricao']} tamanho={meta['tamanho_total_mb']} MB "
        f"fks={meta['chaves_estrangeiras']} | {len(diff['adicionadas'])} adicionadas, "
        f"{len(diff['alteradas'])} alteradas, {len(diff['removidas'])} removidas | log: {log_txt}"
    )
    return meta


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Extrai o catálogo de schema de um banco SQL Server (só metadados).")
    p.add_argument("--incremental", action="store_true", help="só reprocessa tabelas novas/alteradas")
    p.add_argument("--banco", default=bancos.PADRAO, help=f"um de: {', '.join(bancos.BANCOS)}")
    args = p.parse_args(argv)
    executar(incremental=args.incremental, banco=args.banco)
    return 0


if __name__ == "__main__":
    sys.exit(main())
