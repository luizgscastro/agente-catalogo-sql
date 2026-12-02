# Formato do catálogo (`data/catalogo/`)

Gerado por `python -m catalogo.extrair`, `catalogo.sensiveis`, `catalogo.conceitos` e
`catalogo.juncoes`, nessa ordem. Todos os arquivos são JSON UTF-8 com indentação 1.
Outros bancos de `config/bancos.json` ficam em `data/catalogo_<nome>/`, no mesmo formato.

## `_meta.json`
```json
{"servidor": "localhost", "banco": "Vendas", "ultima_varredura": "2026-01-15T10:00:00",
 "modo": "completo", "tabelas": 42, "views": 3, "colunas": 610,
 "colunas_com_descricao": 120, "ultimo_diff": {"adicionadas": 0, "alteradas": 0, "removidas": 0}}
```
Leia primeiro. Cite `ultima_varredura` na resposta.

## `schema.json` — `{ "esquema.objeto": entrada }`
```json
"dbo.PEDIDO": {
  "tipo": "tabela", "pode_select": true, "acesso_negado_motivo": null,
  "linhas_aprox": 125000, "tamanho_mb": 18.4, "hash": "…",
  "fks": [{"nome": "FK_PEDIDO_CLIENTE", "ref_tabela": "dbo.CLIENTE", "colunas": ["CODCLI"], "ref_colunas": ["CODCLI"]}],
  "colunas": [{"nome": "NUMPED", "tipo": "varchar(20)", "tipo_base": "varchar",
               "nulavel": false, "chave": true, "descricao": "Número do pedido", "rotulo": "Número pedido"}, …]}
```
- `pode_select=false` → não usar.
- `descricao` vem do dicionário de dados configurado em `config/bancos.json` (quando houver).
- `ref_tabela: null` numa FK = tabela de destino que o login não enxerga.

Busca eficiente: `Grep` pelo nome da tabela ou da coluna com `-C 2`.

## `conceitos.json` — `conceitos.<nome>`
Gerado a partir de `config/dominio.json` (chave `conceitos`).
```json
"pedido": {"descricao": "Pedido de venda.", "sinonimos": ["PEDIDO","NUMPED","ORDERID"],
  "formato": "PED-NNNNNN", "exemplo_real": null, "observacao": null,
  "colunas": [{"coluna": "dbo.PEDIDO.NUMPED", "tipo": "varchar(20)",
               "descricao_ddic": "Número do pedido", "match": "sinonimo | padrao | condicional: ...",
               "acessivel": true}], "revisado_por": null}
```
`genericas_nao_juntar` lista colunas que nunca servem de junção.

## `juncoes.json` — `grupos[]` e `pares_validados[]`
```json
{"chave": "conceito:pedido", "origem": "conceito", "condicionais": {},
 "membros": [{"coluna": "dbo.PEDIDO.NUMPED", "tipo": "varchar(20)", "chave_unica": true, "linhas_tabela": 125000}],
 "pares": [{"de": "dbo.ITEMPEDIDO.NUMPED", "para": "dbo.PEDIDO.NUMPED", "confianca": "alta", "cast_necessario": false}]}
```
Confiança: `alta` = mesmo nome, mesmo tipo, um lado chave; `media` = sinônimo ou mesmo
nome com tipos da mesma família; `baixa` = família diferente (exige CAST; evitar).
`pares_validados` guarda os INNER JOIN testados com `--validar N`.

## `sensiveis.json` — `tabelas.<esquema.objeto>`
```json
"dbo.FUNCIONARIO": {"tabela_de_pessoa": true, "colunas": {"DTNASCIMENTO": {...}, "EMAIL": {...}},
  "orientacao": "Tabela de pessoa: toda saída deve ser agregada ou usar ID interno", "revisado_por": null}
```
O validador mascara essas colunas na amostra; a skill avisa na resposta.

## Revisão humana
Campos `revisado_por` / `revisado_em` existem em conceitos, junções e sensíveis. Entradas
revisadas são preservadas quando os scripts rodam de novo.
