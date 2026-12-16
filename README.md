# Autopost — ofertas de afiliado para grupos de WhatsApp

Cadastre um produto, gere a oferta no seu modelo de mensagem e envie aos grupos pelo WhatsApp Web que você já usa. Tudo roda no seu computador.


> **Online (servidor):** veja o [DEPLOY.md](DEPLOY.md). Branches: `develop` para atualizações e testes no seu computador, `main` para produção (o que o servidor roda).

## Peças do sistema

| Peça | O que faz | Onde roda |
| --- | --- | --- |
| Painel (React) | Ofertas do dia, Campanhas, Fila, Produtos, Listas escolares, Grupos e nichos, Meu perfil | `http://localhost:5173` (container `frontend`, nginx) |
| API (FastAPI) | Regras, login, imagens, fila | `http://localhost:8000` (`/docs` tem a documentação) |
| Worker e Beat (Celery) | Extração de lojas que permitem, agendamento, recuperação de travas, limpeza | containers `worker` e `scheduler` |
| PostgreSQL e Redis | Banco e fila de tarefas | containers `db` e `redis` |
| Extensão do Chrome | Lê produtos pelo seu navegador, cadastra direto da loja e envia pela sua aba do WhatsApp Web | pasta `extension` |

## Executar

Requer Docker Desktop.

```sh
docker compose up --build -d
```

Copie `.env.example` para `.env` e preencha antes da primeira execução. Para encerrar sem apagar dados: `docker compose down`. Evite `docker compose down -v`, que apaga banco, Redis e imagens.

**Onde guardar o projeto:** fora de pastas sincronizadas com a nuvem (OneDrive, Google Drive). O `.env` tem a senha do administrador e o segredo dos logins. Exemplo: `C:\dev\autopost`. Os dados ficam nos volumes do Docker; mover a pasta não os apaga, desde que o nome da pasta continue `autopost`.

O administrador inicial vem de `ADMIN_EMAIL` e `ADMIN_PASSWORD` do `.env` (usados só na primeira execução). Depois, troque a senha pelo botão **Trocar senha** no topo do painel. Trocar o `JWT_SECRET` encerra todos os logins abertos. O login vale `TOKEN_HOURS` horas (padrão 168 = 7 dias) e se renova sozinho: o painel aberto troca o token a cada 30 min e a extensão a cada 1 h (`POST /api/auth/refresh`), então as campanhas não param por login vencido.

## Instalar a extensão (uma vez)

1. Abra `chrome://extensions` (ou `edge://extensions`) e ligue o **Modo do desenvolvedor**.
2. Clique em **Carregar sem compactação** e selecione a pasta `extension`.
3. Fixe o ícone do Autopost (raio azul) pelo ícone de quebra-cabeça da barra.
4. Abra o painel, faça login e deixe o WhatsApp Web aberto numa aba do mesmo Chrome.

Depois de atualizar os arquivos da extensão, clique em **Recarregar** no cartão dela em `chrome://extensions` e aperte F5 no painel. As opções da extensão (botão direito no ícone > Opções) mostram o intervalo entre mensagens e o envio automático.

## Fluxo do dia a dia

1. **Cadastrar:** na página do produto, clique no raio, cole o link de afiliado, confira o grupo e clique em **Cadastrar e pôr na fila** (ou **Só cadastrar**). Também dá para colar os links em Produtos. A loja (Mercado Livre, Amazon, Magalu, Shopee) é identificada pelo link.
2. **Mercado Livre:** a loja bloqueia acessos do servidor, então esses produtos ficam como "Aguardando navegador" e a extensão lê nome, imagem, preço, preço anterior e a condição ("no Pix") pelo seu navegador. Outras lojas são extraídas pelo servidor.
3. **Fila:** abas Por grupo, Aguardando aprovação, Prontas, Agendadas, Pausadas, Falhas, Enviadas e Canceladas. Com "Exigir aprovação" desligado, as publicações já entram em Prontas.
   - **Por grupo:** um cartão por grupo do WhatsApp com enviadas hoje x limite do dia, prontas, agendadas, aguardando, pausadas, falhas de hoje, próximo envio e quantos produtos estão com preço velho (lido há mais de 15 min) ou esgotados. Clicar num número abre a aba já filtrada pelo grupo. Ações (no cartão ou em massa):
     - **Reorganizar horários:** remarca o que espera no grupo (fora das campanhas, que seguem o próprio plano) nos próximos horários livres da agenda do grupo, na mesma ordem. Resolve ofertas de origens diferentes (copiadas, buscas, avulsas) saindo juntas.
     - **Atualizar preços:** a extensão relê no Chrome os produtos com preço velho; esgotados vão para Falhas com o motivo.
     - **Pausar / Retomar:** pausar desliga o grupo (nada novo entra: campanhas, ofertas copiadas) e põe o que esperava em Pausadas; retomar remarca tudo a partir de agora (campanha pausada continua pausada).
   - **Conferência antecipada:** a extensão relê sozinha, uma por vez, o preço do que sai nos próximos 20 min quando a leitura tem mais de 15 min. Na hora do envio o preço já está em dia, e o esgotado vai para Falhas antes de ocupar o horário do grupo.
4. **Enviar:** em Prontas, **Enviar agora**, **Enviar fila agora** ou ligue o **Envio automático**, que envia mesmo com o painel fechado (precisa do Chrome aberto com o WhatsApp Web). A mensagem vai só como texto, sem foto, colada na conversa como um Ctrl+V. Assim o WhatsApp aplica a formatação do modelo (`*negrito*`, `_itálico_`, `~riscado~`) e monta a prévia do link sozinho.
5. **Preço conferido em todo envio:** antes de enviar, a extensão relê o produto na loja se a última leitura tiver mais de `PRICE_CHECK_MINUTES` (padrão 15 min, só para não reler o mesmo produto a cada grupo de uma rodada). Produto esgotado ou pausado vai para Falhas, com o motivo, em vez de sair. Mensagens no texto padrão recebem o preço novo; mensagens editadas à mão vão para Falhas com o aviso de que o preço mudou.

Regras que valem sempre:

- Nada é inventado: linhas sem dado (por exemplo, sem preço anterior) somem da mensagem.
- Uma publicação ativa por produto e grupo; repost no mesmo grupo só depois de `REPOST_WINDOW_HOURS` (padrão 24 h), a menos que você marque "repostar mesmo assim".
- O envio reserva a publicação antes de mandar (não sai duas vezes), confere o nome do grupo no topo da conversa e espera no mínimo 20 s entre mensagens.
- Preços lidos pelo navegador nunca são apagados por um reprocessamento no servidor.

Automatizar o WhatsApp Web não é um uso previsto pelo WhatsApp e pode levar a restrições no número. Prefira um número dedicado e intervalos generosos.

## Ofertas do dia (radar diário)

Menu **Encontrar > Ofertas do dia**. Em vez de buscar nicho por nicho, você busca **por grupo**:

1. **Para qual grupo?** No topo, escolha o grupo (ex.: "Achados da Casa · 4 nichos") e clique em **Buscar ofertas de …**: todos os nichos ligados ao grupo (em **Grupos e nichos**) entram de uma vez na fila da extensão, e a lista mostra só as ofertas desses nichos. "Todos" busca todos os nichos da busca automática. O botão **Buscar ofertas** no cartão de cada grupo, em Grupos e nichos, faz o mesmo e abre esta tela já no grupo. Com um grupo escolhido, **Criar campanha com estas ofertas** já cria o rascunho com o grupo e os nichos dele.
   **Busca automática diária** (link "Ajustar" logo abaixo): ligue "Rodar todo dia sozinho", escolha a hora (ex.: 05:00), as fontes (busca pelas palavras do nicho e/ou área de ofertas do ML nas categorias do nicho), a confiabilidade e os nichos (nenhum marcado = todos).
2. **No horário,** com o Chrome do Autopost aberto (o computador robô), a extensão roda as buscas de todos os nichos, uma de cada vez, no mesmo ritmo das buscas da campanha. A tela se atualiza sozinha enquanto o radar roda.
3. **De manhã,** a tela mostra uma oferta por produto (os parecidos ficam juntos), das que mais valem a pena para as que menos, com o **termômetro de preço**:
   - **Menor preço em 30 dias**, **Abaixo da média** (5% ou mais), **Preço normal** ou **Desconto de vitrine** (o "De" do anúncio é bem maior que qualquer preço visto em 30 dias: o desconto não é real). Com o "De" inflado, mesmo um preço bom ganha o aviso e perde posições.
   - Uma régua com o menor, a média e o maior preço dos últimos 30 dias e o preço de hoje marcado.
   - O que mudou: **Baixou X% desde ontem**, **Baixou X% na semana**, **Subiu**, **Novidade no radar**.
   - O histórico vem das leituras do próprio radar (o Mercado Livre não mostra histórico). Nos 3 primeiros dias aparece **Histórico curto** e a ordem usa a nota da oferta e o que mudou.
   - **Cansaço:** anúncio que aparece nas buscas há muitos dias ("Visto em N dias") ou que já foi postado ou está na fila nos últimos 14 dias ("Postado há N dias") perde posições. Assim o radar não fica sempre nos mesmos campeões de venda.
4. Filtre por **Boas de verdade**, **Baixaram**, **Novidades**, nicho ou título, selecione e use **Adicionar a uma campanha** (uma existente ou uma nova, criada como rascunho).

As buscas do radar não pertencem a nenhuma campanha e não pulam produtos já anunciados (para o histórico de preço continuar se formando).

## Buscas automáticas (Mercado Livre)

Em **Buscas**, crie buscas salvas para o seu nicho: termos (um por linha), palavras proibidas no título, faixa de preço, desconto mínimo, nota mínima, frete grátis, frequência e grupo de destino.

Um termo também pode ser **`ofertas do dia`** (botão "+ Ofertas do dia do ML"): a extensão lê 3 páginas das [Ofertas do dia do Mercado Livre](https://www.mercadolivre.com.br/ofertas?container_id=MLB1599405-1) em vez de uma busca. Também vale colar um link do Mercado Livre por linha (página de ofertas ou de resultados); links de outros sites nunca são abertos.

1. **A extensão busca pelo seu Chrome.** A cada 30 s ela pergunta ao Autopost se alguma busca está na hora, abre a página de resultados numa aba em segundo plano, lê os anúncios (os patrocinados ficam de fora) e devolve. Termos da mesma busca são lidos com pausas de alguns segundos. Se o Mercado Livre pedir verificação, a busca para e o aviso aparece em Buscas.
2. **Achados.** Cada anúncio recebe uma nota de 0 a 100: desconto (vale metade se o preço ficou parado por dias, sinal de "de/por" inflado), nota ponderada pelas vendas (um 5,0 com poucas vendas vale menos que um 4,8 com milhares), vendas, menor preço dos últimos 30 dias, loja oficial, Full e frete grátis. Os que passam nos filtros aparecem em **Achados**, da melhor nota para a pior. Os demais ficam na aba "Fora dos filtros", com o motivo.
3. **Aprovar.** Escolha um horário ou deixe o sistema distribuir nos próximos horários livres do grupo. **Aceitar todos** aprova a lista inteira de uma vez. Descartados não voltam a aparecer.
4. **Modo automático.** Na busca, escolha "Agendar automaticamente os melhores": a cada execução, os melhores achados (até o limite definido) são agendados sem passar pela sua aprovação.
5. **Agenda dos grupos.** Em Buscas, defina por grupo o horário de postagem, o máximo por dia, o intervalo entre posts e depois de quantos dias o mesmo produto pode voltar.
6. **Link de afiliado.** Logo antes de cada envio, a extensão abre o anúncio no seu Chrome, clica em **Compartilhar** (barra de afiliados do Mercado Livre) e usa o `meli.la` gerado, já com o preço conferido. Para isso, o Chrome precisa estar logado na sua conta de afiliado. Sem o link, a publicação vai para Falhas com o motivo.

O histórico de preço de cada anúncio fica guardado. Use o fuso de `APP_TIMEZONE` (padrão `America/Sao_Paulo`) para os horários da agenda.

## Copiar ofertas: canais do Telegram e grupos do WhatsApp

Em **Copiar ofertas**, adicione canais do Telegram ou grupos do WhatsApp e escolha os grupos do WhatsApp que recebem. Cada oferta nova do canal vira uma publicação com **o seu modelo, o seu #publi e o seu link de afiliado**. O texto do canal não é copiado: ele só serve para achar o produto.

1. **Canais públicos** (abrem em `t.me/nome`): o servidor lê a página pública `t.me/s/<canal>` a cada 2 min, sem login.
2. **Canais e grupos privados**: conecte a sua conta em Telegram > "Sua conta do Telegram" (telefone, código e, se tiver, a senha de duas etapas) e escolha o canal na lista. Precisa de `TELEGRAM_API_ID` e `TELEGRAM_API_HASH` no `.env` (crie em my.telegram.org > API development tools). A conta é usada só para ler. A sessão fica no banco do servidor e nunca é devolvida pela API. "Desconectar" encerra a sessão no Telegram.
3. **Do link ao produto.** Só links do Mercado Livre são copiados. Links de produto viram o endereço limpo (`/p/MLB…` ou `produto.mercadolivre.com.br/MLB-…`), **sem os parâmetros de afiliado de quem postou**. Links escritos sem `https://` (`meli.la/…`, `mercadolivre.com/sec/…`) também valem. Encurtadores (bit.ly, meli.la…) são seguidos pelo servidor sem abrir a página final, inclusive os que redirecionam pela própria página (meta refresh ou JavaScript). Quando isso não basta, a extensão abre o link numa aba de fundo e lê o produto. Os links de outras lojas ficam de fora.
4. **Leitura no Chrome.** A extensão lê nome, preço e foto (uma oferta por vez, antes das buscas). O seu `meli.la` é gerado pela preparação normal da fila, até 30 min antes do envio.
5. **Como enviar** (em cada canal):
   - **Como campanha** (padrão nos canais novos): as ofertas do dia ficam "Esperando horário do grupo" e entram nos horários livres de cada grupo, pela **agenda do grupo** (janela, limite por dia e intervalo, em Grupos e nichos; a mesma das campanhas). A cada horário livre entra a de **maior desconto** que o grupo ainda não recebeu; a publicação é criada até 10 min antes do horário, para dar tempo de gerar o `meli.la`. Ofertas de campanhas, buscas e outros canais dividem a agenda, sem encavalar. "Máximo deste canal por dia" limita quanto um canal ocupa de cada grupo. O que não couber até o fim do dia é descartado ("O dia acabou…"). A aba **Distribuição e mensagens** mostra, por grupo, quantas esperam, quantas já entraram e o próximo horário livre. Grupo pausado na Fila não recebe nada.
   - **Na hora:** cada oferta entra na fila assim que é lida, no ritmo do canal (abaixo).
6. **Ritmo "na hora", por canal:** máximo por dia em cada grupo (padrão 20), intervalo mínimo entre ofertas do canal no mesmo grupo (padrão 15 min, mais uma variação aleatória) e janela de envio (padrão 8h–22h). Fora da janela ou do limite, a oferta fica em "Não copiada" com o motivo. Palavras proibidas descartam a mensagem.
7. **Sem duplicar:** vale a regra de uma publicação ativa por produto e grupo (e 24 h para repostar). Oferta que espera leitura por mais de 3 h é descartada. Na primeira leitura de um canal, as mensagens antigas ficam de fora.

8. **Grupos do WhatsApp como fonte** (tipo "Grupo do WhatsApp"): informe o nome exato de um grupo do qual você participa. A extensão abre esse grupo na sua aba do WhatsApp Web a cada 5 min no máximo, sem trazer a janela para a frente e nunca no meio de um envio. A leitura vem antes de tudo na volta da extensão (só o envio passa na frente), então não depende de clicar em "Ler agora". Ela lê as últimas 40 mensagens (abrindo o "Ler mais"), inclusive fotos com legenda (que só mostram a hora do balão), e manda ao Autopost só o texto, os links e o horário. Nome e telefone de quem postou não saem da aba, e as suas próprias mensagens são ignoradas. Valem só as mensagens postadas depois que o grupo foi adicionado, nas últimas 3 h. Um grupo não pode copiar para ele mesmo. **Atenção:** ler grupos de forma automática é contra as regras do WhatsApp e soma risco ao seu número. A conversa aberta na aba muda durante a leitura.

**Confirmação das leituras:** cada canal mostra quando foi lido e o que achou, e "Ver últimas leituras" lista as 20 últimas (✓ ou ✗ com o erro). Sem leitura há mais de 15 min (grupo do WhatsApp) ou 10 min (Telegram), aparece um aviso. Em grupo do WhatsApp, **Ler agora** pede à extensão deste Chrome para ler na hora e mostra o resultado na tela; sem a extensão neste navegador, a leitura fica pedida para a extensão que estiver aberta (até 30 s).

As publicações saem **já aprovadas** (envio automático): o envio segue a fila e o intervalo da extensão. Em **Distribuição e mensagens**, escolha um grupo de destino (ou "Todas as mensagens") e veja a agenda dele e as mensagens recebidas dos canais que mandam para ele, com a situação da publicação nesse grupo (pronta, agendada, enviada…). Dá para filtrar por situação e por "só de hoje" e, em massa, **Ler de novo** ou **Ignorar** (com confirmação).

## Páginas dos grupos (landing page com Pixel e API de Conversões da Meta)

Em **Grupos e nichos > Páginas dos grupos**, cada grupo pode ter a sua página no ar pelo próprio Autopost, em `https://<PUBLIC_DOMAIN>/grupo/<endereço>/` (no computador: `http://localhost:8000/grupo/<endereço>/`). A página do BASE92 Casa está em `deploy/paginas/BASE92_Casa_site.zip`.

1. **Nova página:** envie a pasta do site compactada em `.zip` (index.html + imagens + vídeo, até 40 MB), escolha o endereço (ex.: `casa`) e o grupo. O convite do grupo é lido do `chat.whatsapp.com/...` da página (ou digite outro). Os arquivos ficam no banco (entram no backup diário). Para trocar o site, **Editar > Enviar nova versão do site**.
2. **Meta:** informe o **ID do Pixel** (Gerenciador de Eventos > Fontes de dados) e o **token da API de Conversões** (no mesmo lugar: Configurações > API de Conversões > Gerar token de acesso). O token fica só no servidor e nunca volta pela API. Se o Pixel usa **Permissões de tráfego** (lista de permissão de domínios, em Configurações do Pixel), o domínio público das páginas (ex.: `base92.com.br` e subdomínios) precisa estar na lista: fora dela, a Meta descarta os eventos do navegador em silêncio e o Gerenciador de Anúncios mostra zero resultados mesmo com cliques contados aqui.
3. **O que é medido:**
   - **Visita** (`PageView`): pelo Pixel no navegador e pela API de Conversões no servidor, com o mesmo `event_id` (a Meta conta uma vez só).
   - **Clique em entrar no grupo** (`Lead`, ou outro evento padrão à sua escolha): todo link da página para `chat.whatsapp.com`, `wa.me` ou com a classe `js-link` passa por `/grupo/<endereço>/entrar`. O Pixel dispara o evento, o servidor registra o clique, manda o mesmo evento pela API de Conversões e abre o convite.
   - A entrada de fato no grupo o WhatsApp não informa a ninguém: a conversão medida é o toque em "Entrar no grupo".
4. **Números:** visitas, cliques e taxa de conversão por dia e por origem (`utm_source` e `utm_campaign`), e quantos cliques vieram de anúncio da Meta (`fbclid`). Use links com UTM fora dos anúncios: `…/grupo/casa/?utm_source=instagram&utm_campaign=bio`. UTM codificada (`%5BB92%5D+LEAD`) é guardada já legível, e macro da Meta não preenchida (`{{campaign.name}}`, de quem abre o link do anúncio fora dele) fica vazia.
5. **Testar:** preencha o **código de teste** (Gerenciador de Eventos > Testar eventos), clique em **Testar Meta** e abra a página: os eventos aparecem lá na hora. Apague o código depois; com ele, os eventos não contam nos relatórios.
6. **LGPD:** nada de nome, telefone ou IP é guardado no Autopost. Para a Meta vão só os dados técnicos do navegador (IP, navegador e os cookies `_fbp`/`_fbc`), como em qualquer Pixel.

## Grupos e nichos, Meu perfil: categorias oficiais

- **Categorias do Mercado Livre:** catálogo oficial (cerca de 12 mil categorias), com nomes e IDs exatamente como a API informa. Clique em **Atualizar categorias do Mercado Livre**: o servidor tenta baixar direto e, se o Mercado Livre bloquear, a extensão baixa pelo seu Chrome (cerca de 30 MB). O servidor também tenta atualizar sozinho toda segunda de manhã. Categorias que somem da API ficam inativas, nada é apagado.
- **Árvore:** expandir e recolher, pesquisa instantânea por nome ou ID, caminho completo, indicação de categoria final e estrela de favorita.
- **Nichos** (aba **Nichos** em **Grupos e nichos**): conjuntos reutilizáveis com categorias oficiais (com ou sem subcategorias), tags pessoais e palavras-chave incluídas e excluídas. Criar, editar, duplicar, excluir e favoritar. Cada cartão mostra os grupos que usam o nicho. O catálogo de categorias fica em **Meu perfil > Categorias do Mercado Livre**. Cada nicho e cada favorita pertencem ao usuário logado; outro usuário não os vê.
- **Separação:** categoria oficial (ID do Mercado Livre), tag pessoal e nicho são coisas diferentes. Uma tag nunca é tratada como categoria.

## Área de ofertas do Mercado Livre como fonte

Na busca da campanha (e na busca por nichos), **Onde buscar: Área de ofertas do Mercado Livre** lê as seções de ofertas do ML em vez de buscar palavras:
**Ofertas relâmpago**, **Oferta do dia**, **Preços imbatíveis**, **Outlet** ou **Todas as ofertas** (marque uma ou mais). Com categorias (as do nicho ou as escolhidas),
a própria página de ofertas já vem filtrada por elas (até 6 categorias); numa busca por nicho com categorias, as palavras do nicho não precisam aparecer no título.
Cada busca lê até 12 páginas (cerca de 50 ofertas cada).

Para não trazer sempre os mesmos produtos:
- **Variar as páginas a cada busca** (ligado por padrão): a primeira busca do dia lê as páginas 1 e 2, a próxima a 3 e 4, e assim por diante até a 20.
- **Pular produtos já anunciados nos últimos N dias** (padrão 7; vale também para a busca por palavras): anúncio de produto que está na fila ou foi enviado nesse período fica de fora, com o motivo "já anunciado".

Na busca automática (tela Buscas), as linhas `ofertas relâmpago`, `ofertas do dia`, `preços imbatíveis` e `outlet` leem 3 páginas da seção.

## Campanhas

Em **Campanhas > Nova campanha**, um assistente em cinco etapas monta a divulgação. Nada é enviado antes da confirmação na revisão.

1. **Grupos:** nome da campanha e os grupos (ou um conjunto de grupos com um clique; com dois ou mais grupos marcados dá para salvar a seleção como conjunto). Cada grupo mostra os nichos dele, e **marcar o grupo já marca os nichos dele** na campanha (as categorias do nicho são copiadas; as palavras ficam no nicho; editar aqui não altera o nicho). Desmarcar o grupo tira os nichos que só ele usava. Ao avançar, a campanha é salva como rascunho.
2. **Buscar produtos:** "Buscar nos N nicho(s) marcado(s)" faz uma busca por nicho, todas de uma vez; os filtros (onde buscar, confiabilidade, preço) valem para todas. **Busca manual** (botão abaixo dos filtros) abre a busca por palavras ou categorias à mão: "Buscar produtos" cria uma busca da campanha que a extensão executa no seu Chrome. Cada resultado é classificado na categoria oficial e filtrado pelas categorias, palavras excluídas, preço, desconto, nota e frete grátis. O histórico mostra cada busca (na fila, buscando, concluída, sem resultados, falhou) com "Ver resultados", "Repetir" e "Usar parâmetros". Nos resultados, selecione e clique em "Adicionar à campanha"; "Mostrar fora dos filtros" exibe o motivo de cada recusa. Em **Público** (Todos, Masculino ou Feminino), cada palavra é buscada com "masculino" ou "feminino" e anúncios do outro público ficam de fora (unissex continua valendo); o modo estrito aceita só anúncios que dizem o público no título. O nicho também guarda o público e o aplica na busca. Em **Confiabilidade**, "Básica" (padrão) exige pelo menos 50 vendidos, nota 4 ou mais e descarta títulos com termos como "banhado", "réplica" ou "1ª linha"; "Alta" exige 500 vendidos, nota 4,5 e só aceita loja oficial ou Full. Os resultados mostram os selos "Loja oficial" e "Full".

   **Parecidos agrupados.** O mesmo produto vendido por lojas diferentes, em outra cor ou com título quase igual vira um grupo: aparece só o melhor (maior nota, com preferência pelo mais barato), com "+N parecidos" para abrir o grupo e o selo "Menor preço entre os parecidos". O agrupamento usa o produto de catálogo do Mercado Livre quando a página informa e, além disso, as palavras do título, a categoria e o preço. Medidas diferentes ("480 GB" x "1 TB"), modelos diferentes e públicos diferentes (masculino x feminino) nunca se juntam. Anúncios parecidos com algo que já está na campanha recebem o aviso "Parecido com um já na campanha". O interruptor "Agrupar parecidos" mostra a lista completa.

   **Novos primeiro.** O Autopost lembra em quantos dias cada anúncio já apareceu nas buscas. Na ordem dos resultados e em "Escolher os melhores", o anúncio que apareceu hoje pela primeira vez ganha pontos (selo **Novo**). O que volta em toda busca perde um pouco (**Visto em N dias**, a partir do 4º dia). O que já foi postado ou está na fila nos últimos 14 dias perde bastante (**Postado há N dias**). Além disso, cada busca por palavra lê um pedaço diferente do Mercado Livre: a página 1, a 2, a 3 ou do menor preço, em rodízio. A 1ª página por relevância quase sempre traz os mesmos campeões de venda, e o rodízio traz anúncios que o Autopost ainda não viu. As buscas da área de ofertas já tinham o próprio rodízio de páginas.

   **Escolher os melhores.** Informe quantos e clique em "Escolher os melhores": o sistema marca um por grupo de parecidos, pula o que já está na campanha (ou é parecido com algo dela) e varia categoria (cerca de 40% no máximo por categoria quando há várias) e loja (até 2 por loja). Se esses limites impedirem de chegar ao número pedido, ele completa sem eles. Nada é adicionado sozinho: confira e clique em "Adicionar à campanha".
   **Onde buscar.** No topo da etapa 3: "Busca por palavras" (uma busca para cada palavra-chave) ou **"Ofertas do dia do Mercado Livre"**, que lê de 1 a 5 páginas das Ofertas do dia (cerca de 50 ofertas por página). Nas ofertas, as palavras-chave não são buscadas: o título precisa citar pelo menos uma delas (vazio = qualquer oferta); categorias, público, confiabilidade, preço e desconto filtram como sempre. Vale para a busca manual e para "Buscar pelos nichos" (uma busca por nicho, com todas as palavras dele).

   **Buscar pelos nichos.** Na etapa 3 aparecem todos os nichos do perfil; marque os que quiser (ou "Marcar todos") e clique em "Buscar nos N nichos marcados": é criada uma busca para cada nicho, cada uma com as palavras, categorias, exclusões e o público do próprio nicho (um nicho masculino busca "masculino"; um de ferramentas, não). Os filtros de preço, desconto e confiabilidade da tela valem para todas. Nicho com mais de 10 palavras vira mais de uma busca. A busca manual também pode ser preenchida com um nicho só. Cada nicho leva cerca de 1,5 min; o histórico se atualiza sozinho e mostra quantas faltam. Excluir buscas concluídas pede confirmação e avisa quantos resultados serão apagados.
   **Montar a campanha com os melhores.** Com buscas concluídas, informe quantos por busca e clique em "Adicionar até N": a campanha recebe os melhores de cada busca (mesma regra de "Escolher os melhores"), sem repetir produto entre as buscas.

3. **Produtos escolhidos:** lista os produtos da campanha, com remoção em massa. Também dá para trazer produtos da tela **Produtos** ("Adicionar a uma campanha").
4. **Envio:** distribuição entre os grupos e total de anúncios (o limite por grupo fica na etapa Grupos), forma de envio e ritmo. Distribuição:
   - *Equilibrada:* cada produto vai para um grupo, alternando;
   - *Sequencial:* cada produto vai para todos os grupos;
   - *Por categoria:* usa as categorias oficiais do Mercado Livre (e as antigas, se houver) do cadastro de cada grupo;
   - *Personalizada:* você escolhe, para cada grupo, quais categorias oficiais da campanha ele recebe.
   Ritmo e regras:
   - anúncios por execução e intervalo entre as mensagens da mesma execução (mínimo 20 s);
   - intervalo entre execuções (fixo ou variável);
   - data de início e de término, janela diária e dias da semana;
   - limite por dia (total e por grupo), pausas a cada N anúncios;
   - reutilizar o mesmo produto no mesmo grupo só depois de N dias (vazio usa o prazo do cadastro do grupo).

   Configurações impossíveis são recusadas, e a prévia avisa quando nem todos os anúncios cabem até a data de término.
5. **Revisão:** nichos, categorias oficiais, produtos na campanha e usados, anúncios por grupo, início e término previstos. Se a campanha programar num dia mais anúncios para um grupo do que o limite diário do cadastro dele (em **Grupos e nichos**), aparece um aviso com o botão "Respeitar o limite do grupo", que preenche "Limite por grupo por dia".
   Na etapa 5, um grupo desligado em **Grupos** aparece com o botão "Ativar e usar". Na etapa 6, "Espalhar" calcula o intervalo para distribuir os anúncios na janela do dia (com variação de cerca de 20%).
   Na etapa 4, **Escolher dos meus produtos** abre os produtos prontos ali mesmo (busca, categoria, tag, ordem e "Marcar os N de maior desconto") e adiciona à campanha sem trocar de tela. Na tela **Produtos**, "Ordenar: Maior desconto" e "Selecionar os N de maior desconto" (só prontos, com os filtros atuais) ajudam a escolher; "Adicionar a uma campanha" deixa criar uma campanha nova ou juntar a um rascunho ou campanha pausada.

Campanhas criadas antes desta versão continuam funcionando com os filtros antigos de categoria e tags enquanto não tiverem produtos adicionados. Cada campanha pertence ao perfil que a criou.

Status no painel: *Rascunho*, *Aguardando execução* (agendada, nada enviado ainda), *Em execução*, *Pausada*, *Concluída*, *Concluída com falhas*, *Falhou* e *Cancelada*.

Ao confirmar, a campanha vira publicações agendadas comuns e sai pela mesma fila e extensão. Um produto nunca vai duas vezes para o mesmo grupo na mesma campanha, e a janela de repostagem de cada grupo é respeitada. **Pausar** segura o que ainda não saiu; **Retomar** replaneja a partir de agora sem repetir o que já foi enviado; **Cancelar** remove o restante da fila; **Duplicar** cria um rascunho igual. Cada campanha mostra progresso, falhas e o histórico de publicações.

Os achados aprovados recebem a categoria oficial identificada pelo Mercado Livre e o termo da busca como tag.

## Listas escolares (orçamento para os pais)

Menu **Publicar > Listas escolares**. Cada lista é a lista de material de uma série (ex.: Maternal II 2027), dividida em **Coletivo** (vai para a escola) e **Individual**.

1. **Nova lista**: escola, série e ano.
2. **Adicionar itens**: cole a lista da escola, um item por linha. `2 Colas brancas 90 g` ou `Folhas de ofício | 500 folhas` (o que vem depois do `|` ou o número do começo vira "como a escola pede").
3. **Escolha os produtos de cada item.** Todas as opções se chamam **Opção 1, Opção 2…** (os nomes antigos Econômica, Equilibrada e Premium aparecem assim). No **coletivo** são até 3; no **individual**, que os pais escolhem, até 8 (sempre aparece uma vazia para acrescentar a próxima). O nome de cada opção é editável. **Itens iguais em várias listas** (mesmo nome e mesma cor, como "Cola branca 90 g" do Maternal ao 9º Ano) mostram "Igual em N outras listas" e, com **Editar junto** ligado (padrão), escolher, trocar, renomear ou remover uma opção numa lista faz o mesmo nas outras. A quantidade continua sendo de cada lista (cada escola pede uma), e remover só tira das outras onde o produto é o mesmo. Desligue **Editar junto** no item que deve ter produtos próprios. Item novo e vazio com iguais já preenchidos ganha o botão **Usar as opções de …**, que copia tudo. No editor, cada item mostra as opções preenchidas e **uma vaga vazia** por vez; item ainda vazio vira uma faixa só, com o campo do link, **Usar de outra lista** e **Buscar equivalentes**. **Pode colar vários links de uma vez** (um por linha ou separados por espaço): viram as opções seguintes, lidas em sequência. **Usar de outra lista** abre já com os produtos parecidos com o item (mesmo item em outra lista primeiro, depois as palavras do nome; "Ver todos" mostra o resto) e sem os que já são opção dele. No topo da lista: barra **"N de M itens com produto"** (com quantos estão sem link e sem preço) e, fixos ao rolar, os filtros **Todos / Faltam produto / Sem preço / Sem link** e o botão **Próximo que falta**, que leva ao próximo item vazio com o cursor no campo do link. Os equivalentes ficam numa linha só e mostram o número de sugestões. Cole o link do anúncio: o Autopost cadastra o produto e a extensão lê nome, foto e preço no seu Chrome. Em **Qtd.** vai quanto o pai precisa comprar daquele anúncio. Ela é **calculada sozinha** ("Qtd. (auto)") pelo "como a escola pede" e pela embalagem do anúncio: a escola pede `4` lápis e o anúncio é kit com 12 → comprar 1 (sobram 8); anúncio unitário → comprar 4; `500 folhas` com pacote de 100 → comprar 5; `1 kg` com pote de 500 g → comprar 2; `2 caixas` → comprar 2. Medidas do nome do item ("cola 90 g", "caderno 96 folhas") descrevem cada unidade, não o total. Sem número no pedido, ou quando o anúncio não diz a medida, vale a quantidade digitada. Digitar uma quantidade a deixa fixa; se ela for diferente da calculada, o painel avisa e **Usar N** volta ao automático. Na página dos pais, a opção mostra o que vem e o que sobra ("vem c/ 12 un. · sobram 8 un.").
   - Prefira a **página de catálogo** (`/p/MLB…`): ela é a mesma para todos os vendedores do produto e o Mercado Livre mostra nela a melhor oferta do momento. Assim o preço conferido é sempre o do **mesmo produto** em promoção, e o link continua valendo quando o vendedor mais barato muda. Anúncio avulso (sem `/p/`) aparece como "Anúncio avulso": só aquele anúncio é acompanhado.
   - **Equivalentes no Mercado Livre**: ao salvar um produto, a extensão procura o **mesmo produto** em outras ofertas e marcas (3 páginas: o item pela relevância, o item do mais barato para o mais caro e o produto escolhido). Cada anúncio é conferido contra o item: mesma medida (folhas, g, ml, cores, cm, nº), mesma cor, unidade e não kit (kit só quando a escola pede várias unidades e ele não sobra mais do que o pedido), mesma variação (espiral x brochura, líquida x bastão...), não acessório ("capa para caderno"), sem termos de baixa confiabilidade, nota ≥ 4 e ≥ 10 vendidos. Na dúvida, fica de fora; o painel mostra quantos foram recusados e por quê.
   - As sugestões aparecem embaixo do item, por opção vazia: **Econômica** (a mais barata, abaixo das que você já tem), **Premium** (loja oficial, nota ≥ 4,6 ou muito vendido) e **Equilibrada** (melhor nota pelo preço). A comparação é pelo **custo de cumprir o pedido** (preço no cartão × quantas vezes comprar): para 4 lápis, um kit com 4 a R$ 5,20 ganha de 4 unidades a R$ 1,60 (R$ 6,40); a sugestão mostra "Comprar 4: R$ 6,40" quando precisa de mais de uma. Com as 3 preenchidas, aparece **Mais barato que as opções atuais** quando houver um ao menos 3% mais barato. **Usar** preenche a opção e gera o link de afiliado; **Descartar** some com o anúncio nas próximas buscas. Nada entra sozinho. **Buscar de novo** refaz a busca.
   - **Piloto automático** (cartão no topo de Listas escolares, ligado por padrão): uma vez por dia, a partir do primeiro horário de conferência, a extensão busca **cada item diferente uma vez só** (itens iguais com "Editar junto" em várias séries são um pedido: 419 itens do CPCM viram cerca de 150 buscas, uma a cada 1 a 2 minutos, intercaladas com as outras buscas). O servidor põe as buscas do dia na fila sozinho (a cada 5 min e ao abrir o cartão), e a extensão dá a vez a elas pelo menos a cada 2 min, mesmo com links, ofertas copiadas e campanhas em andamento. Com buscas na fila e nada pego pela extensão há 10 min, o cartão avisa (Chrome fechado, extensão antiga ou deslogada). **No coletivo, só entra o que é exatamente o pedido:** o anúncio precisa ter todas as palavras do item e dizer a medida, a cor e a variação pedidas ("Caderno espiral 96 folhas azul" não aceita um caderno que não diga 96 folhas ou azul). O que está entre parênteses com várias escolhas ("bolinha, listrado ou xadrez") e as escolhas com "ou" valem uma delas; observação entre parênteses ("só para menino", "conforme a turma") não é exigida. Automática antiga que não é exata só sai quando a busca acha uma exata no lugar (o item não fica vazio). **Opções fixadas não mudam:** as que já existiam antes do piloto e as que você escolheu ficam como estão; use "Deixar tudo no automático" para o piloto poder trocá-las. O individual continua aceitando parecidos. **Dividir entre computadores:** nas Opções da extensão, "O que este Chrome faz sozinho" tem quatro tarefas (links e preço antes do envio, copiar ofertas, buscas, listas escolares). Deixe "Listas escolares" marcado só no computador que vai cuidar delas; um Chrome só com as listas busca a cada volta (30 s), sem esperar a vez. O que você pede pelo painel roda em qualquer um. Os anúncios que cumprem o pedido (mesma conferência das sugestões) são ordenados pelo **custo de cumprir o pedido** de cada série, e as **3 de menor custo entram sozinhas** nas opções 1 a 3, sem clique. O preço vem da própria página de busca: produto das listas que aparece na busca fica conferido sem abrir a página dele. Uma opção automática só é trocada por outra **ao menos 3% mais barata** (o preço oscila; assim a lista não muda toda hora). Opção que você escolhe, troca ou fixa fica **Fixada por você** e o automático não mexe nela nem a repete. Em cada opção: **Fixar** / **Deixar no automático** e **Não usar este** (o anúncio e o mesmo produto de catálogo saem do item e dos iguais, não voltam pelo automático e uma busca nova preenche a vaga). O cartão mostra o andamento do dia, **Buscar tudo agora**, **Deixar tudo no automático** (as opções 1 a 3 escolhidas por você; as que já existiam antes do piloto ficam fixadas) e **Gerar links que faltam**: só a opção que a página dos pais já traz escolhida (a mais barata) de cada item precisa do link de afiliado. **Últimas buscas** mostra as 8 mais recentes: o que foi digitado no site, quantos anúncios a extensão leu, quantos são iguais ao pedido e quantas opções mudaram (página vazia = o site pediu verificação naquele Chrome). A busca no site usa só o nome do item, sem o que está entre parênteses e só com a primeira escolha ("Tinta guache 250 ml amarelo pêssego, amarelo limão ou amarelo ouro (conforme a turma)" busca "Tinta guache 250 ml amarelo pêssego"): com o nome inteiro, o Mercado Livre não achava nada. Embaixo, **Precisa de você** lista só as exceções: item sem nenhuma opção com preço (com o motivo da busca e as séries que usam) e opção fixada que acabou no Mercado Livre. Desligado, a busca volta a só sugerir (com o clique em "Usar").
4. **Conferência automática**: com o Chrome aberto, a extensão relê um produto por vez (no máximo um a cada 2 min, quando não há envio nem busca) sempre que o preço tiver mais de 12 h (ajustável por lista). Só lê a página e confere se o meli.la ainda abre o produto; não gera link. **Atualizar todos os preços** faz a leitura de todos na hora.
   - **Horários da conferência:** em Listas escolares > **Conferência automática dos preços**, defina os horários (padrão **6h, 11h e 16h**, de Brasília). Em cada horário começa uma rodada: a extensão relê preço, Pix, Mercado Pago, cupom e estoque de todos os produtos das listas, um a cada 30 s (cerca de 4 h para 500 produtos), sempre do mais antigo para o mais novo. Produto já lido depois do início da rodada (por exemplo, na conferência antes de um envio) não é lido de novo. O Chrome com a extensão precisa estar aberto. Campo vazio = volta ao intervalo em horas de cada lista.
   - **Nada sai da lista sozinho.** Se a leitura falha, o último preço continua e a próxima tentativa espera 2 h. Se o Mercado Livre diz que acabou ou pausou, a opção fica marcada "Indisponível no ML", sai da página dos pais até voltar (o item continua) e o Autopost busca um substituto.
   - **Pix e Mercado Pago:** o ML destaca o preço no Pix ("R$ 4.435 no Pix, ou R$ 4.580 em 10x sem juros"). O Autopost guarda os dois: a página dos pais soma o **preço no cartão** e mostra o desconto em verde ("R$ 4.435 no Pix"), para o carrinho nunca ficar mais caro que a página. Condições vistas perto do preço (Pix, Mercado Pago, cupom, Meli+) aparecem no painel. Na página dos pais (em toda lista com preço; quando nenhum item está na promoção naquele momento, a explicação é geral, com um exemplo ilustrativo), a pergunta **"Você tem conta no Mercado Pago?"** vem antes de tudo: a lista e o total só aparecem depois da resposta. A pergunta explica o desconto com até dois exemplos da própria lista (foto do produto, preço com e sem conta e a economia), mostra quanto a lista pode ficar mais barata, como o preço aparece no Mercado Livre e responde "O que é", "Como uso" e "E se eu não tiver conta". Depois da resposta, uma faixa no topo mostra a escolha com "Trocar resposta": quem tem vê o preço do Mercado Pago; quem não tem vê o preço no Pix (promoção no Pix vale para todos) ou o normal, e um convite **"Quero ajuda pelo WhatsApp"** que abre o WhatsApp da pessoa com uma mensagem pronta para o seu número (configure em Listas escolares > **Ajuda com o Mercado Pago**: número com DDD e mensagem, com `{escola}` e `{serie}`; sem número, o convite não aparece). A resposta fica guardada no navegador e dá para trocar a qualquer momento. O mesmo vale para o desconto "com saldo no Mercado Pago" ("R$ 26,51 com saldo no Mercado Pago, ou R$ 33,14 em outros meios"): as buscas e as Ofertas do dia guardam os dois preços e a oferta sai com a condição ("com saldo no Mercado Pago"), nunca como preço para todos. Na mensagem, a condição explica o preço de quem não tem saldo: "Por R$ 26,51 com saldo no Mercado Pago (sem saldo: R$ 33,14)". Nos resultados da busca da campanha e nas sugestões das listas, um aviso amarelo diz "Promoção só com saldo no Mercado Pago" com o preço sem saldo.
   - **Cupom do anúncio:** quando o produto tem cupom no ML ("10% OFF com cupom", "R$ 3.199 com cupom", "Compre R$150 e ganhe R$10 OFF"), a conferência automática guarda o texto. No painel ele aparece em verde na opção e em Produtos das listas; na página dos pais aparece abaixo do produto ("🎟️ … · ative o cupom no anúncio antes de comprar"), com 🎟️ no botão da opção e um aviso no resumo. O total não desconta o cupom, porque cada pessoa precisa ativar no ML. Nas mensagens, entra pelas variáveis `{cupom}` e `{condicoes}`.
   - **Produtos das listas** (botão no topo de Listas escolares): cada produto aparece uma vez, mesmo usado em várias listas, com os preços (Pix, cartão, Mercado Pago), a última leitura e onde é usado. **Atualizar todos os preços** (ou só os desatualizados, com mais de 3 h) atualiza todas as listas de uma vez; **Trocar em todas as listas** troca um produto por outro em todas as opções que o usam. Ao preencher uma opção, **Usar de outra lista** reaproveita um produto já cadastrado, e um link diferente do mesmo produto de catálogo (`/p/MLB…`) também reaproveita o cadastro: uma leitura vale para todas as listas.
5. **Link de afiliado**: ao salvar um link ou usar uma sugestão, o painel lê o produto e já gera o meli.la (um clique seu). Opções sem link ou com link que não abriu na última conferência aparecem no aviso da lista; **Gerar links que faltam** gera todos em lote. Na página dos pais, opção sem link (ou com link quebrado) usa o link comum, sem comissão, para nunca levar a uma página com erro.
6. **Baixar página de orçamento**: um arquivo `.html` único (sem dependências) para publicar no seu site ou landing. Os pais escolhem a opção de cada item num **carrossel** de cartões (foto, nome da opção, preço e anúncio; deslizar mostra as outras). **Cada item já vem com a opção de menor custo para cumprir o pedido, e o total já soma a lista inteira.** A troca feita pela pessoa fica guardada no navegador pelo código do produto no ML (se o produto sair da lista, volta para a mais barata); **Tirar do total** deixa o item compacto ("N opções · a partir de R$ X" e **Escolher opção**). O item escolhido mostra a opção, a quantidade, **Comprar**, **Trocar opção** e **Tirar do total**. Itens ainda sem preço ficam num bloco recolhido no fim ("Ainda sem preço (N)"). Opção com preço R$ 0,00 (leitura errada) fica fora da página e do total, e o painel avisa "N opção(ões) sem preço" com o botão **Ler de novo**, ajustam a quantidade, marcam o que já têm ("Já tenho"), veem o total e abrem cada item no Mercado Livre (o ML não deixa encher o carrinho de uma vez; cada item tem o botão "Pus no carrinho"). A página mostra o horário da conferência mais antiga e o aviso #publi do seu perfil. Gere de novo depois de atualizar os preços.

7. **Página online para os pais** (cartão "Página online para os pais" na lista): ligue **Publicada**, adicione as **turmas** da série (ex.: A, B, C; clique no nome para renomear e no ícone para excluir uma repetida) e um **contato** para os pais. **Editar lista** (no topo) muda escola, série e ano, ou exclui a lista. O link para mandar no grupo é `APP_PUBLIC_URL/escolas/<escola>` (ex.: `/escolas/colegio-cpcm`), um por escola.
   - O responsável informa **só o nome do aluno e a turma**, marca a autorização e vai direto para a lista da série, com os preços da última conferência (a página é montada na hora, não precisa baixar nem subir arquivo).
   - O navegador guarda um cookie (só um token, por 1 ano): quem já se identificou entra direto. "trocar aluno" volta ao formulário (irmãos em outra série).
   - Cada identificação fica em **Listas escolares › Responsáveis**: aluno, turma, escola, número de acessos (um por meia hora), primeiro e último acesso. Dá para filtrar, exportar CSV e excluir (pedido de exclusão do responsável). Nada de telefone ou e-mail é coletado.
   - Até 20 identificações por IP a cada 15 min (contra robôs).
   - **Online de verdade:** as páginas são servidas pela API (porta 8000), em `/escolas/...`, sem login. Para os pais abrirem de fora, a API precisa estar acessível na internet (servidor/VPS ou um túnel, como o Cloudflare Tunnel) e o `.env` precisa de `APP_PUBLIC_URL` com o endereço público (vale também para as fotos). Exponha só o caminho `/escolas/` se puder; o painel e a `/api` continuam protegidos por login, mas não precisam ficar abertos.
   - Dados de criança: o nome do aluno é dado pessoal de menor (LGPD, art. 14). O formulário pede a autorização do responsável e mostra o contato para exclusão; confira o texto com a escola antes de divulgar.

Produto de lista escolar não vira publicação automática; para ofertá-lo no grupo, use Campanhas ou a Fila como qualquer produto.

## Forma de envio: prévia do link ou foto + texto

Cada campanha escolhe, em **Regras de automação > Forma de envio**:

- **Texto com prévia do link:** envia só o texto; o WhatsApp monta o cartão com foto e título do link.
- **Foto + texto:** envia a foto do produto com a mensagem como legenda. A foto vem na maior qualidade que o Mercado Livre oferece, tem as bordas brancas cortadas e é padronizada em 1080 x 1080, então todas ficam do mesmo tamanho. Ela leva o selo **#publi** no canto superior esquerdo, o selo de desconto ("-30% OFF") no canto superior direito quando o produto tem preço anterior, e a faixa no rodapé com o nome do grupo e o Instagram (marca d'água).

**Padrão do perfil e personalização.** Em **Meu perfil > Mensagem e foto** ficam o modelo da mensagem, a identificação de publicidade, a marca d'água, o selo de desconto e a forma de envio das ofertas avulsas. Cada campanha usa esse padrão, a menos que você desligue **Usar o padrão do perfil** em **Envio > Mensagem e foto** e defina a mensagem e a marca d'água só daquela campanha (elas começam com o que está no perfil).

**#publi.** O programa de afiliados pede que o afiliado se identifique. A identificação (padrão "#publi"; pode ser, por exemplo, "#publi | link de afiliado", mas precisa ter #publi) vai na primeira linha de toda mensagem e no selo da foto. Ela não fica guardada no texto da publicação: é acrescentada no envio, então editar a mensagem à mão não a remove, e campanha nenhuma consegue tirá-la. A prévia da Fila mostra o texto exatamente como sai.

As **ofertas avulsas** (fora de campanha: aprovadas em Achados, criadas na Fila ou geradas pelos Produtos) usam a forma de envio e a marca d'água do perfil. Para trocar só uma publicação, use **Editar** na Fila e escolha a forma de envio (Padrão, Texto com prévia do link ou Foto + texto).

Para conferir antes, use **Ensaiar no WhatsApp** na **Fila**: a extensão abre o grupo, cola a mensagem (ou a foto com legenda), confere e apaga, sem enviar nada.

## Envio automático: janela coberta

O Chrome "congela" páginas que não estão visíveis. Quando a janela do WhatsApp fica minimizada, coberta por outro programa ou com a tela bloqueada, o WhatsApp não processa o texto colado nem monta a prévia. A extensão traz a janela para a frente antes de cada envio, mas o Windows às vezes não deixa.

Para o Chrome tratar a janela como visível mesmo coberta, abra o Chrome por um atalho com `--disable-backgrounding-occluded-windows` no fim do campo **Destino** (Propriedades do atalho). Deixe a tela sem bloquear enquanto houver campanha rodando.

## Grupos

Cada grupo pode ser **renomeado** (abra o grupo, troque o nome e clique em "Renomear": publicações, inclusive o histórico, buscas automáticas, conjuntos e campanhas em aberto passam a usar o nome novo) e **removido** (lixeira no cartão ou "Remover grupo"; se ainda houver publicações para sair, o aviso diz quantas e elas são canceladas; o grupo sai dos conjuntos e das campanhas em aberto e não volta à lista pelo histórico).

Em **Grupos e nichos**, cadastre os grupos pelo nome exato do WhatsApp e **ligue a cada grupo os nichos que ele recebe** (ex.: "Achados da Casa" com Cozinha, Banho, Decoração e Organização). O cartão do grupo mostra os nichos e o botão **Buscar ofertas**, que roda todos os nichos dele de uma vez e abre as Ofertas do dia do grupo; na campanha, marcar o grupo já marca os nichos. Abrindo o grupo: nichos, horário, limite por dia e prazo para repostar; em "Nome e categorias", renomear e as categorias oficiais usadas na distribuição "Por categoria". Grupos inativos não aparecem nas campanhas.

**Conjuntos de grupos:** selecione grupos na lista e use "Salvar como conjunto" (ex.: "Floripa"). Na campanha, um clique no conjunto adiciona todos os grupos dele. Cada perfil tem os próprios conjuntos.

## Ações em massa

Todas as listas têm caixa de seleção, "Selecionar todos" e uma barra de ações que aparece no rodapé enquanto há itens marcados. Com a página inteira marcada, um aviso oferece "Selecionar todos os N" para agir sobre o filtro inteiro (todas as páginas).

| Tela | Ações em massa |
| --- | --- |
| Produtos | Adicionar a uma campanha, alterar categoria, tags, excluir |
| Fila | Aprovar ou liberar para reenviar, remover da fila e, nas abas Falhas e Canceladas, excluir de vez. Enviadas não são excluídas: contam para o prazo de repostagem |
| Achados | Aprovar e descartar (Para aprovar), descartar (Fora dos filtros), restaurar (Descartados) |
| Buscas | Ativar, pausar, excluir |
| Campanhas | Pausar, retomar, cancelar e excluir (cada uma só onde a campanha permite) |
| Grupos | Salvar como conjunto, ativar, desativar, remover do cadastro |
| Grupos e nichos (aba Nichos) | Excluir nichos |
| Busca da campanha | Excluir buscas do histórico (os produtos já adicionados ficam) |
| Meu perfil > Automação | Limpar o histórico do processamento |

Toda exclusão pede confirmação dizendo o que acontece.

## Modelo da mensagem

Em **Meu perfil > Mensagem e foto** (ou na campanha, se ela personalizar), edite o texto da oferta com variáveis e veja a prévia ao vivo, já com o #publi no topo. Há modelos prontos: Padrão (nome em negrito, "De" riscado, preço em destaque e o aviso "Preço e estoque podem mudar a qualquer momento"), Direto ao ponto, Desconto em destaque e Com a loja. Variáveis de linha (a linha some se faltar o dado): `{titulo}`, `{preco_de}`, `{preco_por}`, `{link}`, `{loja}`, `{categoria}`, `{chamada}` (muda com o desconto: "OFERTA IMPERDÍVEL" com 40% ou mais, "SUPER OFERTA" de 15% a 39%, "OFERTA" no resto), `{condicoes}` (uma linha por condição que vale para o produto: Pix com o preço no cartão, conta no Mercado Pago com o preço sem ela, cupom), `{cupom}` (o cupom do anúncio como o Mercado Livre mostra, por exemplo "10% OFF com cupom" ou "R$ 3.199 com cupom"; lido pela extensão na página do produto, inclusive na conferência antes do envio). Variáveis opcionais (somem sem apagar a linha): `{condicao}` (" no Pix"), `{desconto}` (" (44% OFF)"), `{desconto_pct}` ("44"). **Restaurar modelo padrão** volta ao texto original.

## Testes

```sh
docker compose exec api pytest -q          # backend (74 testes)
pip install playwright pytest && playwright install chromium
pytest tests_e2e                            # extensão: leitura de preço, busca, link de afiliado e envio, com páginas simuladas
```

## API

REST em `/api`: `products` (inclui `/from-browser` e `/{id}/browser-data`), `publications` (inclui `/queue`, `/summary`, `/bulk/approve`, `/{id}/claim`, `/{id}/sent`, `/{id}/failed`), `automations/settings`, `searches` (inclui `/due`, `/{id}/run`, `/{id}/results`), `listings` (inclui `/approve`, `/accept-all`, `/discard`), `group-schedules`, `ml-categories` (inclui `/children`, `/search`, `/favorites`, `/sync`, `/import`), `niches`, `campaigns` (inclui `/options`, `/preview`, `/{id}/confirm`, `/pause`, `/resume`, `/cancel`, `/duplicate`, `/{id}/searches/{sid}/best`, `/{id}/searches/remove`), `publications/bulk/delete`, `listings/restore`, `DELETE automations/logs`, `automations/template-preview`, `automations/logs`, `auth/login`, `auth/password`, `telegram` (inclui `/account`, `/account/code`, `/account/confirm`, `/dialogs`, `/sources`, `/sources/{id}/check`, `/items`, `/items/retry`, `/items/ignore`, `/due`, `/items/{id}/capture`, `/items/{id}/failed`, `/whatsapp/due`, `/sources/{id}/messages`). Listas aceitam `limit` e `offset` e devolvem o total no cabeçalho `X-Total-Count`.

Após 5 senhas erradas em 15 minutos para o mesmo e-mail e IP, o login fica bloqueado temporariamente. Tokens de usuários desativados deixam de valer na hora.
