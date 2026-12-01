"""Entrar com o Google: cada teste leva o nome do abuso ou do defeito que impede. O Google é falso (sem rede)."""
import sys
import threading
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

AQUI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AQUI))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_web import SENHA_DE_TESTE, Cli

import app as aplicacao
import contas as ct
import envio
import oauth
import web


class GoogleFalso:
    """Responde à troca do código e ao userinfo; guarda o que recebeu para o teste conferir o PKCE."""

    def __init__(self, email="ana@gmail.com", verificado=True, codigo_bom="cod-ok"):
        self.email, self.verificado, self.codigo_bom, self.trocas = email, verificado, codigo_bom, []

    def __call__(self, req):
        if req.full_url == oauth.TOKEN:
            corpo = parse_qs(req.data.decode())
            self.trocas.append(corpo)
            if corpo["code"][0] != self.codigo_bom:
                raise oauth.GoogleRecusado("O Google recusou o login. Tente de novo.")
            return {"access_token": "at"}
        return {"email": self.email, "email_verified": self.verificado}


@pytest.fixture
def subir(tmp_path):
    abertos = []

    def _subir(google=None, teto_contas=100_000):
        contas = ct.Contas(tmp_path / f"d{len(abertos)}", SENHA_DE_TESTE, teto_contas=teto_contas)
        g = oauth.Google("cid", "segredo", "http://127.0.0.1", http=google) if google else None
        ctx = web.Ctx(contas, ct.EmissorSimulado(), "", False, web.carregar_css(), envio.Fila(tmp_path / f"d{len(abertos)}"), google=g)
        srv = web.criar_servidor(ctx, "127.0.0.1", 0)
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        abertos.append(srv)
        return Cli(srv.server_address[1]), contas
    yield _subir
    for s in abertos:
        s.shutdown()
        s.server_close()


def ida(cli):
    """Clica no botão: devolve (state que foi ao Google, cookie que o navegador guardou, query inteira)."""
    r = cli.pedir("GET", "/entrar/google")
    assert r.status == 303
    q = parse_qs(urlsplit(r.h["location"]).query)
    return q["state"][0], r.set_cookie[0].split(";")[0], q


def volta(cli, state, cookie, code="cod-ok"):
    return cli.pedir("GET", "/entrar/google/retorno?" + urlencode({"code": code, "state": state}), cab={"Cookie": cookie})


def test_sem_credenciais_do_google_o_botao_nao_aparece_e_a_rota_nao_existe(subir):
    cli, _ = subir()
    assert "/entrar/google" not in cli.pedir("GET", "/").corpo
    assert "/entrar/google" not in cli.pedir("GET", "/entrar").corpo
    assert cli.pedir("GET", "/entrar/google").status == 404


def test_com_credenciais_o_botao_do_google_aparece_no_inicio_e_no_entrar(subir):
    cli, _ = subir(GoogleFalso())
    assert 'href="/entrar/google"' in cli.pedir("GET", "/").corpo
    assert 'href="/entrar/google"' in cli.pedir("GET", "/entrar").corpo


def test_ida_ao_google_leva_pkce_s256_e_o_verificador_fica_so_no_cookie_httponly(subir):
    cli, _ = subir(GoogleFalso())
    r = cli.pedir("GET", "/entrar/google")
    q = parse_qs(urlsplit(r.h["location"]).query)
    assert r.h["location"].startswith(oauth.AUTH)
    assert q["code_challenge_method"] == ["S256"] and q["redirect_uri"] == ["http://127.0.0.1/entrar/google/retorno"]
    cookie = r.set_cookie[0]
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie and "Path=/entrar/google" in cookie
    verificador = cookie.split(";")[0].split("=", 1)[1].split(".", 1)[1]
    assert verificador not in r.h["location"]


def test_fluxo_completo_google_cria_a_conta_abre_sessao_e_o_verificador_certo_vai_na_troca(subir):
    g = GoogleFalso()
    cli, contas = subir(g)
    state, cookie, _ = ida(cli)
    r = volta(cli, state, cookie)
    assert r.status == 303 and r.h["location"] == "/painel"
    sessao = next(c for c in r.set_cookie if c.startswith(web.COOKIE + "=")).split(";")[0]
    assert cli.pedir("GET", "/painel", cab={"Cookie": sessao}).status == 200
    assert g.trocas[0]["code_verifier"][0] == cookie.split(".", 1)[1]
    assert contas.total() == 1
    assert any(c.startswith(web.COOKIE_GOOGLE + "=;") and "Max-Age=0" in c for c in r.set_cookie)


def test_retorno_com_state_de_outra_pessoa_nao_loga_a_vitima_na_conta_do_atacante(subir):
    cli, contas = subir(GoogleFalso())
    _, cookie_vitima, _ = ida(cli)
    state_atacante, _, _ = ida(cli)
    r = volta(cli, state_atacante, cookie_vitima)
    assert r.status == 400 and not any(c.startswith(web.COOKIE + "=") for c in r.set_cookie)
    assert contas.total() == 0


def test_retorno_sem_cookie_de_estado_e_recusado(subir):
    cli, contas = subir(GoogleFalso())
    state, _, _ = ida(cli)
    assert cli.pedir("GET", "/entrar/google/retorno?" + urlencode({"code": "cod-ok", "state": state})).status == 400
    assert contas.total() == 0


def test_conta_google_com_email_nao_verificado_nao_vira_conta_com_o_email_de_outra_pessoa(subir):
    cli, contas = subir(GoogleFalso(email="dono@empresa.com", verificado=False))
    state, cookie, _ = ida(cli)
    r = volta(cli, state, cookie)
    assert r.status == 400 and "verificado" in r.corpo
    assert contas.total() == 0


def test_codigo_recusado_pelo_google_volta_ao_entrar_sem_sessao(subir):
    cli, contas = subir(GoogleFalso())
    state, cookie, _ = ida(cli)
    r = volta(cli, state, cookie, code="codigo-falso")
    assert r.status == 400 and contas.total() == 0


def test_google_nao_fura_o_teto_de_contas_e_manda_para_a_lista_de_espera(subir):
    cli, contas = subir(GoogleFalso(), teto_contas=0)
    state, cookie, _ = ida(cli)
    r = volta(cli, state, cookie)
    assert r.status == 409 and contas.total() == 0 and contas.na_espera() == 1


def test_mesmo_email_por_google_e_por_codigo_e_a_mesma_conta(subir):
    cli, contas = subir(GoogleFalso(email="Ana@Gmail.com"))
    state, cookie, _ = ida(cli)
    volta(cli, state, cookie)
    contas.entrar_verificado("ana@gmail.com")
    assert contas.total() == 1


@pytest.mark.parametrize("env", [
    {"GOOGLE_CLIENT_ID": "c", "GOOGLE_CLIENT_SECRET": "s"},  # sem BASE_URL o redirect não existe
    {"GOOGLE_CLIENT_ID": "c", "GOOGLE_CLIENT_SECRET": "s", "BASE_URL": "http://x.io"},  # Google não aceita redirect http
    {"GOOGLE_CLIENT_ID": "c", "BASE_URL": "https://x.io"},
])
def test_google_so_liga_com_id_segredo_e_base_https(env):
    assert oauth.do_ambiente(env) is None


def test_segredo_do_google_nao_aparece_no_repr(tmp_path):
    g = oauth.do_ambiente({"GOOGLE_CLIENT_ID": "c", "GOOGLE_CLIENT_SECRET": "segredo-xyz", "BASE_URL": "https://x.io"})
    assert g is not None and "segredo-xyz" not in repr(g)
    ctx = aplicacao.configurar({"ZAP_ENVIOS_SIMULAR_EMAIL": "1", "DATA_DIR": str(tmp_path), "BASE_URL": "https://x.io",
                                "GOOGLE_CLIENT_ID": "c", "GOOGLE_CLIENT_SECRET": "segredo-xyz"})
    assert ctx.google is not None and "segredo-xyz" not in repr(ctx)
