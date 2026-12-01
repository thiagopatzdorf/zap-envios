"""Cada teste leva o nome do abuso ou do defeito que impede."""
import sqlite3
import sys
import threading
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import contas as ct

SEGREDO = b"s" * 40
IP = "203.0.113.7"


class Relogio:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t

    def avanca(self, s):
        self.t += s


@pytest.fixture
def rel():
    return Relogio()


@pytest.fixture
def contas(tmp_path, rel):
    return ct.Contas(tmp_path, SEGREDO, rel)


@pytest.fixture
def caixa():
    return ct.EmissorSimulado()


def codigo_de(caixa, email=None):
    return [c for e, c in caixa.enviados if email is None or e == email][-1]


def entrar(contas, caixa, email="ana@exemplo.com", ip=IP):
    contas.pedir_codigo(email, ip, caixa)
    return contas.confirmar_codigo(email, codigo_de(caixa), ip)


# ---- e-mail
def test_gmail_com_ponto_e_alias_cai_na_mesma_conta_para_nao_burlar_a_cota():
    assert ct.normalizar_email(" A.B+promo@Gmail.com ") == "ab@gmail.com"
    assert ct.normalizar_email("x+1@outlook.com") == "x@outlook.com"
    assert ct.normalizar_email("a+1@dominio-proprio.com") == "a+1@dominio-proprio.com"


def test_email_invalido_nao_envia_nem_gasta_cota(contas, caixa):
    for ruim in ("", "sem-arroba", "a@b", "a b@c.com", "@x.com", "+@gmail.com", "a@" + "x" * 300 + ".com"):
        with pytest.raises(ct.LoginRecusado) as e:
            contas.pedir_codigo(ruim, IP, caixa)
        assert e.value.codigo == "email_invalido"
    assert caixa.enviados == []


# ---- código
def test_codigo_certo_cria_conta_com_nome_de_passaro_e_sessao_valida(contas, caixa):
    r = entrar(contas, caixa)
    assert r["novo"] is True
    assert any(r["usuario"]["usuario"].startswith(p + "-") for p in ct.PASSAROS)
    assert contas.sessao(r["token"])["usuario"] == r["usuario"]["usuario"]


def test_segundo_login_do_mesmo_email_entra_na_mesma_conta(contas, caixa, rel):
    a = entrar(contas, caixa)
    rel.avanca(ct.REENVIO_MIN_S + 1)
    b = entrar(contas, caixa, "ANA@exemplo.com ")
    assert b["novo"] is False and b["usuario"] == a["usuario"]


def test_codigo_errado_cinco_vezes_queima_o_codigo_e_o_certo_depois_nao_vale(contas, caixa):
    contas.pedir_codigo("ana@exemplo.com", IP, caixa)
    certo = codigo_de(caixa)
    errado = "000000" if certo != "000000" else "111111"
    for _ in range(ct.CODIGO_TENTATIVAS):
        with pytest.raises(ct.LoginRecusado):
            contas.confirmar_codigo("ana@exemplo.com", errado, IP)
    with pytest.raises(ct.LoginRecusado):
        contas.confirmar_codigo("ana@exemplo.com", certo, IP)


def test_codigo_expirado_e_recusado(contas, caixa, rel):
    contas.pedir_codigo("ana@exemplo.com", IP, caixa)
    rel.avanca(ct.CODIGO_VALIDADE_S + 1)
    with pytest.raises(ct.LoginRecusado):
        contas.confirmar_codigo("ana@exemplo.com", codigo_de(caixa), IP)


def test_codigo_so_vale_uma_vez(contas, caixa):
    contas.pedir_codigo("ana@exemplo.com", IP, caixa)
    c = codigo_de(caixa)
    contas.confirmar_codigo("ana@exemplo.com", c, IP)
    with pytest.raises(ct.LoginRecusado):
        contas.confirmar_codigo("ana@exemplo.com", c, IP)


def test_pedido_novo_invalida_o_codigo_anterior(contas, caixa, rel):
    contas.pedir_codigo("ana@exemplo.com", IP, caixa)
    velho = codigo_de(caixa)
    rel.avanca(ct.REENVIO_MIN_S + 1)
    contas.pedir_codigo("ana@exemplo.com", IP, caixa)
    while codigo_de(caixa) == velho:  # 1 chance em 1 milhão; sem isso o teste não provaria nada nesse caso
        rel.avanca(ct.REENVIO_MIN_S + 1)
        contas.pedir_codigo("ana@exemplo.com", IP, caixa)
    with pytest.raises(ct.LoginRecusado):
        contas.confirmar_codigo("ana@exemplo.com", velho, IP)


def test_codigo_novo_queimado_por_erros_nao_ressuscita_o_codigo_antigo(contas, caixa, rel):
    contas.pedir_codigo("ana@exemplo.com", IP, caixa)
    velho = codigo_de(caixa)
    rel.avanca(ct.REENVIO_MIN_S + 1)
    contas.pedir_codigo("ana@exemplo.com", IP, caixa)
    novo = codigo_de(caixa)
    chute = next(c for c in ("000000", "111111", "222222") if c not in (velho, novo))
    for _ in range(ct.CODIGO_TENTATIVAS):
        with pytest.raises(ct.LoginRecusado):
            contas.confirmar_codigo("ana@exemplo.com", chute, IP)
    if velho != novo:
        with pytest.raises(ct.LoginRecusado):  # sem a invalidação, o antigo voltaria a ser o "último válido"
            contas.confirmar_codigo("ana@exemplo.com", velho, IP)


@pytest.mark.parametrize("lixo", ["", "12345", "1234567", "abcdef", "12 456", None])
def test_codigo_fora_do_formato_e_recusado_sem_consultar_o_banco(contas, caixa, lixo):
    contas.pedir_codigo("ana@exemplo.com", IP, caixa)
    with pytest.raises(ct.LoginRecusado):
        contas.confirmar_codigo("ana@exemplo.com", lixo, IP)


def test_mensagem_de_erro_e_igual_para_email_sem_pedido_e_codigo_errado(contas, caixa):
    contas.pedir_codigo("ana@exemplo.com", IP, caixa)
    with pytest.raises(ct.LoginRecusado) as a:
        contas.confirmar_codigo("ana@exemplo.com", "000000" if codigo_de(caixa) != "000000" else "111111", IP)
    with pytest.raises(ct.LoginRecusado) as b:
        contas.confirmar_codigo("outra@exemplo.com", "123456", IP)
    assert (a.value.codigo, a.value.mensagem) == (b.value.codigo, b.value.mensagem)


def test_pedido_de_codigo_responde_igual_para_email_novo_e_com_conta(contas, caixa, rel):
    novo = contas.pedir_codigo("nova@exemplo.com", IP, caixa)
    entrar(contas, caixa, "velha@exemplo.com")
    rel.avanca(ct.REENVIO_MIN_S + 1)
    velho = contas.pedir_codigo("velha@exemplo.com", IP, caixa)
    assert novo == velho


# ---- limites
def test_reenvio_antes_de_60_segundos_e_recusado_com_o_tempo_que_falta(contas, caixa, rel):
    contas.pedir_codigo("ana@exemplo.com", IP, caixa)
    rel.avanca(10)
    with pytest.raises(ct.LoginRecusado) as e:
        contas.pedir_codigo("ana@exemplo.com", IP, caixa)
    assert e.value.codigo == "aguarde" and 45 <= e.value.espere_s <= 51
    assert len(caixa.enviados) == 1


def test_sexto_pedido_na_hora_para_o_mesmo_email_nao_manda_e_o_relogio_libera_depois(contas, caixa, rel):
    for _ in range(ct.PEDIDOS_POR_EMAIL_HORA):
        contas.pedir_codigo("ana@exemplo.com", IP, caixa)
        rel.avanca(ct.REENVIO_MIN_S + 1)
    with pytest.raises(ct.LoginRecusado) as e:
        contas.pedir_codigo("ana@exemplo.com", IP, caixa)
    assert e.value.codigo == "muitos_pedidos" and len(caixa.enviados) == ct.PEDIDOS_POR_EMAIL_HORA
    rel.avanca(ct.HORA)
    contas.pedir_codigo("ana@exemplo.com", IP, caixa)


def test_mesmo_ip_nao_pede_codigo_para_21_emails_diferentes_na_hora(contas, caixa):
    for i in range(ct.PEDIDOS_POR_IP_HORA):
        contas.pedir_codigo(f"u{i}@exemplo.com", IP, caixa)
    with pytest.raises(ct.LoginRecusado) as e:
        contas.pedir_codigo("u99@exemplo.com", IP, caixa)
    assert e.value.codigo == "muitos_pedidos"
    contas.pedir_codigo("u99@exemplo.com", "198.51.100.9", caixa)  # outro IP segue livre


def test_ip_nao_chuta_codigo_de_varios_emails_acima_do_limite_de_confirmacoes(contas, caixa):
    for _ in range(ct.CONFIRMACOES_POR_IP_HORA):
        with pytest.raises(ct.LoginRecusado):
            contas.confirmar_codigo("ana@exemplo.com", "123456", IP)
    with pytest.raises(ct.LoginRecusado) as e:
        contas.confirmar_codigo("ana@exemplo.com", "123456", IP)
    assert e.value.codigo == "muitos_pedidos"


# ---- envio e armazenamento
def test_falha_no_envio_nao_deixa_codigo_valendo_e_avisa(contas):
    def quebrado(email, codigo):
        raise RuntimeError("smtp fora")
    gravado = []

    def espia(email, codigo):
        gravado.append(codigo)
        quebrado(email, codigo)
    with pytest.raises(ct.LoginRecusado) as e:
        contas.pedir_codigo("ana@exemplo.com", IP, espia)
    assert e.value.codigo == "envio_falhou"
    with pytest.raises(ct.LoginRecusado):
        contas.confirmar_codigo("ana@exemplo.com", gravado[0], IP)


def test_banco_nao_guarda_codigo_token_nem_ip_em_claro(contas, caixa, tmp_path):
    r = entrar(contas, caixa, ip="203.0.113.77")
    bruto = ""
    con = sqlite3.connect(contas.db)
    for (tabela,) in con.execute("select name from sqlite_master where type='table'").fetchall():
        bruto += repr(con.execute(f"select * from {tabela}").fetchall())
    con.close()
    assert codigo_de(caixa) not in bruto.replace(contas._h("cod", "ana@exemplo.com", codigo_de(caixa)), "")
    assert r["token"] not in bruto and "203.0.113.77" not in bruto


def test_segredo_curto_e_recusado(tmp_path):
    with pytest.raises(ValueError):
        ct.Contas(tmp_path, b"curto")


def test_codigo_de_outro_servidor_com_outro_segredo_nao_vale(tmp_path, caixa, rel):
    a = ct.Contas(tmp_path, SEGREDO, rel)
    a.pedir_codigo("ana@exemplo.com", IP, caixa)
    b = ct.Contas(tmp_path, b"x" * 40, rel)
    with pytest.raises(ct.LoginRecusado):
        b.confirmar_codigo("ana@exemplo.com", codigo_de(caixa), IP)


# ---- sessão
def test_sessao_expira_depois_de_30_dias_e_sair_derruba_na_hora(contas, caixa, rel):
    r = entrar(contas, caixa)
    contas.sair(r["token"])
    assert contas.sessao(r["token"]) is None
    rel.avanca(ct.REENVIO_MIN_S + 1)
    r2 = entrar(contas, caixa)
    rel.avanca(ct.SESSAO_VALIDADE_S + 1)
    assert contas.sessao(r2["token"]) is None
    assert contas.sessao("") is None and contas.sessao("token-que-nao-existe") is None


def test_nomes_de_usuario_nunca_se_repetem_mesmo_com_poucos_passaros(contas, caixa, rel, monkeypatch):
    monkeypatch.setattr(ct, "PASSAROS", ("sabia",))
    monkeypatch.setattr(ct, "ADJETIVOS", ("azul",))
    nomes = set()
    for i in range(8):
        nomes.add(entrar(contas, caixa, f"p{i}@exemplo.com", ip=f"198.51.100.{i}")["usuario"]["usuario"])
    assert len(nomes) == 8 and "sabia-azul" in nomes


# ---- Resend e ambiente
def test_resend_manda_o_codigo_com_a_chave_so_no_cabecalho_e_nao_a_expoe_no_repr():
    vistos = []

    def transporte(req: urllib.request.Request) -> int:
        vistos.append(req)
        return 200
    em = ct.EmissorResend("re_chave_secreta_de_teste", "zap <nao-responda@exemplo.com>", transporte)
    em("ana@exemplo.com", "482913")
    req = vistos[0]
    assert req.full_url == "https://api.resend.com/emails" and req.get_header("Authorization") == "Bearer re_chave_secreta_de_teste"
    assert req.get_header("User-agent")  # sem User-Agent o Cloudflare do Resend recusa
    assert b"482913" in req.data and b"re_chave_secreta_de_teste" not in req.data
    assert "re_chave_secreta_de_teste" not in repr(em)


def test_resend_com_erro_http_levanta_sem_vazar_chave_nem_codigo():
    em = ct.EmissorResend("re_chave_secreta_de_teste", "zap <a@b.co>", lambda req: 403)
    with pytest.raises(RuntimeError) as e:
        em("ana@exemplo.com", "482913")
    assert "re_chave" not in str(e.value) and "482913" not in str(e.value)


class ConexaoFalsa:
    """Imita smtplib.SMTP_SSL: guarda o login e a mensagem; `recusados` simula destinatário recusado."""

    def __init__(self, recusados=None, falha_login=None):
        self.recusados, self.falha_login, self.login_com, self.mensagem = recusados or {}, falha_login, None, None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def login(self, usuario, senha):
        if self.falha_login:
            raise self.falha_login
        self.login_com = (usuario, senha)

    def send_message(self, m):
        self.mensagem = m
        return self.recusados


def test_smtp_manda_o_codigo_com_login_e_marca_o_e_mail_como_automatico():
    con = ConexaoFalsa()
    em = ct.EmissorSMTP("mail.exemplo.com", 465, "envios@exemplo.com", "senha-de-teste-xyz", "zap <envios@exemplo.com>", lambda: con)
    em("ana@exemplo.com", "482913")
    assert con.login_com == ("envios@exemplo.com", "senha-de-teste-xyz")
    assert con.mensagem["To"] == "ana@exemplo.com" and "482913" in con.mensagem["Subject"]
    assert "482913" in con.mensagem.get_content() and con.mensagem["Auto-Submitted"] == "auto-generated"
    assert con.mensagem["Message-ID"].endswith("@exemplo.com>")


def test_smtp_que_recusa_o_destinatario_levanta_sem_vazar_senha_nem_codigo():
    con = ConexaoFalsa(recusados={"ana@exemplo.com": (550, b"no")})
    em = ct.EmissorSMTP("h", 465, "u", "senha-de-teste-xyz", "zap <a@b.co>", lambda: con)
    with pytest.raises(RuntimeError) as e:
        em("ana@exemplo.com", "482913")
    assert "senha-de-teste" not in str(e.value) and "482913" not in str(e.value)
    assert "senha-de-teste" not in repr(em)


def test_falha_de_login_no_smtp_nao_deixa_codigo_valendo(contas):
    import smtplib
    em = ct.EmissorSMTP("h", 465, "u", "p", "zap <a@b.co>", lambda: ConexaoFalsa(falha_login=smtplib.SMTPAuthenticationError(535, b"x")))
    with pytest.raises(ct.LoginRecusado) as e:
        contas.pedir_codigo("ana@exemplo.com", IP, em)
    assert e.value.codigo == "envio_falhou"
    with pytest.raises(ct.LoginRecusado):
        contas.confirmar_codigo("ana@exemplo.com", "000000", IP)


def test_smtp_proprio_tem_precedencia_sobre_resend_e_porta_invalida_nao_sobe():
    smtp = {"SMTP_HOST": "mail.exemplo.com", "SMTP_USUARIO": "u", "SMTP_SENHA": "s", "EMAIL_FROM": "a@b.co"}
    ambos = {**smtp, "RESEND_API_KEY": "k"}
    assert isinstance(ct.emissor_do_ambiente(ambos), ct.EmissorSMTP)
    assert ct.emissor_do_ambiente(smtp).porta == 465
    assert ct.emissor_do_ambiente({**smtp, "SMTP_PORTA": "587"}).porta == 587
    with pytest.raises(RuntimeError):
        ct.emissor_do_ambiente({**smtp, "SMTP_PORTA": "abc"})
    sem_senha = {k: v for k, v in smtp.items() if k != "SMTP_SENHA"}
    with pytest.raises(RuntimeError):
        ct.emissor_do_ambiente(sem_senha)  # SMTP pela metade não cai calado no simulado


def test_sem_chave_do_resend_o_app_nao_sobe_calado_e_so_simula_com_pedido_explicito():
    with pytest.raises(RuntimeError):
        ct.emissor_do_ambiente({})
    assert isinstance(ct.emissor_do_ambiente({"ZAP_ENVIOS_SIMULAR_EMAIL": "1"}), ct.EmissorSimulado)
    assert isinstance(ct.emissor_do_ambiente({"RESEND_API_KEY": "k", "EMAIL_FROM": "a@b.co"}), ct.EmissorResend)


# ---- teto de contas e lista de espera
def test_teto_cheio_recusa_conta_nova_poe_na_espera_e_nao_gasta_e_mail(tmp_path, rel, caixa):
    c = ct.Contas(tmp_path, SEGREDO, rel, teto_contas=2)
    entrar(c, caixa, "a@exemplo.com", "198.51.100.1")
    entrar(c, caixa, "b@exemplo.com", "198.51.100.2")
    assert c.lotada() and c.total() == 2
    antes = len(caixa.enviados)
    r = c.pedir_codigo("nova@exemplo.com", "198.51.100.3", caixa)
    assert r == {"ok": True, "valido_por_s": ct.CODIGO_VALIDADE_S} and len(caixa.enviados) == antes
    assert c.na_espera() == 1 and c.total() == 2
    with pytest.raises(ct.LoginRecusado):
        c.confirmar_codigo("nova@exemplo.com", "123456", "198.51.100.3")


def test_quem_ja_tem_conta_continua_entrando_com_o_teto_cheio(tmp_path, rel, caixa):
    c = ct.Contas(tmp_path, SEGREDO, rel, teto_contas=1)
    primeiro = entrar(c, caixa, "a@exemplo.com")
    assert c.lotada()
    rel.avanca(ct.REENVIO_MIN_S + 1)
    de_novo = entrar(c, caixa, "a@exemplo.com")
    assert de_novo["novo"] is False and de_novo["usuario"] == primeiro["usuario"]


def test_com_o_teto_cheio_a_resposta_do_pedido_e_igual_para_e_mail_novo_e_com_conta(tmp_path, rel, caixa):
    c = ct.Contas(tmp_path, SEGREDO, rel, teto_contas=1)
    entrar(c, caixa, "velha@exemplo.com")
    rel.avanca(ct.REENVIO_MIN_S + 1)
    n = len(caixa.enviados)
    antigo = c.pedir_codigo("velha@exemplo.com", IP, caixa)
    novo = c.pedir_codigo("nova@exemplo.com", IP, caixa)
    assert antigo == novo, "a resposta distinguiria quem tem conta"
    assert len(caixa.enviados) == n + 1  # só quem tem conta recebe o código


def test_corrida_pelas_ultimas_vagas_nunca_passa_do_teto(tmp_path, rel, caixa):
    ct.Contas(tmp_path, SEGREDO, rel, teto_contas=3)
    emails = [f"u{i}@exemplo.com" for i in range(10)]
    pedidor = ct.Contas(tmp_path, SEGREDO, rel, teto_contas=3)
    for i, e in enumerate(emails):  # todos pedem com o teto ainda vazio: todos recebem código
        pedidor.pedir_codigo(e, f"198.51.100.{i}", caixa)
    codigos = dict(caixa.enviados)
    resultados, barreira = [], threading.Barrier(10)

    def confirma(i, e):
        c = ct.Contas(tmp_path, SEGREDO, rel, teto_contas=3)
        barreira.wait()
        try:
            c.confirmar_codigo(e, codigos[e], f"198.51.100.{i}")
            resultados.append("entrou")
        except ct.LoginRecusado as x:
            resultados.append(x.codigo)
    ts = [threading.Thread(target=confirma, args=(i, e)) for i, e in enumerate(emails)]
    [x.start() for x in ts]
    [x.join() for x in ts]
    assert resultados.count("entrou") == 3 and resultados.count("lotado") == 7, resultados
    assert pedidor.total() == 3 and pedidor.na_espera() == 7


def test_teto_zero_fecha_o_cadastro_mas_nao_derruba_quem_ja_tem_conta(tmp_path, rel, caixa):
    entrar(ct.Contas(tmp_path, SEGREDO, rel), caixa, "a@exemplo.com")
    fechada = ct.Contas(tmp_path, SEGREDO, rel, teto_contas=0)
    rel.avanca(ct.REENVIO_MIN_S + 1)
    assert entrar(fechada, caixa, "a@exemplo.com")["novo"] is False
    n = len(caixa.enviados)
    fechada.pedir_codigo("nova@exemplo.com", "198.51.100.9", caixa)
    assert len(caixa.enviados) == n and fechada.na_espera() == 1


def test_teto_negativo_e_recusado(tmp_path):
    with pytest.raises(ValueError):
        ct.Contas(tmp_path, SEGREDO, teto_contas=-1)


def test_lista_de_espera_nao_duplica_o_e_mail_e_a_entrada_some_em_180_dias(tmp_path, rel, caixa):
    c = ct.Contas(tmp_path, SEGREDO, rel, teto_contas=0)
    c.pedir_codigo("velho@exemplo.com", "198.51.100.1", caixa)
    rel.avanca(ct.REENVIO_MIN_S + 1)
    c.pedir_codigo("velho@exemplo.com", "198.51.100.1", caixa)
    assert c.na_espera() == 1
    rel.avanca(100 * 86400)  # literal de propósito: 100 dias depois a entrada ainda tem de estar lá
    c.pedir_codigo("meio@exemplo.com", "198.51.100.3", caixa)
    assert c.na_espera() == 2
    rel.avanca(81 * 86400)  # 181 dias da primeira entrada
    c.pedir_codigo("outro@exemplo.com", "198.51.100.2", caixa)  # qualquer pedido faz a limpeza
    con = sqlite3.connect(c.db)
    assert sorted(r[0] for r in con.execute("select email from espera")) == ["meio@exemplo.com", "outro@exemplo.com"]
    con.close()


def test_lista_de_espera_guarda_so_o_e_mail_e_a_data_sem_ip_nem_codigo(tmp_path, rel, caixa):
    c = ct.Contas(tmp_path, SEGREDO, rel, teto_contas=0)
    c.pedir_codigo("a@exemplo.com", "203.0.113.55", caixa)
    con = sqlite3.connect(c.db)
    assert [r[1] for r in con.execute("pragma table_info(espera)")] == ["email", "criada_em"]
    assert "203.0.113.55" not in repr(con.execute("select * from espera").fetchall())
    con.close()


def test_lista_de_espera_tem_tamanho_maximo_para_ninguem_encher_o_disco_girando_ip_e_e_mail(tmp_path, rel, caixa, monkeypatch):
    monkeypatch.setattr(ct, "ESPERA_MAX", 3)
    c = ct.Contas(tmp_path, SEGREDO, rel, teto_contas=0)
    respostas = [c.pedir_codigo(f"e{i}@exemplo.com", f"198.51.100.{i}", caixa) for i in range(8)]
    assert c.na_espera() == 3 and all(r == respostas[0] for r in respostas), "passar do máximo mudou a resposta (ou guardou demais)"
