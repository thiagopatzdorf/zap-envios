"""Camada HTTP do zap-envios: entrar com e-mail e código, painel e cookie de sessão. Só biblioteca padrão.

O que esta camada impede (cada regra tem um abuso real atrás):
- CSRF: POST de outra origem é recusado antes de qualquer e-mail sair (cookie SameSite=Lax + conferência de Origin);
- IP falsificado para furar o limite por IP: `X-Forwarded-For` nunca vale; `CF-Connecting-IP` só com ZAP_ENVIOS_CONFIAR_PROXY=1
  (liga só se o app é alcançável apenas pelo Cloudflare/túnel);
- XSS: tudo que o visitante digita volta escapado, e a CSP não permite script nem estilo inline;
- corpo gigante ou lento: limite de 2 KiB, tipo fixo e tempo-limite por conexão;
- vazar o estado dos segredos: o molde expunha /conectores sem login; aqui essas rotas não existem.
"""
from __future__ import annotations

import hashlib
import hmac
import html
import ipaddress
import json
import re
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import campanhas
import contas as ct
import envio
import nucleo
import oauth

AQUI = Path(__file__).resolve().parent
COOKIE = "zap_sessao"
COOKIE_GOOGLE = "zap_google"  # estado.verificador do OAuth; vive 10 min e só no caminho do retorno
CORPO_MAX = 2048
WEBHOOK_CORPO_MAX = 65_536
CAMPO_MAX = 300
CAMPANHA_CORPO_MAX = 140_000  # a planilha (100 mil caracteres) mais a mensagem; só a rota da prévia aceita tanto
CAMPANHA_CAMPO_MAX = campanhas.PLANILHA_MAX + 1
CAMPANHA_ID_RE = re.compile(r"/campanhas/(\d{1,9})(?:/(confirmar|cancelar))?")
TOKEN_RE = re.compile(r"[A-Za-z0-9_\-]{20,80}")
REPO = "https://github.com/thiagopatzdorf/zap-envios"
SEGURANCA = (
    ("Content-Security-Policy", "default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"),
    ("X-Content-Type-Options", "nosniff"),
    # same-origin, e não no-referrer: com no-referrer o navegador manda `Origin: null` no POST de formulário da
    # própria página, a conferência de origem recusa com 403 e nenhum botão funciona (Pombo Correio, 25/11).
    ("Referrer-Policy", "same-origin"),
    ("X-Frame-Options", "DENY"),
    ("Permissions-Policy", "camera=(), microphone=(), geolocation=()"),
)


@dataclass(frozen=True)
class Ctx:
    contas: ct.Contas
    emissor: Callable[[str, str], None]
    base_url: str = ""
    confiar_proxy: bool = False
    css: bytes = b""
    fila: envio.Fila | None = None
    webhook_token: str = ""
    provedor: object = None  # quem envia de verdade (conectar número e confirmar o SAIR); None = só leitura
    simulado: bool = True  # provedor de WhatsApp simulado: a tela avisa que nada sai de verdade
    google: oauth.Google | None = None  # sem credenciais o botão do Google não aparece e só o e-mail vale

    @property
    def https(self) -> bool:
        return self.base_url.startswith("https://")


def carregar_css() -> bytes:
    return (AQUI / "static" / "estilo.css").read_bytes()


# ------------------------------------------------------------------ páginas (tudo que vem do visitante passa por esc)

def esc(s: str) -> str:
    return html.escape(s or "", quote=True)


def pagina(titulo: str, corpo: str, largo: bool = False) -> bytes:
    return (f'<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{esc(titulo)} · zap-envios</title>'
            f'<link rel="stylesheet" href="/static/estilo.css"></head><body><main{' class="largo"' if largo else ''}>{corpo}</main>'
            f'<footer>Código aberto (AGPL-3.0) · <a href="{REPO}" rel="noopener noreferrer">github.com/thiagopatzdorf/zap-envios</a></footer>'
            f'</body></html>').encode()


def aviso(msg: str) -> str:
    return f'<p class="erro" role="alert">{esc(msg)}</p>' if msg else ""


BOTAO_GOOGLE = '<p><a class="botao" href="/entrar/google">Entrar com o Google</a></p>'


def form_email(email: str = "", erro: str = "", google: bool = False) -> str:
    return ('<h1>Entrar</h1>' + aviso(erro) + (BOTAO_GOOGLE + '<p class="nota">ou receba um código no e-mail:</p>' if google else
            '<p>Digite o seu e-mail. Enviamos um código de 6 dígitos.</p>') +
            '<form method="post" action="/entrar"><label for="email">E-mail</label>'
            f'<input id="email" name="email" type="email" required maxlength="254" autocomplete="email" value="{esc(email)}" autofocus>'
            '<button type="submit">Enviar código</button></form>')


LOTADA = ('<p class="aviso">As vagas estão esgotadas. Quem já tem conta entra normalmente. E-mail novo fica na lista de espera: guardamos só o e-mail, '
          'por até 180 dias, e ainda não avisamos automaticamente, então tente de novo mais tarde.</p>')

def form_codigo(email: str, erro: str = "", lotada: bool = False) -> str:
    return ('<h1>Confira o seu e-mail</h1>'
            f'<p>Se <strong>{esc(email)}</strong> puder receber, o código chega em instantes e vale por {ct.CODIGO_VALIDADE_S // 60} minutos.</p>'
            + (LOTADA if lotada else "") + aviso(erro) +
            '<form method="post" action="/codigo">'
            f'<input type="hidden" name="email" value="{esc(email)}"><label for="codigo">Código</label>'
            '<input id="codigo" name="codigo" inputmode="numeric" pattern="[0-9]{6}" maxlength="6" autocomplete="one-time-code" required autofocus>'
            '<button type="submit">Entrar</button></form><p><a href="/entrar">Usar outro e-mail</a></p>')


def inicio(lotada: bool = False, google: bool = False) -> str:
    return ('<h1>zap-envios</h1><p>Avise a sua própria base por WhatsApp sem queimar o seu número: planilha, mensagem e horário, '
            'com o ritmo de uma pessoa e não de um robô. Grátis e de código aberto.</p>' + (LOTADA if lotada else "") +
            (BOTAO_GOOGLE if google else "") + '<p><a class="botao" href="/entrar">Entrar com o e-mail</a></p>'
            '<p class="nota">Feito para avisar quem já é seu contato. Não é para disparo frio.</p>')


def espera(email: str) -> str:
    return (f'<h1>Você está na lista de espera</h1><p>As vagas acabaram. Guardamos <strong>{esc(email)}</strong>, só o e-mail, por até 180 dias. '
            'Ainda não avisamos automaticamente: tente de novo mais tarde.</p><p><a href="/">Voltar ao início</a></p>')


def painel(usuario: str) -> str:
    return (f'<h1>Olá, {esc(usuario)}</h1><section><h2>Seus números</h2>'
            f'<p><a class="botao" href="/numeros">Meus números (até {nucleo.MAX_NUMEROS_POR_CONTA})</a></p></section>'
            '<section><h2>Campanhas</h2><p><a class="botao" href="/campanhas">Minhas campanhas</a></p></section>'
            '<form method="post" action="/sair"><button type="submit">Sair</button></form>')


# ------------------------------------------------------------------ servidor

def fazer_handler(ctx: Ctx) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "zap-envios"
        sys_version = ""  # não anuncia a versão do Python
        timeout = 10  # conexão que não termina de mandar o pedido em 10 s é derrubada (slowloris)

        # ---- saída
        def _enviar(self, status: int, corpo: bytes, tipo: str = "text/html; charset=utf-8", extra: tuple = (), cache: bool = False,
                    qr: bool = False) -> None:
            self.send_response(status)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(corpo)))
            self.send_header("Cache-Control", "public, max-age=3600" if cache else "no-store")
            for k, v in SEGURANCA:
                # só a página do QR code libera imagem `data:` (o QR vem inline); o resto continua sem nenhuma imagem
                self.send_header(k, v.replace("default-src 'none';", "default-src 'none'; img-src data:;") if qr and k == "Content-Security-Policy" else v)
            if ctx.https:
                self.send_header("Strict-Transport-Security", "max-age=31536000")
            for k, v in extra:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(corpo)

        def _html(self, status: int, titulo: str, corpo: str, extra: tuple = (), largo: bool = False, qr: bool = False) -> None:
            self._enviar(status, pagina(titulo, corpo, largo), extra=extra, qr=qr)

        def _erro(self, status: int, msg: str) -> None:
            self._html(status, "Erro", f'<h1>{status}</h1><p>{esc(msg)}</p><p><a href="/">Voltar ao início</a></p>')

        def _ir(self, destino: str, extra: tuple = ()) -> None:
            self.send_response(303)
            self.send_header("Location", destino)
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            for k, v in SEGURANCA + tuple(extra):
                self.send_header(k, v)
            if ctx.https:  # o redirecionamento que entrega o cookie também precisa do HSTS
                self.send_header("Strict-Transport-Security", "max-age=31536000")
            self.end_headers()

        def _cookie(self, valor: str, segundos: int) -> tuple:
            return (("Set-Cookie", f"{COOKIE}={valor}; Path=/; HttpOnly; SameSite=Lax; Max-Age={segundos}" + ("; Secure" if ctx.https else "")),)

        # ---- entrada
        def _token(self) -> str:
            try:
                c = SimpleCookie(self.headers.get("Cookie", ""))
            except Exception:  # noqa: BLE001 - cookie malformado é só "sem sessão"
                return ""
            v = c[COOKIE].value if COOKIE in c else ""
            return v if TOKEN_RE.fullmatch(v) else ""

        def _usuario(self) -> dict | None:
            return ctx.contas.sessao(self._token())

        def _ip(self) -> str:
            if ctx.confiar_proxy:
                try:
                    return str(ipaddress.ip_address(self.headers.get("CF-Connecting-IP", "").strip()))
                except ValueError:
                    pass
            return self.client_address[0]

        def _origem_ok(self) -> bool:
            if self.headers.get("Sec-Fetch-Site") == "cross-site":
                return False
            origem = self.headers.get("Origin")
            if origem is None:
                return True  # navegador sempre manda Origin em POST de formulário; quem não manda não carrega o cookie de ninguém
            if ctx.base_url:
                return origem == ctx.base_url.rstrip("/")
            return bool(self.headers.get("Host")) and urlsplit(origem).netloc == self.headers.get("Host")

        def _form(self, corpo_max: int = CORPO_MAX, campo_max: int = CAMPO_MAX) -> dict[str, str] | None:
            if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/x-www-form-urlencoded":
                self._erro(415, "Tipo de conteúdo não aceito.")
                return None
            tam = self.headers.get("Content-Length")
            if tam is None or not tam.isdigit():
                self._erro(411, "Faltou o tamanho do corpo.")
                return None
            if int(tam) > corpo_max:
                self._erro(413, "Pedido grande demais.")
                return None
            try:
                campos = parse_qs(self.rfile.read(int(tam)).decode("utf-8"), keep_blank_values=True, max_num_fields=10)
            except (UnicodeDecodeError, ValueError):
                self._erro(400, "Pedido malformado.")
                return None
            return {k: v[0][:campo_max] for k, v in campos.items()}

        # ---- rotas
        def _get(self) -> None:
            caminho = urlsplit(self.path).path
            if caminho == "/health":
                return self._enviar(200, b"ok", "text/plain")
            if caminho == "/static/estilo.css":
                return self._enviar(200, ctx.css, "text/css; charset=utf-8", cache=True)
            u = self._usuario()
            if caminho == "/":
                return self._ir("/painel") if u else self._html(200, "Início", inicio(ctx.contas.lotada(), ctx.google is not None))
            if caminho == "/entrar":
                return self._ir("/painel") if u else self._html(200, "Entrar", form_email(google=ctx.google is not None))
            if caminho in ("/entrar/google", "/entrar/google/retorno"):
                return self._google(caminho) if ctx.google else self._erro(404, "Essa página não existe.")
            if caminho == "/painel":
                return self._html(200, "Painel", painel(u["usuario"])) if u else self._ir("/entrar")
            if caminho == "/numeros":
                return self._html(200, "Números", campanhas.numeros(self._numeros(u), self._estados(u)), largo=True) if u and ctx.fila else self._ir("/entrar")
            if caminho in ("/campanhas", "/campanhas/nova") or CAMPANHA_ID_RE.fullmatch(caminho):
                return self._campanha_get(u, caminho) if u else self._ir("/entrar")
            return self._erro(404, "Essa página não existe.")

        def _google(self, caminho: str) -> None:
            apagar = (("Set-Cookie", f"{COOKIE_GOOGLE}=; Path=/entrar/google; HttpOnly; SameSite=Lax; Max-Age=0" + ("; Secure" if ctx.https else "")),)
            if caminho == "/entrar/google":
                destino, valor = ctx.google.iniciar()
                # SameSite=Lax: o retorno do Google é uma navegação de topo, então o cookie volta; um POST de outro site não o leva
                return self._ir(destino, (("Set-Cookie", f"{COOKIE_GOOGLE}={valor}; Path=/entrar/google; HttpOnly; SameSite=Lax; "
                                           f"Max-Age={oauth.ESTADO_VALIDADE_S}" + ("; Secure" if ctx.https else "")),))
            q = parse_qs(urlsplit(self.path).query, max_num_fields=10)
            try:
                c = SimpleCookie(self.headers.get("Cookie", ""))
                guardado = c[COOKIE_GOOGLE].value if COOKIE_GOOGLE in c else ""
            except Exception:  # noqa: BLE001 - cookie malformado é só "sem estado"
                guardado = ""
            try:
                email = ctx.google.email(q.get("code", [""])[0], q.get("state", [""])[0], guardado)
                r = ctx.contas.entrar_verificado(email)
            except oauth.GoogleRecusado as e:
                return self._html(400, "Entrar", form_email(erro=str(e), google=True), apagar)
            except ct.LoginRecusado as e:
                if e.codigo == "lotado":
                    return self._html(409, "Lista de espera", espera(email), apagar)
                return self._html(400, "Entrar", form_email(erro=e.mensagem, google=True), apagar)
            return self._ir("/painel", self._cookie(r["token"], ct.SESSAO_VALIDADE_S) + apagar)

        def _numeros(self, u: dict) -> list[str]:
            return ctx.fila.numeros(u["id"]) if ctx.fila else []

        def _estados(self, u: dict) -> dict[str, str]:
            if ctx.provedor is None:
                return {}
            return {n: ctx.provedor.estado(envio.nome_da_instancia(u["id"], n)) for n in self._numeros(u)}

        def _numero_post(self, u: dict, dados: dict[str, str]) -> None:
            nome = (dados.get("nome") or "").strip()
            try:
                ctx.fila.adicionar_numero(u["id"], nome)
            except ValueError as e:
                return self._html(400, "Números", campanhas.numeros(self._numeros(u), self._estados(u), str(e)), largo=True)
            r = ctx.provedor.conectar(envio.nome_da_instancia(u["id"], nome)) if ctx.provedor is not None else {"estado": "erro", "qr": None, "codigo": None}
            return self._html(200, "Conectar número", campanhas.conectar(nome, r), largo=True, qr=bool(r.get("qr")))

        def _campanha_get(self, u: dict, caminho: str) -> None:
            if ctx.fila is None:
                return self._erro(404, "Essa página não existe.")
            if caminho == "/campanhas":
                return self._html(200, "Campanhas", campanhas.lista(ctx.fila.listar(u["id"])), largo=True)
            if caminho == "/campanhas/nova":
                return self._html(200, "Nova campanha", campanhas.formulario(numeros=ctx.fila.numeros(u["id"])), largo=True)
            m = CAMPANHA_ID_RE.fullmatch(caminho)
            if m.group(2):
                return self._erro(405, "Use o botão da página da campanha.")
            cid = int(m.group(1))
            try:
                plano, resumo, obs = ctx.fila.plano(cid, u["id"]), ctx.fila.resumo(cid, u["id"]), ctx.fila.observacao(cid, u["id"])
                nome = next(c["nome"] for c in ctx.fila.listar(u["id"], 1000) if c["id"] == cid)
            except (LookupError, StopIteration):
                return self._erro(404, "Essa campanha não existe.")
            return self._html(200, nome, campanhas.detalhe(cid, nome, resumo, plano, obs, ctx.simulado), largo=True)

        def _campanha_post(self, u: dict, caminho: str, dados: dict[str, str]) -> None:
            if ctx.fila is None:
                return self._erro(404, "Essa página não existe.")
            if caminho == "/campanhas/previa":
                try:
                    pronta = campanhas.montar(dados, ctx.fila.saidas_do_usuario(u["id"]), time.time(), ctx.fila.numeros(u["id"]))
                    cid = ctx.fila.criar_campanha(u["id"], pronta["nome"], pronta["agenda"], pronta["observacao"], pronta["ritmo"])
                except campanhas.CampanhaRecusada as e:
                    return self._html(400, "Nova campanha", campanhas.formulario(dados, str(e), ctx.fila.numeros(u["id"])), largo=True)
                except envio.FilaCheia as e:
                    return self._html(409, "Nova campanha", campanhas.formulario(dados, f"Você já tem mensagens demais esperando: {e}.", ctx.fila.numeros(u["id"])), largo=True)
                return self._ir(f"/campanhas/{cid}")
            m = CAMPANHA_ID_RE.fullmatch(caminho)
            cid = int(m.group(1))
            try:
                if m.group(2) == "confirmar":
                    ctx.fila.confirmar(cid, u["id"])
                else:
                    ctx.fila.cancelar(cid, u["id"])
            except LookupError:
                return self._erro(404, "Essa campanha não existe.")
            except ValueError:
                return self._erro(409, "Essa campanha não está mais em prévia.")
            return self._ir(f"/campanhas/{cid}")

        def _webhook(self) -> None:
            """Resposta recebida da Evolution (é aqui que "SAIR" chega). Servidor para servidor: não há cookie nem Origin, a defesa é o token."""
            if not ctx.webhook_token or ctx.fila is None:
                return self._erro(404, "Essa página não existe.")  # sem token configurado a rota não existe
            q = parse_qs(urlsplit(self.path).query).get("token", [""])[0]
            dado = (self.headers.get("Authorization", "").removeprefix("Bearer ").strip() or self.headers.get("X-Webhook-Token", "").strip() or q).encode()
            if not hmac.compare_digest(hashlib.sha256(dado).digest(), hashlib.sha256(ctx.webhook_token.encode()).digest()):
                return self._enviar(403, b'{"ok":false}', "application/json")
            tam = self.headers.get("Content-Length", "")
            if not tam.isdigit() or int(tam) > WEBHOOK_CORPO_MAX:
                return self._enviar(413 if tam.isdigit() else 411, b'{"ok":false}', "application/json")
            try:
                evento = json.loads(self.rfile.read(int(tam)))
            except ValueError:
                return self._enviar(400, b'{"ok":false}', "application/json")
            resultado = ctx.fila.tratar_resposta(evento, ctx.provedor)
            print(f"webhook: {resultado}", flush=True)  # só a categoria: nunca número, texto nem instância
            return self._enviar(200, json.dumps({"ok": True, "resultado": resultado}).encode(), "application/json")

        def _post(self) -> None:
            caminho = urlsplit(self.path).path
            if caminho == "/webhook/evolution":
                return self._webhook()
            if caminho == "/numeros/conectar":
                if not self._origem_ok():
                    return self._erro(403, "Pedido de origem não permitida.")
                u = self._usuario()
                if not u or ctx.fila is None:
                    return self._ir("/entrar")
                dados = self._form()
                return None if dados is None else self._numero_post(u, dados)
            de_campanha = caminho == "/campanhas/previa" or (CAMPANHA_ID_RE.fullmatch(caminho) is not None and caminho.count("/") == 3)
            if caminho not in ("/entrar", "/codigo", "/sair") and not de_campanha:
                return self._erro(404, "Essa página não existe.")
            if not self._origem_ok():
                return self._erro(403, "Pedido de origem não permitida.")
            if de_campanha:
                u = self._usuario()
                if not u:
                    return self._ir("/entrar")
                dados = self._form(CAMPANHA_CORPO_MAX, CAMPANHA_CAMPO_MAX) if caminho == "/campanhas/previa" else self._form()
                return None if dados is None else self._campanha_post(u, caminho, dados)
            dados = self._form()
            if dados is None:
                return None
            email = dados.get("email", "")
            if caminho == "/sair":
                ctx.contas.sair(self._token())
                return self._ir("/", self._cookie("", 0))
            if caminho == "/entrar":
                try:
                    ctx.contas.pedir_codigo(email, self._ip(), ctx.emissor)
                except ct.LoginRecusado as e:
                    status = {"email_invalido": 400, "aguarde": 429, "muitos_pedidos": 429}.get(e.codigo, 502)
                    extra = (("Retry-After", str(e.espere_s)),) if e.espere_s else ()
                    return self._html(status, "Entrar", form_email(email, e.mensagem), extra)
                return self._html(200, "Código", form_codigo(email, lotada=ctx.contas.lotada()))
            try:
                r = ctx.contas.confirmar_codigo(email, dados.get("codigo", ""), self._ip())
            except ct.LoginRecusado as e:
                if e.codigo == "lotado":
                    return self._html(409, "Lista de espera", espera(email))
                return self._html(429 if e.codigo == "muitos_pedidos" else 400, "Código", form_codigo(email, e.mensagem))
            return self._ir("/painel", self._cookie(r["token"], ct.SESSAO_VALIDADE_S))

        def _seguro(self, rota: Callable[[], None]) -> None:
            try:
                rota()
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as e:  # noqa: BLE001 - o visitante vê erro genérico; o log leva só o tipo, sem pilha nem dado
                print(f"erro interno em {self.command} {urlsplit(self.path).path}: {type(e).__name__}", file=sys.stderr, flush=True)
                try:
                    self._erro(500, "Algo deu errado. Tente de novo.")
                except Exception:  # noqa: BLE001, S110 - conexão já caiu
                    pass

        def do_GET(self) -> None:  # nome da stdlib
            self._seguro(self._get)

        def do_POST(self) -> None:  # nome da stdlib
            self._seguro(self._post)

        def log_message(self, formato: str, *args) -> None:  # uma linha por pedido, sem query string nem cookie
            print(f"{self.command} {urlsplit(self.path).path} {args[1] if len(args) > 1 else ''}", flush=True)

    return Handler


def criar_servidor(ctx: Ctx, host: str = "0.0.0.0", porta: int = 8080) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer((host, porta), fazer_handler(ctx))
    srv.daemon_threads = True
    return srv
