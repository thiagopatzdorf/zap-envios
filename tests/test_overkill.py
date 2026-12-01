"""Modo Overkill (pedido do dono, 24/11: lead quente que a pessoa quer mandar inteiro, aceitando o risco de bloqueio).
Cada teste leva o nome do estrago que impede."""
# ruff: noqa: F811  (a fixture `subir` é importada de test_web e reaparece como argumento)
import datetime as dt
import sqlite3
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

AQUI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AQUI))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_campanhas import criar, dados, logada, postar
from test_envio import SEG_10H, Falso, agenda
from test_web import subir  # noqa: F401  (fixture)

import campanhas
import envio as ev
import nucleo

TZ = ZoneInfo(nucleo.TZ)


def lote(n):
    return [{"numero": f"55119{10000000 + i}", "vars": {"nome": f"P{i}"}} for i in range(n)]


def test_overkill_sem_aceitar_o_risco_e_recusado_e_nao_vira_campanha():
    d = dados(overkill="1")
    try:
        campanhas.montar(d, frozenset(), dt.datetime.now(TZ).timestamp(), ["principal"])
    except campanhas.CampanhaRecusada as e:
        assert "bloqueado" in str(e)
    else:
        raise AssertionError("overkill sem o risco aceito passou")


def test_numero_novo_no_overkill_manda_a_lista_inteira_no_mesmo_dia_sem_aquecimento():
    inicio = dt.datetime(2026, 11, 9, 9, 0, tzinfo=TZ)
    normal = nucleo.planejar(lote(300), "Oi {nome}", inicio, idade_conta_dias=0)
    over = nucleo.planejar(lote(300), "Oi {nome}", inicio, idade_conta_dias=0, ritmo=nucleo.RITMO_OVERKILL)
    dias = lambda p: {a["quando"][:10] for a in p["agenda"]}
    assert len(dias(normal)) > 1  # o normal espalha: 20 no primeiro dia
    assert dias(over) == {"2026-11-09"} and len(over["agenda"]) == 300


def test_overkill_ainda_leva_o_sair_e_pula_quem_pediu_para_sair():
    inicio = dt.datetime(2026, 11, 9, 9, 0, tzinfo=TZ)
    p = nucleo.planejar(lote(3), "Oi {nome}", inicio, saidas=frozenset({"5511910000001"}), ritmo=nucleo.RITMO_OVERKILL)
    assert [a["numero"] for a in p["agenda"]] == ["5511910000000", "5511910000002"]
    assert all("SAIR" in a["texto"] for a in p["agenda"])


def test_worker_usa_o_ritmo_da_campanha_overkill_e_nao_espera_os_20_segundos_do_normal(tmp_path):
    f = ev.Fila(tmp_path)
    cid = f.criar_campanha(1, "quente", agenda(3, passo=0), ritmo="overkill")
    f.confirmar(cid, 1)
    prov = Falso()
    for t in (0, 5, 10):  # overkill: pausa mínima de 4 s
        f.tick(SEG_10H + t, prov)
    assert len(prov.chamadas) == 3


def test_campanha_normal_continua_esperando_o_intervalo_minimo(tmp_path):
    f = ev.Fila(tmp_path)
    cid = f.criar_campanha(1, "frio", agenda(3, passo=0))
    f.confirmar(cid, 1)
    prov = Falso()
    for t in (0, 5, 10):
        f.tick(SEG_10H + t, prov)
    assert len(prov.chamadas) == 1


def test_overkill_envia_as_20h_e_o_normal_espera_o_dia_seguinte(tmp_path):
    vinte = dt.datetime(2026, 11, 9, 20, 0, tzinfo=TZ).timestamp()
    f = ev.Fila(tmp_path)
    for nome, ritmo, base in (("q", "overkill", 0), ("f", "normal", 100)):
        cid = f.criar_campanha(1, nome, agenda(1, rem=nome, inicio=vinte, base=base), ritmo=ritmo)
        f.confirmar(cid, 1)
    prov = Falso()
    f.tick(vinte, prov)
    assert [c[1] for c in prov.chamadas] == ["5511910000000"]


def test_ritmo_desconhecido_nao_cria_campanha(tmp_path):
    f = ev.Fila(tmp_path)
    try:
        f.criar_campanha(1, "x", agenda(1), ritmo="turbo")
    except ValueError:
        assert f.listar(1) == []
    else:
        raise AssertionError("ritmo inventado foi aceito")


def test_banco_de_antes_do_overkill_ganha_a_coluna_e_as_campanhas_antigas_ficam_normais(tmp_path):
    c = sqlite3.connect(tmp_path / "envios.db")
    c.execute("create table campanhas(id integer primary key, usuario_id integer not null, nome text not null, "
              "estado text not null default 'previa', criada_em real not null, observacao text not null default '')")
    c.execute("insert into campanhas(usuario_id, nome, criada_em) values(1, 'velha', 0)")
    c.commit()
    c.close()
    f = ev.Fila(tmp_path)
    assert f.resumo(1, 1)["ritmo"] == "normal"


def test_tela_tem_a_opcao_overkill_e_a_previa_avisa_do_risco(subir):
    cli, cab, _ = logada(subir)
    assert 'name="overkill"' in cli.pedir("GET", "/campanhas/nova", cab=cab).corpo
    r = postar(cli, "/campanhas/previa", dados(overkill="1"), cab)
    assert r.status == 400 and "bloqueado" in r.corpo
    cid = criar(cli, cab, overkill="1", aceito_risco="1")
    assert cli.fila.resumo(cid, 1)["ritmo"] == "overkill"
    assert "Modo Overkill" in cli.pedir("GET", f"/campanhas/{cid}", cab=cab).corpo
