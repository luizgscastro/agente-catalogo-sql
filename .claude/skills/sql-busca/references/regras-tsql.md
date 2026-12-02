# Regras T-SQL da skill `/sql-busca` (SQL Server)

## Forma da consulta
1. Somente `SELECT` (ou `WITH ... SELECT`). Um comando por consulta, sem `;` intermediário.
2. Nomes qualificados `esquema.tabela` e alias curto por tabela (`a`, `b`, `c`).
3. Colunas explícitas com alias de negócio quando o nome físico é obscuro
   (`p.NUMPED AS PEDIDO`, `c.CODCLI AS CLIENTE`).
4. Sem `TOP` no SQL entregue: a consulta é para rodar completa no SSMS. O validador aplica
   `TOP 100` sozinho na prévia.
5. `WHERE` com os exemplos reais informados (`p.NUMPED = 'PED-001234'`). Códigos guardados
   como texto vão sempre entre aspas simples.
6. `ORDER BY` determinístico (chave de negócio), nunca por coluna ausente do SELECT com
   `DISTINCT`.
7. Agregações: `GROUP BY` com todas as colunas não agregadas; `SUM` só em colunas numéricas.
   Valor guardado como texto: converter com `TRY_CAST(... AS decimal(18,2))`.
8. Datas: comparar com literal ISO `'2026-01-01'`; nunca formato local no SQL.
9. Sem `SELECT *`, sem `INTO`, sem funções de sistema (`xp_`, `sp_`).
10. Consulta entre bancos: nome de três partes `[Banco].dbo.[Tabela]`, só do banco escolhido.

## Junções
- Chaves estrangeiras declaradas (campo `fks` do `schema.json`) têm preferência.
- Depois, pares de `juncoes.json` com confiança alta/média e `cast_necessario: false`.
- `LEFT JOIN` para enriquecer; `INNER JOIN` quando o filtro depende da outra tabela.
- Chaves compostas (empresa, filial...) entram inteiras na condição de junção.
- Testar a junção isoladamente se houver dúvida:
  `SELECT TOP 100 a.X FROM dbo.A a INNER JOIN dbo.B b ON b.Y = a.X`.

## Dados pessoais (LGPD)
- Colunas em `sensiveis.json` (nome de pessoa, e-mail, telefone, nascimento, gênero,
  saúde, dados bancários...) não entram no SELECT por padrão.
- Se o pedido exigir, usar o ID interno e avisar no bloco PRÉVIA.
