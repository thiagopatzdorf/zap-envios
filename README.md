# zap-envios

<!-- resumo: Envio de WhatsApp em lote por planilha, grátis e de código aberto (AGPL-3.0): planilha CSV, template com variáveis e variação de texto, agendamento com ritmo humano (janela horária, aquecimento, teto por dia), até 10 números por conta e opt-out. Hoje só o núcleo puro está pronto. -->

**Avise a sua própria base por WhatsApp sem queimar o seu número.** Suba uma planilha, escreva a mensagem, escolha o horário.
O `zap-envios` decide *quem recebe o quê, de qual número e quando*, com o ritmo de uma pessoa e não de um robô.

> *Open source (AGPL-3.0). Python 3.12, só biblioteca padrão, zero dependências.*
> *English: a free, AGPL-3.0-licensed core for bulk WhatsApp notices to your own contacts, built around the thing that actually gets numbers banned: pace, repetition and no way to opt out.*

## Por que existe

Todo mundo que já mandou aviso em massa por WhatsApp sabe o fim da história: o número é banido. O banimento quase nunca é azar, é padrão:
centenas de mensagens idênticas, sem pausa, de uma conta recém-criada, para gente que não pode pedir para sair. Este projeto trata esses quatro
pontos como regras do software, não como conselho.

## O que o núcleo faz

| | |
|---|---|
| **Número** | Só Brasil. DDD + celular; celular antigo de 8 dígitos ganha o nono; telefone fixo e DDD inexistente são recusados **com o motivo**. |
| **Planilha** | CSV do Excel (BOM, `;` ou `,`). A coluna do número pode se chamar `numero`, `telefone`, `celular`, `whatsapp`. Até 500 linhas. Duplicado conta uma vez; linha inválida volta com o número da linha. |
| **Template** | `{nome}` vem da coluna. Se a coluna falta, **a linha é recusada**: nunca sai um `{nome}` literal. `{Oi\|Olá\|E aí}` escolhe uma opção, sempre a mesma para o mesmo número, e o lote deixa de ser 500 mensagens idênticas. |
| **Saída** | Toda mensagem termina com "Responda SAIR para não receber mais mensagens." Quem pediu SAIR nunca entra em um plano. |
| **Ritmo** | Só das 9h às 18h (Brasília). Pausa aleatória de 20 a 60 s. **Número novo começa em 20 por dia e dobra**: 20, 40, 80, 160, 300. Teto de 300 por dia por número. O que passa vai para o dia seguinte. |
| **Overkill** | Opção da campanha para lista de lead quente (quem já respondeu): manda tudo, sem aquecimento, pausa de 4 a 10 s, das 8h às 21h. Só com a caixa "entendo que meu número pode ser bloqueado" marcada; o SAIR e quem pediu para sair continuam valendo. |
| **Vários números** | Até **10 números por conta**. O lote é repartido pela capacidade de cada um: o veterano recebe a fatia grande, o novo a pequena, e cada contato recebe de um número só. |
| **Determinístico** | Mesma planilha, mesmo template, mesmo plano. Dá para revisar o plano inteiro (hora, número e texto de cada mensagem) **antes** de enviar uma. |

## Exemplo

```python
import datetime as dt
from zoneinfo import ZoneInfo
import nucleo as n

lote = n.ler_csv("nome;celular\nAna;(11) 91234-5678\nBia;11 98888-7777\nCarlos;1133334444\n")
print(lote["invalidos"])   # [{'linha': 4, 'valor': '1133334444', 'motivo': 'telefone fixo não tem WhatsApp'}]

inicio = dt.datetime(2026, 11, 9, 10, 0, tzinfo=ZoneInfo("America/Sao_Paulo"))
numeros = [{"id": "loja", "idade_dias": 10}, {"id": "novo", "idade_dias": 0}]
plano = n.planejar_multi(lote["contatos"], "{Oi|Olá} {nome}, seu pedido saiu!", inicio, numeros)

for a in plano["agenda"]:
    print(a["quando"], a["remetente"], a["numero"], repr(a["texto"]))
```

Testes: `python3 -m pytest -q tests`. Cada teste leva o nome do defeito ou do abuso que impede, e o conjunto é conferido por mutação: quebrar a
janela, o aquecimento, o opt-out, a repartição ou uma regra de login faz algum teste falhar.

## Limites que a gente declara

- **WhatsApp não oficial.** O envio real (próximas fatias) passa por uma API não oficial (Evolution/Baileys). Mandar em massa para quem não tem o
  remetente salvo pode banir o número; o aquecimento, o teto e a saída reduzem o risco, **não o eliminam**. Para empresa falando com cliente
  em escala, o caminho certo é a API oficial da Meta.
- **Tem teto de usuários.** `ZAP_ENVIOS_TETO_CONTAS` (padrão 100.000, `0` fecha o cadastro). Com o teto cheio, quem já tem conta continua entrando; e-mail novo
  vai para uma lista de espera (só o e-mail, no máximo 100.000 entradas, até 180 dias) e **não recebe código**; a tela avisa isso a todos igualmente. Contas
  não são o gargalo: o que enche o servidor são os **números de WhatsApp conectados ao mesmo tempo**, e esses terão um teto próprio (`pode_conectar` já o aceita).
- **É para avisar a própria base** (cobrança, lembrete, novidade para quem já é seu contato), não para disparo frio. Por isso o teto de 500
  linhas por planilha e de 10 números por conta. Spam é crime e quebra a LGPD; este projeto não ajuda com isso.
- "Enviado" é "a Evolution aceitou", nunca "chegou". Erro de rede ou HTTP 5xx é **incerto** (pode ter saído) e nunca é reenviado.
- **O "SAIR" já é recebido, mas nunca foi testado contra uma Evolution de verdade.** `POST /webhook/evolution` (só existe com `ZAP_ENVIOS_WEBHOOK_TOKEN`, autenticado por token) lê o evento
  `messages.upsert`, cancela o que estava na fila de quem pediu e registra a saída. Só aceita mensagem de **pessoa com número** (`@s.whatsapp.net`): identificador opaco (`@lid`), grupo e mensagem
  nossa são ignorados, porque registrar a saída no número errado é pior que não registrar. O formato do evento é o que o resto da casa já lê; a configuração do webhook na Evolution depende da versão.
  Ainda **não envia confirmação** ("você não receberá mais mensagens") para quem pediu. Até haver um teste de ponta a ponta contra a Evolution, não abra o produto a mais gente.

## Roteiro

1. **Núcleo** (aqui): número, planilha, template, ritmo, vários números. ✅
2. **Conta e entrada** (`contas.py` e `web.py`, feito; páginas sem JavaScript, CSP restrita, cookie `HttpOnly`/`SameSite`, CSRF por Origin): **Entrar com o Google** (`oauth.py`: PKCE S256, `state` preso a cookie, só e-mail verificado, mesmo teto de contas; liga com `GOOGLE_CLIENT_ID`/`GOOGLE_CLIENT_SECRET` e `BASE_URL` https, cliente OAuth único da Genesis) ou login por e-mail com código de 6 dígitos (5 tentativas, 10 min, uso único; enviado por qualquer servidor SMTP ou pelo Resend), limites por e-mail e por IP, sessão, nome de usuário de pássaro, SQLite sem código, token nem IP em claro. 
3. **Envio** (`envio.py`, motor feito): provedor simulado (padrão) ou Evolution, e a fila em SQLite. A campanha nasce em **prévia** e nada sai até ela ser
   confirmada; uma mensagem por número a cada intervalo mínimo, janela de horário e teto do dia rechecados na hora de enviar; mensagem nunca sai duas
   vezes (processo que morre no meio vira INCERTO e não é reenviado); quem pediu SAIR é conferido de novo antes de cada envio. O worker já roda dentro do app e o recebimento do SAIR existe (sem teste contra uma Evolution real). Falta: conectar o número por
   QR code ou código de pareamento e a confirmação da saída.
4. **Tela**: planilha, template, prévia por linha e agendamento.

## Contribuir

Issues e PRs são bem-vindos. Regra da casa: toda mudança traz um teste que falha sem ela, com nome que descreve a falha. Em português ou
inglês, o que fizer a ideia chegar.

## Licença

AGPL-3.0. © 2026 Genesis Innovation.

## Licença e preços

**AGPL-3.0-only ou licença comercial**, desde 01/12/2026 ([LICENCA.md](LICENCA.md)). As versões publicadas até essa data
continuam MIT. Pela AGPL: use, mude e venda, mas quem oferece o zap-envios como serviço pela rede entrega o código-fonte
com as mudanças. Produto fechado, SaaS sem abrir o código ou revenda: licença comercial. Referência: R$ 150/mês
(R$ 290 com a sua marca), suporte R$ 100/mês, suporte com SLA R$ 150/mês, implantação de R$ 1.000 a R$ 5.000.
Contratar: comercial@genesisinnovation.io.
