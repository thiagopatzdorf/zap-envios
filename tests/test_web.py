"""A camada HTTP é a superfície de ataque: cada teste leva o nome do abuso ou do defeito que impede."""
import http.client
import json
import re
import sys
import threading
from pathlib import Path
from urllib.parse import urlencode

import pytest

AQUI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AQUI))
import app as aplicacao
import contas as ct
import envio
import web

SENHA_DE_TESTE = b"s" * 40


class Resposta:
    def __init__(self, r: http.client.HTTPResponse):
        self.status, self.corpo = r.status, r.read().decode("utf-8", "replace")
        self.h = {k.lower(): v for k, v in r.getheaders()}
        self.set_cookie = [v for k, v in r.getheaders() if k.lower() == "set-cookie"]


class Cli:
    def __init__(self, porta: int):
        self.porta = porta

    def pedir(self, metodo: str, caminho: str, corpo=None, cab=None, bruto: bytes | None = None) -> Resposta:
        con = http.client.HTTPConnection("127.0.0.1", self.porta, timeout=5)
        h = dict(cab or {})
        dados = bruto
        if isinstance(corpo, dict):
            dados = urlencode(corpo).encode()
            h.setdefault("Content-Type", "application/x-www-form-urlencoded")
        try:
            con.request(metodo, caminho, body=dados, headers=h)
            return Resposta(con.getresponse())
        finally:
            con.close()


@pytest.fixture
def subir(tmp_path):
    abertos = []

    def _subir(base_url="", confiar_proxy=False, teto_contas=100_000, webhook_token=""):
        caixa = ct.EmissorSimulado()
        contas = ct.Contas(tmp_path / f"d{len(abertos)}", SENHA_DE_TESTE, teto_contas=teto_contas)
        fila = envio.Fila(tmp_path / f"d{len(abertos)}")
        ctx = web.Ctx(contas, caixa, base_url, confiar_proxy, web.carregar_css(), fila, webhook_token)
        srv = web.criar_servidor(ctx, "127.0.0.1", 0)
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        abertos.append(srv)
        cli = Cli(srv.server_address[1])
        cli.fila = fila
        return cli, caixa, contas
    yield _subir
    for s in abertos:
        s.shutdown()
        s.server_close()


def entrar(cli, caixa, email="ana@exemplo.com", cab=None):
    cli.pedir("POST", "/entrar", {"email": email}, cab)
    return cli.pedir("POST", "/codigo", {"email": email, "codigo": caixa.enviados[-1][1]}, cab)


def cookie_de(r: Resposta) -> dict:
    return {"Cookie": r.set_cookie[0].split(";")[0]}


# ---- o básico
def test_sonda_health_sem_login_responde_200_para_o_pod_nao_reiniciar(subir):
    cli, _, _ = subir()
    r = cli.pedir("GET", "/health")
    assert r.status == 200 and r.corpo == "ok"


def test_fluxo_completo_entrar_confirmar_ver_painel_e_sair(subir):
    cli, caixa, _ = subir()
    r = cli.pedir("POST", "/entrar", {"email": "Ana@Exemplo.com "})
    assert r.status == 200 and 'action="/codigo"' in r.corpo and len(caixa.enviados) == 1
    r = cli.pedir("POST", "/codigo", {"email": "ana@exemplo.com", "codigo": caixa.enviados[0][1]})
    assert r.status == 303 and r.h["location"] == "/painel"
    cab = cookie_de(r)
    painel = cli.pedir("GET", "/painel", cab=cab)
    assert painel.status == 200 and "Olá, " in painel.corpo and "Meus números" in painel.corpo
    r = cli.pedir("POST", "/sair", {}, cab)
    assert r.status == 303 and "Max-Age=0" in r.set_cookie[0]
    assert cli.pedir("GET", "/painel", cab=cab).status == 303  # o cookie velho não vale mais


def test_painel_sem_sessao_manda_para_entrar_e_logado_nao_volta_ao_formulario(subir):
    cli, caixa, _ = subir()
    r = cli.pedir("GET", "/painel")
    assert r.status == 303 and r.h["location"] == "/entrar"
    cab = cookie_de(entrar(cli, caixa))
    assert cli.pedir("GET", "/entrar", cab=cab).h["location"] == "/painel"
    assert cli.pedir("GET", "/", cab=cab).h["location"] == "/painel"


def test_codigo_errado_nao_cria_sessao_nem_cookie(subir):
    cli, caixa, _ = subir()
    cli.pedir("POST", "/entrar", {"email": "ana@exemplo.com"})
    errado = "000000" if caixa.enviados[0][1] != "000000" else "111111"
    r = cli.pedir("POST", "/codigo", {"email": "ana@exemplo.com", "codigo": errado})
    assert r.status == 400 and not r.set_cookie and "Código inválido ou expirado" in r.corpo


@pytest.mark.parametrize("cookie", ["zap_sessao=AAAAAAAAAAAAAAAAAAAAAAAAAAAA", "zap_sessao=<script>", "zap_sessao", "x=;;;", "zap_sessao=" + "a" * 500])
def test_cookie_forjado_ou_malformado_nao_vira_sessao_nem_derruba_o_servidor(subir, cookie):
    cli, _, _ = subir()
    assert cli.pedir("GET", "/painel", cab={"Cookie": cookie}).status == 303


def test_e_mail_novo_e_e_mail_com_conta_recebem_a_mesma_resposta(subir):
    cli, caixa, contas = subir()
    hora = [1_800_000_000.0]
    contas.agora = lambda: hora[0]  # a regra de 60 s entre pedidos vale, então o teste anda o relógio
    entrar(cli, caixa, "velha@exemplo.com")
    hora[0] += ct.REENVIO_MIN_S + 1
    novo = cli.pedir("POST", "/entrar", {"email": "nova@exemplo.com"})
    velho = cli.pedir("POST", "/entrar", {"email": "velha@exemplo.com"})
    assert novo.status == velho.status == 200
    assert novo.corpo.replace("nova@exemplo.com", "X") == velho.corpo.replace("velha@exemplo.com", "X")


def test_pedido_repetido_antes_de_60_segundos_recebe_429_com_retry_after(subir):
    cli, caixa, _ = subir()
    cli.pedir("POST", "/entrar", {"email": "ana@exemplo.com"})
    r = cli.pedir("POST", "/entrar", {"email": "ana@exemplo.com"})
    assert r.status == 429 and int(r.h["retry-after"]) > 0 and len(caixa.enviados) == 1


def test_e_mail_invalido_volta_400_sem_enviar(subir):
    cli, caixa, _ = subir()
    r = cli.pedir("POST", "/entrar", {"email": "sem-arroba"})
    assert r.status == 400 and not caixa.enviados


# ---- cabeçalhos, XSS e cookie
def test_toda_pagina_leva_csp_sem_inline_e_os_cabecalhos_de_seguranca(subir):
    cli, _, _ = subir()
    for caminho in ("/", "/entrar", "/nao-existe", "/static/estilo.css"):
        r = cli.pedir("GET", caminho)
        csp = r.h["content-security-policy"]
        assert "default-src 'none'" in csp and "unsafe-inline" not in csp and "frame-ancestors 'none'" in csp, caminho
        assert r.h["x-content-type-options"] == "nosniff" and r.h["x-frame-options"] == "DENY" and r.h["referrer-policy"] == "same-origin"
        assert "python" not in r.h.get("server", "").lower(), "o Server anuncia a versão do Python"


def test_html_das_paginas_nao_tem_script_estilo_nem_evento_inline(subir):
    cli, _, _ = subir()
    cli.pedir("POST", "/entrar", {"email": "ana@exemplo.com"})
    paginas = [cli.pedir("GET", "/").corpo, cli.pedir("GET", "/entrar").corpo,
               cli.pedir("POST", "/codigo", {"email": "ana@exemplo.com", "codigo": "000000"}).corpo]
    for p in paginas:
        assert not re.search(r"<script|\sstyle=|\son[a-z]+=", p, re.IGNORECASE)


def test_e_mail_com_html_volta_escapado_na_pagina_de_erro_e_na_de_codigo(subir):
    cli, _, _ = subir()
    xss = '"><script>alert(1)</script>'
    for r in (cli.pedir("POST", "/entrar", {"email": xss}),
              cli.pedir("POST", "/codigo", {"email": xss, "codigo": "000000"})):
        assert "<script>alert" not in r.corpo and "&lt;script&gt;" in r.corpo


def test_cookie_e_httponly_e_samesite_e_so_leva_secure_quando_o_app_e_https(subir):
    cli, caixa, _ = subir()
    c = entrar(cli, caixa).set_cookie[0]
    assert "HttpOnly" in c and "SameSite=Lax" in c and "Path=/" in c and "Secure" not in c
    base = "https://zap.exemplo.com"
    cli2, caixa2, _ = subir(base_url=base)
    r = entrar(cli2, caixa2, cab={"Origin": base})
    assert "Secure" in r.set_cookie[0] and "max-age=31536000" in r.h["strict-transport-security"].lower()


# ---- CSRF
def test_post_de_outra_origem_e_recusado_antes_de_mandar_qualquer_email(subir):
    cli, caixa, _ = subir()
    for cab in ({"Origin": "http://evil.example"}, {"Origin": "null"}, {"Sec-Fetch-Site": "cross-site"}):
        r = cli.pedir("POST", "/entrar", {"email": "ana@exemplo.com"}, cab)
        assert r.status == 403, cab
    assert caixa.enviados == []


def test_politica_de_referrer_nao_faz_o_navegador_mandar_origin_null_no_proprio_formulario(subir):
    # com `no-referrer` o Chrome e o Safari mandam `Origin: null` no POST da mesma página, e a conferência de
    # origem (que recusa null, com razão) barrava todo botão depois do login: conectar número, sair, campanha.
    cli, _, _ = subir()
    r = cli.pedir("GET", "/entrar")
    assert r.h["referrer-policy"] == "same-origin"


def test_post_da_mesma_origem_passa_e_com_base_url_o_esquema_tambem_conta(subir):
    cli, _, _ = subir()
    assert cli.pedir("POST", "/entrar", {"email": "ana@exemplo.com"}, {"Origin": f"http://127.0.0.1:{cli.porta}"}).status == 200
    base = "https://zap.exemplo.com"
    cli2, _, _ = subir(base_url=base)
    assert cli2.pedir("POST", "/entrar", {"email": "ana@exemplo.com"}, {"Origin": "http://zap.exemplo.com"}).status == 403
    assert cli2.pedir("POST", "/entrar", {"email": "ana@exemplo.com"}, {"Origin": base}).status == 200


# ---- IP e limites
def test_x_forwarded_for_falso_nao_fura_o_limite_por_ip(subir):
    cli, caixa, _ = subir()
    for i in range(ct.PEDIDOS_POR_IP_HORA):
        assert cli.pedir("POST", "/entrar", {"email": f"u{i}@exemplo.com"}, {"X-Forwarded-For": f"198.51.100.{i}"}).status == 200
    r = cli.pedir("POST", "/entrar", {"email": "u99@exemplo.com"}, {"X-Forwarded-For": "203.0.113.250"})
    assert r.status == 429 and len(caixa.enviados) == ct.PEDIDOS_POR_IP_HORA


def test_com_proxy_confiavel_o_limite_vale_por_cf_connecting_ip_e_valor_invalido_cai_no_socket(subir):
    cli, _, _ = subir(confiar_proxy=True)
    for i in range(ct.PEDIDOS_POR_IP_HORA + 2):  # IPs de cliente diferentes: ninguém é limitado pelo IP do túnel
        assert cli.pedir("POST", "/entrar", {"email": f"u{i}@exemplo.com"}, {"CF-Connecting-IP": f"198.51.100.{i}"}).status == 200
    cli2, _, _ = subir(confiar_proxy=True)
    for i in range(ct.PEDIDOS_POR_IP_HORA):
        cli2.pedir("POST", "/entrar", {"email": f"v{i}@exemplo.com"}, {"CF-Connecting-IP": "203.0.113.9"})
    assert cli2.pedir("POST", "/entrar", {"email": "v99@exemplo.com"}, {"CF-Connecting-IP": "203.0.113.9"}).status == 429
    cli3, _, _ = subir(confiar_proxy=True)
    for i in range(ct.PEDIDOS_POR_IP_HORA):
        cli3.pedir("POST", "/entrar", {"email": f"w{i}@exemplo.com"}, {"CF-Connecting-IP": "isso-nao-e-ip"})
    assert cli3.pedir("POST", "/entrar", {"email": "w99@exemplo.com"}, {"CF-Connecting-IP": "isso-nao-e-ip"}).status == 429


# ---- corpo e rotas
def test_corpo_grande_demais_tipo_errado_e_sem_tamanho_sao_recusados_sem_ler(subir):
    cli, caixa, _ = subir()
    assert cli.pedir("POST", "/entrar", bruto=b"email=" + b"a" * (web.CORPO_MAX + 1), cab={"Content-Type": "application/x-www-form-urlencoded"}).status == 413
    assert cli.pedir("POST", "/entrar", bruto=b'{"email":"a@b.co"}', cab={"Content-Type": "application/json"}).status == 415
    con = http.client.HTTPConnection("127.0.0.1", cli.porta, timeout=5)
    con.putrequest("POST", "/entrar")
    con.putheader("Content-Type", "application/x-www-form-urlencoded")
    con.endheaders()
    assert con.getresponse().status == 411
    con.close()
    assert caixa.enviados == []


def test_rotas_do_molde_que_expunham_o_estado_dos_segredos_nao_existem_mais(subir):
    cli, _, _ = subir()
    for caminho in ("/conectores", "/conectores/resend/testar", "/conectores/smtp/testar"):
        assert cli.pedir("GET", caminho).status == 404, caminho


def test_caminho_com_ponto_ponto_nao_le_arquivo_do_servidor(subir):
    cli, _, _ = subir()
    for caminho in ("/static/../app.py", "/static/%2e%2e/app.py", "/static/estilo.css/../../app.py", "/../app.py"):
        r = cli.pedir("GET", caminho)
        assert r.status == 404 and "def main" not in r.corpo, caminho


def test_metodo_nao_suportado_nao_responde_200(subir):
    cli, _, _ = subir()
    assert cli.pedir("PUT", "/entrar", {"email": "a@b.co"}).status in (405, 501)
    assert cli.pedir("DELETE", "/painel").status in (405, 501)


def test_erro_interno_devolve_500_generico_sem_pilha_nem_dado(subir):
    cli, _, contas = subir()

    def quebrado(token):
        raise RuntimeError("segredo-que-nao-pode-sair")
    contas.sessao = quebrado
    r = cli.pedir("GET", "/painel", cab={"Cookie": "zap_sessao=" + "a" * 30})
    assert r.status == 500 and "segredo-que-nao-pode-sair" not in r.corpo and "Traceback" not in r.corpo


def test_conexao_lenta_tem_tempo_limite_para_nao_segurar_o_servidor(subir):
    assert 0 < web.fazer_handler(web.Ctx(None, None)).timeout <= 30


# ---- avaliador de contraste (WCAG AA = 4,5:1), lido do próprio CSS
def _luz(hex_: str) -> float:
    c = [int(hex_[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _razao(a: str, b: str) -> float:
    la, lb = sorted((_luz(a), _luz(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def test_contraste_do_texto_e_dos_botoes_passa_de_4_5_no_claro_e_no_escuro():
    css = (AQUI / "static" / "estilo.css").read_text()
    claro, escuro = [dict(re.findall(r"--([a-z-]+):(#[0-9a-fA-F]{6})", b)) for b in re.findall(r":root\{([^}]*)\}", css)][:2]
    pares = [("texto", "cartao"), ("suave", "cartao"), ("suave", "fundo"), ("marca-texto", "marca"), ("marca", "cartao"), ("erro", "cartao")]
    for nome, t in (("claro", claro), ("escuro", escuro)):
        for a, b in pares:
            assert _razao(t[a], t[b]) >= 4.5, f"{nome}: {a} sobre {b} = {_razao(t[a], t[b]):.2f}"


# ---- imagem e ambiente
def test_dockerfile_leva_todos_os_modulos_o_css_e_o_disco_de_dados():
    d = (AQUI / "Dockerfile").read_text()
    ignorado = (AQUI / ".dockerignore").read_text().split()
    assert "COPY *.py" in d and "COPY static" in d and "DATA_DIR=/data" in d and "USER 10001" in d and "VOLUME /data" in d
    assert not {"*.py", "static", "static/", "app.py"} & set(ignorado), "o .dockerignore esconderia código do build"


def test_sem_segredo_o_app_nao_sobe_calado_e_so_em_modo_dev_gera_um_efemero(tmp_path, capsys):
    base = {"DATA_DIR": str(tmp_path), "SMTP_HOST": "h", "SMTP_USUARIO": "u", "SMTP_SENHA": "s", "EMAIL_FROM": "a@b.co"}
    with pytest.raises(RuntimeError):
        aplicacao.configurar(base)
    with pytest.raises(ValueError):
        aplicacao.configurar({**base, "ZAP_ENVIOS_SEGREDO": "curto"})
    assert isinstance(aplicacao.configurar({**base, "ZAP_ENVIOS_SEGREDO": "x" * 40}).emissor, ct.EmissorSMTP)
    dev = aplicacao.configurar({"DATA_DIR": str(tmp_path / "dev"), "ZAP_ENVIOS_SIMULAR_EMAIL": "1"})
    dev.emissor("ana@exemplo.com", "123456")
    assert "123456" in capsys.readouterr().err  # só em desenvolvimento o código vai ao terminal
    with pytest.raises(RuntimeError):
        aplicacao.configurar({"DATA_DIR": str(tmp_path / "x"), "ZAP_ENVIOS_SEGREDO": "x" * 40})  # sem e-mail nenhum


# ---- teto de contas na tela
def test_sem_teto_cheio_nao_ha_aviso_de_vagas_esgotadas(subir):
    cli, _, _ = subir()
    assert "esgotadas" not in cli.pedir("GET", "/").corpo


def test_com_o_teto_cheio_o_aviso_aparece_e_a_tela_e_igual_para_e_mail_novo_e_com_conta(subir):
    cli, caixa, contas = subir(teto_contas=1)
    hora = [1_800_000_000.0]
    contas.agora = lambda: hora[0]
    entrar(cli, caixa, "velha@exemplo.com")
    hora[0] += ct.REENVIO_MIN_S + 1
    assert "vagas estão esgotadas" in cli.pedir("GET", "/").corpo
    n = len(caixa.enviados)
    velho = cli.pedir("POST", "/entrar", {"email": "velha@exemplo.com"})
    novo = cli.pedir("POST", "/entrar", {"email": "nova@exemplo.com"})
    assert velho.status == novo.status == 200 and "vagas estão esgotadas" in novo.corpo
    assert novo.corpo.replace("nova@exemplo.com", "X") == velho.corpo.replace("velha@exemplo.com", "X"), "a tela distinguiria quem tem conta"
    assert len(caixa.enviados) == n + 1  # só a conta antiga recebeu e-mail


def test_codigo_emitido_antes_de_encher_nao_cria_conta_depois_de_cheio_e_vai_para_a_espera(subir):
    cli, caixa, contas = subir(teto_contas=1)
    cli.pedir("POST", "/entrar", {"email": "retardatario@exemplo.com"})
    codigo = caixa.enviados[-1][1]
    entrar(cli, caixa, "outra@exemplo.com")  # alguém ocupa a última vaga no meio
    r = cli.pedir("POST", "/codigo", {"email": "retardatario@exemplo.com", "codigo": codigo})
    assert r.status == 409 and "lista de espera" in r.corpo and not r.set_cookie
    assert contas.total() == 1 and contas.na_espera() == 1


def test_teto_de_contas_do_ambiente_tem_padrao_de_100_mil_e_recusa_valor_estranho(tmp_path):
    base = {"DATA_DIR": str(tmp_path), "ZAP_ENVIOS_SIMULAR_EMAIL": "1"}
    assert aplicacao.configurar(base).contas.teto_contas == 100_000
    assert aplicacao.configurar({**base, "DATA_DIR": str(tmp_path / "z"), "ZAP_ENVIOS_TETO_CONTAS": "0"}).contas.teto_contas == 0
    assert aplicacao.configurar({**base, "DATA_DIR": str(tmp_path / "y"), "ZAP_ENVIOS_TETO_CONTAS": "250"}).contas.teto_contas == 250
    for ruim in ("-5", "muitos", "", "1.5"):
        with pytest.raises(RuntimeError):
            aplicacao.configurar({**base, "DATA_DIR": str(tmp_path / "w"), "ZAP_ENVIOS_TETO_CONTAS": ruim})


# ---- webhook do SAIR (servidor para servidor, autenticado por token)
TOKEN = "t" * 40
NUMERO = "5511912345678"


def agenda_de_um(numero=NUMERO, rem="a"):
    import datetime as dt
    from zoneinfo import ZoneInfo
    quando = dt.datetime(2026, 11, 9, 10, 0, tzinfo=ZoneInfo("America/Sao_Paulo")).isoformat()
    return [{"numero": numero, "texto": "Oi\n\nResponda SAIR", "remetente": rem, "quando": quando}]


def evento_sair(instancia, texto="SAIR", numero=NUMERO):
    return {"event": "messages.upsert", "instance": instancia, "data": {"key": {"remoteJid": f"{numero}@s.whatsapp.net", "fromMe": False}, "message": {"conversation": texto}}}


def hook(cli, corpo, token=TOKEN, como="bearer", **kw):
    cab = {"Content-Type": "application/json"}
    caminho = "/webhook/evolution"
    if como == "bearer" and token is not None:
        cab["Authorization"] = f"Bearer {token}"
    elif como == "x" and token is not None:
        cab["X-Webhook-Token"] = token
    elif como == "query" and token is not None:
        caminho += f"?token={token}"
    return cli.pedir("POST", caminho, bruto=json.dumps(corpo).encode() if not isinstance(corpo, bytes) else corpo, cab=cab, **kw)


def test_sem_token_configurado_a_rota_do_webhook_nao_existe(subir):
    cli, _, _ = subir()
    assert hook(cli, {}, token="qualquer").status == 404


@pytest.mark.parametrize("token", [None, "", "errado", "t" * 39, "t" * 41, "T" * 40])
def test_webhook_com_token_ausente_ou_errado_e_recusado_e_nada_muda(subir, token):
    cli, _, _ = subir(webhook_token=TOKEN)
    cid = cli.fila.criar_campanha(1, "c", agenda_de_um())
    cli.fila.confirmar(cid, 1)
    r = hook(cli, evento_sair(envio.nome_da_instancia(1, "a")), token=token)
    assert r.status == 403 and cli.fila.saidas_do_usuario(1) == frozenset()


@pytest.mark.parametrize("como", ["bearer", "x", "query"])
def test_webhook_aceita_o_token_por_cabecalho_ou_por_query_e_registra_a_saida(subir, como):
    cli, _, _ = subir(webhook_token=TOKEN)
    cid = cli.fila.criar_campanha(1, "c", agenda_de_um())
    cli.fila.confirmar(cid, 1)
    r = hook(cli, evento_sair(envio.nome_da_instancia(1, "a")), como=como)
    assert r.status == 200 and json.loads(r.corpo) == {"ok": True, "resultado": "saida_registrada"}
    assert cli.fila.saidas_do_usuario(1) == {NUMERO} and cli.fila.plano(cid, 1)[0]["status"] == envio.CANCELADA


def test_webhook_nao_cancela_a_fila_de_outra_conta_nem_aceita_texto_que_nao_e_pedido(subir):
    cli, _, _ = subir(webhook_token=TOKEN)
    for u in (1, 2):
        cli.fila.confirmar(cli.fila.criar_campanha(u, "c", agenda_de_um()), u)
    assert json.loads(hook(cli, evento_sair(envio.nome_da_instancia(1, "a"), "tchau, obrigado")).corpo)["resultado"] == "sem_pedido"
    hook(cli, evento_sair(envio.nome_da_instancia(1, "a")))
    assert cli.fila.saidas_do_usuario(1) == {NUMERO} and cli.fila.saidas_do_usuario(2) == frozenset()


def test_webhook_com_corpo_grande_json_ruim_ou_sem_tamanho_e_recusado(subir):
    cli, _, _ = subir(webhook_token=TOKEN)
    assert hook(cli, b"x" * (web.WEBHOOK_CORPO_MAX + 1)).status == 413
    assert hook(cli, b"isto-nao-e-json").status == 400
    con = http.client.HTTPConnection("127.0.0.1", cli.porta, timeout=5)
    con.putrequest("POST", "/webhook/evolution")
    con.putheader("Authorization", f"Bearer {TOKEN}")
    con.endheaders()
    assert con.getresponse().status == 411
    con.close()


def test_webhook_nao_deixa_numero_nem_texto_no_log_do_servidor(subir, capsys):
    cli, _, _ = subir(webhook_token=TOKEN)
    cli.fila.confirmar(cli.fila.criar_campanha(1, "c", agenda_de_um()), 1)
    hook(cli, evento_sair(envio.nome_da_instancia(1, "a")), como="query")
    saida = capsys.readouterr().out
    assert "webhook: saida_registrada" in saida
    assert NUMERO not in saida and "SAIR" not in saida and TOKEN not in saida and "z_" not in saida


def test_webhook_nao_depende_de_cookie_nem_de_origin_e_nao_cria_sessao(subir):
    cli, _, contas = subir(webhook_token=TOKEN)
    r = hook(cli, evento_sair("z_qualquer"))
    assert r.status == 200 and not r.set_cookie and contas.total() == 0


def test_token_do_webhook_curto_recusa_subir_e_sem_token_o_app_sobe_sem_a_rota(tmp_path):
    base = {"DATA_DIR": str(tmp_path), "ZAP_ENVIOS_SIMULAR_EMAIL": "1"}
    with pytest.raises(RuntimeError):
        aplicacao.configurar({**base, "ZAP_ENVIOS_WEBHOOK_TOKEN": "curto"})
    sem = aplicacao.configurar({**base, "DATA_DIR": str(tmp_path / "a")})
    assert sem.webhook_token == "" and sem.fila is not None
    assert aplicacao.configurar({**base, "DATA_DIR": str(tmp_path / "b"), "ZAP_ENVIOS_WEBHOOK_TOKEN": TOKEN}).webhook_token == TOKEN
