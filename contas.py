"""Contas do zap-envios: login por e-mail com código de 6 dígitos, sessão e limites. SQLite, sem rede própria.

O que este módulo impede (cada regra tem um abuso real atrás):
- código chutado: 5 tentativas por código, 6 dígitos, validade de 10 min, uso único, e um pedido novo invalida o anterior;
- e-mail usado como arma (mandar código para a caixa de um terceiro): 60 s entre pedidos e 5 por hora por e-mail;
- conta em série: 20 pedidos por hora por IP e `+alias`/pontos do Gmail contam como o mesmo e-mail;
- vazamento do banco: nem o código, nem o token de sessão, nem o IP ficam em claro (HMAC com segredo do servidor / sha256);
- descobrir quem já tem conta: o pedido de código responde igual para e-mail novo e antigo.
O envio é injetado (`enviar(email, codigo)`): simulado em teste e em dev, Resend em produção.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import smtplib
import sqlite3
import ssl
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from contextlib import closing
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path

CODIGO_VALIDADE_S = 600
CODIGO_TENTATIVAS = 5
REENVIO_MIN_S = 60
TETO_CONTAS_PADRAO = 100_000
ESPERA_MAX = 100_000  # quem gira IP e e-mail não enche o disco: passou disso, o e-mail novo recebe a mesma resposta e não é guardado
ESPERA_VALIDADE_S = 180 * 86400  # a lista de espera guarda só o e-mail e some em 180 dias (LGPD: finalidade acabou)
PEDIDOS_POR_EMAIL_HORA = 5
PEDIDOS_POR_IP_HORA = 20
CONFIRMACOES_POR_IP_HORA = 30
SESSAO_VALIDADE_S = 30 * 86400
HORA = 3600

EMAIL_RE = re.compile(r"^[a-z0-9._%+\-]+@[a-z0-9\-]+(\.[a-z0-9\-]+)+$")
GMAIL = {"gmail.com", "googlemail.com"}
COM_PLUS = {"outlook.com", "hotmail.com", "live.com", "icloud.com", "me.com", "proton.me", "protonmail.com"}

PASSAROS = ("sabia", "bem-te-vi", "tucano", "arara", "beija-flor", "curio", "canario", "joao-de-barro", "quero-quero",
            "uirapuru", "gaviao", "coruja", "garca", "colibri", "tiziu", "pardal", "andorinha", "pavao", "flamingo",
            "periquito", "araponga", "jacu", "maritaca", "sanhaco", "tie-sangue", "bigodinho", "cardeal", "gralha")
ADJETIVOS = ("azul", "veloz", "curioso", "sereno", "valente", "alegre", "discreto", "atento", "paciente", "leve",
             "madrugador", "teimoso", "esperto", "calmo", "audaz", "gentil", "firme", "brilhante", "ligeiro", "sabido")


class LoginRecusado(Exception):
    """Recusa com código estável (para a tela) e mensagem em português."""

    def __init__(self, codigo: str, mensagem: str, espere_s: int = 0):
        super().__init__(mensagem)
        self.codigo, self.mensagem, self.espere_s = codigo, mensagem, espere_s


def normalizar_email(bruto: str) -> str | None:
    """Minúsculo, sem espaço; Gmail sem pontos e sem +alias, outros provedores sem +alias.
    Sem isso, `a+1@gmail.com`, `a+2@...` seriam contas e cotas infinitas para uma caixa só."""
    e = (bruto or "").strip().lower()
    if len(e) > 254 or not EMAIL_RE.match(e):
        return None
    local, dominio = e.rsplit("@", 1)
    if dominio in GMAIL:
        local = local.split("+", 1)[0].replace(".", "")
    elif dominio in COM_PLUS:
        local = local.split("+", 1)[0]
    return f"{local}@{dominio}" if local else None


# ------------------------------------------------------------------ envio do código

class EmissorSimulado:
    """Teste e dev: guarda em memória, não manda nada. Em produção o app recusa subir assim (ver emissor_do_ambiente)."""

    def __init__(self) -> None:
        self.enviados: list[tuple[str, str]] = []

    def __call__(self, email: str, codigo: str) -> None:
        self.enviados.append((email, codigo))


def _transporte_http(req: urllib.request.Request) -> int:
    try:
        with urllib.request.urlopen(req, timeout=15) as r:  # URL fixa https do Resend
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def _assunto(codigo: str) -> str:
    return f"Seu código do zap-envios: {codigo}"


def _texto(codigo: str) -> str:
    return (f"Seu código é {codigo}. Vale por {CODIGO_VALIDADE_S // 60} minutos e só funciona uma vez.\n"
            "Se não foi você, ignore este e-mail.")


class EmissorSMTP:
    """SMTP SSL (porta 465 por padrão). Na Genesis é o e-mail próprio (Stalwart, que sai pelo relé do Cloudflare com DKIM);
    para quem hospedar o projeto, qualquer servidor SMTP. Caixa e senha vêm do ambiente, nunca do código."""

    def __init__(self, host: str, porta: int, usuario: str, senha: str, remetente: str, conectar: Callable | None = None):
        self.host, self.porta, self.usuario, self.remetente = host, porta, usuario, remetente
        self._senha, self._conectar = senha, conectar

    def __call__(self, email: str, codigo: str) -> None:
        m = EmailMessage()
        m["From"], m["To"], m["Subject"] = self.remetente, email, _assunto(codigo)
        m["Date"], m["Message-ID"] = formatdate(), make_msgid(domain=self.remetente.rsplit("@", 1)[-1].strip("> ") or "localhost")
        m["Auto-Submitted"] = "auto-generated"  # e-mail transacional: responder a ele não abre conversa nem dispara resposta automática
        m.set_content(_texto(codigo))
        con = self._conectar() if self._conectar else smtplib.SMTP_SSL(self.host, self.porta, context=ssl.create_default_context(), timeout=30)
        with con as smtp:
            smtp.login(self.usuario, self._senha)
            if smtp.send_message(m):  # dicionário não vazio = o servidor recusou o destinatário
                raise RuntimeError("o servidor SMTP recusou o destinatário")

    def __repr__(self) -> str:
        return f"EmissorSMTP(host={self.host!r}, porta={self.porta}, remetente={self.remetente!r})"  # a senha não sai nem em log de erro


class EmissorResend:
    """POST https://api.resend.com/emails. O Cloudflare do Resend recusa cliente sem User-Agent (medido no alertas.py da casa)."""

    def __init__(self, chave: str, remetente: str, transporte: Callable[[urllib.request.Request], int] = _transporte_http):
        self._chave, self.remetente, self._transporte = chave, remetente, transporte

    def __call__(self, email: str, codigo: str) -> None:
        corpo = {"from": self.remetente, "to": [email], "subject": _assunto(codigo), "text": _texto(codigo)}
        req = urllib.request.Request("https://api.resend.com/emails", json.dumps(corpo).encode(), method="POST",
                                     headers={"Authorization": f"Bearer {self._chave}", "Content-Type": "application/json",
                                              "User-Agent": "zap-envios/0.1"})
        if (status := self._transporte(req)) >= 300:
            raise RuntimeError(f"resend recusou o envio (HTTP {status})")  # nunca inclui a chave nem o código

    def __repr__(self) -> str:
        return f"EmissorResend(remetente={self.remetente!r})"  # a chave não sai nem em log de erro


def emissor_do_ambiente(env: dict[str, str]) -> Callable[[str, str], None]:
    """SMTP próprio se houver SMTP_HOST/SMTP_USUARIO/SMTP_SENHA/EMAIL_FROM (é o caminho da casa); senão Resend; o simulado só
    com ZAP_ENVIOS_SIMULAR_EMAIL=1. Sem nenhum dos três, não sobe: um login que 'envia' o código para lugar nenhum parece
    funcionar e ninguém entra."""
    if all(env.get(k) for k in ("SMTP_HOST", "SMTP_USUARIO", "SMTP_SENHA", "EMAIL_FROM")):
        porta = env.get("SMTP_PORTA", "465")
        if not porta.isdigit():
            raise RuntimeError("SMTP_PORTA precisa ser um número")
        return EmissorSMTP(env["SMTP_HOST"], int(porta), env["SMTP_USUARIO"], env["SMTP_SENHA"], env["EMAIL_FROM"])
    if env.get("RESEND_API_KEY") and env.get("EMAIL_FROM"):
        return EmissorResend(env["RESEND_API_KEY"], env["EMAIL_FROM"])
    if env.get("ZAP_ENVIOS_SIMULAR_EMAIL") == "1":
        return EmissorSimulado()
    raise RuntimeError("sem e-mail configurado: SMTP_HOST/SMTP_USUARIO/SMTP_SENHA/EMAIL_FROM, ou RESEND_API_KEY/EMAIL_FROM "
                       "(ou ZAP_ENVIOS_SIMULAR_EMAIL=1, só para desenvolvimento)")


# ------------------------------------------------------------------ banco

class Contas:
    def __init__(self, pasta: Path, segredo: bytes, relogio: Callable[[], float] = time.time, teto_contas: int = TETO_CONTAS_PADRAO):
        if len(segredo) < 32:
            raise ValueError("o segredo do servidor precisa de 32 bytes ou mais")
        if teto_contas < 0:
            raise ValueError("o teto de contas não pode ser negativo (0 fecha o cadastro)")
        self.db, self._segredo, self.agora, self.teto_contas = Path(pasta) / "contas.db", segredo, relogio, teto_contas
        Path(pasta).mkdir(parents=True, exist_ok=True)
        with closing(self._con()) as c:
            c.executescript("""
                pragma journal_mode=wal;
                create table if not exists usuarios(id integer primary key, email text unique not null,
                    usuario text unique not null, criado_em real not null);
                create table if not exists codigos(id integer primary key, email text not null, hash text not null,
                    criado_em real not null, expira real not null, tentativas integer not null default 0, usado integer not null default 0);
                create table if not exists limites(chave text not null, t real not null);
                create index if not exists limites_chave on limites(chave, t);
                create table if not exists sessoes(hash text primary key, usuario_id integer not null, expira real not null);
                create table if not exists espera(email text primary key, criada_em real not null);
            """)

    def _con(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.db, timeout=10, isolation_level=None)
        c.row_factory = sqlite3.Row
        return c

    def _h(self, *partes: str) -> str:
        return hmac.new(self._segredo, ":".join(partes).encode(), hashlib.sha256).hexdigest()

    def _contagem(self, c: sqlite3.Connection, chave: str, t: float) -> int:
        return c.execute("select count(*) from limites where chave=? and t>?", (chave, t - HORA)).fetchone()[0]

    def pedir_codigo(self, email: str, ip: str, enviar: Callable[[str, str], None]) -> dict:
        """Responde igual para e-mail novo e antigo. Recusa por limite com o tempo de espera."""
        em = normalizar_email(email)
        if not em:
            raise LoginRecusado("email_invalido", "Esse e-mail não parece válido.")
        t, k_em, k_ip = self.agora(), "pedido-em:" + self._h("em", em), "pedido-ip:" + self._h("ip", ip)
        codigo = f"{secrets.randbelow(10**6):06d}"
        c = self._con()
        try:
            c.execute("begin immediate")
            c.execute("delete from limites where t<?", (t - HORA,))
            c.execute("delete from codigos where criado_em<?", (t - 86400,))
            c.execute("delete from espera where criada_em<?", (t - ESPERA_VALIDADE_S,))
            ultimo = c.execute("select criado_em from codigos where email=? order by criado_em desc limit 1", (em,)).fetchone()
            if ultimo and t - ultimo["criado_em"] < REENVIO_MIN_S:
                faltam = int(REENVIO_MIN_S - (t - ultimo["criado_em"])) + 1
                c.execute("commit")
                raise LoginRecusado("aguarde", f"Espere {faltam} s para pedir outro código.", faltam)
            if self._contagem(c, k_em, t) >= PEDIDOS_POR_EMAIL_HORA or self._contagem(c, k_ip, t) >= PEDIDOS_POR_IP_HORA:
                c.execute("commit")
                raise LoginRecusado("muitos_pedidos", "Muitos pedidos. Tente de novo daqui a pouco.", HORA)
            c.executemany("insert into limites(chave, t) values(?, ?)", [(k_em, t), (k_ip, t)])
            if self._cheia(c) and not c.execute("select 1 from usuarios where email=?", (em,)).fetchone():
                # teto cheio e e-mail novo: vai para a espera e NÃO gasta e-mail; a resposta é a mesma de quem recebe o código
                c.execute("insert or ignore into espera(email, criada_em) select ?, ? where (select count(*) from espera) < ?", (em, t, ESPERA_MAX))
                c.execute("commit")
                return {"ok": True, "valido_por_s": CODIGO_VALIDADE_S}
            c.execute("update codigos set usado=1 where email=? and usado=0", (em,))  # o pedido novo invalida o anterior
            novo = c.execute("insert into codigos(email, hash, criado_em, expira) values(?,?,?,?)",
                             (em, self._h("cod", em, codigo), t, t + CODIGO_VALIDADE_S)).lastrowid
            c.execute("commit")
        except LoginRecusado:
            raise
        except Exception:
            c.execute("rollback")
            raise
        finally:
            c.close()
        try:
            enviar(em, codigo)
        except Exception as e:
            with closing(self._con()) as c2:  # código que ninguém recebeu não pode ficar valendo
                c2.execute("update codigos set usado=1 where id=?", (novo,))
            raise LoginRecusado("envio_falhou", "Não consegui enviar o e-mail agora. Tente de novo.") from e
        return {"ok": True, "valido_por_s": CODIGO_VALIDADE_S}

    def confirmar_codigo(self, email: str, codigo: str, ip: str) -> dict:
        """{token, usuario, novo}. Erro sempre com a mesma mensagem: não diz se o e-mail existe nem se o código expirou."""
        recusa = LoginRecusado("codigo_invalido", "Código inválido ou expirado.")
        em = normalizar_email(email)
        if not em or not re.fullmatch(r"\d{6}", (codigo or "").strip()):
            raise recusa
        t, k_ip = self.agora(), "confirma-ip:" + self._h("ip", ip)
        c = self._con()
        try:
            c.execute("begin immediate")
            if self._contagem(c, k_ip, t) >= CONFIRMACOES_POR_IP_HORA:
                c.execute("commit")
                raise LoginRecusado("muitos_pedidos", "Muitas tentativas. Tente de novo daqui a pouco.", HORA)
            c.execute("insert into limites(chave, t) values(?, ?)", (k_ip, t))
            linha = c.execute("select * from codigos where email=? and usado=0 order by criado_em desc limit 1", (em,)).fetchone()
            if not linha or linha["expira"] < t:
                c.execute("commit")
                raise recusa
            if not hmac.compare_digest(linha["hash"], self._h("cod", em, codigo.strip())):
                c.execute("update codigos set tentativas=tentativas+1, usado=(tentativas+1>=?) where id=?",
                          (CODIGO_TENTATIVAS, linha["id"]))
                c.execute("commit")
                raise recusa
            c.execute("update codigos set usado=1 where id=?", (linha["id"],))
            r = self._abrir_sessao(c, em, t)
            c.execute("commit")
        except LoginRecusado:
            raise
        except Exception:
            c.execute("rollback")
            raise
        finally:
            c.close()
        return r

    def entrar_verificado(self, email: str) -> dict:
        """Login por um provedor que já provou o e-mail (Google com email_verified): mesma conta, mesmo teto e mesma lista de espera
        do login por código, para o botão do Google não virar uma porta lateral que fura o teto de contas."""
        em = normalizar_email(email)
        if not em:
            raise LoginRecusado("email_invalido", "E-mail inválido.")
        c = self._con()
        try:
            c.execute("begin immediate")
            r = self._abrir_sessao(c, em, self.agora())
            c.execute("commit")
        except LoginRecusado:
            raise
        except Exception:
            c.execute("rollback")
            raise
        finally:
            c.close()
        return r

    def _abrir_sessao(self, c: sqlite3.Connection, em: str, t: float) -> dict:
        """Dentro de uma transação aberta: cria a conta se for nova (ou manda para a espera) e abre a sessão."""
        usuario = c.execute("select * from usuarios where email=?", (em,)).fetchone()
        novo = usuario is None
        if novo and self._cheia(c):  # a corrida pelas últimas vagas se decide aqui, dentro da transação
            c.execute("insert or ignore into espera(email, criada_em) select ?, ? where (select count(*) from espera) < ?", (em, t, ESPERA_MAX))
            c.execute("commit")
            raise LoginRecusado("lotado", "As vagas acabaram. Guardamos o seu e-mail na lista de espera.")
        if novo:
            nome = self._nome_livre(c)
            c.execute("insert into usuarios(email, usuario, criado_em) values(?,?,?)", (em, nome, t))
            usuario = c.execute("select * from usuarios where email=?", (em,)).fetchone()
        token = secrets.token_urlsafe(32)
        c.execute("insert into sessoes(hash, usuario_id, expira) values(?,?,?)",
                  (hashlib.sha256(token.encode()).hexdigest(), usuario["id"], t + SESSAO_VALIDADE_S))
        return {"token": token, "usuario": {"id": usuario["id"], "usuario": usuario["usuario"]}, "novo": novo}

    def _cheia(self, c: sqlite3.Connection) -> bool:
        return c.execute("select count(*) from usuarios").fetchone()[0] >= self.teto_contas

    def total(self) -> int:
        with closing(self._con()) as c:
            return c.execute("select count(*) from usuarios").fetchone()[0]

    def lotada(self) -> bool:
        with closing(self._con()) as c:
            return self._cheia(c)

    def na_espera(self) -> int:
        with closing(self._con()) as c:
            return c.execute("select count(*) from espera").fetchone()[0]

    def _nome_livre(self, c: sqlite3.Connection) -> str:
        """pássaro-adjetivo; se colidir, ganha número. Escolha criptográfica: o nome não deixa prever o e-mail nem a ordem."""
        for i in range(60):
            nome = f"{secrets.choice(PASSAROS)}-{secrets.choice(ADJETIVOS)}"
            if i >= 5:
                nome += f"-{secrets.randbelow(900) + 100}"
            if not c.execute("select 1 from usuarios where usuario=?", (nome,)).fetchone():
                return nome
        raise RuntimeError("não achei nome de usuário livre")

    def sessao(self, token: str) -> dict | None:
        if not token:
            return None
        with closing(self._con()) as c:
            r = c.execute("select u.id, u.usuario, s.expira from sessoes s join usuarios u on u.id=s.usuario_id where s.hash=?",
                          (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
            if not r:
                return None
            if r["expira"] < self.agora():
                c.execute("delete from sessoes where hash=?", (hashlib.sha256(token.encode()).hexdigest(),))
                return None
            return {"id": r["id"], "usuario": r["usuario"]}

    def sair(self, token: str) -> None:
        with closing(self._con()) as c:
            c.execute("delete from sessoes where hash=?", (hashlib.sha256((token or "").encode()).hexdigest(),))
