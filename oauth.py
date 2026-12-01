"""Entrar com Google (OAuth 2.0, fluxo de código com PKCE). Só biblioteca padrão.

Por que existe: o login por código de e-mail pede que a pessoa saia do site, abra a caixa e volte; com o Google é um toque
(pedido do dono, 24/11: "login com Google pra ficar mais fácil"). Usa o cliente OAuth único da Genesis (o do cofre
`genesis-ferramentas`); o redirect `<BASE_URL>/entrar/google/retorno` se cadastra com `google-oauth-uri.py <uri> --gravar`.

O que este módulo impede:
- conta criada com o e-mail de outra pessoa: só vale e-mail com `email_verified` verdadeiro;
- CSRF no retorno (alguém logar a vítima na conta dele): o `state` tem de bater com o cookie que só este navegador recebeu;
- código interceptado trocado por outro: PKCE S256, o verificador nunca sai do cookie HttpOnly.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable

AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
USUARIO = "https://openidconnect.googleapis.com/v1/userinfo"
ESTADO_VALIDADE_S = 600


class GoogleRecusado(Exception):
    """O login pelo Google não fechou; a mensagem é segura para mostrar."""


class EstadoPerdido(GoogleRecusado):
    """Voltou do Google sem o cookie que bate com o `state`: navegador embutido (app do X, Instagram) que abre o retorno
    em outro navegador, ou clique duplo que trocou o cookie. `de_novo` diz se isto já era a segunda volta."""

    def __init__(self, msg: str, de_novo: bool):
        super().__init__(msg)
        self.de_novo = de_novo


def _http_padrao(req: urllib.request.Request) -> dict:
    try:
        with urllib.request.urlopen(req, timeout=15) as r:  # só os endereços fixos acima
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raise GoogleRecusado("O Google recusou o login. Tente de novo." if e.code < 500 else "O Google não respondeu. Tente de novo.") from None
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        raise GoogleRecusado("Não foi possível falar com o Google. Tente de novo ou entre com o e-mail.") from None


def _desafio(verificador: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verificador.encode()).digest()).rstrip(b"=").decode()


class Google:
    def __init__(self, client_id: str, segredo: str, base_url: str, http: Callable[[urllib.request.Request], dict] = _http_padrao,
                 auth: str = AUTH, token: str = TOKEN, usuario: str = USUARIO):
        self.client_id, self._segredo, self._http = client_id, segredo, http
        self.retorno = base_url.rstrip("/") + "/entrar/google/retorno"
        self._auth, self._token, self._usuario = auth, token, usuario

    def __repr__(self) -> str:  # o segredo nunca vai para log
        return f"Google(retorno={self.retorno!r})"

    def iniciar(self, de_novo: bool = False) -> tuple[str, str]:
        """(endereço do Google para onde mandar a pessoa, valor do cookie `estado.verificador`).
        A 1ª letra do `state` marca a tentativa (N = primeira, R = recomeço automático) para o retorno não entrar em laço."""
        estado, verif = ("R" if de_novo else "N") + secrets.token_urlsafe(24), secrets.token_urlsafe(48)
        q = {"client_id": self.client_id, "redirect_uri": self.retorno, "response_type": "code", "scope": "openid email",
             "state": estado, "code_challenge": _desafio(verif), "code_challenge_method": "S256", "prompt": "select_account"}
        return self._auth + "?" + urllib.parse.urlencode(q), f"{estado}.{verif}"

    def email(self, codigo: str, estado: str, cookie: str) -> str:
        """Confere o `state` contra o cookie, troca o código e devolve o e-mail VERIFICADO (minúsculo)."""
        guardado, _, verif = (cookie or "").partition(".")
        if not guardado or not verif or not estado or not hmac.compare_digest(guardado, estado):
            raise EstadoPerdido("Este navegador não guardou o login do Google (acontece no navegador de dentro do X, "
                                "do Instagram e de outros apps). Abra este site no Chrome ou no Safari "
                                "e entre de novo, ou entre com o código por e-mail.", de_novo=estado.startswith("R"))
        if not codigo:
            raise GoogleRecusado("O login pelo Google foi cancelado.")
        corpo = urllib.parse.urlencode({"client_id": self.client_id, "client_secret": self._segredo, "code": codigo,
                                        "redirect_uri": self.retorno, "grant_type": "authorization_code", "code_verifier": verif}).encode()
        tk = self._http(urllib.request.Request(self._token, data=corpo, headers={"Accept": "application/json",
                                                                                 "Content-Type": "application/x-www-form-urlencoded"}))
        acesso = tk.get("access_token") if isinstance(tk, dict) else None
        if not acesso:
            raise GoogleRecusado("O Google recusou o login. Tente de novo.")
        u = self._http(urllib.request.Request(self._usuario, headers={"Authorization": f"Bearer {acesso}", "Accept": "application/json"}))
        email = str(u.get("email", "")).strip().lower() if isinstance(u, dict) else ""
        if not email or u.get("email_verified") is not True:
            raise GoogleRecusado("Essa conta do Google não tem e-mail verificado. Entre com o código por e-mail.")
        return email


def do_ambiente(env: dict[str, str]) -> Google | None:
    """Só liga com as duas credenciais e um BASE_URL https: sem isso o botão não aparece e o login por e-mail segue sozinho."""
    cid, seg, base = env.get("GOOGLE_CLIENT_ID", ""), env.get("GOOGLE_CLIENT_SECRET", ""), env.get("BASE_URL", "")
    return Google(cid, seg, base) if cid and seg and base.startswith("https://") else None
