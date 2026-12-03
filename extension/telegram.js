// Ofertas copiadas do Telegram: o servidor lê o canal e acha o link; aqui a extensão abre o produto no seu
// Chrome (aba em segundo plano), lê nome e preço e devolve. O Autopost cria a publicação com o SEU modelo;
// o seu meli.la é gerado depois, pela preparação normal da fila (nunca se usa o link de quem postou).
import {api} from './api.js';
import {capture} from './capture.js';
import {log} from './config.js';
import {isSending, readFromWhatsApp, whatsappTab} from './whatsapp.js';

let running = false;
export function isReadingTelegram() { return running; }

export async function runDueTelegram() {
  if (running) return {skipped: 'running'};
  running = true;
  try {
    const item = await api('/telegram/due');
    if (!item) return {skipped: 'none'};
    log('Telegram: lendo produto', item.url);
    try {
      const data = await capture({url: item.url});
      const result = await api(`/telegram/items/${item.id}/capture`, {method: 'POST', body: data});
      log('Telegram:', result.status, result.detail);
      return {done: item.id, ...result};
    } catch (error) {
      await api(`/telegram/items/${item.id}/failed`, {method: 'POST', body: {error: error.message || String(error)}}).catch(() => {});
      return {error: error.message};
    }
  } catch (error) {
    return {error: error.message || String(error)};   // servidor sem a rota ou fora do ar: tenta no próximo ciclo
  } finally {
    running = false;
  }
}

// Grupos do WhatsApp como fonte: abre o grupo de origem (a cada 5 min no máximo), lê as mensagens
// recentes e manda texto e links ao Autopost. Nunca roda no meio de um envio.
// `sourceId` = "Ler agora" no painel: lê esse grupo já e devolve o resultado (confirmação na tela).
let reading = false;
export function isReadingWhatsApp() { return reading; }
export async function runDueWhatsAppRead({sourceId = null} = {}) {
  if (reading) return {skipped: 'busy', error: sourceId ? 'Já estou lendo um grupo. Tente de novo em alguns segundos.' : undefined};
  if (isSending()) return {skipped: 'busy', error: sourceId ? 'Há um envio em andamento. A leitura roda logo depois.' : undefined};
  reading = true;
  try {
    if (!await whatsappTab()) return {skipped: 'no-tab', error: 'Abra o WhatsApp Web (web.whatsapp.com) em uma aba deste Chrome.'};
    const source = await api(`/telegram/whatsapp/due${sourceId ? `?source=${encodeURIComponent(sourceId)}` : ''}`);
    if (!source) return {skipped: 'none'};
    log('WhatsApp: lendo o grupo de origem', source.group);
    let body;
    try { body = {messages: await readFromWhatsApp({group: source.group})}; }
    catch (error) { body = {error: error.message || String(error)}; }
    const result = await api(`/telegram/sources/${source.id}/messages`, {method: 'POST', body});
    return {read: source.id, group: source.group, ...result};
  } catch (error) {
    return {error: error.message || String(error)};
  } finally {
    reading = false;
  }
}
