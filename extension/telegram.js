// Ofertas copiadas do Telegram: o servidor lê o canal e acha o link; aqui a extensão abre o produto no seu
// Chrome (aba em segundo plano), lê nome e preço e devolve. O Autopost cria a publicação com o SEU modelo;
// o seu meli.la é gerado depois, pela preparação normal da fila (nunca se usa o link de quem postou).
import {api} from './api.js';
import {capture} from './capture.js';
import {log} from './config.js';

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
