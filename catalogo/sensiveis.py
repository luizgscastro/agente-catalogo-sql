"""Marcação de tabelas e colunas com dados pessoais (LGPD).

Gera data/catalogo/sensiveis.json por heurística de nome. A lista é uma proposta:
a revisão humana é registrada no próprio arquivo (campos revisado_por / revisado_em)
e entradas revisadas não são sobrescritas em execuções seguintes.

Uso: python -m catalogo.sensiveis
"""

from __future__ import annotations

import json
import re
import sys
from datetime import date
from pathlib import Path

from catalogo import bancos, extrair

ARQ_SENSIVEIS = extrair.DIR_CATALOGO / "sensiveis.json"


def arquivo(banco: str | None = None):
    """sensiveis.json do banco (o padrão usa a constante do módulo, que os testes podem trocar)."""
    return ARQ_SENSIVEIS if bancos.nome_valido(banco) == bancos.PADRAO else bancos.caminhos(banco).sensiveis

# padrão de nome de coluna -> (categoria, orientação de minimização)
# Os padrões usam limites de palavra/underscore para evitar falsos positivos
# (ex.: IDADE em QUANTIDADE, RACA em DURACAO, PIS em colunas fiscais).
_B = r"(?:^|_)"   # início de token
_E = r"(?:$|_)"   # fim de token
PADROES_COLUNA: list[tuple[str, str, str]] = [
    (rf"{_B}CPF{_E}", "identificador pessoal", "nunca exibir; usar matrícula/ID interno"),
    (rf"{_B}(RG|PASSAPORTE|CNH|CTPS|NUMPIS|PISPASEP|PIS_PASEP|TITULOELEITOR){_E}", "identificador pessoal", "nunca exibir; usar ID interno"),
    (rf"NOME_?(PESSOA|FUNC|FUNCIONARIO|COLAB|COLABORADOR|EMPREG|EMPREGADO|AGENTE|MEDICO|GERENTE)|{_B}APELIDO{_E}", "nome de pessoa", "exibir iniciais ou matrícula"),
    (rf"NOMERESPONSAVEL|NOME_?COMPRADOR|{_B}(RESPONSAVEL|COMPRADOR|GERENTE|USUARIO){_E}|{_B}USUARIO_", "nome de pessoa (responsável/usuário)", "exibir iniciais ou matrícula"),
    (rf"SALARIO|REMUNERAC|PROVENTO|HOLERITE", "financeiro pessoal", "agregar; nunca listar por pessoa"),
    (rf"{_B}E?MAIL{_E}", "contato", "mascarar domínio ou omitir"),
    (rf"{_B}(TELEFONE|CELULAR|FONE){_E}", "contato", "omitir"),
    (rf"NASCIMENTO|DT_?NASC|{_B}IDADE{_E}", "dado demográfico", "usar faixa etária"),
    (rf"ENDERECO|LOGRADOURO|{_B}CEP{_E}|{_B}BAIRRO{_E}", "endereço", "usar só cidade/UF"),
    (rf"{_B}(SEXO|GENERO|ESTADOCIVIL|ESTADO_CIVIL|RACA|COR|RELIGIAO|DEFICIENCIA|PCD){_E}", "dado sensível (art. 5 II LGPD)", "não exibir; só agregados"),
    (rf"{_B}CID{_E}|ATESTADO|DOENCA|{_B}SAUDE{_E}|AFASTAMENTO|ABSENTE", "saúde", "não exibir motivo; só contagens"),
    (rf"{_B}(AGENCIA|CONTACORRENTE|CONTA_CORRENTE|CONTABANCARIA|PIX){_E}", "bancário", "nunca exibir"),
    (rf"DEPENDENTE|{_B}FILHOS?{_E}", "família", "só contagens"),
]
# Identificadores internos de pessoa: quando a tabela tem um deles, NOME é nome de pessoa.
IDS_PESSOA = {"CHAPA", "MATRICULA", "CODMO", "CODPESSOA"}
# Em tabela de pessoa, NOME simples também é nome de pessoa.
PADRAO_NOME_EM_TABELA_PESSOA = rf"{_B}NOME{_E}"

# tabelas/views inteiras consideradas de pessoa
PADROES_TABELA: list[tuple[str, str]] = [
    (r"PESSOA", "cadastro de pessoa"),
    (r"FUNCIONARIO|COLABORADOR|EMPREGADO|FOLHA|(^|_)FUNC$|_PCD$|TREINAMENTO", "RH"),
    (r"ALUNO|ANAMNESE|SAUDE", "aluno/saúde"),
    (r"ABSENTE|ATESTADO|AFASTAMENTO", "saúde/ausências"),
]


def propor(schema: dict[str, dict]) -> dict:
    tabelas: dict[str, dict] = {}
    for qual, t in schema.items():
        motivos_tabela = [cat for pad, cat in PADROES_TABELA if re.search(pad, t["nome"], re.IGNORECASE)]
        colunas: dict[str, dict] = {}
        for c in t["colunas"]:
            for pad, cat, orient in PADROES_COLUNA:
                if re.search(pad, c["nome"], re.IGNORECASE):
                    colunas[c["nome"]] = {"categoria": cat, "minimizacao": orient}
                    break
            else:
                tem_id_pessoa = any(x["nome"].upper() in IDS_PESSOA for x in t["colunas"])
                if (motivos_tabela or tem_id_pessoa) and re.search(PADRAO_NOME_EM_TABELA_PESSOA, c["nome"], re.IGNORECASE):
                    colunas[c["nome"]] = {"categoria": "nome de pessoa", "minimizacao": "exibir iniciais ou matrícula"}
        if motivos_tabela or colunas:
            tabelas[qual] = {
                "tabela_de_pessoa": bool(motivos_tabela),
                "motivo_tabela": motivos_tabela,
                "colunas": colunas,
                "orientacao": (
                    "Tabela de pessoa: toda saída deve ser agregada ou usar matrícula/ID; "
                    "alertar o usuário antes de listar linhas."
                    if motivos_tabela else
                    "Mascarar as colunas marcadas na amostra; sugerir ID interno no lugar de nome/CPF."
                ),
                "revisado_por": None,
                "revisado_em": None,
            }
    return tabelas


def executar(banco: str | None = None) -> dict:
    arq = arquivo(banco)
    schema = extrair.carregar_schema_salvo(banco)
    if not schema:
        raise SystemExit("schema.json não encontrado; rode `python -m catalogo.extrair` antes.")
    proposta = propor(schema)
    atual: dict = {}
    if arq.exists():
        atual = json.loads(arq.read_text(encoding="utf-8")).get("tabelas", {})
    # preserva entradas já revisadas por humano
    for qual, entrada in atual.items():
        if entrada.get("revisado_por"):
            proposta[qual] = entrada
    saida = {
        "gerado_em": date.today().isoformat(),
        "base_legal": "LGPD art. 5 e 6",
        "regra_geral": "Em saídas com dados pessoais, usar identificadores internos (matrícula/ID) e iniciais; nunca CPF, salário, saúde ou dados bancários.",
        "tabelas": dict(sorted(proposta.items())),
    }
    arq.write_text(json.dumps(saida, ensure_ascii=False, indent=1), encoding="utf-8")
    n_pessoa = sum(1 for t in proposta.values() if t["tabela_de_pessoa"])
    n_cols = sum(len(t["colunas"]) for t in proposta.values())
    print(f"sensiveis.json: {len(proposta)} tabelas marcadas ({n_pessoa} de pessoa), {n_cols} colunas sensíveis")
    return saida


if __name__ == "__main__":
    executar(sys.argv[sys.argv.index("--banco") + 1] if "--banco" in sys.argv else None)
    sys.exit(0)
