"""As telas de campanha: cada teste leva o nome do estrago que impede."""
# ruff: noqa: F811  (a fixture `subir` é importada de test_web e reaparece como argumento)
import datetime as dt
import sqlite3
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

AQUI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AQUI))
from test_web import cookie_de, entrar, subir  # noqa: F401  (subir é fixture)

import campanhas
import envio
import nucleo

PLANILHA = "nome;celular\nAna;(11) 91234-5678\nBia;11 98888-7777\n"


def amanha() -> str:
    return (dt.datetime.now(ZoneInfo(nucleo.TZ)) + dt.timedelta(days=1)).strftime("%Y-%m-%dT10:00")


def dados(**o):
    return {"nome": "Aviso", "template": "{Oi|Olá} {nome}, seu pedido saiu!", "planilha": PLANILHA, "inicio": amanha(), "idade_dias": "10", "remetente": "principal", **o}


def postar(cli, caminho, corpo, cab):
    return cli.pedir("POST", caminho, corpo, {**cab, "Origin": f"http://127.0.0.1:{cli.porta}"})


def logada(subir, email="ana@exemplo.com"):
    cli, caixa, _ = subir()
    cab = cookie_de(entrar(cli, caixa, email))
    cli.fila.adicionar_numero(1, "principal")
    return cli, cab, caixa


def criar(cli, cab, **o):
    r = postar(cli, "/campanhas/previa", dados(**o), cab)
    assert r.status == 303, r.corpo[:300]
    return int(r.h["location"].rsplit("/", 1)[1])


def test_campanhas_sem_login_mandam_para_entrar_e_nao_criam_nada(subir):
    cli, _, _ = subir()
    assert cli.pedir("GET", "/campanhas").status == 303
    r = postar(cli, "/campanhas/previa", dados(), {})
    assert r.status == 303 and r.h["location"] == "/entrar"
    assert cli.fila.listar(1) == []


def test_campanha_nova_nasce_em_previa_e_nenhuma_mensagem_sai_sem_confirmar(subir):
    cli, cab, _ = logada(subir)
    cid = criar(cli, cab)
    assert cli.fila.resumo(cid, 1)["estado"] == "previa"
    pagina = cli.pedir("GET", f"/campanhas/{cid}", cab=cab).corpo
    assert "Confirmar e começar" in pagina and "nada foi enviado" in pagina
    saida = cli.fila.tick(time.time() + 3 * 86400, envio.ProvedorSimulado())
    assert sum(cli.fila.resumo(cid, 1)["mensagens"].get(s, 0) for s in (envio.ENVIADO, envio.ENVIANDO)) == 0, saida


def test_confirmar_libera_o_envio_e_confirmar_de_novo_e_recusado(subir):
    cli, cab, _ = logada(subir)
    cid = criar(cli, cab)
    assert postar(cli, f"/campanhas/{cid}/confirmar", {}, cab).status == 303
    assert cli.fila.resumo(cid, 1)["estado"] == "confirmada"
    assert postar(cli, f"/campanhas/{cid}/confirmar", {}, cab).status == 409


def test_cancelar_para_o_que_ainda_nao_saiu(subir):
    cli, cab, _ = logada(subir)
    cid = criar(cli, cab)
    postar(cli, f"/campanhas/{cid}/cancelar", {}, cab)
    r = cli.fila.resumo(cid, 1)
    assert r["estado"] == "cancelada" and r["mensagens"] == {envio.CANCELADA: 2}


def test_campanha_de_outra_pessoa_responde_404_igual_a_que_nao_existe(subir):
    cli, cab_ana, caixa = logada(subir)
    cid = criar(cli, cab_ana)
    cab_bia = cookie_de(entrar(cli, caixa, "bia@exemplo.com"))
    assert cli.pedir("GET", f"/campanhas/{cid}", cab=cab_bia).status == 404
    assert postar(cli, f"/campanhas/{cid}/confirmar", {}, cab_bia).status == 404
    assert postar(cli, f"/campanhas/{cid}/cancelar", {}, cab_bia).status == 404
    assert cli.fila.resumo(cid, 1)["estado"] == "previa"
    assert "Aviso" not in cli.pedir("GET", "/campanhas", cab=cab_bia).corpo


def test_post_de_outra_origem_nao_cria_campanha(subir):
    cli, cab, _ = logada(subir)
    r = cli.pedir("POST", "/campanhas/previa", dados(), {**cab, "Origin": "https://outro.exemplo"})
    assert r.status == 403 and cli.fila.listar(1) == []


def test_planilha_sem_coluna_de_numero_volta_ao_formulario_com_o_erro_e_sem_perder_o_que_foi_digitado(subir):
    cli, cab, _ = logada(subir)
    r = postar(cli, "/campanhas/previa", dados(planilha="nome\nAna\n", template="Oi {nome}"), cab)
    assert r.status == 400 and "sem coluna de número" in r.corpo and "Oi {nome}" in r.corpo
    assert cli.fila.listar(1) == []


def test_horario_no_passado_e_recusado_para_a_campanha_nao_sair_fora_de_hora(subir):
    cli, cab, _ = logada(subir)
    ontem = (dt.datetime.now(ZoneInfo(nucleo.TZ)) - dt.timedelta(days=1)).strftime("%Y-%m-%dT10:00")
    r = postar(cli, "/campanhas/previa", dados(inicio=ontem), cab)
    assert r.status == 400 and "já passou" in r.corpo


def test_texto_com_script_volta_escapado_na_pagina_da_campanha(subir):
    cli, cab, _ = logada(subir)
    cid = criar(cli, cab, nome="<img src=x onerror=alert(1)>", template="<script>alert(1)</script> {nome}")
    pagina = cli.pedir("GET", f"/campanhas/{cid}", cab=cab).corpo
    assert "<script>" not in pagina and "<img src=x" not in pagina and "&lt;script&gt;" in pagina


def test_quem_pediu_sair_nao_entra_na_campanha(subir):
    cli, cab, _ = logada(subir)
    cli.fila.registrar_saida(1, "11912345678")
    cid = criar(cli, cab)
    assert {m["numero"] for m in cli.fila.plano(cid, 1)} == {"5511988887777"}
    assert "contatos recusados" in cli.fila.observacao(cid, 1)


def test_planilha_maior_que_o_teto_do_corpo_e_recusada_sem_ler(subir):
    cli, cab, _ = logada(subir)
    r = postar(cli, "/campanhas/previa", dados(planilha="x" * (web_corpo() + 10)), cab)
    assert r.status == 413


def web_corpo() -> int:
    import web
    return web.CAMPANHA_CORPO_MAX


def test_get_de_confirmar_nao_executa_a_acao(subir):
    cli, cab, _ = logada(subir)
    cid = criar(cli, cab)
    assert cli.pedir("GET", f"/campanhas/{cid}/confirmar", cab=cab).status == 405
    assert cli.fila.resumo(cid, 1)["estado"] == "previa"


def test_banco_criado_antes_da_tela_ganha_a_coluna_observacao_sem_perder_campanhas(tmp_path):
    con = sqlite3.connect(tmp_path / "envios.db")
    con.executescript("create table campanhas(id integer primary key, usuario_id integer not null, nome text not null,"
                      " estado text not null default 'previa', criada_em real not null);"
                      "insert into campanhas(usuario_id, nome, criada_em) values(7, 'velha', 1.0);")
    con.commit()
    con.close()
    fila = envio.Fila(tmp_path)
    assert [c["nome"] for c in fila.listar(7)] == ["velha"] and fila.observacao(1, 7) == ""


def test_inicio_a_mais_de_60_dias_e_recusado_porque_a_campanha_seria_esquecida():
    longe = (dt.datetime.now(ZoneInfo(nucleo.TZ)) + dt.timedelta(days=61)).strftime("%Y-%m-%dT10:00")
    with pytest.raises(campanhas.CampanhaRecusada, match="60 dias"):
        campanhas.montar(dados(inicio=longe), frozenset(), time.time(), ["principal"])


@pytest.mark.parametrize("idade", ["-1", "abc", "99999", "1.5"])
def test_dias_de_uso_invalidos_sao_recusados_para_nao_pular_o_aquecimento(idade):
    with pytest.raises(campanhas.CampanhaRecusada, match="dias"):
        campanhas.montar(dados(idade_dias=idade), frozenset(), time.time(), ["principal"])


def test_numero_de_idade_diferente_muda_o_ritmo_do_plano():
    novo = campanhas.montar(dados(idade_dias="0", template="Oi", planilha="numero\n" + "\n".join(f"1199999{i:04d}" for i in range(60))), frozenset(), time.time(), ["principal"])
    velho = campanhas.montar(dados(idade_dias="30", template="Oi", planilha="numero\n" + "\n".join(f"1199999{i:04d}" for i in range(60))), frozenset(), time.time(), ["principal"])
    dias = lambda p: {a["quando"][:10] for a in p["agenda"]}
    assert len(dias(novo)) > len(dias(velho))


# ---- números, QR code, SAIR com confirmação e a prévia em formato de chat

import threading

from test_web import SENHA_DE_TESTE

import contas as ct
import web


class HttpFalso:
    """Faz as vezes da Evolution: guarda os pedidos e devolve o que o teste mandar."""
    def __init__(self, qr="data:image/png;base64," + "A" * 200, estado="close"):
        self.pedidos, self.qr, self.estado = [], qr, estado

    def __call__(self, metodo, url, cab, corpo, timeout=15):
        self.pedidos.append((metodo, url, corpo))
        if "/instance/create" in url:
            return 201, {}
        if "/instance/connect/" in url:
            return 200, {"base64": self.qr, "pairingCode": "ABCD-1234"}
        if "/instance/connectionState/" in url:
            return 200, {"instance": {"state": self.estado}}
        return 201, {"key": {"id": "x"}}


@pytest.fixture
def subir_com(tmp_path):
    abertos = []

    def _subir(provedor):
        caixa = ct.EmissorSimulado()
        pasta = tmp_path / f"p{len(abertos)}"
        fila = envio.Fila(pasta)
        ctx = web.Ctx(ct.Contas(pasta, SENHA_DE_TESTE), caixa, "", False, web.carregar_css(), fila, "t" * 40, provedor, False)
        srv = web.criar_servidor(ctx, "127.0.0.1", 0)
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        abertos.append(srv)
        cli = type("C", (), {})()
        cli.porta, cli.fila = srv.server_address[1], fila
        cli.pedir = __import__("test_web").Cli(cli.porta).pedir
        return cli, cookie_de(entrar(cli, caixa)), caixa
    yield _subir
    for s in abertos:
        s.shutdown()
        s.server_close()


def evolution(http):
    return envio.ProvedorEvolution("http://evo.local:8080", "k" * 20, http)


def test_conectar_numero_mostra_o_qr_e_so_essa_pagina_libera_imagem_data(subir_com):
    http = HttpFalso()
    cli, cab, _ = subir_com(evolution(http))
    r = postar(cli, "/numeros/conectar", {"nome": "loja"}, cab)
    assert r.status == 200 and 'src="data:image/png;base64,' in r.corpo and "ABCD-1234" in r.corpo
    assert "img-src data:" in r.h["content-security-policy"]
    assert "img-src" not in cli.pedir("GET", "/numeros", cab=cab).h["content-security-policy"]
    assert cli.fila.numeros(1) == ["loja"]
    assert any("/instance/create" in u for _, u, _ in http.pedidos)


def test_qr_que_nao_e_png_em_base64_nunca_vira_atributo_da_pagina(subir_com):
    cli, cab, _ = subir_com(evolution(HttpFalso(qr='x" onerror="alert(1)')))
    r = postar(cli, "/numeros/conectar", {"nome": "loja"}, cab)
    assert 'x" onerror' not in r.corpo and '<img class="qr"' not in r.corpo and "ABCD-1234" in r.corpo  # sem QR válido, só o código de pareamento


def test_o_onze_numero_da_conta_e_recusado(subir_com):
    cli, cab, _ = subir_com(evolution(HttpFalso()))
    for i in range(10):
        assert postar(cli, "/numeros/conectar", {"nome": f"n{i}"}, cab).status == 200
    r = postar(cli, "/numeros/conectar", {"nome": "n10"}, cab)
    assert r.status == 400 and "10 números" in r.corpo and len(cli.fila.numeros(1)) == 10


def test_nome_de_numero_com_caracter_estranho_e_recusado(subir_com):
    cli, cab, _ = subir_com(evolution(HttpFalso()))
    r = postar(cli, "/numeros/conectar", {"nome": "a b<script>"}, cab)
    assert r.status == 400 and cli.fila.numeros(1) == []


def test_campanha_com_numero_que_a_pessoa_nao_tem_e_recusada(subir_com):
    cli, cab, _ = subir_com(evolution(HttpFalso()))
    cli.fila.adicionar_numero(1, "principal")
    r = postar(cli, "/campanhas/previa", dados(remetente="de-outra-pessoa"), cab)
    assert r.status == 400 and "números conectados" in r.corpo and cli.fila.listar(1) == []


def test_sem_numero_conectado_a_tela_de_campanha_manda_conectar(subir_com):
    cli, cab, _ = subir_com(evolution(HttpFalso()))
    r = cli.pedir("GET", "/campanhas/nova", cab=cab)
    assert "conecte um número" in r.corpo and "<textarea" not in r.corpo


def _evento(texto="SAIR", numero="5511912345678", instancia=None):
    return {"event": "messages.upsert", "instance": instancia, "data": {"key": {"remoteJid": f"{numero}@s.whatsapp.net", "fromMe": False},
                                                                          "message": {"conversation": texto}}}


def test_sair_manda_a_confirmacao_uma_vez_so_e_quem_repete_nao_ganha_outra(tmp_path):
    fila = envio.Fila(tmp_path)
    cid = fila.criar_campanha(1, "c", [{"numero": "5511912345678", "remetente": "loja", "texto": "oi", "quando": "2099-01-01T10:00:00-03:00"}])
    inst = envio.nome_da_instancia(1, "loja")
    prov = envio.ProvedorSimulado()
    assert fila.tratar_resposta(_evento(instancia=inst), prov) == "saida_registrada"
    assert fila.tratar_resposta(_evento(instancia=inst), prov) == "saida_registrada"
    assert prov.enviados == [(inst, "5511912345678", envio.CONFIRMA_SAIDA)]
    assert fila.resumo(cid, 1)["mensagens"] == {envio.CANCELADA: 1}


def test_confirmacao_que_nao_sai_e_dita_na_categoria_para_nao_fingir_aviso(tmp_path):
    class Quebrado(envio.ProvedorSimulado):
        def enviar(self, *a):
            return envio.NAO_ENVIADO, "x"
    fila = envio.Fila(tmp_path)
    fila.criar_campanha(1, "c", [{"numero": "5511912345678", "remetente": "loja", "texto": "oi", "quando": "2099-01-01T10:00:00-03:00"}])
    assert fila.tratar_resposta(_evento(instancia=envio.nome_da_instancia(1, "loja")), Quebrado()) == "saida_registrada_sem_aviso"


def test_previa_mostra_a_mensagem_como_bolha_de_chat_com_horario_e_escapa_o_texto(subir_com):
    cli, cab, _ = subir_com(evolution(HttpFalso()))
    cli.fila.adicionar_numero(1, "principal")
    cid = criar(cli, cab, template="<b>oi</b> {nome}")
    pag = cli.pedir("GET", f"/campanhas/{cid}", cab=cab).corpo
    assert 'class="bolha"' in pag and "Prévia no WhatsApp" in pag and "&lt;b&gt;oi&lt;/b&gt; Ana" in pag and "<b>oi</b>" not in pag


def test_conectar_sem_login_ou_de_outra_origem_nao_cria_numero(subir_com):
    cli, cab, _ = subir_com(evolution(HttpFalso()))
    r = cli.pedir("POST", "/numeros/conectar", {"nome": "loja"}, {**cab, "Origin": "https://outro.exemplo"})
    assert r.status == 403 and cli.fila.numeros(1) == []
    assert cli.pedir("POST", "/numeros/conectar", {"nome": "loja"}, {"Origin": f"http://127.0.0.1:{cli.porta}"}).status == 303
