"""Telas de campanha do zap-envios: montar a prévia, rever linha por linha, confirmar ou cancelar. Só biblioteca padrão.

O que esta camada impede (cada regra tem um estrago real atrás):
- mandar sem a pessoa ter visto o que vai sair: criar nunca confirma. O envio só começa no segundo passo, depois da prévia;
- planilha que o servidor lê sem limite: o corpo, a planilha e o texto têm teto próprio (o teto de 500 linhas vem do núcleo);
- horário no passado ou a meses de distância (a campanha ficaria esquecida e sairia fora de hora);
- campanha de outra pessoa: o `Fila` responde "não encontrada" igual para a que não existe;
- vazar o que a pessoa digitou: tudo que volta para a página passa por `esc`.
"""
from __future__ import annotations

import datetime as dt
import html
import re
from zoneinfo import ZoneInfo

import nucleo

PLANILHA_MAX = 100_000  # caracteres: 500 linhas com folga
TEMPLATE_MAX = 1000
NOME_MAX = 80
MAX_DIAS_A_FRENTE = 60
IDADE_MAX_DIAS = 3650
BOLHAS_NA_PREVIA = 6
HORA_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")
ESTADOS = {"previa": "prévia (nada foi enviado)", "confirmada": "confirmada", "cancelada": "cancelada"}


def esc(s: str) -> str:
    return html.escape(s or "", quote=True)


class CampanhaRecusada(ValueError):
    """Erro que a pessoa pode corrigir; a mensagem vai para a tela."""


def _inicio(texto: str, agora: float) -> dt.datetime:
    if not HORA_RE.fullmatch(texto or ""):
        raise CampanhaRecusada("Escolha a data e a hora de início.")
    try:
        inicio = dt.datetime.fromisoformat(texto).replace(tzinfo=ZoneInfo(nucleo.TZ))
    except ValueError:
        raise CampanhaRecusada("Data ou hora inválida.") from None
    t = inicio.timestamp()
    if t < agora - 60:
        raise CampanhaRecusada("Esse horário já passou.")
    if t > agora + MAX_DIAS_A_FRENTE * 86400:
        raise CampanhaRecusada(f"O início pode ser em no máximo {MAX_DIAS_A_FRENTE} dias.")
    return inicio


def montar(dados: dict[str, str], saidas: frozenset[str], agora: float, numeros: list[str]) -> dict:
    """Do formulário ao plano: {nome, agenda, observacao}. Não grava nada; quem grava é `Fila.criar_campanha`."""
    remetente = (dados.get("remetente") or "").strip()
    if remetente not in numeros:
        raise CampanhaRecusada("Escolha um dos seus números conectados.")  # nunca um nome que a pessoa não cadastrou (ou de outra conta)
    nome = (dados.get("nome") or "").strip()
    if not nome:
        raise CampanhaRecusada("Dê um nome à campanha.")
    if len(nome) > NOME_MAX:
        raise CampanhaRecusada(f"O nome pode ter até {NOME_MAX} caracteres.")
    template = (dados.get("template") or "").strip()
    if not template:
        raise CampanhaRecusada("Escreva a mensagem.")
    if len(template) > TEMPLATE_MAX:
        raise CampanhaRecusada(f"A mensagem pode ter até {TEMPLATE_MAX} caracteres.")
    planilha = dados.get("planilha") or ""
    if len(planilha) > PLANILHA_MAX:
        raise CampanhaRecusada("A planilha é grande demais.")
    idade_txt = (dados.get("idade_dias") or "0").strip() or "0"
    if not idade_txt.isdigit() or int(idade_txt) > IDADE_MAX_DIAS:
        raise CampanhaRecusada("Os dias de uso do número precisam ser um número inteiro.")
    inicio = _inicio(dados.get("inicio", ""), agora)
    overkill = dados.get("overkill") == "1"
    if overkill and dados.get("aceito_risco") != "1":
        # Overkill só com o risco aceito por escrito: é o número da própria pessoa que pode ser bloqueado.
        raise CampanhaRecusada("Para o modo Overkill, marque que você entende que o seu número pode ser bloqueado pelo WhatsApp.")
    ritmo = "overkill" if overkill else "normal"
    try:
        lote = nucleo.ler_csv(planilha)
    except nucleo.PlanilhaInvalida as e:
        raise CampanhaRecusada(f"Planilha: {e}.") from None
    plano = nucleo.planejar_multi(lote["contatos"], template, inicio, [{"id": remetente, "idade_dias": int(idade_txt)}], saidas=saidas,
                                   ritmo=nucleo.RITMOS[ritmo])
    if not plano["agenda"]:
        motivo = plano["recusados"][0]["motivo"] if plano["recusados"] else "nenhum número válido na planilha"
        raise CampanhaRecusada(f"Nenhuma mensagem pôde ser montada ({motivo}).")
    partes = [f"{len(plano['agenda'])} mensagens montadas"]
    if lote["invalidos"]:
        partes.append(f"{len(lote['invalidos'])} {'linha' if len(lote['invalidos']) == 1 else 'linhas'} com número inválido (ex.: linha {lote['invalidos'][0]['linha']}: {lote['invalidos'][0]['motivo']})")
    if lote["duplicados"]:
        partes.append(f"{lote['duplicados']} números repetidos contaram uma vez")
    if plano["recusados"]:
        partes.append(f"{len(plano['recusados'])} contatos recusados (ex.: {plano['recusados'][0]['motivo']})")
    if overkill:
        partes.append("modo Overkill: tudo de uma vez, sem aquecimento, risco de bloqueio aceito")
    return {"nome": nome, "agenda": plano["agenda"], "observacao": "; ".join(partes) + ".", "ritmo": ritmo}


# ------------------------------------------------------------------ páginas

def _hora(iso: str) -> str:
    d = dt.datetime.fromisoformat(iso)
    return d.strftime("%d/%m %H:%M")


def _classe(status: str) -> str:
    return {"ENVIADO": "ok", "INCERTO": "incerto", "NAO_ENVIADO": "erro"}.get(status, "")


def _ticks(status: str) -> str:
    return {"ENVIADO": "✓✓", "INCERTO": "?", "NAO_ENVIADO": "✕", "CANCELADA": "—"}.get(status, "🕒")


def numeros(lista_: list[str], estados: dict[str, str], erro: str = "") -> str:
    linhas = "".join(f'<tr><td>{esc(n)}</td><td>{esc({"open": "conectado", "connecting": "conectando", "close": "desconectado"}.get(estados.get(n, ""), "sem informação"))}</td></tr>'
                     for n in lista_)
    tabela = (f'<table><thead><tr><th>Número</th><th>Situação</th></tr></thead><tbody>{linhas}</tbody></table>' if lista_
              else '<p>Nenhum número ainda.</p>')
    return ('<h1>Seus números</h1>' + (f'<p class="aviso erro" role="alert">{esc(erro)}</p>' if erro else "") + tabela
            + f'<p class="nota">Até {nucleo.MAX_NUMEROS_POR_CONTA} números por conta. Cada um tem o próprio ritmo e o próprio risco de bloqueio.</p>'
            '<form method="post" action="/numeros/conectar"><label for="nome">Um nome para o número (ex.: loja, vendas)</label>'
            '<input id="nome" name="nome" maxlength="40" pattern="[A-Za-z0-9_\\-]{1,40}" required>'
            '<button type="submit">Conectar por QR code</button></form><p><a href="/painel">Voltar ao painel</a></p>')


def conectar(nome: str, r: dict) -> str:
    cab = f'<h1>Conectar “{esc(nome)}”</h1>'
    if r.get("estado") == "open":
        corpo = '<p><strong>Conectado.</strong></p>'
    elif r.get("qr") or r.get("codigo"):
        corpo = ('<p>No celular: WhatsApp → Aparelhos conectados → Conectar um aparelho.</p>'
                 + (f'<p><img class="qr" alt="QR code para conectar o número" src="{esc(r["qr"])}" width="260" height="260"></p>' if r.get("qr") else "")
                 + (f'<p>Ou use o código de pareamento: <strong>{esc(r["codigo"])}</strong></p>' if r.get("codigo") else "")
                 + '<p class="nota">Este QR vence em poucos minutos. Se vencer, volte e conecte de novo.</p>')
    else:
        corpo = '<p class="erro">Não consegui pedir o QR code agora. Tente de novo em instantes.</p>'
    return cab + corpo + '<p><a href="/numeros">Ver meus números</a></p>'


def lista(campanhas: list[dict]) -> str:
    if campanhas:
        linhas = "".join(
            f'<tr><td><a href="/campanhas/{c["id"]}">{esc(c["nome"])}</a></td><td>{esc(ESTADOS.get(c["estado"], c["estado"]))}</td>'
            f'<td>{sum(c["mensagens"].values())}</td></tr>' for c in campanhas)
        tabela = f'<table><thead><tr><th>Campanha</th><th>Situação</th><th>Mensagens</th></tr></thead><tbody>{linhas}</tbody></table>'
    else:
        tabela = '<p>Você ainda não tem campanhas.</p>'
    return ('<h1>Campanhas</h1>' + tabela + '<p><a class="botao" href="/campanhas/nova">Nova campanha</a></p>'
            '<p><a href="/painel">Voltar ao painel</a></p>')


def formulario(v: dict[str, str] | None = None, erro: str = "", numeros: list[str] | None = None) -> str:
    v = v or {}
    if not numeros:
        return ('<h1>Nova campanha</h1><p>Antes de criar uma campanha, conecte um número de WhatsApp.</p>'
                '<p><a class="botao" href="/numeros">Conectar um número</a></p><p><a href="/campanhas">Voltar às campanhas</a></p>')
    opcoes = "".join(f'<option value="{esc(n)}"{" selected" if n == v.get("remetente") else ""}>{esc(n)}</option>' for n in numeros)
    return (
        '<h1>Nova campanha</h1>'
        + (f'<p class="aviso erro" role="alert">{esc(erro)}</p>' if erro else "")
        + '<p class="nota">Nada é enviado agora: você vê a prévia, mensagem por mensagem, e só então confirma.</p>'
        '<form method="post" action="/campanhas/previa">'
        f'<label for="remetente">De qual número</label><select id="remetente" name="remetente">{opcoes}</select>'
        f'<label for="nome">Nome da campanha</label><input id="nome" name="nome" maxlength="{NOME_MAX}" value="{esc(v.get("nome", ""))}" required>'
        f'<label for="template">Mensagem</label>'
        f'<textarea id="template" name="template" rows="5" maxlength="{TEMPLATE_MAX}" required>{esc(v.get("template", ""))}</textarea>'
        '<p class="nota">Use <code>{nome}</code> para a coluna da planilha e <code>{Oi|Olá}</code> para variar o texto. '
        'O "Responda SAIR" é colocado no fim de toda mensagem.</p>'
        '<label for="planilha">Lista de contatos (cole do Excel ou CSV: nome e número por linha)</label>'
        f'<textarea id="planilha" name="planilha" rows="8" required>{esc(v.get("planilha", ""))}</textarea>'
        f'<p class="nota">Precisa de uma coluna <code>numero</code> (ou telefone, celular, whatsapp). Até {nucleo.MAX_LINHAS} linhas.</p>'
        '<label for="inicio">Começar em (horário de Brasília)</label>'
        f'<input id="inicio" name="inicio" type="datetime-local" value="{esc(v.get("inicio", ""))}" required>'
        '<label for="idade_dias">Há quantos dias esse número já conversa por WhatsApp</label>'
        f'<input id="idade_dias" name="idade_dias" inputmode="numeric" value="{esc(v.get("idade_dias", "0"))}">'
        '<p class="nota">Número novo começa devagar (20 por dia) e vai dobrando. Quanto mais antigo, mais rápido o plano.</p>'
        '<fieldset class="overkill"><legend>Overkill</legend>'
        f'<label><input type="checkbox" name="overkill" value="1"{" checked" if v.get("overkill") == "1" else ""}> '
        'Mandar tudo: sem aquecimento, pausa de 4 a 10 segundos, das 8h às 21h</label>'
        f'<label><input type="checkbox" name="aceito_risco" value="1"{" checked" if v.get("aceito_risco") == "1" else ""}> '
        'Entendo que o WhatsApp pode <strong>bloquear o meu número</strong> e que a responsabilidade é minha</label>'
        '<p class="nota">Use só com quem já conversa com você (lead que respondeu, cliente). Para contato frio, o ritmo normal protege o número.</p>'
        '</fieldset>'
        '<button type="submit">Ver a prévia</button></form><p><a href="/campanhas">Voltar às campanhas</a></p>')


def detalhe(cid: int, nome: str, resumo: dict, plano: list[dict], observacao: str, simulado: bool) -> str:
    estado, cont = resumo["estado"], resumo["mensagens"]
    total = sum(cont.values())
    dias: dict[str, int] = {}
    for m in plano:
        dias[m["quando"][:10]] = dias.get(m["quando"][:10], 0) + 1
    por_dia = "".join(f'<tr><td>{esc(d[8:10] + "/" + d[5:7])}</td><td>{n}</td></tr>' for d, n in sorted(dias.items()))
    bolhas = "".join(
        f'<div class="para">Para {esc(m["numero"])} · {esc(_hora(m["quando"]))}</div>'
        f'<div class="bolha"><p>{esc(m["texto"][:600])}{"…" if len(m["texto"]) > 600 else ""}</p>'
        f'<span class="hora">{esc(_hora(m["quando"])[-5:])} <span class="ticks {esc(_classe(m["status"]))}">{_ticks(m["status"])}</span></span></div>'
        for m in plano[:BOLHAS_NA_PREVIA])
    chat = ('<div class="chat" role="img" aria-label="Como as mensagens aparecem no WhatsApp">'
            '<div class="chat-topo">Prévia no WhatsApp</div><div class="chat-corpo">' + bolhas + '</div></div>')
    situacao = ", ".join(f"{n} {esc(k)}" for k, n in sorted(cont.items())) or "sem mensagens"
    botoes = ""
    if estado == "previa":
        botoes = (f'<form method="post" action="/campanhas/{cid}/confirmar"><button type="submit">Confirmar e começar</button></form>'
                  f'<form method="post" action="/campanhas/{cid}/cancelar"><button type="submit" class="secundario">Descartar</button></form>')
    elif estado == "confirmada":
        botoes = f'<form method="post" action="/campanhas/{cid}/cancelar"><button type="submit" class="secundario">Parar o que ainda não saiu</button></form>'
    teste = ('<p class="aviso erro">Modo Overkill: sem aquecimento e com pausa curta. O seu número pode ser bloqueado.</p>'
             if resumo.get("ritmo") == "overkill" else "")
    teste += ('<p class="aviso">Modo de teste: neste servidor o envio é simulado, nada sai pelo WhatsApp de verdade.</p>' if simulado else "")
    return (f'<h1>{esc(nome)}</h1><p><strong>{esc(ESTADOS.get(estado, estado))}</strong> · {total} mensagens · {situacao}</p>' + teste
            + (f'<p class="nota">{esc(observacao)}</p>' if observacao else "")
            + '<h2>Por dia</h2><table><thead><tr><th>Dia</th><th>Mensagens</th></tr></thead><tbody>' + por_dia + '</tbody></table>'
            + f'<h2>As {min(BOLHAS_NA_PREVIA, len(plano))} primeiras, como chegam</h2>' + chat
            + (f'<p class="nota">Mais {len(plano) - BOLHAS_NA_PREVIA} mensagens seguem o mesmo ritmo.</p>' if len(plano) > BOLHAS_NA_PREVIA else "")
            + botoes + '<p><a href="/campanhas">Voltar às campanhas</a></p>')
