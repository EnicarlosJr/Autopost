# Autopost: contexto do projeto

> Contexto de trabalho para quem mexe no código (pessoas e Claude).
> **Pasta oficial:** `C:\Projetos\Autopost` (git, remoto `github.com/EnicarlosJr/Autopost`).
> **Branches:** `develop` = atualizações e testes no computador (local); `main` = produção (o servidor roda `sh deploy/deploy.sh`). Trabalhe na `develop` e leve para a `main` por pull request. Guia: `DEPLOY.md`.
> A cópia em `OneDrive\Documentos\Autopost` é antiga (sem git, parada em 13/11) e não deve ser editada.
> Manual de uso: `README.md`. Plano de mudanças: `Roteiro de regularização do Autopost.pdf` (23/11/2026, Matheus Assis), hoje só na pasta do OneDrive.
> Atualizado em 23/11/2026, a partir do commit `21ceb07` (mais a melhoria da busca: parecidos e melhores).

## O que é

Sistema local de **ofertas de afiliado do Mercado Livre** para **grupos de WhatsApp**. Ele busca produtos, classifica na categoria oficial do ML, filtra e pontua, monta a mensagem a partir de um modelo, agenda por grupo e por campanha e envia pela aba do WhatsApp Web do próprio usuário, por meio de uma extensão do Chrome. Tudo roda no computador do usuário via Docker. Interface, textos, comentários e mensagens de erro são em **português do Brasil**.

Canais do usuário citados no roteiro: grupo(s) de WhatsApp, Instagram `@base92.achados` e uma landing page.

## Arquitetura

| Peça | Stack | Endereço / onde |
| --- | --- | --- |
| Painel | React 18 + TS + Vite + MUI 6 + Recharts, servido por nginx | `localhost:5173` (container `frontend`) |
| API | FastAPI + SQLAlchemy 2 + Alembic + Pydantic 2, JWT (PyJWT) + argon2, Pillow | `localhost:8000`, rotas em `/api`, docs em `/docs` |
| Worker / Beat | Celery 5 + Redis | containers `worker` e `scheduler` |
| Banco | PostgreSQL 16 | container `db`, volume `postgres_data` |
| Extensão | Chrome MV3, JS puro em módulos | pasta `extension/`, carregada sem compactação |

**Princípio central:** o servidor não envia nada ao WhatsApp e quase não lê o Mercado Livre, porque a loja bloqueia o servidor e **não libera busca pela API**. Quem age no navegador é sempre a extensão: ela pergunta à API o que fazer, executa na aba do usuário e devolve o resultado.

Tarefas do Beat (`workers/celery_app.py`, fuso `America/Sao_Paulo`): `publications.release_due` (a cada 30 s), `school.autopilot_queue` (a cada 5 min), `maintenance.recover_stuck` (a cada 120 s), `maintenance.cleanup_logs` (diária, 04:17) e `catalog.refresh` (segunda, 05:23, baixa a árvore de categorias do ML).

## Mapa do código

```
backend/app/
  main.py                 app FastAPI, CORS (painel + chrome-extension://), seed do admin e da "Regra principal"
  auth/                   login (bloqueio após 5 erros em 15 min), troca de senha
  core/                   deps (require_user), security (JWT/argon2), ratelimit
  models/                 Product, Publication, AutomationRule/Log, Search, Listing, PricePoint, GroupSchedule,
                          Campaign, CampaignSearch, CampaignSearchResult, CampaignProduct, GroupSet,
                          MlCategory, FavoriteCategory, Niche, NicheCategory, User
  catalog/                categorias oficiais do ML (~12 mil, árvore em api.mercadolibre.com/sites/MLB/categories/all),
                          favoritas e nichos por usuário
  products/               extractor (lojas que permitem servidor), image_fetch, images (rotas), media,
                          social_image.py (foto 1080x1080, corte de bordas, faixa de marca d'água), service, urls
  publications/           messages.py (modelo e variáveis), service.py, router.py (fila, claim/sent/failed)
  searches/               buscas salvas, achados (listings), agenda de grupos
  searches/ranking.py     puro, sem banco: nota da oferta (offer_score), agrupamento de parecidos
                          (same_product, group_offers) e escolha dos melhores com variedade (pick_best)
  campaigns/              service.py (filtros, distribuição, ritmo, plano), search_service.py (busca dentro
                          da campanha: extensão busca no site, classifica com domain_discovery, servidor filtra)
  automations/router.py   configurações, forma de envio avulsa, prévia do modelo, logs
  school_lists/           listas escolares: matching.py (puro: equivalentes do item, medida/cor/kit/variação, custo para cumprir o pedido), quantity.py (puro: quanto comprar),
                          escolha por opção e "mais barato"), router.py (lista, itens, 3 opções por item, fila de conferência
                          /refresh/next, busca de equivalentes /items/{id}/search e /api/school-searches/due|results,
                          sugestões use/dismiss, página page.html, /api/school-visitors), public.py (páginas sem login
                          /escolas/<escola>[/<série>]: identificação por nome do aluno + turma, cookie com token)
                          e service.py (puro: catálogo, totais, render_page, render_landing, slugs)
  telegram/               canais do Telegram copiados para o WhatsApp: parsing.py (puro: página t.me/s, links, endereço
                          limpo do produto do ML sem afiliado de ninguém, palavras proibidas), client.py (Telethon, conta do
                          usuário só para ler privados; TELEGRAM_API_ID/HASH no .env), service.py (leitura a cada 2 min,
                          resolve_link, ritmo plan_time, queue_item com o modelo do perfil), router.py (/api/telegram/...)
  landing/                páginas dos grupos: service.py (puro: .zip do site, Pixel no <head>, rastreio do clique antes do </body>,
                          evento da API de Conversões, Range do vídeo), public.py (/grupo/<slug>/, /entrar, arquivos; envio à Meta
                          em BackgroundTasks), router.py (/api/landing-pages: CRUD, files, stats, test-meta)
  workers/                celery_app.py, tasks.py (telegram.poll a cada 60 s)
backend/migrations/versions/   0001 → 0019 (0011 catálogo, 0012–0013 busca e regras da campanha,
                               0014 público do nicho, 0015 confiabilidade, 0016–0017 forma de envio,
                               0018 produto de catálogo do anúncio, 0019 padrão do perfil: #publi, selo de desconto,
                               campanha personalizada, 0020 listas escolares,
                               0021 página pública e responsáveis, 0022 busca de equivalentes, preço no cartão
                               e condições (regular_price, price_conditions), conferência do link (affiliate_ok),
                               0023 listings.regular_price ("ou R$ X em outros meios" nas buscas e ofertas),
                               0024 automation_rules.mp_help_whatsapp/mp_help_message (convite "Quero ajuda pelo WhatsApp"),
                               0025 radar: campaign_searches.owner_id/radar_date (campaign_id opcional) e radar_settings,
                               0026 products.coupon: cupom do anúncio lido por reader.js, variável {cupom},
                               0027 automation_rules.school_refresh_times: horários das rodadas de conferência das listas,
                               0028 school_list_options.qty_auto: quantidade a comprar calculada pelo pedido da escola,
                               0029 group_schedules.niche_ids: nichos de cada grupo,
                               0030 school_list_items.linked: itens iguais editados juntos,
                               0031 telegram_accounts/telegram_sources/telegram_items: canais do Telegram copiados,
                               0032 telegram_sources.last_result: resumo da última leitura,
                               0033 telegram_sources.mode: "instant" (na hora) | "daily" (como campanha),
                               0034 landing_pages/landing_files/landing_events: páginas dos grupos com Pixel e API de Conversões,
                               0035 school_list_options.auto e automation_rules.school_autopilot: piloto automático das listas,
                               0036 telegram_sources.read_log: últimas 20 leituras de cada canal,
                               0037 listings.seen_days/seen_on: memória do acervo para novidade x cansaço)
backend/tests/                 pytest (README diz 74 testes); fixture HTML do ML
extension/
  background.js   service worker: recebe pedidos do painel, roda a fila automática e as buscas
  bridge.js       ponte painel (localhost:5173) ↔ extensão
  capture.js      abre a página do produto em aba de fundo e roda reader.js; também gera o meli.la
                  clicando em "Compartilhar" da barra de afiliados (com novas tentativas)
  reader.js       lê nome, imagem, preços e condição ("no Pix") da página do produto
  searcher.js / search_reader.js   buscas no site do ML (patrocinados de fora, selos loja oficial/Full)
  telegram.js     ofertas copiadas: GET /telegram/due, abre o link (capture, sem gerar link) e devolve a leitura
                  (/telegram/items/{id}/capture); runDueWhatsAppRead lê os grupos do WhatsApp de origem; roda antes das buscas
  schoollists.js  reconfere o preço dos produtos das listas escolares (uma leitura a cada 30 s nas rodadas de
                  `automation_rules.school_refresh_times`, padrão 6h/11h/16h de Brasília; `service.last_round`; sem gerar link)
                  e confere se o meli.la abre o produto; a busca de equivalentes fica em searcher.js (runDueSchoolSearch)
  catalog.js      baixa o catálogo de categorias pelo Chrome quando o servidor é bloqueado
  publisher.js    envio: reserva (claim), confere preço se velho, ensureAffiliateLink, envia, registra
  whatsapp.js     todos os seletores do WhatsApp Web ficam em sendInWhatsApp: é o único lugar a ajustar.
                  Texto colado como Ctrl+V; foto colada como arquivo com legenda; dryRun = "Ensaiar"
  config.js       MIN_INTERVAL_SECONDS = 20 (trava entre quaisquer mensagens), sendIntervalSeconds = 60
frontend/src/
  pages/          Dashboard, Radar (Ofertas do dia, por grupo), Products, Queue (Falhas é aba), Searches + Listings
                  ("Buscas automáticas", abas `SearchTabs`), Campaigns, CampaignEditor (5 etapas: Grupos, Buscar
                  produtos, Produtos escolhidos, Envio, Revisão), Groups ("Grupos e nichos": abas Grupos e Nichos,
                  esta reaproveita ProfilePage mode="niches"), Profile (Mensagem e foto, Automação = SettingsPage
                  embedded, Categorias do ML), Login; rotas em NewApp.tsx (/settings vira /profile?tab=automation)
  components/     CampaignSearchPanel, CategoryTree, WhatsAppPreview, Ui,
                  Bulk (useSelection, SelectAll, SelectMatching, BulkBar, useConfirm, fetchAllIds, inBatches, eachItem),
                  Fields (GroupPicker, ProductPicker, SendModeFields: forma de envio + marca d'água + prévia da foto)
  services/       api.ts (axios), sender.ts (conversa com a extensão)
  labels.ts, campaignLabels.ts   rótulos em PT-BR dos status
tests_e2e/        Playwright com páginas simuladas do ML e do WhatsApp (7 testes)
```

## Conceitos e estados

- **Categoria oficial** (ID do ML), **tag pessoal** e **nicho** são coisas diferentes: uma tag nunca é tratada como categoria. Nichos, favoritas, campanhas e conjuntos de grupos pertencem ao usuário que os criou.
- **Nicho:** categorias oficiais (com ou sem subcategorias), tags, palavras incluídas e excluídas, público (todos/masculino/feminino). Aplicar um nicho na campanha **copia** os dados; editar na campanha não altera o nicho.
- **Confiabilidade da busca:** Básica (padrão: ≥ 50 vendidos, nota ≥ 4, sem "banhado", "réplica", "1ª linha") ou Alta (≥ 500 vendidos, nota ≥ 4,5, só loja oficial ou Full).
- **Nota da oferta (0–100, `ranking.offer_score`):** desconto até 40 (metade se o preço ficou parado ≥ 3 dias, variação < 5%), nota ponderada pelas vendas até 20 (referência 4,3 com peso 30), vendas até 15, menor preço em 30 dias 10, loja oficial 7, Full 5, frete grátis 3.
- **Parecidos (`ranking.same_product`):** mesmo produto de catálogo (`listings.catalog_product_id`, lido de `/p/MLB…`) ou títulos semelhantes (Jaccard ≥ 0,55, ou 80% do menor contido) na mesma categoria e com preço até 1,8x. Nunca junta medidas diferentes ("480gb" x "1tb"), modelos sem número em comum nem públicos diferentes. Representante do grupo: maior nota + bônus de até 8 para o mais barato.
- **Área de ofertas (`filters.source = "offers"`):** `searches.service.OFFER_KINDS` mapeia as seções (`all`, `lightning` = `promotion_type=lightning`, `deal_of_the_day`, `unbeatable` = `container_id=MLB1298579-1`, `outlet` = `container_id=MLB916440-2`; conferido no site em 26/11/2026) e `offer_urls(kinds, categorias, páginas, início)` monta seção x categoria (`category=MLB…`, aceita subcategoria) x páginas, no máximo `OFFERS_MAX_URLS` = 12. Filtros da busca: `offer_kinds`, `offers_pages`, `offers_rotate` (o servidor grava `offers_start` com `next_offers_start`: muda a cada busca de ofertas do dono nas últimas 24 h), `offers_by_category`, `offers_match_keywords` (falso na busca por nicho com categorias) e `skip_used_days` (`recently_used`: produto na fila ou enviado no período vira "já anunciado"; vale para qualquer fonte). Busca automática aceita as linhas `ofertas do dia`, `ofertas relâmpago`, `preços imbatíveis`, `outlet` ou um link do ML (`pages_for`; outro site nunca é aberto). `search_reader.js` lê os cartões também de JSON comum (`__PRELOADED_STATE__`) e do formato antigo `promotion-item`.
- **Nichos por grupo:** `group_schedules.niche_ids` (PUT sem o campo mantém os atuais; `searches.service.group_niche_ids`). `POST /api/radar/run {group}` roda só os nichos do grupo (422 sem nichos), `GET /api/radar/offers?group=` filtra pelos nichos dele; `/campaigns/options` devolve `niche_ids` de cada grupo e o assistente marca/desmarca os nichos ao marcar o grupo (`CampaignEditor.setGroups`).
- **Grupos:** `POST /group-schedules/{nome}/rename` leva publicações (inclusive enviadas), buscas, conjuntos e campanhas em aberto para o nome novo; `DELETE` com publicações ativas responde 409 e só remove com `cancel_pending=true` (cancela). A lista de grupos não usa mais o histórico de enviadas, só cadastro, buscas e publicações ativas.
- **Preço condicionado ao pagamento:** `price` é o preço em destaque e `price_note` a condição ("no Pix", "com saldo no Mercado Pago"); `regular_price` é o de "outros meios"/cartão. `search_reader.js` (`paymentNote`, `regularFrom`) e `reader.js` leem os dois. Cupons de afiliado: a Central (`/afiliados/hub`) gera códigos com prefixo do afiliado; ainda não integrado (falta o HTML da seção de cupons).
- **Radar diário (`app/radar/`):** `radar_settings` por dono (ligado, hora, nichos, fontes, confiabilidade, `last_run_date`). `ensure_today` roda dentro de `GET /campaign-searches/due`: no horário, cria uma busca por nicho e fonte (`campaigns.router.niche_searches`, a mesma da busca por nichos) com `campaign_id` vazio, `owner_id` e `radar_date`; a fila (`search_service.next_due`) é por `owner_id`. `GET /api/radar/offers` junta os resultados nos filtros do dia, agrupa parecidos e aplica o **termômetro** (`radar/thermometer.measure`, puro: menor/média/maior em 30 dias do `price_history`, veredito lowest | below_avg | normal | fake_discount | short_history, `fake_from` para "De" 15% acima do maior visto, quedas desde ontem e na semana, novidade; `rank` = nota + veredito + queda + novidade). Tela `RadarPage.tsx` (/radar, "Ofertas do dia").
- **Busca por nicho (`POST /campaigns/{id}/searches/by-niches`):** uma busca por nicho, com categorias, palavras, exclusões e público do nicho; os filtros enviados valem para todas, menos o público. Mais de 10 palavras vira mais de uma busca (`MAX_TERMS`).
- **Novidade x cansaço (`ranking.freshness`, migração 0037):** `listings.seen_days`/`seen_on` contam em quantos dias o anúncio apareceu (`upsert_listing`, um por dia). Ajuste da nota: +8 no 1º dia, −1,5 por dia a partir do 4º (teto −12), −25 a −12,5 se postado ou na fila nos últimos 14 dias (`search_service.posted_ages`). Entra em `campaigns.router._grouping` (ordem e Melhores N; resultados trazem `seen_days`, `posted_days_ago`, `freshness`, `fresh_points`) e no radar (só a parte negativa, porque o termômetro já dá +6 ao inédito). **Frentes de busca (`searches.service.front_pages`, `SEARCH_FRONTS`):** busca por palavra da campanha e do radar gira entre página 1, `_Desde_49` (pág. 2), `_OrderId_PRICE_ASC` e `_Desde_97` (pág. 3) pelo id da busca + posição do termo; `filters.rotate_fronts = false` volta à página 1; ofertas e links não giram. Endereços não conferidos no site real (o contêiner é bloqueado).
- **Melhores N (`ranking.pick_best`, `POST /campaigns/{id}/searches/{sid}/best`):** um por grupo, sem grupos já na campanha; limita por categoria (~40% de N quando há várias) e por loja (2), com penalidade para títulos parecidos com os já escolhidos; se os limites travarem, completa sem eles.
- **Estilo da publicação (`Publication.style()`):** forma de envio = da publicação, senão da campanha, senão do perfil. Modelo da mensagem e marca d'água = da campanha se `campaigns.custom_style`, senão do perfil (`publications.service.template_for`). #publi e selo de desconto (`show_discount`) = sempre do perfil. Ao mudar o preço, cada publicação é comparada com o texto padrão do seu próprio modelo (`products.service._standard_texts`).
- **Perfil = `automation_rules` (linha única).** Editado em Meu perfil > Mensagem e foto (`StyleSettings.tsx`, `TemplateEditor.tsx`); Configurações ficou só com a automação dos produtos e o histórico.
- **Foto (`social_image.compose`):** desenhada em 2x e reduzida (bordas suaves); selo #publi no canto superior esquerdo, selo de desconto (≥ 5%) no superior direito, faixa no rodapé com grupo à esquerda e Instagram à direita (fonte encolhe para caber); com selo, o topo ganha respiro. Cache em disco com chave `v2|…`.
- **Forma de envio** (`send_mode`): `preview` (só texto; o WhatsApp monta o cartão do link) ou foto + texto (imagem 1080x1080 com legenda e marca d'água opcional). Definida por campanha, pelas Configurações para ofertas avulsas, e por publicação (`send_mode_choice`) na Fila.
- **Listas escolares:** a página dos pais pergunta "Você tem conta no Mercado Pago?" antes da lista (`mpGate`: abas, lista e barra ficam com `.gated` até responder; até dois exemplos reais da lista com maior economia; resposta guardada no navegador; depois, faixa `.mpbar` com "Trocar resposta"). Preço de cada opção (`page_data`: `price` = cartão/outros meios, `pay_price` + `pay_kind` "pix" | "mp"): Pix vale para todos; saldo no Mercado Pago só para quem disse que tem; senão, o preço normal. `price` do produto continua sendo o preço em destaque (usado nas mensagens). Promoção com saldo no Mercado Pago na mensagem: `{condicao}` vira " com saldo no Mercado Pago (sem saldo: R$ X)" e existe `{preco_sem_mp}`; no painel, `PaymentNote` (Ui.tsx) explica nos resultados da campanha e nas sugestões/opções das listas. Quem responde "Não tenho" vê o convite "Quero ajuda pelo WhatsApp" (`service.whatsapp_link`, wa.me com a mensagem pronta; número e mensagem em Listas escolares > "Ajuda com o Mercado Pago", rota `/api/school-lists/settings/mp-help`; sem número, sem convite). Página dos pais em vermelho (`--navy` = #C62828). Produtos compartilhados: `service.shared_products` (GET `/api/school-lists/products`, tela "Produtos das listas"), POST `/products/{id}/replace` troca em todas as listas; `router._resolve_product` reaproveita o produto pelo mesmo link ou pelo mesmo código de catálogo. Na promoção do Mercado Pago, a página e a mensagem mostram "Pix ou cartão: R$ X" (`regular_price`). Turmas: etiquetas com excluir e renomear; "Editar lista" muda escola, série e ano. `availability = "indisponível"` tira a opção da página dos pais sem apagar nada. Equivalentes só sugerem (regra 9). Cupom (`products.coupon`, `option_read`/`page_data` → `coupon`): linha verde na opção do painel e na página dos pais (com 🎟️ no botão e aviso `#cupNote`), fora do total. Quantidade (`school_lists/quantity.py`, puro): `need(nome, pedido)` lê "4", "2 caixas", "4 rolos", "500 folhas", "1 kg", "uma dúzia" (embalagem pedida: um anúncio "com 6 rolos" vale 6) (medidas do nome do item são de cada unidade; "metros" e pedido sem número = None) e `plan(need, título)` diz quantas vezes comprar o anúncio e o que sobra; `service.buy_plan` usa o cálculo enquanto `qty_auto` (digitar a Qtd. a deixa manual; PATCH `qty_auto: true` volta). As sugestões (`matching.buying`/`pick`) comparam pelo custo de cumprir o pedido (`cost` = preço do cartão × `buy_qty`), inclusive o "mais barato"; kit só passa quando a escola pede várias unidades e o kit tem até o dobro.
- **Itens iguais e opções:** `service.item_key` = nome + cor sem acento; `same_index` devolve os iguais do dono (`same` no item, com `linked`). Com `linked` (padrão), PUT/PATCH/DELETE de opção e "usar sugestão" vão para os iguais na mesma vaga (`spread_option`, `spread_removal`; a quantidade digitada de cada lista fica), e `POST /items/{id}/copy-from-same` copia do igual com mais opções. `MAX_SLOTS`: coletivo 3, individual 8; `slot_label` dá "Opção N" em tudo (nomes antigos de faixa viram "Opção N"). Página dos pais (`orcamento3:` no localStorage): `page_data.default` = opção de menor custo (`option_price`), já escolhida e somada; a escolha da pessoa fica com `mine` + `k` (`key` = `ml_id`, código do produto no ML) e volta à mais barata se o produto sair; "Tirar do total" deixa o cartão `.card.picking` compacto com "Escolher opção" que abre o carrossel `.orow`/`.oc` (posição mantida ao redesenhar), escolhido mostra Trocar/Tirar do total; sem preço vai para `details.nopx`. Preço ≤ 0 = sem preço (`effective_price`, `no_price` no detalhe da lista).
- **Piloto automático das listas (`service.apply_autopilot`, `matching.accept`/`auto_choice`):** `automation_rules.school_autopilot` (padrão ligado) e `school_list_options.auto` (falso = fixada por você; opções anteriores à 0035 ficam fixadas). `queue_auto_searches` (em `GET /school-searches/due`) põe uma busca `reason="auto"` por pedido diferente (`unique_requests`: `item_key` dos itens com `linked`, `#id` dos outros; listas do ano atual em diante) por dia, a partir do primeiro horário de `school_refresh_times` (`autopilot_round_start`); `next_search` dá prioridade às outras buscas e espaça as automáticas em `AUTO_GAP` (90 s). A fila também é montada pelo beat `school.autopilot_queue` (a cada 5 min, `workers/tasks.py`) e por `GET /autopilot`; na extensão, `background.js` dá a vez a `runDueSchoolSearch` pelo menos a cada `SCHOOL_TURN_MS` (2 min), logo depois da leitura dos grupos (antes ficava atrás de `prepareUpcoming`, Telegram e campanhas, e erro na busca da campanha travava tudo). `autopilot_overview` devolve `last_pickup_at`, `stalled` (fila sem nada pego há `STALL_MINUTES` = 10) e `recent` (`recent_searches`: últimas 8 buscas com termo, lidos, aceitos, opções mudadas e recusas; "Últimas buscas" no `AutopilotCard`). O termo digitado no site vem de `matching.search_text` (sem parênteses, só a primeira escolha antes de ",", "ou" ou "/", "nº 9" → "n 9"; o nome inteiro da lista não achava nada no ML). Busca que mudou opções ou teve anúncio aceito fica `done`, não `no_results`. Coletivo só aceita o exato (`service.exact_only` → `matching.accept(..., strict=True)`/`compare(strict)`: todas as palavras do item, medida, cor e variação ditas no anúncio; automática antiga não exata só sai quando há exata no lugar). `matching._main_and_options`: parênteses com várias escolhas e "x ou y" viram `option_words` (no exato, precisa de uma), parênteses com uma coisa só e `NOTE_WORDS` (só, conforme, turma…) não contam. Teste de ponta a ponta com a lista real: `test_real_cpcm_list_end_to_end`. Extensão: `config.tasks` {send, copy, searches, lists} (Opções, "O que este Chrome faz sozinho") filtra o alarme em `background.js`; só `lists` = busca das listas a cada volta; comandos do painel rodam sempre. `receive_search`: `refresh_from_listings` atualiza o preço dos produtos das listas que aparecem na busca (`product_for`; conta como leitura e a rodada de conferência pula), e, ligado, `apply_autopilot` preenche as vagas 0–2 (`AUTO_SLOTS`) não fixadas do item e de cada igual (custo pelo pedido de cada um; `dismissed` de cada um): as `n` de menor custo, com a atual trocada só por outra ≥ 3% mais barata (`CHEAPER_MIN_GAIN`), sem repetir anúncio nem produto de catálogo. PUT de opção, "usar sugestão", `/products/{id}/replace` deixam `auto` falso; PATCH `auto` fixa/libera (vai para os iguais com o mesmo produto); `POST /items/{id}/options/{slot}/veto` (`veto_option`) põe o anúncio e o catálogo em `dismissed` do item e dos iguais, tira a opção e busca de novo. `GET/PUT /api/school-lists/autopilot` (`autopilot_overview`: andamento do dia, `empty`, `pinned_unavailable`, `missing_links` só da opção principal = `main_option`), `POST /autopilot/run` (força), `POST /autopilot/release` (`auto` = verdadeiro nas vagas 0–2). Painel: `AutopilotCard` em SchoolListsPage. Regra 9 nas listas: com o piloto ligado, as opções automáticas entram sem clique (decisão do usuário); desligado, a busca só sugere.
- **Telegram como fonte (`app/telegram/`):** um `TelegramSource` por canal (público por `t.me/s/<canal>`, privado por `channel:ID:HASH` da conta do dono), com grupos de destino, limite/dia por grupo, intervalo, janela e palavras proibidas. Cada link de ML vira um `TelegramItem` (waiting → capturing → queued | skipped | failed; 3 tentativas, lease de 10 min, descarta após 3 h). O texto do canal nunca é copiado (regra 1): a publicação usa `offer_text` do perfil, sai aprovada e `affiliate_url` começa no endereço limpo do produto; o meli.la é o do usuário, gerado pelo `prepareUpcoming`/`ensureAffiliateLink`. Primeira leitura do canal só marca `last_message_id`. O meli.la leva a `/social/<afiliado>?ref=…`: o servidor baixa essa página (o ML entrega) e `parsing.featured_product` pega o primeiro card depois de `card-featured` (sem o marcador = vitrine `/lists`, não adivinha); se a extensão parar no `/social/`, `apply_capture` faz o mesmo e relê o produto. O que o servidor não resolve vai para a extensão abrir; mensagem só com links de fora do ML vira item `skipped` com o motivo; `last_result` resume cada leitura. **Grupo do WhatsApp como fonte** (`kind = "whatsapp"`, `channel` = nome do grupo): o servidor não lê (fora de `poll_due`); a extensão pede `GET /telegram/whatsapp/due` (no máximo a cada 5 min por grupo), lê com `readFromWhatsApp` (modo `readOnly` de `sendInWhatsApp`: últimas 40 mensagens, sem `true_`, sem remetente) e envia a `POST /telegram/sources/{id}/messages`; `ingest_whatsapp` aceita só mensagens após `created_at` e da última leitura (`last_message_id` guarda o horário dela em segundos), dentro de 3 h; `message_id` = hash do `data-id`. Foto com legenda não tem `data-pre-plain-text`: a extensão manda só a hora do balão ("14:32") e `whatsapp_time` usa hoje (ou ontem, se a hora não chegou). A leitura roda logo depois de `processQueueOnce` no alarme (antes de `prepareUpcoming` e das buscas); `readWhatsAppGroup` (painel, "Ler agora") chama `GET /whatsapp/due?source=` e devolve o resultado. `service.log_read` grava `read_log` (20 últimas, ok/erro) e `last_result`/`last_error`; `_source_read` devolve `read_log`, `last_read_at` e `late_minutes` (aviso após 15 min no WhatsApp, 10 no Telegram). `parsing.links_in` aceita link do ML sem `https://`; `follow_redirects` segue página 200 de encurtador de fora (`parsing.page_redirect`: meta refresh, `location` em JS ou primeiro link do ML). Painel: abas Canais e "Distribuição e mensagens" (`daily_overview` de todos os canais, por grupo: recebidas, na fila, esperando, em leitura, não copiadas, falhas; `GET /items?group=&today=` com `sent_to` = publicação de cada grupo).
- **Ofertas copiadas "como campanha" (`mode = "daily"`):** `queue_item` deixa o item em `ready`; `service.dispatch_daily` (no beat `telegram.poll`, a cada 60 s) pega, por grupo de destino, o próximo horário livre de `searches.service.next_slots` (agenda do grupo, contando tudo que já está no grupo) e, se chegou (até `DISPATCH_AHEAD_MINUTES` = 10 antes), cria a publicação da oferta pronta de maior desconto que o grupo não recebeu (`conflict_reason`, limite do canal por grupo `max_per_day`). Item vira `queued` quando todos os grupos receberam ou não podem; `ready` de dias anteriores fecha (queued se saiu para algum, senão skipped). Canal trocado para "instant" manda os `ready` para `queue_item`. `GET /api/telegram/today` = `daily_overview`.
- **Fila por grupo (`publications/groups.py`):** `overview` (GET `/api/publications/groups`), `respace` (remarca approved/scheduled sem campanha com `next_slots(..., exclude_ids=)`), `pause` (GroupSchedule.active = False + publicações em `paused`; `is_paused` barra `queue_item` e `dispatch_daily`), `resume`, `stale_products` (GET `/groups/stale?group=&ahead_minutes=`) e `fail_unavailable` (POST `/products/{id}/browser-data?queue_check=true`). Rotas `/groups/...` ficam antes de `/{publication_id}`. Extensão: `publisher.refreshUpcomingPrice` (em `prepareUpcoming`, quando não há link a gerar) relê o que sai em 20 min. Painel: aba "Por grupo" (`components/GroupQueue.tsx`).
- **Páginas dos grupos (`app/landing/`):** arquivos do .zip no banco (`landing_files`, sobrevivem ao deploy). `/grupo/<slug>` → 308 para `/grupo/<slug>/` (arquivos relativos). A página recebe o Pixel com `PageView` (event_id gerado no servidor, o mesmo do evento da API de Conversões) e um script que troca os links de WhatsApp por `/grupo/<slug>/entrar?<utm>&eid=` e dispara `fbq('track', lead_event)` com o mesmo eid; `/entrar` registra o clique (não conta o mesmo eid duas vezes), manda o evento à Meta e redireciona ao `invite_url` (só chat.whatsapp.com/wa.me). `landing_events` guarda só tipo, UTM, `from_meta_ad` e o status do envio à Meta (sem IP/telefone). `capi_token` nunca sai na API (`has_capi_token`). `META_GRAPH_VERSION` (padrão v21.0). Caddy: `/grupo/*` nos dois domínios. Painel: Grupos e nichos > "Páginas dos grupos" (`components/LandingPages.tsx`).
- **Importar listas:** `deploy/importar-listas.py <json>` (pela API, com login; pula lista existente, `--completar`, `--ensaiar`); dados em `deploy/listas/` (CPCM 2027: 13 séries, sem livros literários).
- **Produto:** `pending` → `processed` | `needs_review` | `awaiting_browser` (ML: a extensão completa os dados).
- **Publicação, ativos:** `pending`, `awaiting_approval`, `approved` (Prontas), `scheduled`, `sending`, `paused`. **Finais:** `sent`, `failed`, `cancelled`.
- **Busca da campanha:** `queued` → buscando → concluída / sem resultados / falhou (com lease de 10 min, até 10 termos).
- **Campanha no painel:** Rascunho, Aguardando execução, Em execução, Pausada, Concluída, Concluída com falhas, Falhou, Cancelada. Ao confirmar, ela vira publicações agendadas comuns.

## Regras que o código garante (não quebrar)

1. **Nada é inventado:** linha do modelo sem dado some da mensagem.
2. **Uma publicação ativa por produto e grupo.** Repost só após `REPOST_WINDOW_HOURS` (24 h) ou com "repostar mesmo assim". A campanha nunca manda o mesmo produto duas vezes ao mesmo grupo e respeita o prazo de reuso (da campanha ou do grupo).
3. **Envio com reserva** (`/publications/{id}/claim`): nunca sai duas vezes. Confere o nome do grupo no topo da conversa. Mínimo de 20 s entre quaisquer mensagens.
4. **Preço conferido em todo envio:** se a leitura tem mais de `PRICE_CHECK_MINUTES` (15 min), a extensão relê antes de enviar; esgotado/pausado vai para Falhas. Texto padrão é atualizado; texto editado à mão vai para Falhas.
5. **Preço lido pelo navegador nunca é sobrescrito** por reprocessamento no servidor.
6. Sem link de afiliado, a publicação vai para Falhas com o motivo.
7. Configurações impossíveis de campanha são recusadas, nunca "consertadas" em silêncio.
8. Categorias que somem da API do ML ficam inativas; nada é apagado.
9. Agrupar e "escolher os melhores" só sugerem: nada entra na campanha sem o clique em "Adicionar à campanha".
10. **#publi sempre:** a identificação de publicidade do perfil (`automation_rules.disclosure_text`, precisa conter "publi") vai na primeira linha do texto enviado (`Publication.outgoing_message` = `messages.with_disclosure`) e no selo da foto. Não é guardada em `publication.message` (o `normalize_offer_text` antigo ainda tira "#publi" do topo do texto salvo); a extensão envia `outgoing_message`. Campanha não remove.

## Configuração e comandos

`.env` (modelo em `.env.example`): `JWT_SECRET`, `ADMIN_EMAIL`, `ADMIN_PASSWORD` (só na primeira execução), `POSTGRES_PASSWORD` (só na criação do volume), `REPOST_WINDOW_HOURS`, `PRICE_CHECK_MINUTES`, `LOG_RETENTION_DAYS`, `VITE_API_URL`. Nunca colar valores do `.env` em conversas ou commits (já está no `.gitignore`).

```sh
docker compose up --build -d          # subir
docker compose down                   # parar sem perder dados (NUNCA -v)
docker compose exec api pytest -q     # testes do backend
pytest tests_e2e                      # extensão (precisa de playwright + chromium)
```
- Depois de mudar a extensão: subir a `version` no `manifest.json`, Recarregar em `chrome://extensions` e F5 no painel.
- Envio automático com a janela coberta: abrir o Chrome com `--disable-backgrounding-occluded-windows` e não bloquear a tela.

## Rumo atual: roteiro de regularização

Princípio: o sistema continua fazendo o trabalho pesado, mas **deixa de agir sozinho no gerador de link do ML e no WhatsApp Web**, que proíbem automação. Nesses dois, a automação prepara e o usuário dá **um clique por lote**. Onde há caminho oficial (API da Shopee, bot do Telegram, API da Amazon), segue 100% automático. Meta: 10 a 15 min/dia do usuário.

| Ordem | Fase | O que muda | Esforço |
| --- | --- | --- | --- |
| hoje | **0. Sem código** | cadastrar mídias no painel de afiliado do ML; 2º admin no grupo; ler Termos (cláusulas 1.8, 4.3, 4.4); mensagem fixa de regras no grupo; landing sem cara de canal oficial | < 1 h |
| sem. 1 | **1. Mensagem, filtros, ritmo** | linha fixa "#publi \| link de afiliado" (por campanha, nunca removível); preço reconferido até 30 min antes, produto esgotado cancela; rodapé "Preço e estoque podem mudar" com horário; palavras bloqueadas no título. Filtros (`campaigns/search_service.py`, `searches/service.py`): só novos, reputação mínima do vendedor (padrão verde), só página de anúncio. Ritmo (`publisher.js`, regras da campanha): ≥ 15 min entre mensagens com variação aleatória, teto de 20/dia por grupo, janela 8h–22h, abertura variada | 2–3 dias |
| sem. 2 | **3. Telegram + liberação no WhatsApp** | destino "Telegram" (token do bot + ID do canal) nas campanhas; `whatsapp.js` em modo "liberação": cola mensagem/foto e **para no botão enviar**; painel "Prontas para enviar" para liberar em lote. Migração: Telegram recebe tudo, WhatsApp recebe uma seleção | 4–6 dias |
| sem. 3 | **2. Links do ML em lote** | status "Aguardando link" e tela "Gerar links do dia" com contador ("12 de 20"); `capture.js` deixa de clicar no gerador (só lê o link após o clique do usuário); `publisher.js` deixa de chamar `ensureAffiliateLink` no envio. Busca: avaliar API oficial do ML ou ler só durante a tela de links. `meli.la` sem encurtador nem parâmetro extra | 3–4 dias |
| sem. 4+ | **4. Conectores de loja** | tabela `stores` e campo `store` em produtos, ofertas e campanhas; interface por loja `search()`, `make_link()`, `rules()`; Shopee (Open API GraphQL, `sub_id` por campanha), Amazon (API de associados após as primeiras vendas), Magalu (lote, como o ML); credenciais só no `.env` do servidor, nunca na extensão | 1 sem. + 2–3 dias/loja |
| sem. 4+ | **5. Monitoramento** | painel por canal e loja (envios, cliques por `sub_id`/UTM, entradas); alertas de restrição, sessão caída e saídas em massa; lembrete semanal de comissões anuladas; registro de cada envio (data, canal, link, preço); **não guardar telefones de membros** (LGPD; a página das listas escolares guarda só nome do aluno + turma, com autorização); número reserva como admin | 2–3 dias |

O que já existe e ajuda no roteiro:
- **Foto + texto** e **marca d'água** já estão prontos (0016/0017, `social_image.py`), então o modo "liberação" pode colar a foto também.
- **"Ensaiar no WhatsApp"** (`dryRun` em `whatsapp.js`) já abre o grupo, cola, confere e apaga: é a base natural do modo liberação (parar antes de enviar em vez de apagar).
- Campanhas já têm janela diária, limite por dia e por grupo, intervalo variável e mínimo de 20 s; a Fase 1 sobe esses mínimos e acrescenta variação no texto.
- O filtro de confiabilidade já cobre parte da "reputação do vendedor" da Fase 1 (vendidos, nota, loja oficial/Full), mas ainda não lê a cor da reputação nem a condição novo/usado.

Duplicação conhecida: há dois sistemas de busca, as Buscas automáticas (tela Buscas, com filtros próprios e sem categorias oficiais, confiabilidade e público) e a busca dentro da campanha. Unificar (por exemplo, a busca automática usando nicho e os mesmos filtros) é um candidato natural.

Próximos passos possíveis na busca: levar o agrupamento e os "melhores" para a tela Achados (buscas automáticas), ler a reputação do vendedor e a condição novo/usado (Fase 1), e usar as páginas "Mais vendidos" e "Ofertas do dia" como fonte.

Cuidados: o roteiro se baseia em resumos de terceiros dos Termos do ML, então o texto oficial deve ser conferido antes da Fase 2 (não é orientação jurídica). Envio 100% automático no WhatsApp continua fora das regras; se for mantido, usar o ritmo da Fase 1 e deixar só admins postando no grupo.

## Convenções

- Textos de interface, erros e comentários em PT-BR, frases curtas e diretas.
- Toda mudança de schema vem com migração Alembic numerada (próxima: `0038_…`), idempotente (checa colunas com `inspect`, como as atuais).
- Listas da API aceitam `limit`/`offset` e devolvem `X-Total-Count`.
- Seletores do WhatsApp só em `whatsapp.js > sendInWhatsApp`; leitura de página só em `reader.js`/`search_reader.js`.
- Ao mudar regra de negócio: atualizar o teste correspondente e o README.
- Listas: toda lista tem seleção (`useSelection` ou estado local), `SelectAll` da página, `SelectMatching` quando é paginada (usa `fetchAllIds` com os mesmos filtros) e `BulkBar` com as ações. Rotas em massa aceitam até 200 ids: chame com `inBatches`; rotas sem versão em massa, com `eachItem`.
- Confirmações sempre com `useConfirm` (nunca `window.confirm`), com o texto do botão dizendo o que acontece.
- Campo de grupo do WhatsApp: sempre `GroupPicker` (grupos cadastrados + nome livre). Produto: `ProductPicker` (busca no servidor). Forma de envio: `SendModeFields`.
- A loja do produto (`marketplace`) vem do link (`products/sources.marketplace_of`); o formulário não pede.
- Exclusões: publicações só canceladas ou com falha (enviadas contam para a repostagem); buscas da campanha em andamento não são apagadas.
- Verificar o painel sem `node_modules`: `tsc` com stubs de `@mui/material`, `react-router-dom`, `axios` e `react` pega erros de sintaxe e de tipos do próprio projeto.
- Commits pequenos e descritivos (em inglês, como os atuais), na `develop`; a `main` só recebe o que já foi testado.
- **Produção** (`docker-compose.prod.yml` + `.env.production`, fora do git): Caddy com HTTPS em dois domínios (`PANEL_DOMAIN` = painel + `/api`; `PUBLIC_DOMAIN` = só `/escolas`, `/grupo` e `/media/products`), sem portas de db/redis/api, `APP_ENV=production` (a API recusa segredo fraco ou de exemplo, `main.check_production_secrets`), `/docs` desligado, backup diário em `./backups` (14 dias). A extensão só aceita comandos de `localhost:5173` ou do painel liberado nas Opções (`remotePanel`, ponte registrada com `chrome.scripting.registerContentScripts`).
