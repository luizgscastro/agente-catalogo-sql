"""Entende o pedido a partir de exemplos: texto livre ou linhas coladas do Excel.

Duas entradas possíveis no campo "O que você precisa?":

1. **Linhas coladas** (separadas por TAB, como vêm do Excel), por exemplo:
       1.07001.01.002	Usinagem Mecanica Pesada
       1.07001.02.001	Preparação
   O módulo descobre em qual tabela e em quais colunas esses valores aparecem JUNTOS,
   e propõe a tabela de saída (cabeçalhos, exemplo e filtro com os valores colados).

2. **Texto livre**, por exemplo "cliente, pedido e produto do pedido PED-001234": reconhece termos
   de negócio e nomes reais de coluna (viram cabeçalhos) e valores com formato conhecido
   (viram exemplos).

Estratégia de busca (somente leitura, SELECT TOP 1):
- o formato do valor indica o conceito (regras em config/dominio.json, chave padroes_valor), e só as
  colunas desse conceito são testadas: rápido;
- sem formato reconhecido, faz busca ampla com orçamento de tempo, pulando tabelas de
  sistema (P_SYS_*) e colunas varchar(max);
- os demais valores da linha são procurados só nas tabelas onde a âncora apareceu, na
  MESMA linha (WHERE ancora = v1 AND coluna = v2).
"""

from __future__ import annotations

import re
import time
from collections import defaultdict
from dataclasses import dataclass, field

from catalogo import db, dominio, montador
from catalogo.juncoes import _familia

ORCAMENTO_BUSCA_AMPLA_S = 25.0

# formato do valor -> (conceitos, regex de nome de coluna): vem de config/dominio.json
PADROES_VALOR = dominio.PADROES_VALOR
RE_TOKEN = re.compile(r"[^\s,;]+")


@dataclass
class Achado:
    tabela: str
    colunas: dict[int, str]                      # índice da coluna colada -> coluna física
    linhas_batidas: int                          # quantas linhas coladas apareceram inteiras
    linhas_tabela: int
    ancora: int
    detalhes: list[str] = field(default_factory=list)


def formato(valor: str) -> tuple[str, list[str], str | None] | None:
    v = valor.strip()
    for nome, rx, conceitos, nome_col in PADROES_VALOR:
        if rx.match(v):
            return nome, conceitos, nome_col
    return None


def _lit(valor: str) -> str:
    return "'" + valor.replace("'", "''") + "'"


def _igual(cat, q: str, col: str, valor: str) -> str:
    """Igualdade que ignora acento e maiúsculas em texto ('Preparação' = 'Preparacao')."""
    meta = cat.coluna(q, col)
    c = montador._q(col)
    if meta and _familia(meta["tipo_base"]) == "texto":
        return f"{c} COLLATE Latin1_General_CI_AI = {_lit(valor)} COLLATE Latin1_General_CI_AI"
    return f"{c} = {_lit(valor)}"


class _Busca:
    def __init__(self, banco: str | None = None) -> None:
        self.banco = banco
        self.cat = montador.carregar_catalogo(banco)
        self.cn = db.conectar(self.cat.banco)
        self.consultas = 0
        self.inicio = time.perf_counter()

    def fechar(self) -> None:
        self.cn.close()

    def _sel(self, sql: str) -> list:
        self.consultas += 1
        try:
            return db.executar_select(sql, top=None, conexao=self.cn, banco=self.cat.banco).linhas
        except (RuntimeError, db.ComandoNaoPermitido):
            return []

    def existe(self, q: str, col: str, valor: str, extra: str = "") -> bool:
        t = montador._q(q.split(".", 1)[1])
        return bool(self._sel(f"SELECT TOP 1 1 AS x FROM dbo.{t} WHERE {_igual(self.cat, q, col, valor)}{extra}"))

    def mestre(self, q: str, col: str) -> bool:
        """Tabela de cadastro: cada valor da âncora aparece uma vez só."""
        t = montador._q(q.split(".", 1)[1])
        r = self._sel(f"SELECT COUNT(*) AS n, COUNT(DISTINCT {montador._q(col)}) AS d FROM dbo.{t}")
        return bool(r) and r[0][0] > 0 and r[0][0] == r[0][1]

    def colunas_texto(self, q: str) -> list[str]:
        return [c["nome"] for c in self.cat.tabelas[q]["colunas"]
                if _familia(c["tipo_base"]) == "texto" and not c["tipo"].endswith("(max)")]

    def candidatas_ancora(self, valor: str) -> tuple[list[tuple[str, str]], str]:
        """Colunas onde o valor-âncora pode estar, e o modo usado (formato ou busca ampla)."""
        fmt = formato(valor)
        if fmt:
            nome, conceitos, rx_nome = fmt
            cands = {(q, col) for c in conceitos for q, col, _ in self.cat.conceito_cols.get(c, [])}
            if rx_nome:
                rx = re.compile(rx_nome, re.IGNORECASE)
                cands |= {(q, col) for (q, col), m in self.cat.colmeta.items()
                          if rx.search(col) and _familia(m["tipo_base"]) == "texto"}
            return sorted(cands, key=lambda x: self.cat.linhas(x[0])), f"formato de {nome}"
        cands = [(q, col) for q in self.cat.tabelas if not q.startswith("dbo.P_SYS_") for col in self.colunas_texto(q)]
        return sorted(cands, key=lambda x: self.cat.linhas(x[0])), "busca ampla"


def ler_linhas(texto: str) -> list[list[str]]:
    linhas = []
    for bruta in (texto or "").splitlines():
        if "\t" in bruta:
            cel = [c.strip() for c in bruta.split("\t")]
        elif ";" in bruta:
            cel = [c.strip() for c in bruta.split(";")]
        else:
            continue
        if any(cel):
            linhas.append(cel)
    return linhas


def _parece_cabecalho(linha: list[str], cat) -> bool:
    nomes = {c.upper() for (_, c) in cat.colmeta}
    termos = set(cat.termo_conceito)
    return all(c and not formato(c) and (c.upper() in nomes or montador.normalizar(c) in termos) for c in linha)


def localizar_linhas(linhas: list[list[str]], max_linhas: int = 50, banco: str | None = None) -> dict:
    """Descobre tabela e colunas onde as linhas coladas aparecem juntas."""
    busca = _Busca(banco)
    avisos: list[str] = []
    try:
        cabecalhos_colados = None
        if linhas and _parece_cabecalho(linhas[0], busca.cat):
            cabecalhos_colados, linhas = linhas[0], linhas[1:]
        linhas = [l for l in linhas if any(l)][:max_linhas]
        if not linhas:
            return {"ok": False, "avisos": ["Cole ao menos uma linha de valores (separados por TAB, como no Excel)."]}
        n_col = max(len(l) for l in linhas)
        linhas = [l + [""] * (n_col - len(l)) for l in linhas]

        # âncora: coluna com formato reconhecido; senão a que tem mais dígitos
        ancora = next((j for j in range(n_col) if formato(linhas[0][j])), None)
        if ancora is None:
            ancora = max(range(n_col), key=lambda j: sum(ch.isdigit() for ch in linhas[0][j]))
        v_ancora = linhas[0][ancora]
        cands, modo = busca.candidatas_ancora(v_ancora)

        achados: list[Achado] = []
        for q, col in cands:
            if modo == "busca ampla" and time.perf_counter() - busca.inicio > ORCAMENTO_BUSCA_AMPLA_S:
                avisos.append(f"Busca ampla interrompida após {ORCAMENTO_BUSCA_AMPLA_S:.0f}s: resultado parcial.")
                break
            if not busca.existe(q, col, v_ancora):
                continue
            mapa = {ancora: col}
            detalhes = [f"{col} = {v_ancora}"]
            for j in range(n_col):
                if j == ancora or not linhas[0][j]:
                    continue
                for x in busca.colunas_texto(q) + [c["nome"] for c in busca.cat.tabelas[q]["colunas"] if _familia(c["tipo_base"]) == "numero"]:
                    if x in mapa.values():
                        continue
                    extra = f" AND {_igual(busca.cat, q, col, v_ancora)}"
                    if busca.existe(q, x, linhas[0][j], extra):
                        mapa[j] = x
                        detalhes.append(f"{x} = {linhas[0][j]}")
                        break
            # quantas linhas coladas existem inteiras nessa tabela (até 20 conferidas)
            batidas = 0
            for l in linhas[:20]:
                conds = " AND ".join(_igual(busca.cat, q, c, l[j]) for j, c in mapa.items() if l[j])
                if conds and busca._sel(f"SELECT TOP 1 1 AS x FROM dbo.{montador._q(q.split('.', 1)[1])} WHERE {conds}"):
                    batidas += 1
            achados.append(Achado(q, mapa, batidas, busca.cat.linhas(q), ancora, detalhes))

        mestres = {a.tabela for a in achados if busca.mestre(a.tabela, a.colunas[a.ancora])}
        achados.sort(key=lambda a: (-len(a.colunas), -a.linhas_batidas, a.tabela not in mestres, a.linhas_tabela))
        conferidas = min(len(linhas), 20)
        resultado = {
            "ok": bool(achados),
            "modo": modo,
            "consultas": busca.consultas,
            "segundos": round(time.perf_counter() - busca.inicio, 1),
            "n_colunas": n_col,
            "n_linhas": len(linhas),
            "linhas_conferidas": conferidas,
            "cabecalhos_colados": cabecalhos_colados,
            "linhas": linhas,
            "achados": [{
                "tabela": a.tabela, "linhas_tabela": a.linhas_tabela,
                "colunas": {str(j): c for j, c in sorted(a.colunas.items())},
                "linhas_batidas": a.linhas_batidas, "detalhes": a.detalhes, "mestre": a.tabela in mestres,
                "ancora": _ancora({"linhas": linhas}, {"colunas": {str(j): c for j, c in a.colunas.items()}}),
                "completo": len(a.colunas) == sum(1 for j in range(n_col) if linhas[0][j]),
            } for a in achados[:8]],
            "avisos": avisos,
        }
        if not achados:
            resultado["avisos"].append(f"Não encontrei '{v_ancora}' no banco ({modo}). Confira o valor ou cole outra linha.")
        return resultado
    finally:
        busca.fechar()


def proposta_de(resultado: dict, indice_achado: int = 0) -> dict:
    """Transforma um achado em proposta para a grade: cabeçalhos, exemplo, escolhas e filtro."""
    a = resultado["achados"][indice_achado]
    linhas, cab_colados = resultado["linhas"], resultado.get("cabecalhos_colados")
    colunas, escolhas, exemplos, filtro = [], {}, {}, {}
    for j_txt, col in a["colunas"].items():
        j = int(j_txt)
        cab = (cab_colados[j] if cab_colados and j < len(cab_colados) and cab_colados[j] else col).upper()
        colunas.append(cab)
        escolhas[cab] = f"{a['tabela']}.{col}"
        exemplos[cab] = linhas[0][j]
    ancora_col = next(c for jt, c in a["colunas"].items() if jt == str(_ancora(resultado, a)))
    cab_ancora = next(cab for cab, q in escolhas.items() if q.endswith("." + ancora_col))
    valores = [l[_ancora(resultado, a)] for l in linhas if l[_ancora(resultado, a)]]
    if len(valores) > 1:
        filtro = {cab_ancora: valores}
    return {"cabecalhos": colunas, "escolhas": escolhas, "exemplos": exemplos, "filtro_valores": filtro}


def _ancora(resultado: dict, achado: dict) -> int:
    linhas = resultado["linhas"]
    for jt in achado["colunas"]:
        if formato(linhas[0][int(jt)]):
            return int(jt)
    return int(min(achado["colunas"], key=int))


def interpretar_texto(texto: str, banco: str | None = None) -> dict:
    """Texto livre: termos de negócio e colunas reais viram cabeçalhos; valores com formato, exemplos."""
    cat = montador.carregar_catalogo(banco)
    norm = " " + montador.normalizar(texto) + " "
    usados: list[tuple[int, str, str | None]] = []  # (posição, cabeçalho, conceito)
    termos = sorted(cat.termo_conceito.items(), key=lambda kv: -len(kv[0]))
    ocupado = [False] * len(norm)
    for termo, conceito in termos:
        for m in re.finditer(rf"(?<= ){re.escape(termo)}(?= )", norm):
            if any(ocupado[m.start():m.end()]):
                continue
            ocupado[m.start():m.end()] = [True] * (m.end() - m.start())
            usados.append((m.start(), termo, conceito))
    nomes_reais = {c.upper(): c for (_, c) in cat.colmeta}
    for m in re.finditer(r"[A-Z][A-Z0-9_]{3,}", texto or ""):
        if m.group(0).upper() in nomes_reais and m.group(0).upper() not in {t for _, t, _ in usados}:
            usados.append((10_000 + m.start(), nomes_reais[m.group(0).upper()], None))
    usados.sort()
    cabecalhos, conceitos_vistos = [], set()
    for _, cab, conceito in usados:
        if conceito and conceito in conceitos_vistos:
            continue
        conceitos_vistos.add(conceito)
        if cab.upper() not in cabecalhos:
            cabecalhos.append(cab.upper())

    exemplos = {}
    for m in RE_TOKEN.finditer(texto or ""):
        valor = m.group(0).strip(".:()[]")
        fmt = formato(valor)
        if not fmt:
            continue
        alvo = next((cab for _, cab, conc in usados if conc in fmt[1]), None)
        if alvo is None:
            alvo = (montador.TERMOS.get(fmt[1][0]) or [fmt[0]])[0]
            if alvo not in cabecalhos:
                cabecalhos.insert(0, alvo)
        exemplos.setdefault(alvo.upper(), valor)
    return {"cabecalhos": cabecalhos, "exemplos": exemplos, "escolhas": {}, "filtro_valores": {}}


def amostra(coluna: str, tabela: str | None = None, n: int = 5, banco: str | None = None) -> dict:
    """Valores reais de uma coluna (para a pessoa ver se é o que quer). Dados pessoais não aparecem."""
    from catalogo import validar
    cat = montador.carregar_catalogo(banco)
    if tabela is None:
        donas = [q for (q, c) in cat.colmeta if c.upper() == coluna.upper()]
        if not donas:
            raise ValueError(f"Coluna '{coluna}' não existe no catálogo.")
        tabela = max(donas, key=cat.linhas)
        coluna = next(c for (q, c) in cat.colmeta if q == tabela and c.upper() == coluna.upper())
    if cat.coluna(tabela, coluna) is None:
        raise ValueError(f"{tabela}.{coluna} não existe ou não é acessível.")
    if not cat.tabelas.get(tabela, {}).get("pode_select", True):
        return {"tabela": tabela, "coluna": coluna, "valores": [], "aviso": "seu login não tem leitura nesta tabela"}
    if coluna.upper() in validar._colunas_sensiveis(cat.banco):
        return {"tabela": tabela, "coluna": coluna, "valores": [], "aviso": "dado pessoal: sem amostra (LGPD)"}
    c = montador._q(coluna)
    sql = (f"SELECT DISTINCT TOP {n} {c} AS v FROM dbo.{montador._q(tabela.split('.', 1)[1])} "
           f"WHERE {c} IS NOT NULL AND LTRIM(RTRIM(CAST({c} AS varchar(400)))) <> ''")
    try:
        r = db.executar_select(sql, top=n, banco=cat.banco)
    except RuntimeError as exc:
        return {"tabela": tabela, "coluna": coluna, "valores": [], "aviso": str(exc).split("\nSQL:")[0][:160]}
    valores = [str(l[0]).replace(" 00:00:00", "")[:60] for l in r.linhas]
    return {"tabela": tabela, "coluna": coluna, "valores": valores, "aviso": None if valores else "coluna vazia"}


def interpretar(texto: str, banco: str | None = None) -> dict:
    """Ponto de entrada: decide entre linhas coladas e texto livre."""
    linhas = ler_linhas(texto)
    if linhas:
        res = localizar_linhas(linhas, banco=banco)
        res["tipo"] = "linhas"
        res["proposta"] = proposta_de(res) if res.get("achados") else None
        return res
    prop = interpretar_texto(texto, banco)
    avisos = [] if prop["cabecalhos"] else ["Não reconheci termos no texto. Digite os cabeçalhos na tabela ou cole linhas de exemplo."]
    return {"tipo": "texto", "ok": bool(prop["cabecalhos"]), "proposta": prop, "avisos": avisos}
