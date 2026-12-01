"""zap-envios: ponto de entrada. Lê o ambiente, monta o servidor de web.py e sobe.

Variáveis (nada de segredo no código nem no Git; no cluster vêm do pacote `zap-envios` do Secret Manager):
  DATA_DIR                  pasta do SQLite (o disco persistente; padrão ./data)
  ZAP_ENVIOS_SEGREDO        32+ caracteres; sela o código de login e o IP no banco (HMAC). Trocar invalida códigos pendentes
  SMTP_HOST SMTP_PORTA SMTP_USUARIO SMTP_SENHA EMAIL_FROM   e-mail próprio (preferido), ou RESEND_API_KEY + EMAIL_FROM
  BASE_URL                  https://onde.o.app.mora; com https o cookie vai `Secure` e a Origin dos POSTs é conferida contra ela
  ZAP_ENVIOS_CONFIAR_PROXY  1 só se o app é alcançável apenas pelo Cloudflare/túnel (passa a valer o CF-Connecting-IP)
  ZAP_ENVIOS_WEBHOOK_TOKEN  32+ caracteres; autentica o webhook da Evolution em POST /webhook/evolution (Authorization: Bearer). Sem ele a rota não existe
  ZAP_ENVIOS_PROVEDOR       simulado (padrão) ou evolution (+ EVOLUTION_URL e EVOLUTION_CHAVE); ZAP_ENVIOS_WORKER=0 desliga o envio neste processo
  ZAP_ENVIOS_SIMULAR_EMAIL  1 = desenvolvimento: o código aparece no terminal em vez de ir por e-mail, e o segredo pode faltar
  ZAP_ENVIOS_TETO_CONTAS    teto de contas (padrão 100000; 0 fecha o cadastro; quem já tem conta continua entrando)
  GOOGLE_CLIENT_ID GOOGLE_CLIENT_SECRET   cliente OAuth da Genesis; com BASE_URL https liga "Entrar com o Google" (redirect <BASE_URL>/entrar/google/retorno)
  PORT, HOST                padrão 8080 e 0.0.0.0
"""
from __future__ import annotations

import dataclasses
import os
import secrets
import sys
import threading
import time
from pathlib import Path

import contas as ct
import envio
import oauth
import web


def configurar(env: dict[str, str]) -> web.Ctx:
    simular = env.get("ZAP_ENVIOS_SIMULAR_EMAIL") == "1"
    emissor = ct.emissor_do_ambiente(env)
    if isinstance(emissor, ct.EmissorSimulado):
        def emissor(email: str, codigo: str) -> None:
            print(f"[DEV] código de {email}: {codigo}", file=sys.stderr, flush=True)
    segredo = env.get("ZAP_ENVIOS_SEGREDO", "").encode()
    if not segredo:
        if not simular:
            raise RuntimeError("falta ZAP_ENVIOS_SEGREDO (32 caracteres ou mais)")
        segredo = secrets.token_bytes(32)
        print("[DEV] segredo efêmero: os códigos pendentes morrem quando o processo reinicia", file=sys.stderr, flush=True)
    teto = env.get("ZAP_ENVIOS_TETO_CONTAS", str(ct.TETO_CONTAS_PADRAO))
    if not teto.isdigit():
        raise RuntimeError("ZAP_ENVIOS_TETO_CONTAS precisa ser um número inteiro (0 fecha o cadastro)")
    token = env.get("ZAP_ENVIOS_WEBHOOK_TOKEN", "")
    if token and len(token) < 32:
        raise RuntimeError("ZAP_ENVIOS_WEBHOOK_TOKEN precisa de 32 caracteres ou mais (sem ele a rota do SAIR não existe)")
    pasta = Path(env.get("DATA_DIR", "./data"))
    return web.Ctx(ct.Contas(pasta, segredo, teto_contas=int(teto)), emissor, env.get("BASE_URL", ""),
                   env.get("ZAP_ENVIOS_CONFIAR_PROXY") == "1", web.carregar_css(), envio.Fila(pasta), token,
                   env.get("ZAP_ENVIOS_PROVEDOR", "simulado") == "simulado", google=oauth.do_ambiente(env))


def main() -> None:
    ctx = configurar(dict(os.environ))
    provedor = envio.provedor_do_ambiente(dict(os.environ))  # simulado por padrão: só sai de verdade com ZAP_ENVIOS_PROVEDOR=evolution
    ctx = dataclasses.replace(ctx, provedor=provedor)
    if os.environ.get("ZAP_ENVIOS_WORKER", "1") == "1":
        threading.Thread(target=envio.executar_worker, args=(ctx.fila, provedor, time.time, threading.Event()), daemon=True).start()
    web.criar_servidor(ctx, os.environ.get("HOST", "0.0.0.0"), int(os.environ.get("PORT", "8080"))).serve_forever()


if __name__ == "__main__":
    main()
