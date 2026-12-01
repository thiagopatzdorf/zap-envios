# Pombo Correio: pesquisa jurídico-técnica (rascunho para o advogado)

> **Aviso.** Quem escreveu isto é pesquisador técnico, **não é advogado**. Isto não é parecer
> nem aconselhamento jurídico. Data da pesquisa e dos acessos: **07/11/2026**.
> Regra do documento: afirmação só entra com URL lida em 07/11/2026. O que não deu para ler
> na fonte primária está marcado **"não verificado"** e não deve ser repetido como fato.

## 0. O que foi e o que não foi possível ler

| Fonte | Resultado em 07/11/2026 |
|---|---|
| planalto.gov.br (CDC, Lei 9.279, LGPD) | **Bloqueado** ("Acesso negado" da Presidência, 3 URLs). Texto oficial **não lido** |
| conar.org.br (Código) | HTTP 403. Texto oficial **não lido** |
| gov.br/anpd (guias) | URLs tentadas deram 404. Guias **não lidos** |
| whatsapp.com/legal/terms-of-service | Lido (atualizado em 04/01/2021) |
| whatsappbusiness.com/policy | Lido (atualizado em 23/09/2026) |
| whatsapp.com/legal/business-terms | Só índice; os dois termos de verdade **não lidos** |
| developers.facebook.com/docs/whatsapp/cloud-api/overview | Lido |
| Tech Provider / Embedded Signup / preços por mensagem | **Não verificado** |

Onde cito lei brasileira abaixo, a fonte é busca web com resumos de sites secundários
(modeloinicial.com.br, legjur.com, conjur, migalhas); serve de pista, **não de prova**.

## 1. Propaganda comparativa (vídeo com Meta, Twilio, respond.io, WATI, Zenvia)

Fatos com fonte:
- CDC art. 36: a publicidade deve ser identificável como tal, "fácil e imediatamente".
  CDC art. 37: "é proibida toda publicidade enganosa ou abusiva"; o § 3º trata de enganosidade
  por omissão de dado essencial. Fonte secundária (resumo de busca; Planalto bloqueado):
  https://www.legjur.com/legislacao/art/LEI_00080781990-37 e
  https://modeloinicial.com.br/lei/CDC/publicidade-@___I_V_III (acessos em 07/11/2026).
  **Texto oficial: não verificado.**
- Código CONAR art. 32 admite publicidade comparativa dentro de limites listados em alíneas;
  comentário diz que a comparação não deve ser abusiva e deve informar o consumidor.
  Fonte secundária: https://www.meioemensagem.com.br/proxxima/pxx-noticias/publicidade-comparativa
  e https://www.migalhas.com.br/quentes/427558/conar-diz-que-vermelho-nao-e-exclusivo-da-claro-e-valida-outdoor-da-oi
  (acessos em 07/11/2026). **Alíneas exatas: não verificado.**
- Há decisões judiciais que reconhecem a licitude da comparativa explícita (STJ, via escritório):
  https://www.sturzeneggerecavalcante.com.br/decisoes/stj-reconhece-licitude-de-propaganda-publicitaria-comparativa-explicita/
  (acesso em 07/11/2026). Número do processo e teor: **não verificado**.

**Não verificado** (nenhuma fonte lida): Lei 9.279/96 art. 195 (concorrência desleal) e uso de
marca de terceiros em comparação. Pergunta para o advogado (seção D).

Checklist prático (critério de engenharia, a validar com advogado; não é citação de lei):
- [ ] Cada preço do vídeo tem **fonte (URL), data de acesso e moeda**, e a página citada ainda diz o mesmo.
- [ ] **Mesma base**: mesma unidade (por mensagem, por conversa, por mês), mesma categoria
      (marketing, utilidade), mesmo país, com ou sem impostos, mesmo volume.
- [ ] Comparar o que é comparável: Meta cobra a tarifa oficial; Twilio/respond.io/WATI/Zenvia cobram
      plataforma e/ou repasse. A frase "cobram por cima da tarifa oficial" precisa de prova por
      concorrente (alguns podem não cobrar margem sobre a tarifa). Se algum não cobra, tirar ou qualificar.
- [ ] Nossa gratuidade dita com o custo real: o usuário **ainda paga a Meta** na API oficial;
      o "grátis" é só o software. Sem isso há risco de omissão de dado essencial (CDC art. 37 § 3º, ver acima).
- [ ] Dizer no próprio vídeo, não só no rodapé: "não oficial", "risco de bloqueio" (o roteiro já diz).
- [ ] Sem adjetivo denegritório, sem sugerir que o concorrente é golpe ou ilegal.
- [ ] Marcas: só o **nome** em texto neutro; sem logotipo, cor ou identidade visual; sem insinuar parceria ou aprovação.
- [ ] Preço volátil: dizer "preços publicados em DD/MM/AAAA" na tela e guardar print/arquivo (evidência).
- [ ] Anunciante identificado (Genesis Innovation) e conteúdo reconhecível como publicidade (art. 36).

## 2. LGPD para quem envia mensagens

- Fonte primária da lei (Planalto) **bloqueada**: arts. 7º, 8º, 10, 18 e 52 **não verificados**
  por mim em 07/11/2026. Quem for citar, ler antes em https://www.planalto.gov.br/ccivil_03/_ato2015-2018/2018/lei/l13709compilado.htm
- ANPD: o guia de hipóteses legais, com foco em legítimo interesse (publicado em 02/2024 segundo
  escritório de advocacia) exigiria teste de balanceamento documentado. Fonte secundária:
  https://www.bmalaw.com.br/conteudo/direito-digital-protecao-de-dados-e-cybersecurity/artigos-e-noticias/o-legitimo-interesse-na-visao-da-anpd/pdf
  (acesso 07/11/2026). **Guia oficial: não lido; não verificado.**
- **Não achei** guia da ANPD específico para marketing por WhatsApp (busca de 07/11/2026,
  só blogs de fornecedores). Não afirmar que exista nem que não exista; perguntar ao advogado.
- Distinção controlador x operador: guia de agentes de tratamento da ANPD **não lido** (404).
  Hipótese de trabalho (a validar): o **usuário** que sobe a planilha e decide a quem escrever é
  controlador; o Pombo Correio, se rodar na máquina/instância do próprio usuário sem acesso da
  Genesis aos dados, pode nem tratar dados; se a Genesis hospedar, tende a ser operador.
  Isso depende da arquitetura: **definir antes** de escrever os termos.
- Dados na planilha são da base do usuário: o produto deve (por design) manter SAIR/opt-out,
  não compartilhar a lista, e permitir apagar dados. Isso é decisão de produto, não citação legal.

## 3. Regras do WhatsApp / Meta

Lido em 07/11/2026:
- Termos de Serviço do WhatsApp (https://www.whatsapp.com/legal/terms-of-service, atualização 04/01/2021).
  Segundo o resumo da página: proíbe "bulk messaging, auto-messaging, auto-dialing" (Legal and
  Acceptable Use, item e); proíbe criar contas "por meios não autorizados ou automatizados";
  proíbe engenharia reversa e criar software ou APIs "que funcionem substancialmente igual";
  a empresa pode "disabling or suspending your account" e encerrar acesso "anytime for any reason".
  O texto **não nomeia** "cliente não oficial"; a relação com Baileys/Evolution é **interpretação minha**.
- Política de Mensagens do WhatsApp Business (https://whatsappbusiness.com/policy/, atualizada 23/09/2026):
  só contatar quem forneceu o número e deu **opt-in**; respeitar opt-out; não fazer spam;
  fora das 24 h, só modelos aprovados; operar serviço que escreve a pessoas "em escala de modo
  não autorizado" pode restringir acesso; a Meta pode "limitar ou remover" acesso e banir de uso futuro.
  A página **não trata** de clientes não oficiais.
- Cloud API (https://developers.facebook.com/docs/whatsapp/cloud-api/overview): exige
  business portfolio e app; modelos precisam de aprovação e de opt-in do usuário; fora da janela
  de atendimento há limite de usuários únicos por 24 h; ~80 msg/s por número; 1 msg a cada 6 s
  por usuário em média.
- **Não verificado:** Termos da Plataforma WhatsApp Business (os dois links do índice não lidos),
  requisitos de Tech Provider/Embedded Signup, tabela de preços por mensagem.

## 4. Outras frentes (marcação honesta)
- Marco Civil (Lei 12.965/2014), CDC art. 72 (sanção penal por impedir acesso a cadastro) e
  eventual lei específica de spam: **não verificados**, nenhuma fonte lida. Não citar.
- Sanções da LGPD (art. 52): **não verificadas** na fonte primária.

## A. Riscos por ordem de gravidade
1. **Banimento do número do usuário** pelo uso de conexão não oficial (risco certo de existir,
   probabilidade depende do volume e das denúncias). Atinge o negócio do usuário, não só o nosso.
2. **Violação contratual com a Meta/WhatsApp** (termos proíbem automação em massa e software
   equivalente): risco de ação da Meta contra o projeto/mantenedor. Não verificado o histórico de ações contra projetos semelhantes.
3. **Comparação com preço errado ou "mesma base" falsa** no vídeo: pedido de retirada, representação
   ao CONAR, ação de concorrente (base: seção 1; **normas não confirmadas na fonte**).
4. **Envio sem base legal / sem opt-out pelo usuário** (spam), com a Genesis arrastada por ter dado a ferramenta.
5. **Papel LGPD mal definido** (operador x controlador) nos termos.
6. Uso da marca de terceiros além do nome em texto.

## B. O que fazer antes de publicar o vídeo
- [ ] Advogado revisa o roteiro final e responde as perguntas da seção D.
- [ ] Tabela de preços com URL e data por concorrente, conferida no dia da publicação; guardar prints.
- [ ] Confirmar por concorrente se realmente cobra "por cima" da tarifa Meta; remover a frase onde não for provado.
- [ ] Mesma unidade/categoria/país/moeda/impostos em todos os números.
- [ ] Dizer na tela: "grátis é o software; a tarifa da Meta continua valendo na API oficial".
- [ ] Dizer na tela e na legenda: modo não oficial = risco de bloqueio; opt-in obrigatório; SAIR.
- [ ] Sem logotipos ou identidade dos concorrentes; só nomes em texto.
- [ ] Adjetivos fora; nada que sugira ilegalidade dos concorrentes.
- [ ] Rotular como publicidade da Genesis Innovation.
- [ ] Ler os textos oficiais bloqueados hoje (CDC 36/37, CONAR art. 32 e Anexo, Lei 9.279 art. 195, LGPD) e anotar a versão.
- [ ] Termos de uso e aviso de risco publicados no repositório e linkados no vídeo.
- [ ] Plano de retirada rápida do vídeo se algum concorrente mudar preço ou reclamar.

## C. Texto sugerido (termos de uso / aviso de risco, 8 linhas, a validar por advogado)
1. O Pombo Correio é software livre (AGPL-3.0), fornecido "como está", sem garantia.
2. Use-o só para avisar contatos que deram permissão para receber suas mensagens.
3. Você é o responsável pela lista, pelo conteúdo e pela base legal do envio (LGPD).
4. Todo envio deve oferecer SAIR; quem pedir para sair não pode receber nova mensagem.
5. A conexão não oficial não é aprovada pelo WhatsApp e pode levar ao bloqueio do seu número.
6. A API oficial da Meta exige sua conta, modelos aprovados e cobra a tarifa da Meta, não nossa.
7. A Genesis Innovation não acessa sua lista [confirmar a arquitetura] e não responde por bloqueios ou multas.
8. Preços de terceiros citados em materiais nossos são os publicados na data indicada e podem mudar.

## D. Perguntas para o advogado
1. A comparação de preços com marca nominal de concorrentes é lícita sob CDC 36/37, CONAR art. 32 e Lei 9.279 art. 195? Quais ajustes mínimos?
2. Basta citar o nome em texto, ou há risco de uso de marca? Precisamos de ressalva sobre "não somos afiliados"?
3. "Cobram por cima da tarifa oficial" exige prova individual? Que prova guardar?
4. Qual o risco de a Genesis, como autora do software, responder por mensagens indevidas dos usuários?
5. Pombo Correio é operador, controlador ou nenhum dos dois, conforme rodar localmente ou hospedado?
6. Legítimo interesse serve para avisar a própria base de clientes, ou exigimos consentimento no termo?
7. Como a LGPD (art. 18, 52) e a ANPD tratam o opt-out de listas importadas por CSV?
8. Distribuir software que usa cliente não oficial gera exposição contratual ou de PI perante a Meta/WhatsApp?
9. Existe norma da ANPD ou do Senacon sobre mensagens de marketing por aplicativo que devamos seguir?
10. Marco Civil e CDC art. 72 se aplicam ao nosso caso? Precisamos de seguro ou de CNPJ separado para o projeto?
