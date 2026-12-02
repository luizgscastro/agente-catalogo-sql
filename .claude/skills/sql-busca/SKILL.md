---
name: sql-busca
description: Use quando o usuário precisar saber em quais tabelas/colunas de um banco SQL Server catalogado está uma informação e quiser a consulta T-SQL pronta. Lê o catálogo local (não o banco inteiro), propõe tabelas e junções, gera o SELECT e valida contra os exemplos reais informados.
references: [formato-catalogo.md, regras-tsql.md]
---

# sql-busca

## Quando usar

- "Preciso de uma consulta que traga X, Y e Z" sobre um banco configurado em `config/bancos.json`
  (ou o `SQL_DATABASE` do `.env`)
- "Em qual tabela está a coluna que mostra ...?"
- Pedido com exemplos reais (códigos, números de documento, datas) para validar a consulta
- Não usar para bancos que não foram catalogados: rode `python -m catalogo.extrair` antes

## Princípios não-negociáveis

1. **Catálogo antes do banco.** Toda resposta nasce de `data/catalogo*/*.json`. O banco só é
   tocado pelo validador, em SELECT com TOP 100.
2. **Nunca inventar.** Tabela ou coluna que não está em `schema.json` não existe. Sem
   correspondência, responder `-- NAO_ENCONTRADO` com sugestões.
3. **Validar com o exemplo real.** A consulta só é "entregue" após `catalogo.validar`
   confirmar cada exemplo informado. Se não validar, dizer isso explicitamente.
4. **Somente leitura.** Nenhum INSERT/UPDATE/DELETE/DDL, nenhuma view criada.
5. **Dados pessoais minimizados.** Coluna em `sensiveis.json` gera aviso e sugestão de
   ID interno ou iniciais (LGPD).
6. **Data da varredura sempre visível.** Ler `_meta.json`; se > 30 dias, recomendar
   `python -m catalogo.extrair --incremental`.

## Workflow

1. **Ler contexto**: `data/catalogo/_meta.json` (data, contagens). Se não existir, orientar
   `python -m catalogo.extrair` e parar. Outros bancos ficam em `data/catalogo_<nome>/`.
2. **Extrair termos** do pedido e dos exemplos. Para cada termo, buscar em
   `conceitos.json` (nome, `sinonimos`, `descricao`) e depois por nome de coluna em
   `schema.json`. Usar Grep no JSON em vez de ler o arquivo inteiro. Ver
   `references/formato-catalogo.md`.
   **Correspondência parcial:** se qualquer termo essencial do pedido não tiver coluna,
   a resposta é `-- NAO_ENCONTRADO`, listando o que existe e o que falta.
3. **Escolher tabelas**: entre as colunas com `acessivel: true`, preferir a tabela que reúne
   mais informações pedidas; evitar cópias históricas (`sufixo_historico` em
   `config/dominio.json`); views só se `pode_select` for verdadeiro.
   Se existir `_acesso_local.json`, as tabelas em `negadas` não são legíveis pelo login de
   quem usa: não propor.
4. **Junções** só se necessário: chaves estrangeiras declaradas primeiro; depois grupos de
   `juncoes.json` com `confianca` alta/média, respeitando `condicionais`.
5. **Montar T-SQL** conforme `references/regras-tsql.md`. Gravar em arquivo temporário.
   - **Aliases = nomes dos exemplos.** Cada exemplo `COLUNA=valor` informado vira uma
     coluna do SELECT com exatamente esse nome.
   - **WHERE pelo exemplo mais específico** (ordem de `prioridade_filtro` em
     `config/dominio.json`).
   - **`DISTINCT`** em pedidos de listagem sem agregação.
   - **Colunas extras:** no máximo 3 de contexto, nunca sensíveis.
6. **Validar**:
   `python -m catalogo.validar --arquivo <sql> --espera COLUNA=valor [--espera ...] [--banco NOME]`
   com os exemplos reais. Até 3 tentativas de ajuste; depois entregar como não validado.
   Erro de conexão não conta como tentativa. Todos os exemplos precisam estar na **mesma
   linha** do resultado.
7. **Responder** em 4 blocos:
   1. **ONDE ESTÁ**: tabela.coluna por informação pedida, com descrição do dicionário e linhas aprox.
   2. **JUNÇÕES**: como as tabelas se ligam (ou "tabela única").
   3. **PRÉVIA**: a tabela impressa pelo validador, mais o resultado da conferência dos
      exemplos ("todos os valores na linha N").
   4. **CONSULTA**: o T-SQL **completo, sem TOP**, pronto para colar no SSMS. Se a tabela
      for grande (> 100 mil linhas) e não houver WHERE, avisar.

## Anti-patterns

- **Sintoma:** `SELECT *`. **Cura:** colunas explícitas. O SQL entregue não leva `TOP`;
  o validador aplica o limite sozinho na prévia.
- **Sintoma:** juntar por `ID`, `NOME`, `STATUS`, `DATA`. **Cura:** são genéricas
  (`genericas_nao_juntar` em `conceitos.json`); usar chaves de negócio ou FKs.
- **Sintoma:** declarar "pronto" sem rodar o validador. **Cura:** o bloco PRÉVIA sempre traz
  a saída real do `catalogo.validar`.

## Veja também

- `prompts/sql-busca.system.md` — prompt canônico desta skill
- `config/dominio.example.json` — como ensinar os termos do seu negócio ao catálogo
