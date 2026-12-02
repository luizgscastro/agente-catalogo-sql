# Agente catálogo SQL

Ferramenta local para quem precisa achar informação num banco **SQL Server** grande e sem
documentação. Ela varre o banco **uma vez** (só leitura), guarda um catálogo em JSON e,
a partir de cabeçalhos ou de uma frase com exemplos reais ("pedido, cliente e produto do
pedido PED-001234"), responde:

- em quais tabelas e colunas a informação está;
- como juntar as tabelas (chaves estrangeiras ou junções inferidas pelo nome e tipo);
- a consulta T-SQL completa, conferida contra os exemplos que você informou.

Nada sai da sua máquina: o catálogo fica em `data/` (fora do git) e a plataforma só
escuta em `127.0.0.1`.

## Como funciona

```
SQL Server ──(SELECT em sys.* / INFORMATION_SCHEMA)──> extrair  ─> data/catalogo/schema.json
                                                        sensiveis ─> sensiveis.json  (dados pessoais)
                    config/dominio.json ──────────────> conceitos ─> conceitos.json  (termo de negócio -> coluna)
                                                        juncoes   ─> juncoes.json    (como juntar)
                                                              │
               ┌──────────────────────────────────────────────┴──────────────┐
        Montador (página local, sem IA)                       Skill /sql-busca (Claude Code)
        cabeçalhos -> colunas -> SQL + prévia                  pedido em texto -> SQL validado
```

- **Somente leitura.** Toda consulta passa por um filtro que recusa qualquer coisa que não
  seja `SELECT` (INSERT, UPDATE, DELETE, DDL, `SELECT INTO`, várias instruções e nomes de
  outros bancos). A conexão usa `ApplicationIntent=ReadOnly`. Mesmo assim, use um login com
  permissão só de leitura.
- **Dados pessoais.** Colunas como CPF, e-mail, nascimento e salário são marcadas no
  catálogo e mascaradas na prévia.
- **Banco sem FKs.** Quando não há chaves estrangeiras declaradas, as junções são inferidas
  por nome, tipo e pelos conceitos do domínio, com nível de confiança.

## Requisitos

- Python 3.10 ou mais novo.
- [ODBC Driver 17 ou 18 for SQL Server](https://learn.microsoft.com/sql/connect/odbc/download-odbc-driver-for-sql-server).
- Um login no SQL Server com permissão de leitura no banco que você quer catalogar.
- Opcional: [Claude Code](https://claude.com/claude-code) para usar a skill `/sql-busca`.

## Instalação

```powershell
git clone https://github.com/luizgscastro/agente-catalogo-sql.git
cd agente-catalogo-sql
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

Edite o `.env`:

| Variável | Para que serve |
|---|---|
| `SQL_SERVER` | servidor ou instância (`localhost`, `SERVIDOR\INSTANCIA`) |
| `SQL_DATABASE` | banco a catalogar |
| `SQL_DRIVER` | `ODBC Driver 17 for SQL Server` ou `ODBC Driver 18 for SQL Server` |
| `SQL_TRUSTED_CONNECTION` | `yes` = autenticação Windows |
| `SQL_USER` / `SQL_PASSWORD` | login SQL (se preenchido, substitui a autenticação Windows) |
| `SQL_EXTRA` | parâmetros extras, ex.: `TrustServerCertificate=yes;` (comum no Driver 18) |

Teste a conexão:

```powershell
python -m catalogo.db
```

## Primeiro uso: catalogar o seu banco

```powershell
python -m catalogo.extrair        # varre tabelas, views, colunas, FKs, linhas e permissões
python -m catalogo.sensiveis      # marca colunas com dados pessoais
python -m catalogo.conceitos      # liga termos de negócio às colunas reais
python -m catalogo.juncoes        # calcula como as tabelas se juntam
```

Depois, quando entrarem tabelas ou colunas novas, revarra só o que mudou:

```powershell
python -m catalogo.extrair --incremental
```

Opcional: `python -m catalogo.juncoes --validar 20` testa no banco os 20 primeiros pares de
junção, e `python -m catalogo.acesso` registra o que o seu login consegue ler.

## Usar

### Montador (página local)

```powershell
python -m plataforma.servidor --abrir
```

No Windows, dá para abrir com um duplo clique em `abrir-montador.bat`.

Digite os cabeçalhos da tabela que você quer receber e, se souber, um exemplo real por
coluna. O Montador mostra de quais colunas cada cabeçalho vem, deixa trocar a fonte,
monta as junções, mostra uma prévia limitada e entrega o SQL completo para rodar no SSMS.
Consultas podem ser salvas na biblioteca (`data/biblioteca/`, também fora do git).

### Skill `/sql-busca` (Claude Code)

Abra a pasta no Claude Code e peça, por exemplo:

```
/sql-busca preciso do pedido, cliente e valor total do pedido PED-001234
```

A skill lê o catálogo (não o banco inteiro), propõe tabelas e junções, gera o `SELECT` e o
valida com `python -m catalogo.validar --espera COLUNA=valor` antes de entregar.

## Adaptar ao seu negócio (opcional)

Sem configuração, a ferramenta funciona com o banco do `.env` e o vocabulário de exemplo
(vendas). Para ensinar os termos da sua empresa, copie e edite:

- `config/dominio.example.json` → `config/dominio.json`: os **conceitos** (cliente, pedido,
  produto...), os sinônimos que aparecem nos nomes de coluna, os termos que as pessoas
  digitam, as chaves preferidas para junção e formatos de valor (ex.: `PED-\d{6}`).
- `config/bancos.example.json` → `config/bancos.json`: **vários bancos** no mesmo servidor,
  qual é o padrão, a consulta do seu dicionário de dados (se houver uma tabela de
  descrições) e módulos por prefixo de tabela.

Esses dois arquivos ficam fora do git, porque descrevem o seu ambiente. Depois de mudar o
domínio, rode de novo `python -m catalogo.conceitos` e `python -m catalogo.juncoes`.

## Testes

Os testes usam um catálogo fictício de vendas e não precisam de banco:

```powershell
python -m pytest
```

## Estrutura

```
catalogo/      extrator, filtro de leitura, conceitos, junções, sensíveis, montador, validador
config/        exemplos de domínio e de bancos (copie sem o .example para usar)
plataforma/    servidor local (biblioteca padrão do Python) + página em static/
prompts/       prompt de sistema da skill
.claude/       skill /sql-busca para o Claude Code
tests/         pytest com catálogo fictício
data/          catálogo e biblioteca gerados no seu ambiente (ignorado pelo git)
```

## Segurança

- Nunca coloque usuário, senha ou servidor no código; use o `.env` (ignorado pelo git).
- O catálogo descreve a estrutura do seu banco. Não publique a pasta `data/` nem os seus
  `config/*.json`.
- A plataforma não tem login: ela escuta só em `127.0.0.1` e foi feita para uso individual
  na própria máquina. Não a exponha na rede sem colocar autenticação na frente.

## Licença

[MIT](LICENSE).
