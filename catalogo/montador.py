"""Montador de consultas a partir dos cabeçalhos que o usuário quer receber.

É o motor da plataforma local: a pessoa digita as colunas da "planilha" que deseja
(ex.: CLIENTE, PEDIDO, PRODUTO) e, opcionalmente, um exemplo real em cada uma. O
montador usa só o catálogo local (schema.json + conceitos.json), sem IA e sem tocar no
banco, para:

1. resolver cada cabeçalho em colunas candidatas, com pontuação e motivo;
2. escolher a tabela base que cobre mais cabeçalhos e juntar outras tabelas pelas
   chaves de negócio compartilhadas (config/dominio.json, chaves_juncao);
3. montar o SELECT da prévia (filtrado pelo exemplo) e o SELECT final para o SSMS.

A execução da prévia fica a cargo de catalogo.validar, que passa pelo filtro
somente leitura de catalogo.db.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime

from catalogo import acesso, bancos, dominio, extrair
from catalogo.juncoes import _familia

ARQ_CONCEITOS = extrair.DIR_CATALOGO / "conceitos.json"

# Termos, colunas preferidas e chaves de negócio vêm de config/dominio.json.
TERMOS = dominio.TERMOS
PREFERIDAS = dominio.PREFERIDAS

# Abreviações comuns nos nomes físicos das colunas.
ABREVIACOES: dict[str, list[str]] = {
    "DESCRICAO": ["DSC", "DESC"],
    "CODIGO": ["COD"],
    "QUANTIDADE": ["QTD", "QTDE", "QNT"],
    "NUMERO": ["NUM", "NR"],
}

CHAVES_JUNCAO = dominio.CHAVES_JUNCAO
PRIORIDADE_FILTRO = dominio.PRIORIDADE_FILTRO
MAX_TABELAS = 4
TABELAS_EXCLUIDAS = {"dbo.dtproperties"}
NOMES_GENERICOS = {"DESCRICAO", "NOME", "STATUS", "DATA", "VALOR", "QUANTIDADE", "TIPO", "OBS", "OBSERVACAO",
                   "HISTORICO", "CODIGO", "ID", "SITUACAO", "TOTAL"}
ALIASES = "abcd"


def normalizar(texto: str | None) -> str:
    s = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode().upper()
    return re.sub(r"[^A-Z0-9]+", " ", s).strip()


@dataclass
class Candidato:
    tabela: str
    coluna: str
    score: int
    motivo: str
    tipo: str
    descricao: str | None
    conceito: str | None = None
    condicional: bool = False
    rotulo: str | None = None

    @property
    def chave(self) -> tuple[str, str]:
        return (self.tabela, self.coluna)


@dataclass
class Plano:
    descricao: str
    colunas: list[dict]
    tabelas: list[dict]
    avisos: list[str]
    sql_previa: str
    sql_final: str
    esperados: list[dict]
    filtro: dict | None
    catalogo: dict = field(default_factory=dict)


class Catalogo:
    """Índices do catálogo carregados uma vez por processo (recarrega se os arquivos mudarem)."""

    def __init__(self, banco: str | None = None) -> None:
        self.banco = bancos.nome_valido(banco)
        arq_conceitos = _arq_conceitos(self.banco)
        # acesso do login atual (configurador) sobreposto em memória; schema.json não muda
        self.schema = acesso.aplicar(extrair.carregar_schema_salvo(self.banco), self.banco)
        if not self.schema:
            raise FileNotFoundError(f"Catálogo do {self.banco} vazio ou ausente; rode `python -m catalogo.extrair --banco {self.banco}`.")
        if not arq_conceitos.exists():
            raise FileNotFoundError(f"conceitos.json do {self.banco} ausente; rode `python -m catalogo.conceitos --banco {self.banco}`.")
        self.conceitos = json.loads(arq_conceitos.read_text(encoding="utf-8"))["conceitos"]
        self.meta = extrair.carregar_meta(self.banco)
        # Tabelas consultáveis: sem views sem permissão de SELECT.
        self.tabelas = {q: t for q, t in self.schema.items()
                        if t["pode_select"] and t["tipo"] == "tabela" and q not in TABELAS_EXCLUIDAS}
        self.colmeta: dict[tuple[str, str], dict] = {
            (q, c["nome"]): c for q, t in self.tabelas.items() for c in t["colunas"]
        }
        # conceito -> [(tabela, coluna, match)]
        self.conceito_cols: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
        for nome, c in self.conceitos.items():
            for m in c["colunas"]:
                q, col = m["coluna"].rsplit(".", 1)
                if q in self.tabelas:
                    self.conceito_cols[nome].append((q, col, m["match"]))
        # termo normalizado -> conceito
        self.termo_conceito: dict[str, str] = {}
        for nome, termos in TERMOS.items():
            for t in termos:
                self.termo_conceito[normalizar(t)] = nome
        for nome in self.conceitos:
            self.termo_conceito.setdefault(normalizar(nome.replace("_", " ")), nome)
        # chaves estrangeiras declaradas entre tabelas acessíveis
        self.fks: dict[tuple[str, str], list[dict]] = defaultdict(list)
        for q, t in self.tabelas.items():
            for fk in t.get("fks") or []:
                ref = fk.get("ref_tabela")
                if ref and ref in self.tabelas and ref != q:
                    self.fks[(q, ref)].append({"nome": fk["nome"], "de": fk["colunas"], "para": fk["ref_colunas"]})
                    self.fks[(ref, q)].append({"nome": fk["nome"], "de": fk["ref_colunas"], "para": fk["colunas"]})

    def linhas(self, q: str) -> int:
        return self.tabelas.get(q, {}).get("linhas_aprox") or 0

    def coluna(self, q: str, col: str) -> dict | None:
        return self.colmeta.get((q, col))


_CACHE: dict = {}


def _arq_conceitos(banco: str):
    return ARQ_CONCEITOS if banco == bancos.PADRAO else bancos.caminhos(banco).conceitos


def carregar_catalogo(banco: str | None = None) -> Catalogo:
    banco = bancos.nome_valido(banco)
    if banco == bancos.PADRAO:
        arqs = [extrair.ARQ_SCHEMA, ARQ_CONCEITOS, extrair.ARQ_META]
    else:
        c = bancos.caminhos(banco)
        arqs = [c.schema, c.conceitos, c.meta]
    arqs.append(acesso.arquivo(banco))
    marca = tuple(a.stat().st_mtime if a.exists() else 0 for a in arqs)
    if _CACHE.get(("marca", banco)) != marca:
        _CACHE[("cat", banco)] = Catalogo(banco)
        _CACHE[("marca", banco)] = marca
    return _CACHE[("cat", banco)]


def _penalidade(q: str, cat: "Catalogo | None" = None) -> int:
    """Desconta cópias históricas, tabelas vazias e módulos pouco prováveis (config/bancos.json)."""
    p = -25 if dominio.SUFIXO_HISTORICO.search(q) else 0
    nome = q.split(".", 1)[-1].upper()
    if re.search(r"LOG|HIST|TEMP|BKP|BACKUP|_OLD$", nome):  # log, histórico e temporária não são a fonte do relatório
        p -= 15
    if cat is not None:
        t = cat.tabelas.get(q, {})
        if t.get("linhas_aprox") == 0:
            p -= 30
        mod = t.get("modulo")
        if mod:
            p += bancos.relevancia(cat.banco, mod["prefixo"])
    return p


def resolver_cabecalho(cat: Catalogo, cabecalho: str) -> list[Candidato]:
    """Candidatos para um cabeçalho, do mais provável para o menos provável."""
    hn = normalizar(cabecalho)
    if not hn:
        return []
    hk, hc = hn.replace(" ", "_"), hn.replace(" ", "")
    melhores: dict[tuple[str, str], Candidato] = {}

    def add(q: str, col: str, score: int, motivo: str, conceito: str | None = None, condicional: bool = False):
        meta = cat.coluna(q, col)
        if meta is None:
            return
        score += _penalidade(q, cat)
        atual = melhores.get((q, col))
        if atual is None or score > atual.score:
            melhores[(q, col)] = Candidato(q, col, score, motivo, meta["tipo"], meta["descricao"], conceito, condicional,
                                           meta.get("rotulo"))

    # 1) nome de coluna igual, contido, ou descrição do dicionário de dados
    palavras = [p for p in hn.split() if len(p) >= 4]
    palavras_rot = [p for p in hn.split() if len(p) >= 3 and p not in ("DE", "DA", "DO", "DOS", "DAS")]
    for (q, col), c in cat.colmeta.items():
        cn = normalizar(col).replace(" ", "")
        if col.upper() == hk or cn == hc:
            if col.upper() in NOMES_GENERICOS:  # DESCRICAO, NOME, STATUS... existem em dezenas de tabelas
                add(q, col, 70, "nome da coluna igual ao cabeçalho (nome genérico)")
            else:
                add(q, col, 100, "nome da coluna igual ao cabeçalho")
        elif len(hc) >= 3 and hc in cn:
            add(q, col, 55, "nome da coluna contém o cabeçalho")
        elif palavras_rot and c.get("rotulo") and _cobre(palavras_rot, normalizar(c["rotulo"]).split()):
            add(q, col, 50, f"rótulo legível: {c['rotulo']}")
        elif c["descricao"] and len(hn) >= 4 and hn in normalizar(c["descricao"]):
            add(q, col, 45, "descrição do dicionário de dados cita o termo")
        elif palavras and any(p == cn for p in palavras):
            add(q, col, 35, "uma palavra do cabeçalho é o nome da coluna")
        elif any(cn.startswith(ab) for p in hn.split() for ab in ABREVIACOES.get(p, [])):
            add(q, col, 50, "abreviação do cabeçalho no nome da coluna (ex.: DSC = descrição)")

    # 2) conceito de negócio (sinônimos do conceitos.json)
    conceito = cat.termo_conceito.get(hn)
    if conceito:
        sinonimos = [s.upper() for s in cat.conceitos[conceito]["sinonimos"]]
        preferidas = PREFERIDAS.get(conceito, [])
        for q, col, match in cat.conceito_cols[conceito]:
            up = col.upper()
            if up in preferidas:
                base = 90 - preferidas.index(up) * 2
            elif up in sinonimos:
                base = 80 - sinonimos.index(up) * 2
            elif match.startswith("condicional"):
                base = 70
            else:
                base = 60
            add(q, col, base, f"conceito '{conceito}'", conceito, match.startswith("condicional"))

    # conceito também para candidatos achados por nome
    for cand in melhores.values():
        if cand.conceito is None:
            for nome in CHAVES_JUNCAO + list(cat.conceitos):
                if any(q == cand.tabela and col == cand.coluna for q, col, _ in cat.conceito_cols.get(nome, [])):
                    cand.conceito = nome
                    break
    return sorted(melhores.values(), key=lambda c: (-c.score, c.tabela, c.coluna))


def _cobre(palavras: list[str], alvo: list[str]) -> bool:
    """Todas as palavras do cabeçalho aparecem no rótulo (aceita prefixo: PREV ~ PREVISTA)."""
    return bool(alvo) and all(any(a == p or a.startswith(p) for a in alvo) for p in palavras)


def _chave_de(cat: Catalogo, q: str, conceito: str) -> tuple[str, bool] | None:
    """Melhor coluna da tabela q para o conceito de junção (sinônimo antes de condicional)."""
    sinonimos = [s.upper() for s in cat.conceitos.get(conceito, {}).get("sinonimos", [])]
    opcoes = [(col, m.startswith("condicional")) for tq, col, m in cat.conceito_cols.get(conceito, []) if tq == q]
    if not opcoes:
        return None
    opcoes.sort(key=lambda x: (x[1], sinonimos.index(x[0].upper()) if x[0].upper() in sinonimos else 99))
    return opcoes[0]


def chaves_juncao(cat: Catalogo, a: str, b: str) -> list[dict]:
    """Chaves para ligar a (já no plano) a b. Chave estrangeira declarada vem primeiro;
    sem ela, chaves de negócio (config/dominio.json) + CODCOLIGADA quando as duas têm."""
    fks = cat.fks.get((a, b))
    if fks:
        fk = fks[0]
        return [{"conceito": f"chave estrangeira {fk['nome']}", "de": de, "para": para, "condicional": False, "fk": True}
                for de, para in zip(fk["de"], fk["para"])]
    chaves = []
    for conceito in CHAVES_JUNCAO:
        ka, kb = _chave_de(cat, a, conceito), _chave_de(cat, b, conceito)
        if not ka or not kb:
            continue
        ta, tb = cat.coluna(a, ka[0]), cat.coluna(b, kb[0])
        if _familia(ta["tipo_base"]) != _familia(tb["tipo_base"]):
            continue
        chaves.append({"conceito": conceito, "de": ka[0], "para": kb[0], "condicional": ka[1] or kb[1]})
    if chaves and cat.coluna(a, "CODCOLIGADA") and cat.coluna(b, "CODCOLIGADA"):
        chaves.append({"conceito": "coligada", "de": "CODCOLIGADA", "para": "CODCOLIGADA", "condicional": False})
    return chaves


def _q(nome: str) -> str:
    return "[" + nome.replace("]", "]]") + "]"


def _literal(valor: str, tipo_base: str) -> str:
    if _familia(tipo_base) == "numero" and re.fullmatch(r"-?\d+(\.\d+)?", valor.strip()):
        return valor.strip()
    return "'" + valor.replace("'", "''") + "'"


class _Sonda:
    """Confere no banco se um valor de exemplo existe numa coluna (SELECT TOP 1, somente leitura)."""

    def __init__(self, ativa: bool, banco: str | None = None) -> None:
        self.ativa, self.cn, self.cache, self.consultas, self.banco = ativa, None, {}, 0, banco

    def existe(self, cat: "Catalogo", q: str, col: str, valor: str) -> bool | None:
        if not self.ativa:
            return None
        chave = (q, col, valor)
        if chave in self.cache:
            return self.cache[chave]
        from catalogo import db
        if self.cn is None:
            self.cn = db.conectar(self.banco)
        meta = cat.coluna(q, col)
        sql = f"SELECT TOP 1 1 AS x FROM dbo.{_q(q.split('.', 1)[1])} WHERE {_q(col)} = {_literal(valor, meta['tipo_base'])}"
        try:
            r = db.executar_select(sql, top=1, conexao=self.cn, banco=self.banco)
            self.cache[chave] = bool(r.linhas)
        except (RuntimeError, db.ComandoNaoPermitido):
            self.cache[chave] = None
        self.consultas += 1
        return self.cache[chave]

    def fechar(self) -> None:
        if self.cn is not None:
            self.cn.close()


def planejar(descricao: str, cabecalhos: list[str], exemplos: dict[str, str] | None = None,
             escolhas: dict[str, str] | None = None, manter_filtro: bool = False,
             sondar: bool = True, filtro_valores: dict[str, list[str]] | None = None,
             banco: str | None = None) -> Plano:
    banco = bancos.nome_valido(banco)
    sonda = _Sonda(sondar and bool(exemplos and any(v and v.strip() for v in exemplos.values())), banco)
    try:
        return _planejar(descricao, cabecalhos, exemplos, escolhas, manter_filtro, sonda, filtro_valores or {}, banco)
    finally:
        sonda.fechar()


def _planejar(descricao, cabecalhos, exemplos, escolhas, manter_filtro, sonda, filtro_valores, banco) -> Plano:
    """Monta o plano completo (mapeamento, junções, SQL da prévia e SQL final)."""
    cat = carregar_catalogo(banco)
    exemplos = {k: v for k, v in (exemplos or {}).items() if v and v.strip()}
    escolhas = escolhas or {}
    cabecalhos = [h.strip() for h in cabecalhos if h and h.strip()]
    if not cabecalhos:
        raise ValueError("Informe ao menos um cabeçalho de coluna.")
    if len({h.upper() for h in cabecalhos}) != len(cabecalhos):
        raise ValueError("Há cabeçalhos repetidos; cada coluna precisa de um nome diferente.")

    candidatos: dict[str, list[Candidato]] = {}
    for h in cabecalhos:
        lista = resolver_cabecalho(cat, h)
        if h in escolhas:
            q, col = escolhas[h].rsplit(".", 1)
            meta = cat.coluna(q, col)
            if meta is None:
                raise ValueError(f"Coluna escolhida para '{h}' não existe ou não é acessível: {escolhas[h]}")
            forcado = next((c for c in lista if c.chave == (q, col)), None) or Candidato(
                q, col, 100, "definida pelo seu exemplo ou escolha", meta["tipo"], meta["descricao"])
            forcado.score, forcado.motivo = max(forcado.score, 100), "definida pelo seu exemplo ou escolha"
            candidatos[h] = [forcado]
        else:
            candidatos[h] = lista

    cobertura: dict[str, dict[str, Candidato]] = defaultdict(dict)
    for h, lista in candidatos.items():
        # só conta como "cobre" o candidato próximo do melhor daquele cabeçalho: uma
        # correspondência fraca (ex.: descrição que cita o termo) não pode puxar a tabela base
        melhor = max((c.score for c in lista), default=0)
        corte = min(melhor, max(50, melhor - 25))
        for c in lista:
            if c.score < corte:
                continue
            atual = cobertura[c.tabela].get(h)
            if atual is None or c.score > atual.score:
                cobertura[c.tabela][h] = c

    # exemplos encontrados no banco por tabela (só nas tabelas mais promissoras)
    presentes: dict[str, int] = defaultdict(int)
    if sonda.ativa:
        promissoras = sorted(cobertura, key=lambda q: (-len(cobertura[q]), -sum(c.score for c in cobertura[q].values())))[:12]
        for q in promissoras:
            for h, c in cobertura[q].items():
                if h in exemplos and sonda.existe(cat, q, c.coluna, exemplos[h]):
                    presentes[q] += 1

    def peso(q: str) -> tuple:
        cov = cobertura[q]
        return (presentes[q], len(cov), sum(c.score for c in cov.values()), _penalidade(q, cat), cat.linhas(q))

    forcadas = {candidatos[h][0].tabela for h in escolhas if h in candidatos}
    opcoes_base = [q for q in cobertura if not forcadas or q in forcadas]
    avisos: list[str] = []
    if not opcoes_base:
        return _plano_vazio(descricao, cabecalhos, candidatos, cat)

    base = max(opcoes_base, key=peso)
    plano_tabelas = [{"tabela": base, "alias": "a", "papel": "base", "chaves": [], "linhas": cat.linhas(base),
                      "exemplo_no_banco": presentes[base] if sonda.ativa else None}]
    if sonda.ativa and presentes[base] == 0:
        avisos.append("O exemplo informado não foi encontrado na tabela escolhida. Confira o valor ou escolha outras colunas.")
    atribuido: dict[str, tuple[Candidato, str]] = {h: (c, "a") for h, c in cobertura[base].items()}
    restantes = [h for h in cabecalhos if h not in atribuido and candidatos[h]]

    while restantes and len(plano_tabelas) < MAX_TABELAS:
        melhor = None
        for q, cov in cobertura.items():
            if any(t["tabela"] == q for t in plano_tabelas):
                continue
            hs = [h for h in restantes if h in cov]
            if not hs:
                continue
            for t in plano_tabelas:
                ch = chaves_juncao(cat, t["tabela"], q)
                if not ch:
                    continue
                k = (presentes[q], len(hs), len(ch), sum(cov[h].score for h in hs), _penalidade(q, cat))
                if melhor is None or k > melhor[0]:
                    melhor = (k, q, hs, ch, t["alias"])
        if melhor is None:
            break
        _, q, hs, ch, ancora = melhor
        alias = ALIASES[len(plano_tabelas)]
        plano_tabelas.append({"tabela": q, "alias": alias, "papel": "junção", "ancora": ancora,
                              "chaves": ch, "linhas": cat.linhas(q),
                              "exemplo_no_banco": presentes[q] if sonda.ativa else None})
        for h in hs:
            atribuido[h] = (cobertura[q][h], alias)
        restantes = [h for h in restantes if h not in hs]
        avisos.append(
            f"{q.split('.')[-1]} entra por {' + '.join(c['conceito'].replace('_', ' ') for c in ch)}. "
            "Sem chave única no banco: confira na prévia se as linhas não se repetem além do esperado."
        )

    # mapeamento por cabeçalho (na ordem pedida)
    colunas_saida = []
    for h in cabecalhos:
        alternativas = [asdict(c) for c in candidatos[h][:8]]
        if h in atribuido:
            c, alias = atribuido[h]
            conf = "alta" if c.score >= 80 else "média" if c.score >= 50 else "baixa"
            colunas_saida.append({"cabecalho": h, "status": "ok", "confianca": conf, "alias": alias,
                                  "escolhida": asdict(c), "alternativas": alternativas})
        elif candidatos[h]:
            colunas_saida.append({"cabecalho": h, "status": "sem_juncao", "confianca": None, "alias": None,
                                  "escolhida": None, "alternativas": alternativas})
            avisos.append(f"'{h}' existe no banco, mas não achei como ligar a tabela dela às demais. Escolha outra coluna ou remova.")
        else:
            colunas_saida.append({"cabecalho": h, "status": "nao_encontrado", "confianca": None, "alias": None,
                                  "escolhida": None, "alternativas": []})
            avisos.append(f"Não encontrei '{h}' no catálogo. Use a busca para escolher a coluna certa ou descreva melhor.")

    # filtro do exemplo e condições obrigatórias
    filtro = None
    for conceito in PRIORIDADE_FILTRO:
        for h in cabecalhos:
            if h in exemplos and h in atribuido and atribuido[h][0].conceito == conceito:
                filtro = {"cabecalho": h, "valor": exemplos[h]}
                break
        if filtro:
            break
    if filtro is None:
        for h in cabecalhos:
            if h in exemplos and h in atribuido:
                filtro = {"cabecalho": h, "valor": exemplos[h]}
                break

    # lista colada (ex.: 6 centros de custo) vira filtro IN e tem prioridade sobre o exemplo único
    for h, valores in filtro_valores.items():
        valores = [str(v).strip() for v in valores if str(v).strip()][:200]
        if h in atribuido and valores:
            filtro = {"cabecalho": h, "valor": valores[0], "valores": valores}
            break

    condicoes_fixas = []
    for h, (c, alias) in atribuido.items():
        if c.condicional and c.conceito == "ordem_de_servico":
            condicoes_fixas.append(f"{alias}.{_q(c.coluna)} LIKE '3.%'")

    sql_previa = _montar_sql(descricao, cabecalhos, atribuido, plano_tabelas, condicoes_fixas, filtro, cat, filtro_ativo=True, meta=cat.meta)
    sql_final = _montar_sql(descricao, cabecalhos, atribuido, plano_tabelas, condicoes_fixas, filtro, cat, filtro_ativo=manter_filtro, meta=cat.meta)
    esperados = [{"coluna": h, "valor": exemplos[h]} for h in cabecalhos if h in exemplos and h in atribuido]
    if not exemplos:
        avisos.append("Sem exemplo real: a prévia mostra as primeiras linhas, mas não dá para conferir se é a informação certa.")

    return Plano(descricao=descricao, colunas=colunas_saida, tabelas=plano_tabelas, avisos=avisos,
                 sql_previa=sql_previa, sql_final=sql_final, esperados=esperados, filtro=filtro,
                 catalogo={"banco": cat.banco, "varredura": cat.meta.get("ultima_varredura"), "tabelas": cat.meta.get("tabelas"),
                           "sondagens_no_banco": sonda.consultas})


def _montar_sql(descricao, cabecalhos, atribuido, plano_tabelas, condicoes_fixas, filtro, cat, filtro_ativo, meta) -> str:
    if not atribuido:
        return "-- NAO_ENCONTRADO: nenhum cabeçalho foi resolvido"
    linhas = [
        f"-- Montado pela plataforma local em {datetime.now():%Y-%m-%d %H:%M} | banco {cat.banco} | catálogo varrido em {meta.get('ultima_varredura', '?')}",
        "-- Pedido: " + " ".join((descricao or "(sem descrição)").split())[:200],
        "SELECT DISTINCT",
    ]
    itens = [f"       {atribuido[h][1]}.{_q(atribuido[h][0].coluna)} AS {_q(h)}" for h in cabecalhos if h in atribuido]
    linhas.append(",\n".join(itens))
    base = plano_tabelas[0]
    linhas.append(f"FROM {_q(cat.banco)}.dbo.{_q(base['tabela'].split('.', 1)[1])} AS {base['alias']}")
    for t in plano_tabelas[1:]:
        conds = " AND ".join(_cond_juncao(cat, t, c, plano_tabelas) for c in t["chaves"])
        linhas.append(f"LEFT JOIN {_q(cat.banco)}.dbo.{_q(t['tabela'].split('.', 1)[1])} AS {t['alias']} ON {conds}")
    where = list(condicoes_fixas)
    linha_filtro = None
    if filtro:
        c, alias = atribuido[filtro["cabecalho"]]
        meta_col = cat.coluna(c.tabela, c.coluna)
        if filtro.get("valores"):
            lista = ", ".join(_literal(v, meta_col["tipo_base"]) for v in filtro["valores"])
            linha_filtro = f"{alias}.{_q(c.coluna)} IN ({lista})"
        else:
            linha_filtro = f"{alias}.{_q(c.coluna)} = {_literal(filtro['valor'], meta_col['tipo_base'])}"
        if filtro_ativo:
            where.append(linha_filtro)
    if where:
        linhas.append("WHERE " + "\n  AND ".join(where))
    if linha_filtro and not filtro_ativo:
        prefixo = "--   AND " if where else "-- WHERE "
        linhas.append(f"{prefixo}{linha_filtro}   -- filtro do exemplo: descomente para filtrar")
    if not filtro_ativo:
        total = sum(t.get("linhas") or 0 for t in plano_tabelas)
        linhas.insert(2, f"-- Atenção: sem filtro, percorre as tabelas inteiras (~{total:,} linhas antes das junções)".replace(",", "."))
    n = min(3, len(itens))
    linhas.append("ORDER BY " + ", ".join(str(i) for i in range(1, n + 1)) + ";")
    return "\n".join(linhas)


def _cond_juncao(cat, t: dict, c: dict, plano_tabelas: list[dict]) -> str:
    """Condição de junção. Texto recebe COLLATE DATABASE_DEFAULT: tabelas de origens diferentes
    usam collations diferentes (SQL_Latin1_General_CP1_CI_AI x Latin1_General_CI_AS)."""
    ancora = next(x for x in plano_tabelas if x["alias"] == t["ancora"])
    esq, dir_ = f"{t['alias']}.{_q(c['para'])}", f"{t['ancora']}.{_q(c['de'])}"
    meta = cat.coluna(ancora["tabela"], c["de"])
    if meta and _familia(meta["tipo_base"]) == "texto":
        return f"{esq} COLLATE DATABASE_DEFAULT = {dir_} COLLATE DATABASE_DEFAULT"
    return f"{esq} = {dir_}"


def _plano_vazio(descricao, cabecalhos, candidatos, cat) -> Plano:
    cols = [{"cabecalho": h, "status": "nao_encontrado", "confianca": None, "alias": None, "escolhida": None,
             "alternativas": [asdict(c) for c in candidatos.get(h, [])[:8]]} for h in cabecalhos]
    return Plano(descricao=descricao, colunas=cols, tabelas=[], esperados=[], filtro=None,
                 avisos=["Nenhum cabeçalho foi encontrado no catálogo. Tente nomes de negócio (config/dominio.json) ou use a busca."],
                 sql_previa="-- NAO_ENCONTRADO", sql_final="-- NAO_ENCONTRADO",
                 catalogo={"banco": cat.banco, "varredura": cat.meta.get("ultima_varredura"), "tabelas": cat.meta.get("tabelas")})


def buscar(termo: str, limite: int = 25, banco: str | None = None) -> list[dict]:
    """Busca livre de colunas por nome, rótulo ou descrição (para cabeçalhos não encontrados)."""
    cat = carregar_catalogo(banco)
    lista = resolver_cabecalho(cat, termo)
    if not lista:
        tn = normalizar(termo)
        for (q, col), c in cat.colmeta.items():
            alvo = normalizar(col) + " " + normalizar(c["descricao"]) + " " + normalizar(q)
            if tn and all(p in alvo for p in tn.split()):
                lista.append(Candidato(q, col, 30, "busca livre", c["tipo"], c["descricao"]))
    return [asdict(c) | {"linhas_tabela": cat.linhas(c.tabela)} for c in lista[:limite]]


def sugestoes() -> list[str]:
    """Cabeçalhos sugeridos na tela (um termo principal por conceito)."""
    return [termos[0] for termos in TERMOS.values() if termos]


# ---------------------------------------------------------------------------
# Índice de colunas reais para a lista suspensa e para as "mais utilizadas"
# ---------------------------------------------------------------------------

DIR_BIBLIOTECA = extrair.RAIZ / "data" / "biblioteca"
COLUNAS_TECNICAS = {
    "ID", "RECCREATEDBY", "RECCREATEDON", "RECMODIFIEDBY", "RECMODIFIEDON", "CODCOLIGADA",
    "CODFILIAL", "INDICE", "CHAVE", "IDLAN", "NSEQITMMOV",
}


def _usos_biblioteca(banco: str | None = None) -> dict[str, int]:
    """Quantas vezes cada coluna física foi usada em relatórios salvos daquele banco (aprende com o uso)."""
    banco = bancos.nome_valido(banco)
    usos: dict[str, int] = defaultdict(int)
    if not DIR_BIBLIOTECA.exists():
        return usos
    for arq in DIR_BIBLIOTECA.glob("*.json"):
        try:
            reg = json.loads(arq.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if bancos.nome_valido(reg.get("banco")) != banco:
            continue
        for qual in reg.get("colunas_usadas") or []:
            usos[str(qual).rsplit(".", 1)[-1].upper()] += 1
    return usos


def _relevancia_tabela(cat: Catalogo, q: str) -> int:
    t = cat.tabelas.get(q, {})
    if not t.get("linhas_aprox"):
        return -100
    mod = t.get("modulo")
    return bancos.relevancia(cat.banco, mod["prefixo"]) if mod else 0


def indice_colunas(banco: str | None = None) -> dict:
    """Colunas reais (nome único) + termos de negócio, ranqueados por utilidade.

    Popularidade = usos em relatórios salvos x10 + em quantas tabelas COM DADOS a coluna
    aparece (limitado a 20) + bônus se for chave de negócio + bônus se tiver descrição.
    Tabelas vazias e módulos pouco prováveis (educacional, biblioteca, portal) não contam.
    """
    cat = carregar_catalogo(banco)
    usos = _usos_biblioteca(cat.banco)
    chaves_negocio = {col.upper() for conceito in CHAVES_JUNCAO for _, col, _ in cat.conceito_cols.get(conceito, [])}
    conceito_de: dict[str, str] = {}
    for nome, lista in cat.conceito_cols.items():
        for _, col, _ in lista:
            conceito_de.setdefault(col.upper(), nome)

    por_nome: dict[str, dict] = {}
    for (q, col), meta in cat.colmeta.items():
        up = col.upper()
        item = por_nome.setdefault(up, {"nome": col, "tabelas": [], "descricao": None, "rotulo": meta.get("rotulo"),
                                        "conceito": conceito_de.get(up)})
        item["tabelas"].append(q)
        if not item["descricao"] and meta["descricao"]:
            item["descricao"] = meta["descricao"]

    colunas = []
    for up, item in por_nome.items():
        tabs = sorted(item["tabelas"], key=lambda q: (-(_relevancia_tabela(cat, q) >= 0), -cat.linhas(q)))
        uteis = [q for q in tabs if _relevancia_tabela(cat, q) >= 0]
        pop = usos.get(up, 0) * 10 + min(len(uteis), 20) + (8 if up in chaves_negocio else 0) + (2 if item["descricao"] else 0)
        if up in COLUNAS_TECNICAS or not uteis:
            pop = 0
        colunas.append({
            "nome": item["nome"], "rotulo": item["rotulo"], "n_tabelas": len(tabs),
            "tabelas": [q.split(".", 1)[1] for q in tabs[:4]], "tabela_principal": tabs[0] if tabs else None,
            "descricao": item["descricao"], "conceito": item["conceito"], "usos": usos.get(up, 0),
            "popularidade": pop, "tecnica": up in COLUNAS_TECNICAS,
        })
    colunas.sort(key=lambda c: (-c["popularidade"], c["nome"]))

    termos = []
    for conceito, lista in TERMOS.items():
        cols = sorted({col for _, col, _ in cat.conceito_cols.get(conceito, [])})
        if not cols:
            continue
        for t in lista[:3]:
            termos.append({"termo": t, "conceito": conceito, "colunas": cols[:5]})

    mais_utilizadas = [c["nome"] for c in colunas if not c["tecnica"] and c["popularidade"] > 0][:18]
    return {"banco": cat.banco, "colunas": colunas, "termos": termos, "mais_utilizadas": mais_utilizadas,
            "total_colunas": len(colunas), "varredura": cat.meta.get("ultima_varredura")}


# ---------------------------------------------------------------------------
# Explorador de tabelas e inventário de pesos
# ---------------------------------------------------------------------------

def _resumo_tabela(cat: Catalogo, q: str, t: dict) -> dict:
    mod = t.get("modulo")
    return {
        "tabela": q, "nome": t["nome"], "tipo": t["tipo"],
        "linhas": t.get("linhas_aprox") or 0, "tamanho_mb": t.get("tamanho_mb") or 0.0,
        "n_colunas": len(t["colunas"]), "pode_select": bool(t.get("pode_select")),
        "modulo": f"{mod['rotulo']} ({mod['prefixo']})" if mod else None,
        "assunto": mod["assunto"] if mod else None,
        "fks": len(t.get("fks") or []),
    }


def listar_tabelas(banco: str | None = None, termo: str = "", ordem: str = "relevancia", limite: int = 400) -> dict:
    """Tabelas do banco para o explorador. O termo procura no nome da tabela, no nome e no
    rótulo das colunas e na descrição do dicionário (ex.: 'data prevista', 'apontamento')."""
    cat = carregar_catalogo(banco)
    tn = normalizar(termo)
    palavras = [p for p in tn.split() if len(p) >= 2]
    itens = []
    for q, t in cat.schema.items():
        if q in TABELAS_EXCLUIDAS:
            continue
        acertos = []
        if palavras:
            nome_t = normalizar(t["nome"]).replace(" ", "")
            mod = t.get("modulo") or {}
            texto_t = nome_t + " " + normalizar(mod.get("rotulo", "")) + " " + normalizar(mod.get("assunto", ""))
            tabela_bate = all(p.replace(" ", "") in texto_t for p in palavras)
            for c in t["colunas"]:
                alvo = " ".join([normalizar(c["nome"]), normalizar(c.get("rotulo")), normalizar(c.get("descricao"))])
                if all(p in alvo for p in palavras):
                    acertos.append(c["nome"])
            if not tabela_bate and not acertos:
                continue
        r = _resumo_tabela(cat, q, t)
        r["colunas_que_batem"] = acertos[:8]
        r["relevancia"] = _relevancia_tabela(cat, q) + (len(acertos) * 2 if acertos else 0)
        itens.append(r)
    if ordem == "tamanho":
        itens.sort(key=lambda r: -r["tamanho_mb"])
    elif ordem == "linhas":
        itens.sort(key=lambda r: -r["linhas"])
    elif ordem == "nome":
        itens.sort(key=lambda r: r["nome"])
    else:
        itens.sort(key=lambda r: (not r["pode_select"], -r["relevancia"], -r["linhas"]))
    return {"banco": cat.banco, "total": len(itens), "tabelas": itens[:limite],
            "varredura": cat.meta.get("ultima_varredura")}


def detalhe_tabela(tabela: str, banco: str | None = None) -> dict:
    """Colunas de uma tabela com rótulo legível, descrição, chave e ligações declaradas."""
    cat = carregar_catalogo(banco)
    if "." not in tabela:
        tabela = f"dbo.{tabela}"
    t = cat.schema.get(tabela)
    if t is None:
        raise ValueError(f"Tabela {tabela} não existe no catálogo do {cat.banco}.")
    from catalogo import validar
    try:
        sens = validar._colunas_sensiveis(cat.banco)
    except FileNotFoundError:
        sens = set()
    fk_por_col: dict[str, str] = {}
    for fk in t.get("fks") or []:
        destino = fk.get("ref_tabela") or "tabela que seu login não enxerga"
        for c in fk["colunas"]:
            fk_por_col.setdefault(c, destino.split(".", 1)[-1])
    colunas = [{
        "nome": c["nome"], "rotulo": c.get("rotulo"), "tipo": c["tipo"], "chave": c["chave"],
        "descricao": c.get("descricao"), "origem_descricao": c.get("origem_descricao"),
        "liga_com": fk_por_col.get(c["nome"]), "sensivel": c["nome"].upper() in sens,
        "tecnica": c["nome"].upper() in COLUNAS_TECNICAS,
    } for c in t["colunas"]]
    return {"banco": cat.banco, **_resumo_tabela(cat, tabela, t), "colunas": colunas,
            "acesso_negado_motivo": t.get("acesso_negado_motivo")}


def inventario(banco: str | None = None) -> list[dict]:
    """Todas as tabelas e views do banco com linhas e tamanho (peso), da maior para a menor."""
    cat = carregar_catalogo(banco)
    itens = [_resumo_tabela(cat, q, t) | {"banco": cat.banco} for q, t in cat.schema.items()]
    itens.sort(key=lambda r: -r["tamanho_mb"])
    return itens
