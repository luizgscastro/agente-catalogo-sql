"""Inferência de junções entre tabelas do catálogo.

O banco não tem chaves estrangeiras. As junções são propostas por:
  (a) mesmo nome de coluna em duas tabelas            -> confiança alta se tipos iguais e um lado é chave, senão média
  (b) colunas do mesmo conceito (conceitos.json)       -> confiança média se tipos compatíveis, senão baixa
Colunas genéricas (ID, NOME, STATUS, DATA...) nunca geram junção.

Estrutura de data/catalogo/juncoes.json:
  grupos: um por chave de junção (conceito ou nome de coluna) com os membros
  pares_validados: junções testadas no banco com INNER JOIN TOP 100 (--validar N)

Uso:
    python -m catalogo.juncoes              # gera grupos
    python -m catalogo.juncoes --validar 10 # testa 10 pares de maior valor no banco
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import date
from itertools import combinations

from catalogo import conceitos as mod_conceitos
from catalogo import bancos, db, dominio, extrair

ARQ_JUNCOES = extrair.DIR_CATALOGO / "juncoes.json"
MAX_MEMBROS_PARES = 40  # grupos maiores (comuns em bancos de ERP) guardam só os membros, sem a lista de pares


def arquivo(banco: str | None = None):
    return ARQ_JUNCOES if bancos.nome_valido(banco) == bancos.PADRAO else bancos.caminhos(banco).juncoes

FAMILIA = {
    "varchar": "texto", "nvarchar": "texto", "char": "texto", "nchar": "texto", "text": "texto",
    "int": "numero", "bigint": "numero", "smallint": "numero", "tinyint": "numero",
    "decimal": "numero", "numeric": "numero", "float": "numero", "real": "numero", "money": "numero",
    "datetime": "data", "date": "data", "datetime2": "data", "smalldatetime": "data",
    "bit": "bool",
}


def _familia(tipo_base: str) -> str:
    return FAMILIA.get(tipo_base, tipo_base)


def _confianca(a: dict, b: dict, origem: str) -> str:
    mesma_familia = _familia(a["tipo_base"]) == _familia(b["tipo_base"])
    if not mesma_familia:
        return "baixa"
    if origem == "mesmo_nome":
        return "alta" if (a["chave"] or b["chave"]) and a["tipo"] == b["tipo"] else "media"
    return "media"


def gerar_grupos(schema: dict[str, dict], conceitos: dict[str, dict]) -> list[dict]:
    genericas = set(mod_conceitos.GENERICAS_NAO_JUNTAR)
    # índice coluna qualificada -> metadados
    meta: dict[str, dict] = {}
    por_nome: dict[str, list[str]] = defaultdict(list)
    for qual, t in schema.items():
        if not t["pode_select"]:
            continue
        for c in t["colunas"]:
            chave = f"{qual}.{c['nome']}"
            meta[chave] = {**c, "tabela": qual, "linhas": t["linhas_aprox"]}
            if c["nome"].upper() not in genericas:
                por_nome[c["nome"].upper()].append(chave)

    grupos: list[dict] = []
    cobertas: set[str] = set()

    # (b) grupos por conceito: reúnem sinônimos (ex.: PEDIDO = NUMPEDIDO = ORDERID)
    for nome_conceito, c in conceitos.items():
        membros = [m["coluna"] for m in c["colunas"] if m["acessivel"] and m["coluna"] in meta]
        if len({meta[m]["tabela"] for m in membros}) < 2:
            continue
        grupos.append(_grupo(f"conceito:{nome_conceito}", membros, meta, origem="conceito",
                             regra=c.get("observacao"), condicionais={m["coluna"]: m["match"] for m in c["colunas"] if m["match"].startswith("condicional")}))
        cobertas.update(membros)

    # (a) grupos por nome idêntico que não estejam já em conceito
    for nome, membros in sorted(por_nome.items()):
        restantes = [m for m in membros if m not in cobertas]
        if len({meta[m]["tabela"] for m in restantes}) < 2:
            continue
        grupos.append(_grupo(f"coluna:{nome}", restantes, meta, origem="mesmo_nome", regra=None, condicionais={}))
    return grupos


def _grupo(chave: str, membros: list[str], meta: dict, origem: str, regra, condicionais: dict) -> dict:
    tabelas = sorted({meta[m]["tabela"] for m in membros})
    pares = []
    for a, b in ([] if len(membros) > MAX_MEMBROS_PARES else combinations(sorted(membros), 2)):
        if meta[a]["tabela"] == meta[b]["tabela"]:
            continue
        ma, mb = meta[a], meta[b]
        orig = "mesmo_nome" if ma["nome"].upper() == mb["nome"].upper() else origem
        pares.append({"de": a, "para": b, "confianca": _confianca(ma, mb, orig),
                      "cast_necessario": _familia(ma["tipo_base"]) != _familia(mb["tipo_base"])})
    return {
        "chave": chave,
        "origem": origem,
        "regra": regra,
        "condicionais": condicionais,
        "tabelas": tabelas,
        "membros": [{"coluna": m, "tipo": meta[m]["tipo"], "chave_unica": meta[m]["chave"], "linhas_tabela": meta[m]["linhas"]} for m in sorted(membros)],
        "pares": pares,
        "revisado_por": None,
        "revisado_em": None,
    }


def validar_pares(grupos: list[dict], n: int, banco: str | None = None) -> list[dict]:
    """Executa INNER JOIN TOP 100 nos n pares de maior confiança e registra o resultado."""
    candidatos = [(g["chave"], p) for g in grupos for p in g["pares"] if not p["cast_necessario"]]
    ordem = {"alta": 0, "media": 1, "baixa": 2}
    candidatos.sort(key=lambda x: ordem[x[1]["confianca"]])
    # prioriza chaves de negócio conhecidas
    prioridade = tuple(f"conceito:{c}" for c in dominio.CHAVES_JUNCAO)
    candidatos.sort(key=lambda x: 0 if x[0] in prioridade else 1)
    # diversifica: no máximo um par por tabela de origem e por grupo, para não testar
    # só a primeira tabela em ordem alfabética
    escolhidos: list[tuple[str, dict]] = []
    vistos: set[tuple[str, str]] = set()
    for chave, p in candidatos:
        marca = (chave, p["de"].rsplit(".", 1)[0])
        if marca in vistos:
            continue
        vistos.add(marca)
        escolhidos.append((chave, p))
        if len(escolhidos) >= n:
            break
    if not escolhidos:
        raise ValueError("Nenhum par de junção elegível para validar (sem candidatos sem CAST).")
    resultados: list[dict] = []
    cn = db.conectar(banco)
    try:
        for chave, p in escolhidos:
            ta, ca = p["de"].rsplit(".", 1)
            tb, cb = p["para"].rsplit(".", 1)
            cond = ""
            if chave == "conceito:ordem_de_servico":
                cond = f" WHERE a.[{ca}] LIKE '3.%'"
            sql = f"SELECT TOP 100 a.[{ca}] AS chave FROM {ta} a INNER JOIN {tb} b ON b.[{cb}] = a.[{ca}]{cond}"
            try:
                r = db.executar_select(sql, top=None, conexao=cn, banco=banco)
                resultados.append({"grupo": chave, "de": p["de"], "para": p["para"], "linhas": len(r.linhas), "tempo_s": r.tempo_s, "ok": len(r.linhas) > 0, "erro": None})
            except (RuntimeError, db.ComandoNaoPermitido) as exc:
                resultados.append({"grupo": chave, "de": p["de"], "para": p["para"], "linhas": 0, "tempo_s": None, "ok": False, "erro": str(exc).split("SQL:")[0][-200:]})
    finally:
        cn.close()
    return resultados


def executar(validar: int = 0, banco: str | None = None) -> dict:
    arq = arquivo(banco)
    arq_conceitos = mod_conceitos.arquivo(banco)
    schema = extrair.carregar_schema_salvo(banco)
    if not arq_conceitos.exists():
        raise SystemExit("conceitos.json não encontrado; rode `python -m catalogo.conceitos` antes.")
    conceitos = json.loads(arq_conceitos.read_text(encoding="utf-8"))["conceitos"]
    grupos = gerar_grupos(schema, conceitos)
    anterior = json.loads(arq.read_text(encoding="utf-8")) if arq.exists() else {}
    # preserva revisões humanas por chave de grupo
    revisados = {g["chave"]: g for g in anterior.get("grupos", []) if g.get("revisado_por")}
    grupos = [revisados.get(g["chave"], g) for g in grupos]
    validacoes = anterior.get("pares_validados", [])
    if validar:
        validacoes = validar_pares(grupos, validar, banco)
    saida = {
        "gerado_em": date.today().isoformat(),
        "metodo": "mesmo nome de coluna + sinônimos de conceitos.json; confiança alta/média/baixa; sem FKs no banco",
        "grupos": grupos,
        "pares_validados": validacoes,
    }
    arq.write_text(json.dumps(saida, ensure_ascii=False, indent=1), encoding="utf-8")
    n_pares = sum(len(g["pares"]) for g in grupos)
    print(f"juncoes.json: {len(grupos)} grupos, {n_pares} pares; validados: {sum(1 for v in validacoes if v['ok'])}/{len(validacoes)}")
    for v in validacoes:
        print(f"  {'ok ' if v['ok'] else 'X  '} {v['de']} = {v['para']} -> {v['linhas']} linhas {v['tempo_s']}s {v['erro'] or ''}")
    return saida


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--validar", type=int, default=0, help="testa N pares no banco com INNER JOIN TOP 100")
    p.add_argument("--banco", default=None, help="nome do banco (padrão: o banco padrão)")
    a = p.parse_args(argv)
    executar(validar=a.validar, banco=a.banco)
    return 0


if __name__ == "__main__":
    sys.exit(main())
