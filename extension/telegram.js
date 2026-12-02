// Ofertas copiadas do Telegram: o servidor lê o canal e acha o link; aqui a extensão abre o produto no seu
// Chrome (aba em segundo plano), lê nome e preço e devolve. O Autopost cria a publicação com o SEU modelo;
// o seu meli.la é gerado depois, pela preparação normal da fila (nunca se usa o link de quem postou).
import {api} from './api.js';
import {capture} from './capture.js';
import {log} from './config.js';
import {isSending, readFromWhatsApp, whatsappTab} from './whatsapp.js';

let running = false;
export function isReadingTelegram() { return running || reading; }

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
let reading = false;
export async function runDueWhatsAppRead() {
  if (reading || running || isSending()) return {skipped: 'busy'};
  reading = true;
  try {
    if (!await whatsappTab()) return {skipped: 'no-tab'};
    const source = await api('/telegram/whatsapp/due');
    if (!source) return {skipped: 'none'};
    log('WhatsApp: lendo o grupo de origem', source.group);
    let body;
    try { body = {messages: await readFromWhatsApp({group: source.group})}; }
    catch (error) { body = {error: error.message || String(error)}; }
    const result = await api(`/telegram/sources/${source.id}/messages`, {method: 'POST', body});
    return {read: source.id, ...result};
  } catch (error) {
    return {error: error.message || String(error)};
  } finally {
    reading = false;
  }
}
