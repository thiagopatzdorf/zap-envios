# zap-envios: operação (só no monorepo; não vai para o repositório público)

Estado e decisões internas da Genesis. O README é o que o repositório público mostra.

- **Pedido**: Thiago, 07/11/2026 ("automação de WhatsApp de graça, cadastro simples, QR code e planilha"). Decisões dele no mesmo dia: login por
  **e-mail com código** (nada de Google), **até 10 números por pessoa**, **código aberto**, nome de usuário de pássaro, agendamento de horário.
- **No ar desde 24/11/2026 em `https://pombocorreio.io`** (ordem do Thiago: "pode fazer tudo"; o primeiro usuário é um contato dele que quer avisar a própria agenda do WhatsApp). Roda na **factory-01**, não no cluster: `apps/factory/deploy/factory01/instalar-zap-envios.sh --aplicar` (app + Evolution + Postgres só dele, portas 8142/8143 em 127.0.0.1, túnel `zap-envios`), inversa `desinstalar-zap-envios.sh`. Login com Google pelo cliente da Genesis (retorno cadastrado e aceito pelo Google em 24/11) e código por e-mail pelo Resend da casa. Teto de 30 contas no piloto. **Dívida declarada**: deveria ser carga do cluster ("água"), mas lá não cabe a Evolution (medidas abaixo). Reinstalar a partir de um checkout estável depois do merge: a unit do túnel aponta para a pasta de onde o instalador rodou.
- **Primeiro envio real: quem faz é o próprio usuário**, pelo número dele (ordem do dono, 24/11). Ninguém da casa testou envio contra esta Evolution.
- **Onde rodaria (plano original)**: namespace `sistemas` do k3s `fabrica` (gerado por `apps/factory/bin/sistema_novo.py`, molde `sistema-web`). Hoje **nada está no cluster**:
  só o núcleo puro está pronto. `app.py`, `sistema.json` e `conectores.json` são o molde do gerador e não vão para o repo público.
- **Não reusa a Evolution do `apps/maus-conexoes`** (números de sócios e clientes): número anônimo banido não pode contaminar quem é nosso.
  O teto de 300 por dia por número é o mesmo `CONEXOES_TETO_DIA` de lá.
- **E-mail do código de login: o e-mail próprio da casa** (`docs/arquitetura/email-proprio.md`): Stalwart no cluster, saída pelo relé do Cloudflare
  (que assina DKIM; a porta 25 da GCP é bloqueada), caixa nossa, sem terceiro. `EmissorSMTP` lê `SMTP_HOST`, `SMTP_PORTA` (465), `SMTP_USUARIO`,
  `SMTP_SENHA` e `EMAIL_FROM`; tem precedência sobre o Resend (`RESEND_API_KEY`), que fica como alternativa. Falta, tudo do dono ou de infra:
  (1) a caixa de envio (`bin/email-proprio.py caixa <endereço> --confirmar`; a senha vai para o cofre), de preferência num subdomínio só do produto
  para a reputação do domínio principal não depender de um serviço aberto a qualquer e-mail; (2) o segredo no pacote `zap-envios` do Secret Manager;
  (3) a saída do pod até o SMTP: o gerador só abre TCP 443 (`egresso_https`), então a 465 precisa de regra de rede em `infra/k8s` (a conferir; risco alto);
  (4) a cota: os 3.000 envios/mês do Workers Paid são da casa inteira (fabricador, alertas, propostas), depois US$ 0,35 por mil. Cada login é um e-mail.
  **Erro meu (07/11):** cheguei a dizer que o caminho próprio "podia ser rejeitado" pelo DMARC `p=reject` e que a GCP bloqueia a 25, sem ler o doc.
  O doc já mostra que o relé resolve as duas coisas (selector `cf2024-1`, 4 de 4 na INBOX do Gmail em 08/10). Procurei DKIM pelos nomes comuns em vez de ler a casa.
- **Repo público**: `thiagopatzdorf/zap-envios`, criado por `apps/factory/bin/publicar-repo.py` (licença AGPL-3.0, titular Genesis Innovation, como a
  agenda-clinica). Hoje ele tem só a parte 1 (`README.md`, `LICENSE`, `nucleo.py`, `tests/test_nucleo.py`, `.gitignore`). Na próxima republicação
  (depois do merge) entram também `contas.py`, `web.py`, `app.py`, `static/`, `Dockerfile`, `.dockerignore` e `tests/`; ficam de fora `OPERACAO.md`,
  `sistema.json` e `conectores.json` (do gerador). O monorepo é a fonte; o script é idempotente.
- **Fatias**: 1 núcleo (feito); 2 login + SQLite (`contas.py` e `web.py` feitos; `EmissorSMTP` e `EmissorResend` prontos, `emissor_do_ambiente` recusa subir sem nenhum dos dois, a menos que `ZAP_ENVIOS_SIMULAR_EMAIL=1`, só dev); 3 provedor Evolution dedicado + worker (`envio.py` feito: provedor `simulado` por padrão, só sai de verdade com `ZAP_ENVIOS_PROVEDOR=evolution` + `EVOLUTION_URL` + `EVOLUTION_CHAVE`; faltam conexão por QR, worker no app e o webhook do SAIR); 4 Evolution + Postgres/Redis no cluster,
  rota pública e tela. Gasto novo e host público são decisão do dono; HawkScan entra na fatia 2 (primeira com HTTP).

## Rodar e publicar (parte 2b)

- **Local, sem e-mail de verdade**: `ZAP_ENVIOS_SIMULAR_EMAIL=1 DATA_DIR=./data python3 app.py`; o código de login aparece no terminal do servidor (só nesse modo).
- **Variáveis de produção**: `ZAP_ENVIOS_SEGREDO` (32+ caracteres, estável: trocar invalida códigos pendentes), `SMTP_*` + `EMAIL_FROM`, `BASE_URL`
  (https; liga o cookie `Secure`, o HSTS e a conferência exata da Origin) e, **só** se o app for alcançável apenas pelo túnel/Cloudflare,
  `ZAP_ENVIOS_CONFIAR_PROXY=1` (passa a valer o `CF-Connecting-IP` no limite por IP; sem isso o IP de todo mundo seria o do túnel).
- **O Dockerfile do molde estava errado para este app**: copiava só `app.py` e os JSON do gerador (a imagem subiria sem `nucleo.py`, `contas.py`,
  `web.py` e o CSS) e não tinha o disco `/data`. Corrigido; `tests/test_web.py` cobra que o `.dockerignore` não esconde código.
- **Removido do molde de propósito**: as rotas `/conectores` e `/conectores/<id>/testar` eram públicas, mostravam o estado dos segredos e disparavam uma
  chamada ao provedor para qualquer visitante. Os 6 testes do `test_app.py` cobriam só isso; o teste `rotas_do_molde_que_expunham_...` garante que não voltam.
- **Segurança testada**: 18 mutações na camada web (CSRF, IP falsificado, XSS, CSP, flags do cookie, limites de corpo, vazamento em erro, painel sem sessão,
  HSTS no redirect, tempo-limite, rota de segredos) pegas, cada uma pelo teste esperado; fluxo real por `curl` contra o processo.
- **HawkScan NÃO foi rodado** (07/11): o `hawk` não está instalado nesta sessão e não há `HAWK_API_KEY`; sem a chave não se cria nem o app na
  plataforma. Isso é uma credencial do dono (entra pelo Correio, nunca pelo chat). Quando houver: `hawk init`, `hawk create app`, `stackhawk.yml` com
  `host: ${APP_HOST}` e `authentication` por formulário (`/entrar` + `/codigo`), `testPath` em `/painel`, e varrer a imagem rodando em modo `SIMULAR_EMAIL`.
- **Pendências para o `publicar` do cluster**: `sistema.json` ainda lista o conector `resend`, então o pacote de segredos geraria só `RESEND_API_KEY`.
  O caminho principal é o SMTP próprio (`SMTP_HOST`, `SMTP_USUARIO`, `SMTP_SENHA`, `EMAIL_FROM`) e `ZAP_ENVIOS_SEGREDO`: falta o conector no catálogo
  (`apps/factory/config/conectores.json`) ou outra via de ExternalSecret. Infra (risco alto), junto com a regra de rede para a 465.

## Folga do cluster `fabrica` (medida em 07/11, 02:50 UTC) e o que isso decide

- **Namespace `sistemas` (cota `teto`)**: pods 2/20, `requests.memory` **176 Mi de 768 Mi**, `requests.cpu` 60 m de 300 m, volumes 2/3, armazenamento 3 de 5 Gi.
  Sobram **592 Mi de memória pedida e 1 volume**. O app web do zap-envios cabe; **uma Evolution com várias sessões não cabe** (a principal da factory-01 usa 1,65 GiB
  com 3 sessões abertas de 6 cadastradas; os contêineres pequenos de cliente ficam em ~100 MiB). Evolution precisa de namespace próprio, e cota e namespace são `infra/**`
  (risco alto; pela regra do Flux, a mudança de cota vai num PR promovido **antes** do recurso que a usa).
- **Nós**: os fixos têm 8 GiB e já estão com 34% (`dados-b`), 63% (`server-a`) e 66% (`efemero`) da memória **pedida**; os de `lote` têm 32 GiB e 8 vCPU, mas são
  spot e escalam a zero. Sessão de WhatsApp é conexão longa: preempção derruba tudo de uma vez, e reconexão em massa é padrão que o WhatsApp penaliza.
  A folga estável de hoje é de ~5 GiB em `dados-b`. Com 150 a 300 MiB por sessão (estimativa, não medida com configuração enxuta) isso dá algumas dezenas de números,
  não centenas. Passar disso pede um nó fixo a mais ou o `lote` fora de spot para as sessões: decisão de custo do dono.
- CPU não é o gargalo: 0% a 32% nos nós e ~0,5% nos contêineres de WhatsApp.

## Domínio do produto: `pombocorreio.io` (comprado em 07/11/2026)

- **Compra**: Thiago, 07/11: *"Pode ser, sim!!! pombocorreio.io"*. Feita pelo `dominio_email.py comprar` (Cloudflare Registrar, cartão padrão da conta, trava `--preco-esperado 32.00`).
  Prova pelo estado, lida do registrador: registrado em 2026-11-07T04:08Z, vence em **2027-11-07**, `auto_renew: false`, trancado, com privacidade; uma entrada só na conta.
  Zona do Cloudflare **ativa** (`pombocorreio.io`), servidores de nome do próprio Cloudflare.
- **Custo**: US$ 32,00 na compra e **US$ 50,00 por ano na renovação**. Foi uma escolha do dono entre opções cotadas; o `.com` equivalente custaria US$ 11,17 nos dois
  (`correiodopombo.com`, `sabiavisa.com`). **A renovação automática está desligada de propósito: se ninguém renovar até 2027-11-07 o endereço do produto some.**
  Lembrete para a renovação: `dominio_email.py` tem a cotação; renovar é gasto do dono.
- **Por que um domínio só do produto**: o código de login sai de um serviço aberto a qualquer e-mail; as devoluções e reclamações caem aqui, não no `genesisinnovation.io`.
  É também uma zona própria, fora do teto de 100 domínios de Workers da zona da Genesis.
- **Falta (nada disso foi feito)**: (1) o app no cluster atrás de uma rota do túnel (`sistema_novo.py rota`, decisão do dono: expõe à internet); (2) o onboarding do envio de e-mail
  num subdomínio (`POST /zones/{z}/email/sending/subdomains`, ver `docs/arquitetura/email-proprio.md`) e a caixa de envio; (3) `BASE_URL=https://pombocorreio.io` no app.
- **Erro meu na compra (07/11)**: rodei o comando de compra direto no `executar`, que o cliente corta em ~60 s (regra do CLAUDE.md: trabalho longo vai com `nohup` e poll). A chamada
  foi cortada no cliente mas **completou no servidor**. Não repeti: li o estado do registrador antes (uma entrada só, sem cobrança duplicada). Comando que gasta dinheiro vai com
  `nohup`, para o corte do cliente nunca deixar dúvida sobre ter rodado.

## Teto de usuários (pedido do Thiago, 07/11: "acho que 100.000?")

- **Implementado** em duas camadas. (1) **Contas**: `ZAP_ENVIOS_TETO_CONTAS`, padrão **100.000**, `0` fecha. Vale na criação, dentro da transação (a corrida pelas últimas vagas
  nunca passa do teto: teste com 10 confirmações simultâneas para 3 vagas). Quem já tem conta continua entrando. E-mail novo com o teto cheio vai para `espera` (só e-mail e data,
  no máximo 100.000 entradas, 180 dias) e não gasta e-mail. (2) **Números conectados**: `nucleo.pode_conectar(..., total_global, teto_global)`, pronto e testado; **ainda sem
  chamador**, porque a conexão por QR não existe.
- **Medido** com 100.000 usuários no SQLite: banco de 10,4 MB; `lotada()` 1,3 ms (p99 2,1 ms); pedido de código com o teto cheio 2,4 ms. Contas custam quase nada.
- **O 100.000 não é a capacidade do produto.** Cada conta pode conectar até 10 números e cada sessão é uma conexão aberta (150 a 300 MiB, estimativa; 550 MiB no pior caso medido).
  A folga estável de hoje é de ~5 GiB: algumas dezenas de números. **Recomendo subir o piloto com o teto de contas perto da capacidade real** (algumas dezenas) e subir o valor
  junto com os nós, em vez de deixar 100.000 e descobrir pelo lado de dentro. O padrão do código é o teto técnico, não a promessa.
- **Limite conhecido**: com o teto cheio, e-mail novo volta na hora e e-mail antigo espera o envio do SMTP; o tempo de resposta distingue os dois. A resposta e a tela são iguais.
  Só vale enquanto lotado e só revela se um e-mail tem conta. Fechar isso exige enviar em segundo plano (e perder o aviso imediato de falha de envio).
- **A lista de espera ainda não avisa ninguém**: não há envio de "abriu uma vaga". A tela diz isso.

## Vídeo explicativo (pedido do Thiago, 07/11: "um vídeo explicando com voz feminina tudo")

- **Onde está**: roteiro `apps/genesis-reels/motor/exemplos/pombo-correio.roteiro.json` (12 cenas, ~90 s), fatos em `apps/genesis-reels/motor/fatos.json` (8 novos, cada um com **prova por comando**
  que o motor roda: os testes do próprio `zap-envios`), captura real do painel em `exemplos/pombo-correio/painel.png`. **O MP4 e o áudio não vão para o Git** (regra de `apps/genesis-reels`).
- **Voz**: Kokoro `pf_dora` (feminina, pt-BR), grátis e CPU, pelo `apps/genesis-reels/motor/kokoro_servidor.py`. É a voz que a casa manteve em 03/11 quando tirou a mídia paga; nenhum crédito pago foi tocado.
- **Honestidade**: o produto **não está no ar**, e o vídeo diz isso. Cada coisa dita como existente aponta um fato com prova; a cena "o que ainda falta" (conectar o número por QR, receber o SAIR, tela de
  campanhas, colocar no ar) está marcada `construir`. A tela mostrada é a versão de teste, com a barra "versão de teste, ainda fora do ar": **`pombocorreio.io` não aparece como se estivesse funcionando**.
  A voz diz "o Pombo Correio" como nome do produto: foi uma suposição minha a partir do domínio comprado; o repositório se chama `zap-envios`.
- **Refazer** (precisa do servidor de voz de pé; passo a passo no README do motor):
  `TTS_PROVEDOR=aberto TTS_ABERTO_URL=http://127.0.0.1:8880/v1 TTS_ABERTO_VOZ=pf_dora TTS_ABERTO_FORMATO=wav python3 apps/genesis-reels/motor/motor.py renderizar <roteiro> --saida <pasta> --formato 16:9 --fps 24 --tts elevenlabs`.
  Antes de publicar: `motor.py provar` (reroda a prova de cada fato) e **ouvir o vídeo inteiro**: quem gerou o áudio não ouviu.
- **Vale reler quando o produto mudar**: os fatos têm validade de 90 dias, e a cena "o que ainda falta" fica errada no dia em que o QR code existir.

## Webhook do SAIR e worker (07/11)

- **Worker**: `app.py` sobe um laço (`envio.executar_worker`, uma passada a cada 5 s) quando `ZAP_ENVIOS_WORKER` não é `0`. Com o provedor `simulado` (padrão) ele "envia" para a memória; só sai de verdade com `ZAP_ENVIOS_PROVEDOR=evolution`.
  Erro numa passada não derruba o laço e o log leva só o tipo do erro.
- **Webhook**: `POST /webhook/evolution`, `Authorization: Bearer <ZAP_ENVIOS_WEBHOOK_TOKEN>` (também aceita `X-Webhook-Token` e `?token=`; prefira o cabeçalho, a query pode ir parar em log de quem está no meio).
  Sem o token configurado a rota **não existe** (404). Corpo até 64 KiB. O log guarda só a categoria (`saida_registrada`, `sem_pedido`, `ignorado`, `instancia_desconhecida`): nunca número, texto nem instância.
- **Não foi testado contra uma Evolution real.** Os testes usam o formato que o `apps/zapfunil` já lê (`data.key.remoteJid`, `fromMe`, `message.conversation` / `extendedTextMessage.text`). Duas incertezas a conferir
  na versão em uso: (1) o **identificador `@lid`** que o WhatsApp vem usando no lugar do número: sem `remoteJidAlt` ou `senderPn` com o número, a resposta é ignorada e a saída **não é registrada**; (2) como cadastrar o
  webhook da instância (URL, cabeçalho de autorização e o evento `MESSAGES_UPSERT`). A Evolution dedicada ainda não existe no cluster.
- **Vídeo v1 desatualizado**: a cena "o que ainda falta" diz que receber o SAIR é "a construir"; agora existe o código, ainda sem prova contra a Evolution. Refazer o vídeo quando houver essa prova.

## Vídeo premium com preços de concorrentes (pedido do Thiago, 07/11)

- **Onde está**: `apps/genesis-reels/motor/exemplos/pombo-correio-precos.roteiro.json` (9 cenas, ~93 s, `tema: luxo`, voz Kokoro `pf_dora`), fatos em `motor/fatos.json` (10 novos: 8 de preço e fonte,
  2 do próprio projeto), créditos da filmagem em `exemplos/pombo-correio-precos/creditos.json`. **O MP4 e o áudio não vão para o Git**; as 3 filmagens (Pexels License, autor e página creditados) ficam em
  `exemplos/pombo-correio-precos/midia/` (ignorada pelo Git) e se baixam de novo pela API do Pexels (chave só no cofre da factory-01: `factory secret get --quiet factory-cauteloso PEXELS_API_KEY`).
- **Preços usados, todos lidos por mim nas páginas oficiais em 07/11/2026** (e reconferidos por `motor.py provar`, 10 de 10): Meta, Brasil, em BRL: marketing R$ 0,3217 e utilidade R$ 0,035 (1ª faixa) por mensagem **entregue**;
  Twilio: US$ 0,005 por mensagem + a tarifa da Meta por cima; respond.io: Starter US$ 79/mês, tarifas do WhatsApp não incluídas; WATI: Growth US$ 69/mês (US$ 59 no anual); Zenvia: R$ 649 de ativação e Specialist R$ 600/mês.
  Não convertido: dólar fica em dólar. A conta de "mil mensagens" (R$ 35,00 e R$ 321,70) é aritmética sobre a tarifa publicada, rotulada `exemplo`, sem imposto nem margem de revenda.
- **O que NÃO entrou, e por quê**: Blip (mensalidade não lida), Gupshup (tarifa do Brasil não lida), a frase "Additional charges apply for template messages" da WATI, "182 WhatsApp" e "Total: R$ 100" da Zenvia (não aparecem no que eu consigo ler),
  e a página de documentação da Meta (recusa a minha leitura; a unidade "por mensagem entregue" vem da página de preços dela, que eu li).
- **O vídeo compara honestamente**: o Pombo Correio é grátis, mas usa conexão **não oficial** (pode bloquear o número); a oficial custa por mensagem, tem contrato e exige verificação do negócio; para empresa em escala o projeto recomenda a oficial.
  **Preço muda sem aviso**: os fatos têm validade de 30 dias e `motor.py provar` reprova se um trecho sumir. **Propaganda comparativa tem regra (CONAR e Código de Defesa do Consumidor): a revisão jurídica antes de publicar é do dono.** Não sou advogado.

## Jurídico e telas de campanha (07/11)

- **Pesquisa jurídico-técnica**: `docs/JURIDICO.md` (rascunho para o advogado, **não é parecer**). Os textos oficiais do CDC, da Lei 9.279 e da LGPD (Planalto bloqueou), do Código CONAR (403) e dos guias da ANPD (404) **não foram lidos**; o documento marca cada ponto como "não verificado".
  Os termos de serviço e a política de mensagens do WhatsApp foram lidos. Contém riscos por gravidade, lista do que fazer antes de publicar o vídeo e 10 perguntas ao advogado.
- **O vídeo de preços ainda não deve ser publicado.** Pela lista do documento faltam: (1) a frase "quem revende cobra por cima" só tem prova para Twilio e respond.io; para WATI e Zenvia eu não li que cobram a tarifa da Meta a mais, então cortar ou qualificar;
  (2) dizer na tela que **"grátis é o software; na API oficial a tarifa da Meta continua valendo"**; (3) rotular como publicidade da Genesis Innovation; (4) revisão do advogado.
- **Telas de campanha** (`campanhas.py`, rotas `/campanhas`, `/campanhas/nova`, `/campanhas/<id>`): a pessoa cola a planilha, escreve a mensagem, escolhe o início e vê a prévia (por dia e as 30 primeiras) **antes** de confirmar; criar nunca envia. Hoje há um remetente fixo (`principal`) até a conexão por QR existir.

## Números, QR code, confirmação do SAIR e prévia em chat (07/11)

- `/numeros`: até 10 por conta; "Conectar por QR code" cria a instância na Evolution e mostra o QR (só PNG em base64 passa; só essa página libera `img-src data:`) e o código de pareamento. A campanha escolhe um dos números da pessoa.
- **SAIR**: quem escreve SAIR recebe uma confirmação, **uma vez**; se ela não sai, a categoria do log é `saida_registrada_sem_aviso`.
- A prévia da campanha é um chat estilo WhatsApp (bolha, horário, tiques).
- **Nada disto foi provado contra uma Evolution de verdade**: os formatos de `instance/create`, `instance/connect` (campos `base64` e `pairingCode`) e do webhook por instância variam com a versão e vêm do que a casa já usa. Testado só com um servidor falso. A API oficial da Meta (modelos aprovados, token do usuário) **não foi construída**: ela muda o modelo de dados (modelo aprovado no lugar de texto livre) e precisa da documentação lida antes.

## Overkill (pedido do Thiago, 24/11)

- *"Tem que ter uma opção chamada Overkill onde a pessoa manda tudo com opção de cair conta, porque ele tem contato que já respondeu, lead quente."*
- `nucleo.RITMO_OVERKILL`: janela 8h–21h, pausa 4–10 s, teto 1.000/dia, sem aquecimento. A campanha guarda o ritmo (coluna `ritmo`) e o worker usa o da campanha na hora de enviar.
- Só com o aceite explícito do risco na tela (`aceito_risco`); a prévia mostra o aviso em vermelho. SAIR, saídas e uma mensagem por número continuam.
- Decisão do produto, não proteção: quem escolhe o Overkill aceita que o WhatsApp pode banir o número dele. O padrão continua sendo o ritmo normal.
