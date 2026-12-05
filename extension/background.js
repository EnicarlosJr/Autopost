// Service worker da extensão: recebe pedidos do painel e do botão, e roda a fila automática.
import {captureProduct, capture, __test_generateAffiliateLink} from './capture.js';
import {getConfig, isAllowedPanel, setConfig, MIN_INTERVAL_SECONDS} from './config.js';
import {prepareUpcoming, processQueueOnce, sendPublication} from './publisher.js';
import {isSearching, runDueCampaignSearch, runDueSchoolSearch, runDueSearch} from './searcher.js';
import {syncCategories} from './catalog.js';
import {isReadingTelegram, isReadingWhatsApp, runDueTelegram, runDueWhatsAppRead} from './telegram.js';
import {isRefreshingLists, refreshNextListProduct} from './schoollists.js';
import {isSending, nextSendIn, sendToWhatsApp, whatsappTab, __test_sendInWhatsApp} from './whatsapp.js';
import {api, apiBase64, refreshTokenIfDue} from './api.js';

// Usado pelos testes de ponta a ponta (tests_e2e) para exercitar o envio numa página simulada.
globalThis.__autopostTest = {sendInWhatsApp: __test_sendInWhatsApp, generateAffiliateLink: __test_generateAffiliateLink, runDueSchoolSearch};

const ALARM = 'autopost-queue';
const SCHOOL_TURN_MS = 2 * 60 * 1000;
let lastSchoolTurn = 0;

async function ensureAlarm() {
  if (!await chrome.alarms.get(ALARM)) chrome.alarms.create(ALARM, {periodInMinutes: 0.5});
}
chrome.runtime.onInstalled.addListener(ensureAlarm);
chrome.runtime.onStartup.addListener(ensureAlarm);

// Ponte do painel online (liberado nas Opções). O Chrome apaga essa ponte quando a extensão é
// recarregada ou atualizada, e o painel passava a mostrar "Extensão não encontrada". Aqui ela volta sozinha.
const BRIDGE_ID = 'autopost-bridge-remote';
async function ensureRemoteBridge() {
  try {
    const {remotePanel} = await getConfig();
    if (!remotePanel) return;
    if (!await chrome.permissions.contains({origins: [`${remotePanel}/*`]})) return;
    const existing = await chrome.scripting.getRegisteredContentScripts({ids: [BRIDGE_ID]});
    if (existing.length) return;
    await chrome.scripting.registerContentScripts([{id: BRIDGE_ID, matches: [`${remotePanel}/*`], js: ['bridge.js'], runAt: 'document_start'}]);
    // Abas do painel já abertas recebem a ponte agora, sem precisar de F5.
    const tabs = await chrome.tabs.query({url: `${remotePanel}/*`});
    await Promise.all(tabs.map(tab => chrome.scripting.executeScript({target: {tabId: tab.id}, files: ['bridge.js']}).catch(() => {})));
  } catch (error) {
    console.info('[Autopost] não consegui religar a ponte do painel online', error);
  }
}
chrome.runtime.onInstalled.addListener(ensureRemoteBridge);
chrome.runtime.onStartup.addListener(ensureRemoteBridge);
ensureRemoteBridge();
chrome.alarms.onAlarm.addListener(async alarm => {
  if (alarm.name !== ALARM) return;
  await refreshTokenIfDue();
  // Cada Chrome faz só as tarefas marcadas nas Opções (dá para dividir o trabalho entre computadores).
  const {tasks} = await getConfig();
  const sent = await processQueueOnce();
  if (isSending() || sent?.sent) return;
  // Grupos do WhatsApp copiados: a leitura vem antes de tudo (só depende da aba do WhatsApp, livre agora).
  // Antes ela ficava atrás da preparação de links e das buscas e, com a fila cheia, só rodava com "Ler agora".
  if (tasks.copy && !isReadingWhatsApp()) {
    const copied = await runDueWhatsAppRead();
    if (copied && copied.read) return;
  }
  // Busca das listas escolares (piloto automático): ganha a vez pelo menos a cada 2 min (a cada volta, se este
  // Chrome só cuida das listas). Antes ficava no fim da fila e, com o Autopost ocupado, quase nunca rodava.
  const onlyLists = tasks.lists && !tasks.send && !tasks.copy && !tasks.searches;
  if (tasks.lists && !isSending() && !isSearching() && (onlyLists || Date.now() - lastSchoolTurn > SCHOOL_TURN_MS)) {
    lastSchoolTurn = Date.now();
    const school = await runDueSchoolSearch();
    if (school && !school.skipped) return;
  }
  // Sem envio agora: prepara o link de afiliado da próxima publicação e, se não havia nada, roda as buscas.
  if (tasks.send) {
    const prepared = await prepareUpcoming();
    if (prepared?.prepared || prepared?.skipped === 'busy') return;
  }
  // Ofertas do Telegram envelhecem rápido: leem antes das buscas.
  if (tasks.copy && !isSending() && !isSearching() && !isRefreshingLists() && !isReadingTelegram()) {
    const telegram = await runDueTelegram();
    if (telegram && !telegram.skipped) return;
  }
  // Buscas só rodam quando não há envio em andamento. As da campanha têm prioridade.
  if (!isSending() && !isSearching() && !isRefreshingLists()) {
    if (tasks.searches) {
      const campaign = await runDueCampaignSearch();
      // Erro na busca da campanha (servidor fora, rota com problema) não trava as outras buscas.
      if (campaign && !campaign.skipped && !campaign.error) return;
      if (campaign?.skipped === 'running') return;
    }
    if (tasks.lists) {
      // Equivalentes das listas escolares: você está esperando as sugestões na tela.
      lastSchoolTurn = Date.now();
      const school = await runDueSchoolSearch();
      if (school && !school.skipped) return;
    }
    const search = tasks.searches ? await runDueSearch() : null;
    // Sem busca na hora: reconfere o preço de um produto das listas escolares.
    if (tasks.lists && (!search || search.skipped)) refreshNextListProduct();
  }
});
ensureAlarm();

async function status() {
  const config = await getConfig();
  const {apiToken, queueStatus} = await chrome.storage.local.get(['apiToken', 'queueStatus']);
  return {
    ready: true,
    version: chrome.runtime.getManifest().version,
    logged_in: Boolean(apiToken),
    whatsapp_tab: Boolean(await whatsappTab()),
    sending: isSending(),
    searching: isSearching(),
    auto_send: config.autoSend,
    tasks: config.tasks,
    send_interval_seconds: config.sendIntervalSeconds,
    min_interval_seconds: MIN_INTERVAL_SECONDS,
    next_send_in_seconds: await nextSendIn(),
    queue_status: queueStatus || null,
  };
}

async function handle(message, sender) {
  switch (message.type) {
    case 'ping': return status();
    case 'sendPublication': return sendPublication(message.payload || {});
    case 'capture': return captureProduct(message.payload || {});
    case 'captureUrl': return capture(message.payload || {});
    case 'runSearches': {
      const campaign = await runDueCampaignSearch();
      return campaign?.skipped === 'none' ? runDueSearch() : campaign;
    }
    case 'syncCategories': return syncCategories();
    case 'runTelegram': return runDueTelegram();
    case 'readWhatsAppGroup': return runDueWhatsAppRead({sourceId: message.payload?.id});
    case 'refreshListProduct': return refreshNextListProduct({force: true});
    case 'runSchoolSearch': {
      // Pedido pelo painel ("Buscar equivalentes"): roda agora se não há outra busca em andamento.
      if (isSearching()) return {skipped: 'running'};
      return runDueSchoolSearch();
    }
    case 'testSend': {
      // Ensaio sem enviar: abre o grupo, cola o texto (ou a foto com legenda), confere e apaga.
      const {publication_id: id, group} = message.payload || {};
      const publication = await api(`/publications/${id}`);
      const imageBase64 = publication.send_mode === 'image' ? await apiBase64(`/publications/${id}/image`) : '';
      return sendToWhatsApp({group: group || publication.group_name, message: publication.outgoing_message || publication.message, imageBase64, dryRun: true});
    }
    case 'config': {
      // O painel informa o endereço da API em uso.
      const {api} = message.payload || {};
      if (api) await setConfig({apiBase: api});
      if (sender.origin) await setConfig({panelUrl: sender.origin});
      return {saved: true};
    }
    case 'setAutoSend': {
      const {enabled, intervalSeconds} = message.payload || {};
      await setConfig({autoSend: Boolean(enabled), ...(intervalSeconds ? {sendIntervalSeconds: Number(intervalSeconds)} : {})});
      await ensureAlarm();
      if (enabled) processQueueOnce();
      return status();
    }
    case 'token': {
      // O painel informa o login atual; o botão e a fila usam esse acesso.
      const {token} = message.payload || {};
      if (token) await chrome.storage.local.set({apiToken: token, apiTokenRefreshedAt: Date.now()});
      else await chrome.storage.local.remove('apiToken');
      return {saved: Boolean(token)};
    }
    default: throw new Error('Comando desconhecido.');
  }
}

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (sender.id !== chrome.runtime.id) { reply({ok: false, error: 'Origem não autorizada.'}); return false; }
  isAllowedPanel(sender.url).then(allowed => {
    if (!allowed) throw new Error('Origem não autorizada. Libere o endereço do painel nas Opções da extensão.');
    return handle(message, sender);
  }).then(
    result => reply({ok: true, result}),
    error => { console.info('[Autopost] erro em', message.type, error); reply({ok: false, error: error.message || String(error)}); },
  );
  return true; // resposta assíncrona
});
