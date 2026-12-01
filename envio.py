"""Motor de envio do zap-envios: provedor de WhatsApp (simulado ou Evolution) e fila em SQLite.

O que este módulo impede (cada regra tem um estrago real atrás):
- mandar sem a pessoa ter revisado: a campanha nasce em `previa` e a fila só toca em campanha `confirmada`;
- mandar duas vezes: a mensagem é reivindicada numa transação (`begin immediate`) e gravada como `enviando` ANTES de ir à rede;
  se o processo morrer no meio, vira INCERTO e nunca é reenviada (reenviar duplicaria a mensagem a um cliente real);
- rajada depois de uma parada do worker: no máximo uma mensagem por número a cada intervalo mínimo, conferido dentro da mesma
  transação da reivindicação (duas réplicas não furam o ritmo);
- passar do teto ou da janela por erro do plano ou do relógio: o teto absoluto do dia e a janela são rechecados na hora do envio;
- escrever para quem pediu SAIR depois de o plano estar pronto: a saída é conferida de novo antes de cada envio e cancela o resto;
- esconder incerteza: "ENVIADO" é "a Evolution aceitou", nunca "chegou"; erro de rede ou HTTP 5xx é INCERTO, não NAO_ENVIADO.
O aquecimento (20, 40, 80...) é do plano (`nucleo.planejar_multi`); aqui vale só o teto absoluto por número.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo

import nucleo

AGENDADA, ENVIANDO = "agendada", "enviando"
ENVIADO, NAO_ENVIADO, INCERTO, CANCELADA = "ENVIADO", "NAO_ENVIADO", "INCERTO", "CANCELADA"
RESULTADOS = {ENVIADO, NAO_ENVIADO, INCERTO}
PRESO_TTL_S = 600
REAGENDA_DESCONECTADO_S = 300
MAX_PENDENTES_POR_USUARIO = 2000
TEXTO_MAX = 4000
QR_RE = re.compile(r"data:image/png;base64,[A-Za-z0-9+/=]{100,200000}")
CONFIRMA_SAIDA = "Pronto, você não vai mais receber mensagens deste número."
REMETENTE_RE = re.compile(r"[A-Za-z0-9_\-]{1,40}")
PEDIDOS_DE_SAIDA = {"sair", "parar", "pare", "stop", "cancelar", "descadastrar", "remover"}


def eh_pedido_de_saida(texto: str) -> bool:
    """A mensagem INTEIRA é um pedido de parada ("Sair.", "PARAR!"). Frase com a palavra no meio ("não quero sair de casa") não conta:
    errar para o lado de parar custa um contato; errar para o outro lado é spam."""
    return re.sub(r"[^\w\s]", "", nucleo.sem_acento(texto or "")).strip() in PEDIDOS_DE_SAIDA


def extrair_resposta(evento: object) -> tuple[str, str, str] | None:
    """(instância, número, texto) de um `messages.upsert` recebido de uma PESSOA; None para todo o resto (mensagem nossa, grupo, evento de outro tipo).
    Formato da Evolution v2 (o mesmo que o apps/zapfunil já lê): data.key.remoteJid/fromMe e message.conversation ou extendedTextMessage.text.
    Só aceita JID de pessoa com número (`@s.whatsapp.net`): um identificador opaco (`@lid`) não diz de quem é o número, e registrar saída no número errado é pior que não registrar."""
    if not isinstance(evento, dict):
        return None
    nome_evento = str(evento.get("event", "messages.upsert")).lower().replace("_", ".")
    d = evento.get("data")
    d = d[0] if isinstance(d, list) and d else d
    if nome_evento != "messages.upsert" or not isinstance(d, dict) or not isinstance(d.get("key"), dict) or d["key"].get("fromMe"):
        return None
    instancia = evento.get("instance")
    msg = d.get("message") if isinstance(d.get("message"), dict) else {}
    texto = msg.get("conversation") or (msg.get("extendedTextMessage") or {}).get("text") or ""
    if not isinstance(instancia, str) or not isinstance(texto, str) or not 0 < len(instancia) <= 80:
        return None
    for jid in (d["key"].get("remoteJid"), d["key"].get("remoteJidAlt"), d["key"].get("senderPn")):
        if isinstance(jid, str) and jid.endswith("@s.whatsapp.net"):
            num = nucleo.normalizar_numero(jid.split("@")[0].split(":")[0])[0]
            if num:
                return instancia, num, texto[:500]
    return None


def nome_da_instancia(usuario_id: int, remetente: str) -> str:
    """Nome da instância na Evolution: derivado, estável e sem o usuário em claro."""
    return "z_" + hashlib.sha256(f"zap:{usuario_id}:{remetente}".encode()).hexdigest()[:20]


# ------------------------------------------------------------------ provedores

class ProvedorSimulado:
    """Padrão do ambiente: nada sai da máquina. Guarda o que 'enviaria'."""

    def __init__(self) -> None:
        self.enviados: list[tuple[str, str, str]] = []

    def estado(self, instancia: str) -> str:
        return "open"

    def enviar(self, instancia: str, numero: str, texto: str) -> tuple[str, str]:
        self.enviados.append((instancia, numero, texto))
        return ENVIADO, "simulado"

    def conectar(self, instancia: str) -> dict:
        return {"estado": "open", "qr": None, "codigo": None}


class _SemRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def _http_padrao(metodo: str, url: str, cab: dict, corpo: dict | None, timeout: float = 15) -> tuple[int, object]:
    req = urllib.request.Request(url, data=None if corpo is None else json.dumps(corpo).encode(), method=metodo, headers=cab)
    try:
        with urllib.request.build_opener(_SemRedirect).open(req, timeout=timeout) as r:
            status, bruto = r.status, r.read(1_000_000)
    except urllib.error.HTTPError as e:
        status, bruto = e.code, e.read(1_000_000)
    try:
        return status, json.loads(bruto)
    except ValueError:
        return status, None


class ProvedorEvolution:
    """Evolution API (a mesma da casa: `apikey` no cabeçalho, POST /message/sendText/<instância> com {number, text})."""

    def __init__(self, url: str, chave: str, http: Callable = _http_padrao, webhook: dict | None = None):
        self.webhook = webhook  # {url, token}: onde a Evolution avisa as respostas (SAIR); sem isso o SAIR não chega
        partes = urlsplit(url)
        if partes.scheme not in ("http", "https") or not partes.netloc or partes.username or partes.password:
            raise ValueError("EVOLUTION_URL precisa ser http(s)://host[:porta] sem usuário nem senha")
        self.url, self._chave, self._http = url.rstrip("/"), chave, http

    def _cab(self) -> dict:
        return {"apikey": self._chave, "Content-Type": "application/json", "User-Agent": "zap-envios/0.1"}

    def estado(self, instancia: str) -> str:
        try:
            status, dados = self._http("GET", f"{self.url}/instance/connectionState/{quote(instancia)}", self._cab(), None)
        except Exception:  # noqa: BLE001 - sem resposta = não dá para mandar agora
            return "close"
        s = dados.get("instance", {}).get("state") if status == 200 and isinstance(dados, dict) else None
        return s if s in ("open", "connecting", "close") else "close"

    def conectar(self, instancia: str) -> dict:
        """Cria a instância (se ainda não existe) e pede o QR code e o código de pareamento. Nunca levanta: erro vira estado `erro`."""
        corpo = {"instanceName": instancia, "qrcode": True, "integration": "WHATSAPP-BAILEYS"}
        if self.webhook:
            corpo["webhook"] = {"url": self.webhook["url"], "byEvents": False, "base64": False, "events": ["MESSAGES_UPSERT"],
                                "headers": {"Authorization": "Bearer " + self.webhook["token"]}}
        try:
            self._http("POST", f"{self.url}/instance/create", self._cab(), corpo)  # já existir (403/409) não é erro
            status, dados = self._http("GET", f"{self.url}/instance/connect/{quote(instancia)}", self._cab(), None)
        except Exception:  # noqa: BLE001
            return {"estado": "erro", "qr": None, "codigo": None}
        if status != 200 or not isinstance(dados, dict):
            return {"estado": "erro", "qr": None, "codigo": None}
        qr = dados.get("base64")
        qr = qr if isinstance(qr, str) and QR_RE.fullmatch(qr) else None  # só PNG em base64: nada que a página possa interpretar como outra coisa
        cod = dados.get("pairingCode")
        cod = cod if isinstance(cod, str) and re.fullmatch(r"[A-Z0-9\-]{4,20}", cod) else None
        return {"estado": self.estado(instancia), "qr": qr, "codigo": cod}

    def enviar(self, instancia: str, numero: str, texto: str) -> tuple[str, str]:
        if nucleo.normalizar_numero(numero)[0] != numero:
            return NAO_ENVIADO, "número inválido"
        texto = (texto or "")[:TEXTO_MAX]
        if not texto.strip():
            return NAO_ENVIADO, "mensagem vazia"
        try:
            status, dados = self._http("POST", f"{self.url}/message/sendText/{quote(instancia)}", self._cab(),
                                       {"number": numero, "text": texto})
        except Exception:  # noqa: BLE001 - pode ter ido: não reenviar
            return INCERTO, "sem resposta da Evolution; não reenviado"
        if 200 <= status < 300:
            ident = dados.get("key", {}).get("id") if isinstance(dados, dict) else None
            return ENVIADO, str(ident or "")[:80]
        if 300 <= status < 400:
            return NAO_ENVIADO, "redirecionamento recusado"
        if 400 <= status < 500:
            return NAO_ENVIADO, f"a Evolution recusou (HTTP {status})"
        return INCERTO, f"a Evolution respondeu HTTP {status}; não reenviado"

    def __repr__(self) -> str:
        return f"ProvedorEvolution(url={self.url!r})"  # a chave não sai nem em log de erro


def provedor_do_ambiente(env: dict[str, str]):
    """`simulado` é o padrão: sair de verdade exige pedir `ZAP_ENVIOS_PROVEDOR=evolution` com URL e chave."""
    nome = env.get("ZAP_ENVIOS_PROVEDOR", "simulado")
    if nome == "simulado":
        return ProvedorSimulado()
    if nome == "evolution":
        if not (env.get("EVOLUTION_URL") and env.get("EVOLUTION_CHAVE")):
            raise RuntimeError("ZAP_ENVIOS_PROVEDOR=evolution pede EVOLUTION_URL e EVOLUTION_CHAVE")
        token, base = env.get("ZAP_ENVIOS_WEBHOOK_TOKEN", ""), env.get("BASE_URL", "").rstrip("/")
        hook = {"url": base + "/webhook/evolution", "token": token} if token and base.startswith("https://") else None
        return ProvedorEvolution(env["EVOLUTION_URL"], env["EVOLUTION_CHAVE"], webhook=hook)
    raise RuntimeError(f"ZAP_ENVIOS_PROVEDOR desconhecido: {nome!r} (simulado ou evolution)")


# ------------------------------------------------------------------ fila

class FilaCheia(Exception):
    """O usuário já tem mensagens demais esperando."""


def _local(t: float) -> dt.datetime:
    return dt.datetime.fromtimestamp(t, ZoneInfo(nucleo.TZ))


def _abertura(t: float, ritmo: nucleo.Ritmo, proximo_dia: bool = False) -> float:
    """Próxima abertura da janela: hoje, se ainda não abriu; senão amanhã (sempre amanhã com proximo_dia)."""
    local = _local(t)
    dia = local.date()
    if proximo_dia or local.hour >= ritmo.janela[1]:
        dia += dt.timedelta(days=1)
    return dt.datetime.combine(dia, dt.time(ritmo.janela[0]), tzinfo=ZoneInfo(nucleo.TZ)).timestamp()


class Fila:
    def __init__(self, pasta: Path, relogio: Callable[[], float] = time.time):
        self.db, self.agora = Path(pasta) / "envios.db", relogio
        Path(pasta).mkdir(parents=True, exist_ok=True)
        with closing(self._con()) as c:
            c.executescript("""
                pragma journal_mode=wal;
                create table if not exists campanhas(id integer primary key, usuario_id integer not null, nome text not null,
                    estado text not null default 'previa', criada_em real not null, observacao text not null default '');
                create table if not exists mensagens(id integer primary key, campanha_id integer not null references campanhas(id),
                    usuario_id integer not null, remetente text not null, instancia text not null, numero text not null,
                    texto text not null, quando real not null, status text not null default 'agendada', tentativa_em real,
                    detalhe text not null default '');
                create index if not exists msg_fila on mensagens(status, quando);
                create index if not exists msg_rem on mensagens(usuario_id, remetente, tentativa_em);
                create table if not exists numeros(usuario_id integer not null, remetente text not null, criada_em real not null,
                    primary key(usuario_id, remetente));
                create table if not exists saidas(usuario_id integer not null, numero text not null, criada_em real not null,
                    primary key(usuario_id, numero));
            """)
            colunas = {r[1] for r in c.execute("pragma table_info(campanhas)")}
            if "observacao" not in colunas:  # banco criado antes da tela de campanhas
                c.execute("alter table campanhas add column observacao text not null default ''")
            if "ritmo" not in colunas:  # banco criado antes do modo overkill: tudo que já existia segue no ritmo normal
                c.execute("alter table campanhas add column ritmo text not null default 'normal'")

    def _con(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.db, timeout=10, isolation_level=None)
        c.row_factory = sqlite3.Row
        return c

    # ---- campanhas
    def criar_campanha(self, usuario_id: int, nome: str, agenda: list[dict], observacao: str = "", ritmo: str = "normal") -> int:
        """`agenda` é a saída de nucleo.planejar_multi. A campanha nasce em `previa`: nada sai até `confirmar`.
        `ritmo` é o nome em nucleo.RITMOS; o worker usa o da campanha na hora de enviar, não um global."""
        if ritmo not in nucleo.RITMOS:
            raise ValueError(f"ritmo desconhecido: {ritmo!r}")
        if not agenda:
            raise ValueError("campanha vazia")
        if len(agenda) > nucleo.MAX_LINHAS:
            raise ValueError(f"a campanha tem {len(agenda)} mensagens; o teto é {nucleo.MAX_LINHAS}")
        linhas = []
        for a in agenda:
            if nucleo.normalizar_numero(a["numero"])[0] != a["numero"] or not REMETENTE_RE.fullmatch(a["remetente"]) \
                    or not a["texto"].strip() or len(a["texto"]) > TEXTO_MAX:
                raise ValueError(f"item inválido na agenda: {a['numero']!r}")
            linhas.append((usuario_id, a["remetente"], nome_da_instancia(usuario_id, a["remetente"]), a["numero"], a["texto"],
                           dt.datetime.fromisoformat(a["quando"]).timestamp()))
        with closing(self._con()) as c:
            c.execute("begin immediate")
            pend = c.execute("select count(*) from mensagens where usuario_id=? and status in (?,?)", (usuario_id, AGENDADA, ENVIANDO)).fetchone()[0]
            if pend + len(linhas) > MAX_PENDENTES_POR_USUARIO:
                c.execute("rollback")
                raise FilaCheia(f"já há {pend} mensagens esperando; o teto é {MAX_PENDENTES_POR_USUARIO}")
            cid = c.execute("insert into campanhas(usuario_id, nome, criada_em, observacao, ritmo) values(?,?,?,?,?)",
                            (usuario_id, nome[:80], self.agora(), observacao[:600], ritmo)).lastrowid
            c.executemany("insert into mensagens(campanha_id, usuario_id, remetente, instancia, numero, texto, quando) values(?,?,?,?,?,?,?)",
                          [(cid, *ln) for ln in linhas])
            c.execute("commit")
        return cid

    def _dona(self, c: sqlite3.Connection, campanha_id: int, usuario_id: int) -> sqlite3.Row:
        k = c.execute("select * from campanhas where id=? and usuario_id=?", (campanha_id, usuario_id)).fetchone()
        if not k:
            raise LookupError("campanha não encontrada")  # a de outra pessoa responde igual a uma que não existe
        return k

    def confirmar(self, campanha_id: int, usuario_id: int) -> None:
        with closing(self._con()) as c:
            c.execute("begin immediate")
            if self._dona(c, campanha_id, usuario_id)["estado"] != "previa":
                c.execute("rollback")
                raise ValueError("só uma campanha em prévia pode ser confirmada")
            c.execute("update campanhas set estado='confirmada' where id=?", (campanha_id,))
            c.execute("commit")

    def cancelar(self, campanha_id: int, usuario_id: int) -> int:
        with closing(self._con()) as c:
            c.execute("begin immediate")
            self._dona(c, campanha_id, usuario_id)
            c.execute("update campanhas set estado='cancelada' where id=?", (campanha_id,))
            n = c.execute("update mensagens set status=?, detalhe='campanha cancelada' where campanha_id=? and status=?",
                          (CANCELADA, campanha_id, AGENDADA)).rowcount
            c.execute("commit")
            return n

    def plano(self, campanha_id: int, usuario_id: int) -> list[dict]:
        """A prévia por linha: hora, número, texto e situação de cada mensagem."""
        with closing(self._con()) as c:
            self._dona(c, campanha_id, usuario_id)
            return [{"quando": _local(r["quando"]).isoformat(), "numero": r["numero"], "remetente": r["remetente"],
                     "texto": r["texto"], "status": r["status"], "detalhe": r["detalhe"]}
                    for r in c.execute("select * from mensagens where campanha_id=? order by quando, id", (campanha_id,))]

    def numeros(self, usuario_id: int) -> list[str]:
        with closing(self._con()) as c:
            return [r[0] for r in c.execute("select remetente from numeros where usuario_id=? order by criada_em, remetente", (usuario_id,))]

    def adicionar_numero(self, usuario_id: int, remetente: str) -> bool:
        """True se é novo. Até 10 por conta (cada número é um risco de ban separado)."""
        if not REMETENTE_RE.fullmatch(remetente):
            raise ValueError("o nome do número usa letras, números, - e _ (até 40)")
        with closing(self._con()) as c:
            c.execute("begin immediate")
            if c.execute("select 1 from numeros where usuario_id=? and remetente=?", (usuario_id, remetente)).fetchone():
                c.execute("rollback")
                return False
            if c.execute("select count(*) from numeros where usuario_id=?", (usuario_id,)).fetchone()[0] >= nucleo.MAX_NUMEROS_POR_CONTA:
                c.execute("rollback")
                raise ValueError(f"o limite é {nucleo.MAX_NUMEROS_POR_CONTA} números por conta")
            c.execute("insert into numeros(usuario_id, remetente, criada_em) values(?,?,?)", (usuario_id, remetente, self.agora()))
            c.execute("commit")
            return True

    def listar(self, usuario_id: int, limite: int = 50) -> list[dict]:
        """As campanhas da pessoa, da mais nova para a mais velha, com a contagem de mensagens por situação."""
        with closing(self._con()) as c:
            saida = []
            for k in c.execute("select * from campanhas where usuario_id=? order by id desc limit ?", (usuario_id, limite)).fetchall():
                cont = {r[0]: r[1] for r in c.execute("select status, count(*) from mensagens where campanha_id=? group by status", (k["id"],))}
                saida.append({"id": k["id"], "nome": k["nome"], "estado": k["estado"], "criada_em": k["criada_em"], "mensagens": cont})
            return saida

    def observacao(self, campanha_id: int, usuario_id: int) -> str:
        with closing(self._con()) as c:
            return self._dona(c, campanha_id, usuario_id)["observacao"]

    def resumo(self, campanha_id: int, usuario_id: int) -> dict:
        with closing(self._con()) as c:
            k = self._dona(c, campanha_id, usuario_id)
            cont = {r[0]: r[1] for r in c.execute("select status, count(*) from mensagens where campanha_id=? group by status", (campanha_id,))}
            return {"estado": k["estado"], "mensagens": cont, "ritmo": k["ritmo"]}

    # ---- saída (opt-out)
    def registrar_saida(self, usuario_id: int, numero: str) -> int:
        n, _ = self._registrar_saida(usuario_id, numero)
        return n

    def _registrar_saida(self, usuario_id: int, numero: str) -> tuple[int, bool]:
        """(mensagens canceladas, a saída é nova?). A confirmação só vai na primeira vez: quem repete SAIR não ganha outra mensagem."""
        num = nucleo.normalizar_numero(numero)[0]
        if not num:
            raise ValueError("número inválido")
        with closing(self._con()) as c:
            c.execute("begin immediate")
            nova = c.execute("select 1 from saidas where usuario_id=? and numero=?", (usuario_id, num)).fetchone() is None
            c.execute("insert or ignore into saidas(usuario_id, numero, criada_em) values(?,?,?)", (usuario_id, num, self.agora()))
            n = c.execute("update mensagens set status=?, detalhe='pediu para sair' where usuario_id=? and numero=? and status=?",
                          (CANCELADA, usuario_id, num, AGENDADA)).rowcount
            c.execute("commit")
            return n, nova

    def saidas_do_usuario(self, usuario_id: int) -> frozenset[str]:
        with closing(self._con()) as c:
            return frozenset(r[0] for r in c.execute("select numero from saidas where usuario_id=?", (usuario_id,)))

    def usuario_da_instancia(self, instancia: str) -> int | None:
        """De quem é a instância: a que já mandou (ou agendou) mensagens. O nome é hash de usuário+número, então não colide entre contas."""
        with closing(self._con()) as c:
            r = c.execute("select usuario_id from mensagens where instancia=? limit 1", (instancia,)).fetchone()
            return r[0] if r else None

    def tratar_resposta(self, evento: object, provedor=None) -> str:
        """Uma resposta recebida pelo webhook. Devolve só uma categoria (nunca número nem texto, que vão para o log)."""
        r = extrair_resposta(evento)
        if r is None:
            return "ignorado"
        instancia, numero, texto = r
        if not eh_pedido_de_saida(texto):
            return "sem_pedido"
        usuario = self.usuario_da_instancia(instancia)
        if usuario is None:
            return "instancia_desconhecida"
        _, nova = self._registrar_saida(usuario, numero)
        if provedor is not None and nova:
            # resposta a quem acabou de nos escrever: não conta no ritmo nem no teto do dia, e só vai na primeira vez
            resultado, _ = provedor.enviar(instancia, numero, CONFIRMA_SAIDA)
            return "saida_registrada" if resultado == ENVIADO else "saida_registrada_sem_aviso"
        return "saida_registrada"

    # ---- o worker
    def tick(self, agora: float, provedor, ritmo: nucleo.Ritmo = nucleo.RITMO_PADRAO) -> dict:
        """Uma passada: no máximo UMA mensagem por número. Chamar a cada poucos segundos; seguro com várias réplicas."""
        saida = {"enviadas": 0, "adiadas": 0, "canceladas": 0, "incertas": 0, "nao_enviadas": 0}
        with closing(self._con()) as c:
            c.execute("update mensagens set status=?, detalhe='o processo parou durante o envio; não reenviado' where status=? and tentativa_em<?",
                      (INCERTO, ENVIANDO, agora - PRESO_TTL_S))
            alvos = [(r[0], r[1]) for r in c.execute(
                "select distinct m.usuario_id, m.remetente from mensagens m join campanhas k on k.id=m.campanha_id "
                "where m.status=? and m.quando<=? and k.estado='confirmada'", (AGENDADA, agora))]
        for usuario, remetente in alvos:
            self._um(usuario, remetente, agora, provedor, ritmo, saida)
        return saida

    def _reivindicar(self, usuario: int, rem: str, agora: float, ritmo: nucleo.Ritmo, saida: dict) -> sqlite3.Row | None:
        c = self._con()
        try:
            c.execute("begin immediate")
            m = c.execute("select m.*, k.ritmo as ritmo_campanha from mensagens m join campanhas k on k.id=m.campanha_id "
                          "where m.usuario_id=? and m.remetente=? and m.status=? and m.quando<=? and k.estado='confirmada' "
                          "order by m.quando, m.id limit 1", (usuario, rem, AGENDADA, agora)).fetchone()
            if not m:
                c.execute("commit")
                return None
            # O ritmo é o da campanha da mensagem (overkill ou normal); o `ritmo` recebido só vale para campanha de ritmo desconhecido.
            ritmo = nucleo.RITMOS.get(m["ritmo_campanha"], ritmo) if m["ritmo_campanha"] != "normal" else ritmo
            ultimo = c.execute("select max(tentativa_em) from mensagens where usuario_id=? and remetente=?", (usuario, rem)).fetchone()[0]
            if ultimo is not None and agora - ultimo < ritmo.intervalo_s[0]:
                c.execute("commit")
                return None  # o intervalo mínimo vale mesmo com 1 hora de atraso acumulado
            if c.execute("select 1 from saidas where usuario_id=? and numero=?", (usuario, m["numero"])).fetchone():
                c.execute("update mensagens set status=?, detalhe='pediu para sair' where id=?", (CANCELADA, m["id"]))
                saida["canceladas"] += 1
                c.execute("commit")
                return None
            if not ritmo.janela[0] <= _local(agora).hour < ritmo.janela[1]:
                c.execute("update mensagens set quando=? where id=?", (_abertura(agora, ritmo), m["id"]))
                saida["adiadas"] += 1
                c.execute("commit")
                return None
            ini = dt.datetime.combine(_local(agora).date(), dt.time(0), tzinfo=ZoneInfo(nucleo.TZ)).timestamp()
            feitas = c.execute("select count(*) from mensagens where usuario_id=? and remetente=? and status in (?,?,?) "
                               "and tentativa_em>=? and tentativa_em<?", (usuario, rem, ENVIANDO, ENVIADO, INCERTO, ini, ini + 86400)).fetchone()[0]
            if feitas >= ritmo.teto_dia:
                c.execute("update mensagens set quando=? where id=?", (_abertura(agora, ritmo, proximo_dia=True), m["id"]))
                saida["adiadas"] += 1
                c.execute("commit")
                return None
            c.execute("update mensagens set status=?, tentativa_em=? where id=?", (ENVIANDO, agora, m["id"]))
            c.execute("commit")
            return m
        except Exception:
            c.execute("rollback")
            raise
        finally:
            c.close()

    def _um(self, usuario: int, rem: str, agora: float, provedor, ritmo: nucleo.Ritmo, saida: dict) -> None:
        m = self._reivindicar(usuario, rem, agora, ritmo, saida)
        if m is None:
            return
        try:
            aberta = provedor.estado(m["instancia"]) == "open"
        except Exception:  # noqa: BLE001
            aberta = False
        if not aberta:  # nada saiu: volta para a fila sem contar tentativa
            with closing(self._con()) as c:
                c.execute("update mensagens set status=?, tentativa_em=null, quando=?, detalhe='número desconectado; tenta de novo' where id=?",
                          (AGENDADA, agora + REAGENDA_DESCONECTADO_S, m["id"]))
            saida["adiadas"] += 1
            return
        try:
            status, detalhe = provedor.enviar(m["instancia"], m["numero"], m["texto"])
            if status not in RESULTADOS:
                status, detalhe = INCERTO, "resposta desconhecida do provedor; não reenviado"
        except Exception as e:  # noqa: BLE001 - não sabemos se saiu
            status, detalhe = INCERTO, f"erro inesperado ({type(e).__name__}); não reenviado"
        with closing(self._con()) as c:
            c.execute("update mensagens set status=?, detalhe=? where id=?", (status, detalhe[:200], m["id"]))
        saida[{ENVIADO: "enviadas", INCERTO: "incertas", NAO_ENVIADO: "nao_enviadas"}[status]] += 1


def executar_worker(fila: Fila, provedor, relogio: Callable[[], float], parar: threading.Event, pausa_s: float = 5.0,
                    ritmo: nucleo.Ritmo = nucleo.RITMO_PADRAO) -> None:
    """O laço do worker: uma passada a cada `pausa_s`. Erro numa passada não derruba o laço (o próximo tick refaz o que ficou) e o log leva só o tipo."""
    while not parar.is_set():
        try:
            fila.tick(relogio(), provedor, ritmo)
        except Exception as e:  # noqa: BLE001
            print(f"worker: erro na passada ({type(e).__name__})", flush=True)
        parar.wait(pausa_s)
