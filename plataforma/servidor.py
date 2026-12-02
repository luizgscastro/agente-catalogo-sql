"""Plataforma local do Montador de Consultas (só 127.0.0.1).

Roda só nesta máquina, em http://127.0.0.1:8790, com a biblioteca padrão do Python
(nada para instalar). Usa o login Windows de quem executa para ler o banco configurado,
sempre pelo filtro somente leitura de catalogo.db.

Uso:
    python -m plataforma.servidor --abrir    # http://127.0.0.1:8790 (ou a próxima porta livre) e abre o navegador
    python -m plataforma.servidor --porta 8800 --porta-fixa

Proteções do protótipo:
- escuta apenas em 127.0.0.1 (outras máquinas da rede não acessam);
- confere o cabeçalho Host (bloqueia DNS rebinding);
- toda chamada de API exige o token gerado na inicialização e embutido na página
  (outro site aberto no navegador não consegue chamar a API);
- corpo de requisição limitado a 64 KB;
- nenhum SQL é executado fora de catalogo.validar -> catalogo.db (só SELECT, até 100 linhas).
"""

from __future__ import annotations

import argparse
import getpass
import json
import re
import secrets
import socket
import sys
import threading
import time
import traceback
import webbrowser
from dataclasses import asdict
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from catalogo import bancos, conceitos, db, exemplos, extrair, juncoes, montador, sensiveis, validar

RAIZ = extrair.RAIZ
DIR_STATIC = Path(__file__).resolve().parent / "static"
DIR_BIBLIOTECA = RAIZ / "data" / "biblioteca"
LIMITE_CORPO = 64 * 1024
ESTATICOS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/estilo.css": ("estilo.css", "text/css; charset=utf-8"),
}


class ErroUsuario(ValueError):
    """Erro de entrada que vira resposta 400 com mensagem legível."""


def _slug(texto: str) -> str:
    s = montador.normalizar(texto).lower().replace(" ", "-")
    return re.sub(r"-+", "-", s).strip("-")[:60] or "relatorio"


class App:
    def __init__(self, porta: int) -> None:
        self.porta = porta
        self.token = secrets.token_urlsafe(24)
        self.hosts = {f"127.0.0.1:{porta}", f"localhost:{porta}"}
        self.trava_atualizacao = threading.Lock()

    # ---- rotas de API -------------------------------------------------------
    @staticmethod
    def _banco(dados: dict) -> str:
        try:
            return bancos.nome_valido(dados.get("banco"))
        except ValueError as exc:
            raise ErroUsuario(str(exc)) from exc

    def bancos(self, _dados: dict) -> dict:
        """Bancos disponíveis e o resumo do catálogo de cada um."""
        itens = []
        for nome, cfg in bancos.BANCOS.items():
            meta = extrair.carregar_meta(nome)
            itens.append({"banco": nome, "rotulo": cfg["rotulo"], "descricao": cfg["descricao"],
                          "catalogado": bool(meta), "meta": meta})
        return {"bancos": itens, "padrao": bancos.PADRAO}

    def meta(self, dados: dict) -> dict:
        cat = montador.carregar_catalogo(self._banco(dados))
        return {"banco": cat.banco, "catalogo": cat.meta, "sugestoes": montador.sugestoes(), "usuario": getpass.getuser()}

    def interpretar(self, dados: dict) -> dict:
        """Texto livre ou linhas coladas do Excel -> proposta de tabela (cabeçalhos, exemplo, origem)."""
        texto = str(dados.get("texto", ""))
        if not texto.strip():
            raise ErroUsuario("Escreva o que precisa ou cole linhas de exemplo.")
        if len(texto) > 20000:
            raise ErroUsuario("Texto grande demais: cole até umas 50 linhas de exemplo.")
        banco = self._banco(dados)
        res = exemplos.interpretar(texto, banco)
        if res.get("tipo") == "linhas" and res.get("achados") and "indice" in dados:
            res["proposta"] = exemplos.proposta_de(res, int(dados["indice"]))
        res["banco"] = banco
        return res

    def amostra(self, dados: dict) -> dict:
        """Até 5 valores reais de uma coluna, para a pessoa ver se é o que quer."""
        coluna = str(dados.get("coluna", "")).strip()
        if not coluna:
            raise ErroUsuario("Informe a coluna.")
        tabela = dados.get("tabela")
        try:
            return exemplos.amostra(coluna, str(tabela) if tabela else None, banco=self._banco(dados))
        except ValueError as exc:
            raise ErroUsuario(str(exc)) from exc

    def colunas(self, dados: dict) -> dict:
        """Índice das colunas reais (lista suspensa) e as mais utilizadas (chips)."""
        return montador.indice_colunas(self._banco(dados))

    def tabelas(self, dados: dict) -> dict:
        """Explorador: tabelas do banco, com busca por significado e ordenação por peso."""
        ordem = str(dados.get("ordem", "relevancia"))
        if ordem not in ("relevancia", "tamanho", "linhas", "nome"):
            raise ErroUsuario("Ordem inválida.")
        return montador.listar_tabelas(self._banco(dados), str(dados.get("termo", ""))[:80], ordem)

    def tabela(self, dados: dict) -> dict:
        """Explorador: colunas de uma tabela, com rótulo legível, descrição e ligações."""
        nome = str(dados.get("tabela", "")).strip()
        if not nome:
            raise ErroUsuario("Informe a tabela.")
        try:
            return montador.detalhe_tabela(nome, self._banco(dados))
        except ValueError as exc:
            raise ErroUsuario(str(exc)) from exc

    def inventario(self, dados: dict) -> dict:
        """Todas as tabelas com linhas e peso (MB) de um banco ou dos dois."""
        alvo = dados.get("banco")
        nomes = list(bancos.BANCOS) if not alvo or str(alvo).lower() == "todos" else [self._banco(dados)]
        itens = []
        for b in nomes:
            if extrair.carregar_meta(b):
                itens += montador.inventario(b)
        return {"itens": itens, "total": len(itens),
                "tamanho_total_mb": round(sum(i["tamanho_mb"] for i in itens), 1)}

    def atualizar(self, dados: dict) -> dict:
        """Repassa o schema do banco (incremental) e regenera o conhecimento derivado.

        Só lê metadados (sys.tables, sys.columns, chaves, dicionário). Devolve o que mudou.
        """
        banco = self._banco(dados)
        if not self.trava_atualizacao.acquire(blocking=False):
            raise ErroUsuario("Já existe uma atualização em andamento. Aguarde.")
        try:
            inicio = time.perf_counter()
            antes = extrair.carregar_schema_salvo(banco)
            meta = extrair.executar(incremental=True, banco=banco)
            depois = extrair.carregar_schema_salvo(banco)
            diff = extrair.comparar(antes, depois)
            colunas_novas = []
            for q in diff["alteradas"]:
                velhas = {c["nome"] for c in antes[q]["colunas"]}
                colunas_novas += [f"{q.split('.', 1)[1]}.{c['nome']}" for c in depois[q]["colunas"] if c["nome"] not in velhas]
            sensiveis.executar(banco)
            conceitos.executar(banco)
            juncoes.executar(banco=banco)
            return {
                "ok": True, "banco": banco,
                "segundos": round(time.perf_counter() - inicio, 1),
                "varredura": meta["ultima_varredura"],
                "tabelas": meta["tabelas"], "views": meta["views"], "colunas": meta["colunas"],
                "adicionadas": [q.split(".", 1)[1] for q in diff["adicionadas"]],
                "alteradas": [q.split(".", 1)[1] for q in diff["alteradas"]],
                "removidas": [q.split(".", 1)[1] for q in diff["removidas"]],
                "colunas_novas": colunas_novas,
            }
        finally:
            self.trava_atualizacao.release()

    def planejar(self, dados: dict) -> dict:
        cabecalhos = dados.get("cabecalhos")
        if not isinstance(cabecalhos, list) or not all(isinstance(h, str) for h in cabecalhos):
            raise ErroUsuario("Envie 'cabecalhos' como lista de textos.")
        if len(cabecalhos) > 20:
            raise ErroUsuario("No máximo 20 colunas por relatório.")
        try:
            plano = montador.planejar(
                descricao=str(dados.get("descricao", ""))[:500],
                cabecalhos=[h[:60] for h in cabecalhos],
                exemplos={str(k): str(v)[:120] for k, v in (dados.get("exemplos") or {}).items()},
                escolhas={str(k): str(v) for k, v in (dados.get("escolhas") or {}).items()},
                manter_filtro=bool(dados.get("manter_filtro")),
                filtro_valores={str(k): [str(x)[:120] for x in v][:200] for k, v in (dados.get("filtro_valores") or {}).items() if isinstance(v, list)},
                banco=self._banco(dados),
            )
        except ValueError as exc:
            raise ErroUsuario(str(exc)) from exc
        return asdict(plano)

    def previa(self, dados: dict) -> dict:
        sql = dados.get("sql")
        if not isinstance(sql, str) or not sql.strip():
            raise ErroUsuario("SQL da prévia vazio.")
        esperados = [e for e in (dados.get("esperados") or []) if isinstance(e, dict) and e.get("coluna") and e.get("valor")]
        v = validar.validar(sql, esperados, top=100, previa=10, banco=self._banco(dados))
        out = asdict(v)
        out["amostra"] = [[None if x is None else str(x) for x in linha] for linha in v.amostra]
        return out

    def buscar(self, dados: dict) -> dict:
        termo = str(dados.get("termo", "")).strip()
        if len(termo) < 2:
            raise ErroUsuario("Digite ao menos 2 letras para buscar.")
        return {"resultados": montador.buscar(termo[:60], banco=self._banco(dados))}

    def salvar(self, dados: dict) -> dict:
        nome = str(dados.get("nome", "")).strip()[:80]
        sql = str(dados.get("sql_final", ""))
        if not nome or not sql.strip():
            raise ErroUsuario("Informe um nome e gere a consulta antes de salvar.")
        banco = self._banco(dados)
        db.validar_somente_leitura(sql, banco)  # nunca salva algo que não seja SELECT
        DIR_BIBLIOTECA.mkdir(parents=True, exist_ok=True)
        slug = _slug(nome)
        registro = {
            "nome": nome,
            "slug": slug,
            "banco": banco,
            "descricao": str(dados.get("descricao", ""))[:500],
            "cabecalhos": dados.get("cabecalhos") or [],
            "escolhas": dados.get("escolhas") or {},
            "tabelas": dados.get("tabelas") or [],
            "colunas_usadas": [str(c) for c in (dados.get("colunas_usadas") or [])][:40],
            "sql_final": sql,
            "validado": bool(dados.get("validado")),
            "criado_por": getpass.getuser(),
            "criado_em": datetime.now().isoformat(timespec="seconds"),
        }
        (DIR_BIBLIOTECA / f"{slug}.json").write_text(json.dumps(registro, ensure_ascii=False, indent=1), encoding="utf-8")
        (DIR_BIBLIOTECA / f"{slug}.sql").write_text(sql + "\n", encoding="utf-8")
        return {"ok": True, "slug": slug, "arquivo": f"data/biblioteca/{slug}.sql"}

    def biblioteca(self, _dados: dict) -> dict:
        itens = []
        if DIR_BIBLIOTECA.exists():
            for arq in sorted(DIR_BIBLIOTECA.glob("*.json"), key=lambda a: a.stat().st_mtime, reverse=True):
                try:
                    reg = json.loads(arq.read_text(encoding="utf-8"))
                    reg.setdefault("banco", bancos.PADRAO)
                    itens.append(reg)
                except json.JSONDecodeError:
                    itens.append({"nome": arq.stem, "erro": "arquivo corrompido"})
        return {"itens": itens}

    ROTAS = {
        "/api/bancos": "bancos",
        "/api/meta": "meta",
        "/api/planejar": "planejar",
        "/api/previa": "previa",
        "/api/buscar": "buscar",
        "/api/salvar": "salvar",
        "/api/biblioteca": "biblioteca",
        "/api/colunas": "colunas",
        "/api/tabelas": "tabelas",
        "/api/tabela": "tabela",
        "/api/inventario": "inventario",
        "/api/interpretar": "interpretar",
        "/api/amostra": "amostra",
        "/api/atualizar": "atualizar",
    }


def criar_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "MontadorLocal/1.0"

        def log_message(self, fmt, *args):  # log curto, sem corpo de requisição
            sys.stderr.write(f"[{datetime.now():%H:%M:%S}] {self.command} {self.path.split('?')[0]} {args[1] if len(args) > 1 else ''}\n")

        def _host_ok(self) -> bool:
            return self.headers.get("Host", "") in app.hosts

        def _enviar(self, status: int, corpo: bytes, tipo: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(corpo)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; style-src 'self' https://fonts.googleapis.com; "
                "font-src https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'",
            )
            self.end_headers()
            self.wfile.write(corpo)

        def _json(self, status: int, dados: dict) -> None:
            self._enviar(status, json.dumps(dados, ensure_ascii=False, default=str).encode("utf-8"), "application/json; charset=utf-8")

        def do_GET(self) -> None:
            if not self._host_ok():
                return self._json(HTTPStatus.FORBIDDEN, {"erro": "Host não permitido."})
            caminho = self.path.split("?")[0]
            if caminho in ESTATICOS:
                nome, tipo = ESTATICOS[caminho]
                corpo = (DIR_STATIC / nome).read_bytes()
                if nome == "index.html":
                    corpo = corpo.replace(b"__TOKEN__", app.token.encode())
                return self._enviar(HTTPStatus.OK, corpo, tipo)
            return self._json(HTTPStatus.NOT_FOUND, {"erro": "Não encontrado."})

        def do_POST(self) -> None:
            if not self._host_ok():
                return self._json(HTTPStatus.FORBIDDEN, {"erro": "Host não permitido."})
            if not secrets.compare_digest(self.headers.get("X-Token", ""), app.token):
                return self._json(HTTPStatus.FORBIDDEN, {"erro": "Token inválido. Recarregue a página."})
            rota = App.ROTAS.get(self.path.split("?")[0])
            if rota is None:
                return self._json(HTTPStatus.NOT_FOUND, {"erro": "Rota não encontrada."})
            tamanho = int(self.headers.get("Content-Length") or 0)
            if tamanho > LIMITE_CORPO:
                return self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"erro": "Requisição grande demais."})
            try:
                dados = json.loads(self.rfile.read(tamanho) or b"{}")
                if not isinstance(dados, dict):
                    raise ErroUsuario("Corpo deve ser um objeto JSON.")
                return self._json(HTTPStatus.OK, getattr(app, rota)(dados))
            except (ErroUsuario, db.ComandoNaoPermitido, json.JSONDecodeError) as exc:
                return self._json(HTTPStatus.BAD_REQUEST, {"erro": str(exc)})
            except (ConnectionError, RuntimeError, FileNotFoundError) as exc:
                return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"erro": str(exc).split("\nSQL:")[0]})
            except Exception as exc:  # noqa: BLE001 - erro inesperado volta com contexto, não some
                traceback.print_exc()
                return self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"erro": f"Erro interno: {type(exc).__name__}: {exc}"})

    return Handler


class _Servidor(ThreadingHTTPServer):
    """Exige a porta só para si. Sem isso, no Windows o Python reaproveita uma porta já usada
    por outro programa e as requisições caem no programa errado."""

    allow_reuse_address = False
    daemon_threads = True

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


PORTA_PADRAO = 8790
TENTATIVAS_PORTA = 10


def _abrir_servidor(porta_inicial: int, fixa: bool) -> tuple[ThreadingHTTPServer, App]:
    """Abre na porta pedida; se estiver ocupada (outro programa), tenta as seguintes."""
    ultima = None
    for porta in range(porta_inicial, porta_inicial + (1 if fixa else TENTATIVAS_PORTA)):
        app = App(porta)
        try:
            return _Servidor(("127.0.0.1", porta), criar_handler(app)), app
        except OSError as exc:
            ultima = exc
            print(f"Porta {porta} ocupada por outro programa; tentando a próxima…")
    raise SystemExit(f"Nenhuma porta livre a partir de {porta_inicial}: {ultima}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Plataforma local do Montador de Consultas.")
    p.add_argument("--porta", type=int, default=PORTA_PADRAO)
    p.add_argument("--porta-fixa", action="store_true", help="não tenta outra porta se a escolhida estiver ocupada")
    p.add_argument("--abrir", action="store_true", help="abre o navegador quando o servidor estiver pronto")
    a = p.parse_args(argv)
    for b in bancos.BANCOS:  # carrega cedo os catálogos que existirem
        if extrair.carregar_meta(b):
            montador.carregar_catalogo(b)
    srv, app = _abrir_servidor(a.porta, a.porta_fixa)
    url = f"http://127.0.0.1:{app.porta}"
    print(f"Montador de Consultas rodando em {url}  (feche esta janela ou Ctrl+C para parar)")
    if a.abrir:
        threading.Timer(0.5, webbrowser.open, args=(url,)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nEncerrado.")
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
