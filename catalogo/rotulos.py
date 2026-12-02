"""Rótulo legível a partir do nome físico da coluna.

Bancos de ERP costumam não ter descrições e os nomes são abreviações coladas
(DTHRINICIALPREV, QTDEPLANEJADA, CODCCUSTO). Este módulo segmenta o nome pelos pedaços
conhecidos (maior pedaço primeiro) e monta um rótulo em português:
    DTHRINICIALPREV -> "Data/hora inicial prevista"
    CODCCUSTO       -> "Código centro de custo"
Pedaços desconhecidos ficam como estão. É uma ajuda de leitura, não uma definição oficial.
"""

from __future__ import annotations

import re
from functools import lru_cache

PEDACOS: dict[str, str] = {
    # prefixos / tipos
    "DTHR": "data/hora", "DT": "data", "DATA": "data", "HR": "hora", "HORA": "hora",
    "COD": "código", "CODIGO": "código", "ID": "identificador", "NUM": "número", "NUMERO": "número",
    "NR": "número", "DSC": "descrição", "DESC": "descrição", "DESCR": "descrição", "DESCRICAO": "descrição",
    "NOME": "nome", "QTDE": "quantidade", "QTD": "quantidade", "QNT": "quantidade", "QUANTIDADE": "quantidade",
    "VLR": "valor", "VALOR": "valor", "PERC": "percentual", "PERCENTUAL": "percentual", "TOT": "total",
    "TOTAL": "total", "SEQ": "sequencial", "IND": "indicador", "FLAG": "indicador", "STATUS": "status",
    "TIPO": "tipo", "TP": "tipo", "OBS": "observação", "OBSERVACAO": "observação", "HIST": "histórico",
    "HISTORICO": "histórico", "REC": "registro", "CREATED": "criado", "MODIFIED": "alterado", "BY": "por",
    "ON": "em",
    # negócio (termos comuns em ERP industrial)
    "COLIGADA": "coligada", "COL": "coligada", "FILIAL": "filial", "CCUSTO": "centro de custo",
    "CUSTO": "custo", "ORDEM": "ordem", "ATV": "atividade", "ATIVIDADE": "atividade", "PRJ": "projeto",
    "PROJETO": "projeto", "PRD": "produto", "PRODUTO": "produto", "CFO": "cliente/fornecedor",
    "CLIENTE": "cliente", "FORNECEDOR": "fornecedor", "MO": "mão de obra", "MAOOBRA": "mão de obra",
    "EQP": "equipamento", "EQUIPAMENTO": "equipamento", "POSTO": "posto", "LINHA": "linha",
    "ESTRUTURA": "estrutura", "EST": "estrutura", "MP": "matéria-prima", "LOTE": "lote",
    "SERIE": "série", "PERDA": "perda", "PARADA": "parada", "APTO": "apontamento",
    "APONTAMENTO": "apontamento", "APONTADO": "apontado", "PROCESSO": "processo", "PRODUCAO": "produção",
    "QUALIDADE": "qualidade", "DESENHO": "desenho", "TAG": "tag", "OS": "ordem de serviço", "OP": "ordem de produção",
    "LOC": "local", "LOCAL": "local", "ESTOQUE": "estoque", "MOV": "movimento", "MOVIMENTO": "movimento",
    "TMV": "tipo de movimento", "ITM": "item", "ITEM": "item", "UND": "unidade", "UNIDADE": "unidade",
    "PESO": "peso", "BRUTO": "bruto", "LIQ": "líquido", "LIQUIDO": "líquido", "CHAPA": "chapa (matrícula)",
    "FUNC": "funcionário", "FUNCAO": "função", "SECAO": "seção", "DEPTO": "departamento",
    "DEPARTAMENTO": "departamento", "RESPONSAVEL": "responsável", "USUARIO": "usuário", "ATENDIMENTO": "atendimento",
    "ATENDENTE": "atendente", "CONTRATO": "contrato", "PRIORIDADE": "prioridade", "MOTIVO": "motivo",
    "CAUSA": "causa", "CAUSADOR": "causador", "RNC": "RNC", "RETRABALHO": "retrabalho", "PEDIDO": "pedido",
    "NF": "nota fiscal", "DOC": "documento", "DOCUMENTO": "documento", "EMISSAO": "emissão",
    "VENCIMENTO": "vencimento", "ENTREGA": "entrega", "COMPRA": "compra", "VENDA": "venda", "CONTA": "conta",
    "PLANO": "plano", "GRUPO": "grupo", "CATEGORIA": "categoria", "CLASSE": "classe", "MODELO": "modelo",
    "VERSAO": "versão", "REVISAO": "revisão", "ARQUIVO": "arquivo", "ANEXO": "anexo", "TEMPO": "tempo",
    "DURACAO": "duração", "MIN": "minutos", "HORAS": "horas", "SEM": "sem", "COM": "com",
    "TRIBUTOS": "tributos", "APONTADAS": "apontadas", "APONTADOS": "apontados", "PREVISTAS": "previstas",
    "REALIZADAS": "realizadas", "REALIZADA": "realizada", "PROJETADA": "projetada", "PROJETADO": "projetado",
    "ORCADA": "orçada", "ORCADO": "orçado", "VENDIDAS": "vendidas", "SEMANA": "semana", "MES": "mês", "ANO": "ano",
    # qualificadores
    "INICIAL": "inicial", "INI": "inicial", "INICIO": "início", "FINAL": "final", "FIM": "fim",
    "PREV": "prevista", "PREVISTO": "previsto", "PREVISTA": "prevista", "EFET": "efetiva",
    "EFETIVO": "efetivo", "EFETIVADA": "efetivada", "REAL": "real", "REALIZADO": "realizado",
    "ORIGINAL": "original", "PLANEJADA": "planejada", "PLANEJADO": "planejado", "PROGRAMADA": "programada",
    "ATUAL": "atual", "ANTERIOR": "anterior", "PADRAO": "padrão", "MEDIO": "médio", "MAX": "máximo",
    "MINIMO": "mínimo", "UNIT": "unitário", "UNITARIO": "unitário", "ALOC": "alocação", "ALOCACAO": "alocação",
    "COMPL": "complemento", "REPROCESSAMENTO": "reprocessamento", "ENTRADA": "entrada", "SAIDA": "saída",
}
_MAIOR = max(len(p) for p in PEDACOS)


@lru_cache(maxsize=50_000)
def legivel(nome: str) -> str:
    """Segmentação gulosa (maior pedaço conhecido primeiro); trechos desconhecidos ficam intactos."""
    if not nome:
        return ""
    partes: list[str] = []
    for bloco in re.split(r"[_\s]+", nome.upper()):
        i, desconhecido = 0, ""
        while i < len(bloco):
            achou = None
            for tam in range(min(_MAIOR, len(bloco) - i), 1, -1):
                pedaco = bloco[i:i + tam]
                # pedaços de 2 letras (ON, OS, MO, DT...) só valem no início ou no fim do nome,
                # para não quebrar palavras no meio ("APONTADAS" não é "AP" + "ON" + ...)
                if tam == 2 and i != 0 and i + 2 != len(bloco):
                    continue
                if pedaco in PEDACOS:
                    achou = pedaco
                    break
            if achou:
                if desconhecido:
                    partes.append(desconhecido.lower())
                    desconhecido = ""
                partes.append(PEDACOS[achou])
                i += len(achou)
            else:
                desconhecido += bloco[i]
                i += 1
        if desconhecido:
            partes.append(desconhecido.lower())
    texto = " ".join(p for p in partes if p)
    return texto[:1].upper() + texto[1:]


def confiavel(nome: str) -> bool:
    """True se todo o nome foi reconhecido (nenhum trecho ficou cru)."""
    rot = legivel(nome).lower()
    return not any(p.lower() in rot.split() for p in re.findall(r"[A-Z]{2,}", nome.upper()) if p not in PEDACOS and len(p) > 2)
