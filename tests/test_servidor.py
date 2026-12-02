"""Proteções do servidor local: Host, token, rotas, tamanho e SQL de escrita."""

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from plataforma import servidor


@pytest.fixture(scope="module")
def srv():
    app = servidor.App(0)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), servidor.criar_handler(app))
    porta = httpd.server_address[1]
    app.porta, app.hosts = porta, {f"127.0.0.1:{porta}", f"localhost:{porta}"}
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    yield app, porta
    httpd.shutdown()


def _req(porta, caminho, dados=None, token=None, host=None):
    corpo = None if dados is None else json.dumps(dados).encode()
    r = urllib.request.Request(f"http://127.0.0.1:{porta}{caminho}", data=corpo, method="POST" if corpo is not None else "GET")
    r.add_header("Content-Type", "application/json")
    if token:
        r.add_header("X-Token", token)
    if host:
        r.add_header("Host", host)
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def test_pagina_traz_token_e_cabecalhos_de_seguranca(srv):
    app, porta = srv
    st, corpo, cab = _req(porta, "/")
    assert st == 200 and app.token.encode() in corpo
    assert "default-src 'self'" in cab["Content-Security-Policy"]
    assert cab["X-Frame-Options"] == "DENY"


def test_api_sem_token_e_negada(srv):
    _, porta = srv
    st, corpo, _ = _req(porta, "/api/meta", {})
    assert st == 403 and "Token" in json.loads(corpo)["erro"]


def test_host_estranho_e_negado(srv):
    app, porta = srv
    st, _, _ = _req(porta, "/api/meta", {}, token=app.token, host="evil.example:80")
    assert st == 403






def test_salvar_recusa_sql_de_escrita(srv):
    app, porta = srv
    st, corpo, _ = _req(porta, "/api/salvar", {"nome": "x", "sql_final": "DROP TABLE t"}, token=app.token)
    assert st == 400




def test_rota_inexistente(srv):
    app, porta = srv
    st, _, _ = _req(porta, "/api/nada", {}, token=app.token)
    assert st == 404




def test_atualizar_devolve_novidades_e_bloqueia_concorrencia(srv, monkeypatch):
    app, porta = srv
    from catalogo import conceitos, extrair, juncoes, sensiveis
    antes = {"dbo.A": {"hash": "1", "colunas": [{"nome": "X"}]}}
    depois = {"dbo.A": {"hash": "2", "colunas": [{"nome": "X"}, {"nome": "NOVA"}]}, "dbo.B": {"hash": "3", "colunas": []}}
    estados = iter([antes, depois])
    monkeypatch.setattr(extrair, "carregar_schema_salvo", lambda *a, **k: next(estados))
    monkeypatch.setattr(extrair, "executar", lambda incremental, banco=None: {"ultima_varredura": "2026-10-09T10:00:00", "tabelas": 2, "views": 0, "colunas": 2})
    for mod in (sensiveis, conceitos, juncoes):
        monkeypatch.setattr(mod, "executar", lambda *a, **k: None)
    st, corpo, _ = _req(porta, "/api/atualizar", {}, token=app.token)
    d = json.loads(corpo)
    assert st == 200 and d["adicionadas"] == ["B"] and d["alteradas"] == ["A"] and d["colunas_novas"] == ["A.NOVA"]
    app.trava_atualizacao.acquire()
    try:
        st, corpo, _ = _req(porta, "/api/atualizar", {}, token=app.token)
        assert st == 400 and "andamento" in json.loads(corpo)["erro"]
    finally:
        app.trava_atualizacao.release()




def test_banco_invalido_e_400(srv):
    app, porta = srv
    st, corpo, _ = _req(porta, "/api/tabelas", {"banco": "master"}, token=app.token)
    assert st == 400 and "não configurado" in json.loads(corpo)["erro"]


