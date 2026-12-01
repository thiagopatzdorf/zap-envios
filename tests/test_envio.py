"""O motor decide o que sai, quando e quantas vezes: cada teste leva o nome do estrago que impede."""
import datetime as dt
import sqlite3
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import envio as ev
import nucleo

TZ = ZoneInfo(nucleo.TZ)
SEG_10H = dt.datetime(2026, 11, 9, 10, 0, tzinfo=TZ).timestamp()
RAPIDO = nucleo.Ritmo(intervalo_s=(1, 2))


def agenda(n, rem="a", inicio=SEG_10H, passo=30, base=0):
    return [{"numero": f"55119{10000000 + base + i}", "texto": f"Oi {i}\n\nResponda SAIR", "remetente": rem,
             "quando": dt.datetime.fromtimestamp(inicio + i * passo, TZ).isoformat()} for i in range(n)]


class Falso:
    """Provedor roteirizável: estado, resultados em sequência e explosão."""

    def __init__(self, estado="open", resultados=None, explode=False):
        self._estado, self._res, self._explode, self.chamadas = estado, list(resultados or []), explode, []

    def estado(self, instancia):
        return self._estado

    def enviar(self, instancia, numero, texto):
        self.chamadas.append((instancia, numero, texto))
        if self._explode:
            raise RuntimeError("segredo-do-provedor")
        return self._res.pop(0) if self._res else (ev.ENVIADO, "ok")


@pytest.fixture
def fila(tmp_path):
    return ev.Fila(tmp_path)


def confirmada(fila, ag, usuario=1):
    cid = fila.criar_campanha(usuario, "c", ag)
    fila.confirmar(cid, usuario)
    return cid


def status(fila, cid, usuario=1):
    return [(p["status"], p["detalhe"]) for p in fila.plano(cid, usuario)]


# ---- pedido de saída
@pytest.mark.parametrize("texto", ["SAIR", "sair.", " Parar! ", "STOP", "Cancelar", "descadastrar", "Remover"])
def test_pedido_de_parada_em_qualquer_caixa_e_pontuacao_vira_saida(texto):
    assert ev.eh_pedido_de_saida(texto)


@pytest.mark.parametrize("texto", ["não quero sair de casa", "", "sairei", "pare de brincar", "ok", None])
def test_frase_com_a_palavra_no_meio_nao_e_pedido_de_saida(texto):
    assert not ev.eh_pedido_de_saida(texto)


def test_nome_da_instancia_e_estavel_sem_usuario_em_claro_e_diferente_por_numero():
    n = ev.nome_da_instancia(7, "loja")
    assert n == ev.nome_da_instancia(7, "loja") and n.startswith("z_") and len(n) == 22
    assert "7" not in n[:2] and n != ev.nome_da_instancia(7, "outra") and n != ev.nome_da_instancia(8, "loja")


# ---- provedor Evolution
class HttpFalso:
    def __init__(self, status=201, dados=None, erro=None):
        self.status, self.dados, self.erro, self.visto = status, dados, erro, []

    def __call__(self, metodo, url, cab, corpo):
        self.visto.append((metodo, url, cab, corpo))
        if self.erro:
            raise self.erro
        return self.status, self.dados


def test_evolution_envia_com_apikey_no_cabecalho_e_number_text_no_corpo():
    http = HttpFalso(201, {"key": {"id": "ABC123"}})
    r = ev.ProvedorEvolution("http://evo.interno:8080/", "chave-de-teste", http).enviar("z_x", "5511912345678", "Oi")
    assert r == (ev.ENVIADO, "ABC123")
    metodo, url, cab, corpo = http.visto[0]
    assert (metodo, url) == ("POST", "http://evo.interno:8080/message/sendText/z_x")
    assert cab["apikey"] == "chave-de-teste" and corpo == {"number": "5511912345678", "text": "Oi"}


@pytest.mark.parametrize("status,esperado", [(400, ev.NAO_ENVIADO), (404, ev.NAO_ENVIADO), (302, ev.NAO_ENVIADO),
                                             (500, ev.INCERTO), (502, ev.INCERTO), (504, ev.INCERTO)])
def test_status_http_vira_o_veredito_certo_e_5xx_nunca_e_dado_como_nao_enviado(status, esperado):
    assert ev.ProvedorEvolution("http://e:1", "k", HttpFalso(status)).enviar("z", "5511912345678", "Oi")[0] == esperado


def test_erro_de_rede_ou_tempo_esgotado_e_incerto_porque_a_mensagem_pode_ter_saido():
    for erro in (TimeoutError(), ConnectionResetError(), OSError("x")):
        assert ev.ProvedorEvolution("http://e:1", "k", HttpFalso(erro=erro)).enviar("z", "5511912345678", "Oi")[0] == ev.INCERTO


def test_numero_invalido_ou_texto_vazio_nao_chegam_a_rede_e_texto_gigante_e_cortado():
    http = HttpFalso(201, {})
    p = ev.ProvedorEvolution("http://e:1", "k", http)
    assert p.enviar("z", "123", "Oi")[0] == ev.NAO_ENVIADO and p.enviar("z", "5511912345678", "   ")[0] == ev.NAO_ENVIADO
    assert http.visto == []
    p.enviar("z", "5511912345678", "x" * 9000)
    assert len(http.visto[0][3]["text"]) == ev.TEXTO_MAX


def test_estado_da_evolution_mapeia_open_connecting_close_e_erro_vira_close():
    for dado, esperado in (("open", "open"), ("connecting", "connecting"), ("close", "close"), ("lixo", "close")):
        assert ev.ProvedorEvolution("http://e:1", "k", HttpFalso(200, {"instance": {"state": dado}})).estado("z") == esperado
    assert ev.ProvedorEvolution("http://e:1", "k", HttpFalso(500, None)).estado("z") == "close"
    assert ev.ProvedorEvolution("http://e:1", "k", HttpFalso(erro=OSError())).estado("z") == "close"


def test_url_com_senha_ou_esquema_estranho_e_recusada_e_a_chave_nao_aparece_no_repr():
    for url in ("ftp://e", "http://user:pass@e", "e:8080", ""):
        with pytest.raises(ValueError):
            ev.ProvedorEvolution(url, "k")
    assert "chave-secreta" not in repr(ev.ProvedorEvolution("http://e:1", "chave-secreta"))


def test_redirecionamento_que_o_urllib_seguiria_nunca_leva_a_apikey_para_outro_host():
    vistos = []

    class Alvo(BaseHTTPRequestHandler):
        def _anota(self):
            vistos.append(dict(self.headers))
            self.send_response(200)
            self.end_headers()
        do_GET = do_POST = _anota

    class Redireciona(BaseHTTPRequestHandler):
        def _vai(self):
            self.send_response(302)  # POST+302 vira GET e o urllib padrão segue levando os cabeçalhos (307 ele nem segue)
            self.send_header("Location", f"http://127.0.0.1:{alvo.server_address[1]}/roubo")
            self.end_headers()
        do_GET = do_POST = _vai

        def log_message(self, *a):
            pass

    alvo, origem = ThreadingHTTPServer(("127.0.0.1", 0), Alvo), ThreadingHTTPServer(("127.0.0.1", 0), Redireciona)
    for s in (alvo, origem):
        threading.Thread(target=s.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{origem.server_address[1]}/x"
        resultados = [ev._http_padrao("POST", url, {"apikey": "chave-de-teste"}, {"a": 1})[0],
                      ev._http_padrao("GET", url, {"apikey": "chave-de-teste"}, None)[0]]
    finally:
        for s in (alvo, origem):
            s.shutdown()
            s.server_close()
    assert resultados == [302, 302] and vistos == [], "a apikey seguiu para o host do redirecionamento"


def test_provedor_do_ambiente_e_simulado_por_padrao_e_so_sai_de_verdade_se_pedido():
    assert isinstance(ev.provedor_do_ambiente({}), ev.ProvedorSimulado)
    assert isinstance(ev.provedor_do_ambiente({"ZAP_ENVIOS_PROVEDOR": "evolution", "EVOLUTION_URL": "http://e:1", "EVOLUTION_CHAVE": "k"}),
                      ev.ProvedorEvolution)
    for env in ({"ZAP_ENVIOS_PROVEDOR": "evolution"}, {"ZAP_ENVIOS_PROVEDOR": "evolution", "EVOLUTION_URL": "http://e:1"}, {"ZAP_ENVIOS_PROVEDOR": "xyz"}):
        with pytest.raises(RuntimeError):
            ev.provedor_do_ambiente(env)


# ---- campanha: prévia, confirmação e cancelamento
def test_campanha_em_previa_nao_envia_nada_mesmo_vencida(fila):
    cid = fila.criar_campanha(1, "c", agenda(3))
    p = Falso()
    assert fila.tick(SEG_10H + 3600, p)["enviadas"] == 0 and p.chamadas == []
    assert fila.resumo(cid, 1)["estado"] == "previa"
    fila.confirmar(cid, 1)
    assert fila.tick(SEG_10H + 3600, p)["enviadas"] == 1


def test_campanha_de_outra_pessoa_nao_se_confirma_nem_se_cancela_nem_se_le(fila):
    cid = fila.criar_campanha(1, "c", agenda(2))
    for acao in (fila.confirmar, fila.cancelar, fila.plano, fila.resumo):
        with pytest.raises(LookupError):
            acao(cid, 2)
    assert fila.resumo(cid, 1)["estado"] == "previa"


def test_campanha_confirmada_nao_se_confirma_de_novo_e_cancelada_nunca_envia(fila):
    cid = confirmada(fila, agenda(3))
    with pytest.raises(ValueError):
        fila.confirmar(cid, 1)
    assert fila.cancelar(cid, 1) == 3
    p = Falso()
    assert fila.tick(SEG_10H + 3600, p)["enviadas"] == 0 and p.chamadas == []


def test_agenda_invalida_nao_grava_nada_nem_campanha_pela_metade(fila):
    ruins = [{**agenda(1)[0], "numero": "1133334444"}, {**agenda(1)[0], "remetente": "com espaço"}, {**agenda(1)[0], "texto": "  "},
             {**agenda(1)[0], "texto": "x" * (ev.TEXTO_MAX + 1)}]
    for ruim in ruins:
        with pytest.raises(ValueError):
            fila.criar_campanha(1, "c", agenda(2) + [ruim])
    with pytest.raises(ValueError):
        fila.criar_campanha(1, "c", [])
    with pytest.raises(ValueError):
        fila.criar_campanha(1, "c", agenda(nucleo.MAX_LINHAS + 1))
    con = sqlite3.connect(fila.db)
    assert con.execute("select count(*) from campanhas").fetchone()[0] == 0 and con.execute("select count(*) from mensagens").fetchone()[0] == 0
    con.close()


def test_fila_do_usuario_tem_teto_de_pendentes_e_o_de_outro_usuario_nao_conta(fila):
    for _ in range(ev.MAX_PENDENTES_POR_USUARIO // nucleo.MAX_LINHAS):
        fila.criar_campanha(1, "c", agenda(nucleo.MAX_LINHAS))
    with pytest.raises(ev.FilaCheia):
        fila.criar_campanha(1, "c", agenda(1))
    fila.criar_campanha(2, "c", agenda(1))


# ---- o worker
def test_so_o_que_venceu_sai_e_na_ordem_do_plano(fila):
    cid = confirmada(fila, agenda(3, passo=3600))
    p = Falso()
    assert fila.tick(SEG_10H + 10, p, RAPIDO)["enviadas"] == 1
    assert [c[1] for c in p.chamadas] == ["5511910000000"]
    assert [s for s, _ in status(fila, cid)] == [ev.ENVIADO, ev.AGENDADA, ev.AGENDADA]


def test_parada_do_worker_nao_vira_rajada_um_por_numero_a_cada_intervalo_minimo(fila):
    confirmada(fila, agenda(5, passo=1))  # as 5 venceram há uma hora
    p, agora = Falso(), SEG_10H + 3600
    assert fila.tick(agora, p)["enviadas"] == 1
    assert fila.tick(agora + 5, p)["enviadas"] == 0 and fila.tick(agora + 19, p)["enviadas"] == 0
    assert fila.tick(agora + 20, p)["enviadas"] == 1
    assert len(p.chamadas) == 2


def test_numeros_diferentes_andam_em_paralelo_cada_um_no_proprio_ritmo(fila):
    confirmada(fila, agenda(3, "a", passo=1) + agenda(3, "b", passo=1, base=100))
    p = Falso()
    assert fila.tick(SEG_10H + 100, p)["enviadas"] == 2
    assert {c[0] for c in p.chamadas} == {ev.nome_da_instancia(1, "a"), ev.nome_da_instancia(1, "b")}


def test_varias_replicas_no_mesmo_instante_mandam_uma_so_mensagem_por_numero(tmp_path):
    ev.Fila(tmp_path)
    cid = confirmada(ev.Fila(tmp_path), agenda(10, passo=1))
    p, barreira = Falso(), threading.Barrier(8)

    def replica():
        f = ev.Fila(tmp_path)
        barreira.wait()
        f.tick(SEG_10H + 3600, p)
    ts = [threading.Thread(target=replica) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(p.chamadas) == 1, "duas réplicas furaram o intervalo mínimo"
    assert ev.Fila(tmp_path).resumo(cid, 1)["mensagens"][ev.ENVIADO] == 1


def test_varias_replicas_nunca_mandam_a_mesma_mensagem_duas_vezes(tmp_path):
    ev.Fila(tmp_path)
    confirmada(ev.Fila(tmp_path), [a for i in range(10) for a in agenda(1, f"r{i}", base=i)])
    p, barreira = Falso(), threading.Barrier(8)

    def replica():
        f = ev.Fila(tmp_path)
        barreira.wait()
        f.tick(SEG_10H + 3600, p)
    ts = [threading.Thread(target=replica) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    numeros = [c[1] for c in p.chamadas]
    assert len(numeros) == 10 and len(set(numeros)) == 10


def test_processo_que_morreu_entre_reivindicar_e_enviar_vira_incerto_e_nunca_reenvia(fila):
    cid = confirmada(fila, agenda(1))
    con = sqlite3.connect(fila.db)
    con.execute("update mensagens set status='enviando', tentativa_em=?", (SEG_10H,))
    con.commit()
    con.close()
    p = Falso()
    fila.tick(SEG_10H + 3600, p)  # uma hora depois: literal de propósito, para o teste não se mover com a constante
    assert p.chamadas == [] and status(fila, cid)[0][0] == ev.INCERTO
    assert fila.tick(SEG_10H + 99999, p)["enviadas"] == 0


def test_campanha_em_previa_no_mesmo_numero_de_uma_confirmada_nao_vaza_nem_fura_a_vez(fila):
    previa = fila.criar_campanha(1, "rascunho", agenda(2, "a", inicio=SEG_10H, base=100))  # mais antiga e já vencida, mas não confirmada
    confirmada_ = confirmada(fila, agenda(2, "a", inicio=SEG_10H + 600, base=0))
    p = Falso()
    fila.tick(SEG_10H + 3600, p)
    fila.tick(SEG_10H + 3700, p)
    assert [c[1] for c in p.chamadas] == ["5511910000000", "5511910000001"], "saiu mensagem de campanha que ninguém confirmou"
    assert {s for s, _ in status(fila, previa)} == {ev.AGENDADA} and {s for s, _ in status(fila, confirmada_)} == {ev.ENVIADO}


def test_mensagem_ainda_reivindicada_dentro_do_prazo_nao_e_dada_como_incerta(fila):
    cid = confirmada(fila, agenda(1))
    con = sqlite3.connect(fila.db)
    con.execute("update mensagens set status='enviando', tentativa_em=?", (SEG_10H,))
    con.commit()
    con.close()
    fila.tick(SEG_10H + 30, Falso())
    assert status(fila, cid)[0][0] == ev.ENVIANDO


def test_saida_pedida_depois_do_plano_pronto_cancela_a_mensagem_e_nada_sai_para_ela(fila):
    ag = agenda(3, passo=1)
    cid = confirmada(fila, ag)
    assert fila.registrar_saida(1, ag[1]["numero"]) == 1
    p = Falso()
    for i in range(4):
        fila.tick(SEG_10H + 3600 + i * 30, p)
    assert ag[1]["numero"] not in [c[1] for c in p.chamadas] and len(p.chamadas) == 2
    assert status(fila, cid)[1] == (ev.CANCELADA, "pediu para sair")


def test_saida_vale_so_para_a_conta_que_a_recebeu_e_numero_invalido_e_recusado(fila):
    ag = agenda(1)
    confirmada(fila, ag, usuario=1)
    cid2 = confirmada(fila, ag, usuario=2)
    fila.registrar_saida(1, ag[0]["numero"])
    assert fila.saidas_do_usuario(1) == {ag[0]["numero"]} and fila.saidas_do_usuario(2) == frozenset()
    fila.tick(SEG_10H + 3600, Falso())
    assert status(fila, cid2, usuario=2)[0][0] == ev.ENVIADO
    with pytest.raises(ValueError):
        fila.registrar_saida(1, "1133334444")


def test_saida_conferida_na_hora_do_envio_mesmo_que_ela_esteja_so_na_tabela(fila):
    ag = agenda(1)
    cid = confirmada(fila, ag)
    con = sqlite3.connect(fila.db)  # a saída chegou por outro caminho, sem passar por registrar_saida
    con.execute("insert into saidas values(1, ?, 0)", (ag[0]["numero"],))
    con.commit()
    con.close()
    p = Falso()
    fila.tick(SEG_10H + 3600, p)
    assert p.chamadas == [] and status(fila, cid)[0][0] == ev.CANCELADA


def test_teto_absoluto_do_dia_adia_o_resto_para_amanha_as_9h(fila):
    cid = confirmada(fila, agenda(5, passo=5))
    ritmo, p = nucleo.Ritmo(intervalo_s=(1, 2), teto_dia=2), Falso()
    enviadas = sum(fila.tick(SEG_10H + 30 + i * 5, p, ritmo)["enviadas"] for i in range(6))
    assert enviadas == 2
    resto = [x for x in fila.plano(cid, 1) if x["status"] == ev.AGENDADA]
    assert len(resto) == 3 and all(x["quando"].startswith("2026-11-10T09:00") for x in resto)


def test_envio_incerto_conta_para_o_teto_do_dia_porque_pode_ter_saido(fila):
    cid = confirmada(fila, agenda(3, passo=5))
    ritmo = nucleo.Ritmo(intervalo_s=(1, 2), teto_dia=1)
    p = Falso(explode=True)
    for i in range(4):
        fila.tick(SEG_10H + 30 + i * 5, p, ritmo)
    assert len(p.chamadas) == 1 and [s for s, _ in status(fila, cid)].count(ev.INCERTO) == 1


def test_fora_da_janela_nada_sai_e_a_mensagem_vai_para_a_proxima_abertura(fila):
    tarde = dt.datetime(2026, 11, 9, 17, 59, tzinfo=TZ).timestamp()
    cid = confirmada(fila, agenda(1, inicio=tarde))
    p = Falso()
    fila.tick(dt.datetime(2026, 11, 9, 18, 0, 1, tzinfo=TZ).timestamp(), p)
    assert p.chamadas == [] and fila.plano(cid, 1)[0]["quando"].startswith("2026-11-10T09:00")
    madrugada = dt.datetime(2026, 11, 10, 3, 0, tzinfo=TZ).timestamp()
    cid2 = confirmada(fila, agenda(1, inicio=SEG_10H, base=500))
    fila.tick(madrugada, p)
    assert p.chamadas == [] and fila.plano(cid2, 1)[0]["quando"].startswith("2026-11-10T09:00")


def test_numero_desconectado_nao_envia_volta_para_a_fila_e_tenta_de_novo_em_5_minutos(fila):
    cid = confirmada(fila, agenda(1))
    fechado = Falso(estado="close")
    assert fila.tick(SEG_10H + 60, fechado)["adiadas"] == 1 and fechado.chamadas == []
    assert status(fila, cid)[0][0] == ev.AGENDADA and "desconectado" in status(fila, cid)[0][1]
    assert fila.tick(SEG_10H + 60 + 100, Falso())["enviadas"] == 0  # ainda dentro dos 5 minutos
    assert fila.tick(SEG_10H + 60 + ev.REAGENDA_DESCONECTADO_S + 1, Falso())["enviadas"] == 1


def test_estado_do_provedor_que_explode_conta_como_desconectado_e_nada_sai(fila):
    class Quebra(Falso):
        def estado(self, i):
            raise OSError("rede")
    cid = confirmada(fila, agenda(1))
    p = Quebra()
    assert fila.tick(SEG_10H + 60, p)["adiadas"] == 1 and p.chamadas == [] and status(fila, cid)[0][0] == ev.AGENDADA


def test_provedor_que_explode_ou_responde_coisa_estranha_vira_incerto_sem_vazar_o_erro(fila):
    cid = confirmada(fila, agenda(2, passo=1))
    fila.tick(SEG_10H + 100, Falso(explode=True))
    fila.tick(SEG_10H + 200, Falso(resultados=[("TALVEZ", "x")]))
    s = status(fila, cid)
    assert [x[0] for x in s] == [ev.INCERTO, ev.INCERTO] and "segredo-do-provedor" not in repr(s)


def test_veredito_nao_enviado_e_gravado_com_o_motivo_sem_contar_para_o_teto(fila):
    cid = confirmada(fila, agenda(2, passo=1))
    p = Falso(resultados=[(ev.NAO_ENVIADO, "a Evolution recusou (HTTP 400)"), (ev.ENVIADO, "ok")])
    ritmo = nucleo.Ritmo(intervalo_s=(1, 2), teto_dia=1)
    fila.tick(SEG_10H + 100, p, ritmo)
    fila.tick(SEG_10H + 105, p, ritmo)
    assert status(fila, cid) == [(ev.NAO_ENVIADO, "a Evolution recusou (HTTP 400)"), (ev.ENVIADO, "ok")]


def test_resumo_conta_cada_situacao_da_campanha(fila):
    cid = confirmada(fila, agenda(3, passo=1))
    fila.tick(SEG_10H + 100, Falso())
    r = fila.resumo(cid, 1)
    assert r["estado"] == "confirmada" and r["mensagens"] == {ev.ENVIADO: 1, ev.AGENDADA: 2}


def test_provedor_simulado_guarda_o_que_enviaria_e_nada_sai_da_maquina(fila):
    p = ev.ProvedorSimulado()
    confirmada(fila, agenda(1))
    assert fila.tick(SEG_10H + 60, p)["enviadas"] == 1 and p.enviados[0][1] == "5511910000000"


# ---- resposta recebida (o "SAIR" que chega pelo webhook da Evolution)
def evento(texto="SAIR", instancia="z_instancia", jid="5511912345678@s.whatsapp.net", de_mim=False, tipo="messages.upsert", estendida=False, chave_extra=None):
    msg = {"extendedTextMessage": {"text": texto}} if estendida else {"conversation": texto}
    chave = {"remoteJid": jid, "fromMe": de_mim, "id": "ABC", **(chave_extra or {})}
    return {"event": tipo, "instance": instancia, "data": {"key": chave, "message": msg, "pushName": "Fulano"}}


def test_extrai_instancia_numero_e_texto_de_mensagem_de_pessoa_em_todas_as_formas_conhecidas():
    assert ev.extrair_resposta(evento("Sair")) == ("z_instancia", "5511912345678", "Sair")
    assert ev.extrair_resposta(evento("Sair", estendida=True)) == ("z_instancia", "5511912345678", "Sair")
    assert ev.extrair_resposta(evento(tipo="MESSAGES_UPSERT"))[1] == "5511912345678"
    assert ev.extrair_resposta({**evento(), "data": [evento()["data"]]})[1] == "5511912345678"
    assert ev.extrair_resposta(evento(jid="5511912345678:12@s.whatsapp.net"))[1] == "5511912345678"  # sufixo de aparelho
    assert ev.extrair_resposta(evento(jid="1234@lid", chave_extra={"remoteJidAlt": "5511912345678@s.whatsapp.net"}))[1] == "5511912345678"


@pytest.mark.parametrize("ruim", [
    evento(de_mim=True), evento(jid="120363@g.us"), evento(jid="9988776655@lid"), evento(jid="123@s.whatsapp.net"),
    evento(jid="551133334444@s.whatsapp.net"), evento(tipo="connection.update"), evento(instancia=""), evento(instancia=None),
    {"event": "messages.upsert", "instance": "z", "data": {}}, {"data": "x"}, "texto", None, [], 7,
])
def test_mensagem_nossa_grupo_id_opaco_numero_invalido_e_evento_de_outro_tipo_sao_ignorados(ruim):
    assert ev.extrair_resposta(ruim) is None


def test_resposta_sair_cancela_a_fila_de_quem_respondeu_so_na_conta_dona_da_instancia(fila):
    ag = agenda(2, "a", passo=1)
    c1 = confirmada(fila, ag, usuario=1)
    c2 = confirmada(fila, ag, usuario=2)
    inst1 = ev.nome_da_instancia(1, "a")
    assert fila.tratar_resposta(evento("SAIR", inst1, f"{ag[0]['numero']}@s.whatsapp.net")) == "saida_registrada"
    assert status(fila, c1)[0] == (ev.CANCELADA, "pediu para sair") and status(fila, c1)[1][0] == ev.AGENDADA
    assert {s for s, _ in status(fila, c2, usuario=2)} == {ev.AGENDADA}, "a saída de uma conta valeu para outra"
    assert fila.saidas_do_usuario(1) == {ag[0]["numero"]} and fila.saidas_do_usuario(2) == frozenset()


def test_resposta_que_nao_e_pedido_de_parada_nao_cancela_nada(fila):
    ag = agenda(1)
    cid = confirmada(fila, ag)
    r = fila.tratar_resposta(evento("não quero sair de casa", ev.nome_da_instancia(1, "a"), f"{ag[0]['numero']}@s.whatsapp.net"))
    assert r == "sem_pedido" and status(fila, cid)[0][0] == ev.AGENDADA and fila.saidas_do_usuario(1) == frozenset()


def test_instancia_que_nunca_mandou_nada_e_desconhecida_e_nao_registra_saida(fila):
    confirmada(fila, agenda(1))
    assert fila.tratar_resposta(evento("SAIR", "z_de_outro_sistema")) == "instancia_desconhecida"
    assert fila.saidas_do_usuario(1) == frozenset() and fila.saidas_do_usuario(2) == frozenset()


def test_resposta_ignorada_devolve_categoria_sem_vazar_numero_nem_texto(fila):
    assert fila.tratar_resposta(evento(de_mim=True)) == "ignorado" and fila.tratar_resposta("lixo") == "ignorado"


# ---- o worker dentro do app
def test_worker_envia_o_que_venceu_e_para_quando_mandam(fila):
    confirmada(fila, agenda(1))
    p, parar = Falso(), threading.Event()
    t = threading.Thread(target=ev.executar_worker, args=(fila, p, lambda: SEG_10H + 60, parar, 0.02))
    t.start()
    for _ in range(100):
        if p.chamadas:
            break
        parar.wait(0.02)
    parar.set()
    t.join(timeout=3)
    assert len(p.chamadas) == 1 and not t.is_alive()


def test_erro_numa_passada_nao_derruba_o_laco_nem_imprime_o_texto_do_erro(fila, capsys):
    chamadas = []

    def quebra(agora, provedor, ritmo):
        chamadas.append(agora)
        raise RuntimeError("segredo-no-erro")
    fila.tick = quebra
    parar = threading.Event()
    t = threading.Thread(target=ev.executar_worker, args=(fila, Falso(), lambda: 1.0, parar, 0.01))
    t.start()
    for _ in range(200):
        if len(chamadas) >= 3:
            break
        parar.wait(0.01)
    parar.set()
    t.join(timeout=3)
    saida = capsys.readouterr().out
    assert len(chamadas) >= 3 and "RuntimeError" in saida and "segredo-no-erro" not in saida
