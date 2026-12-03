"""Conta do Telegram do usuário (Telethon), usada só para ler canais e grupos privados.

Precisa de TELEGRAM_API_ID e TELEGRAM_API_HASH no .env (criados em https://my.telegram.org > API development tools).
Nada aqui envia mensagem: só login, lista de conversas e leitura das mensagens novas."""
import asyncio
import os
from app.telegram.parsing import Message, links_in


class TelegramError(Exception):
    """Erro com mensagem pronta para o usuário."""


def credentials() -> tuple[int, str] | None:
    try:
        api_id = int(os.getenv("TELEGRAM_API_ID", "").strip() or 0)
    except ValueError:
        return None
    api_hash = os.getenv("TELEGRAM_API_HASH", "").strip()
    return (api_id, api_hash) if api_id and api_hash else None


def _client(session: str = ""):
    creds = credentials()
    if creds is None:
        raise TelegramError("Falta configurar TELEGRAM_API_ID e TELEGRAM_API_HASH no .env do servidor (crie em my.telegram.org).")
    try:
        from telethon import TelegramClient
        from telethon.sessions import StringSession
    except ImportError as exc:  # imagem antiga, sem a dependência
        raise TelegramError("O servidor está sem o Telethon. Rode docker compose up --build -d.") from exc
    return TelegramClient(StringSession(session or None), creds[0], creds[1], device_model="Autopost",
                          app_version="1.0", system_version="servidor")


def _run(coro):
    try:
        return asyncio.run(coro)
    except TelegramError:
        raise
    except Exception as exc:
        name = type(exc).__name__
        friendly = {
            "PhoneNumberInvalidError": "Número de telefone inválido. Use o formato +5511999999999.",
            "PhoneCodeInvalidError": "Código incorreto. Confira o código que chegou no Telegram.",
            "PhoneCodeExpiredError": "O código expirou. Peça um novo.",
            "PasswordHashInvalidError": "Senha de duas etapas incorreta.",
            "FloodWaitError": "O Telegram pediu para esperar antes de tentar de novo.",
            "AuthKeyUnregisteredError": "A sessão do Telegram foi encerrada. Conecte a conta de novo.",
            "ChannelPrivateError": "Sua conta não tem mais acesso a este canal.",
        }.get(name)
        raise TelegramError(friendly or f"O Telegram recusou: {str(exc)[:200]}") from exc


def send_code(phone: str) -> tuple[str, str]:
    """Pede o código de login. Devolve (sessão parcial, phone_code_hash)."""
    async def go():
        client = _client()
        await client.connect()
        try:
            sent = await client.send_code_request(phone)
            return client.session.save(), sent.phone_code_hash
        finally:
            await client.disconnect()
    return _run(go())


def sign_in(session: str, phone: str, code: str, phone_code_hash: str, password: str = "") -> tuple[str, str, bool]:
    """Confirma o código (e a senha de duas etapas, se houver). Devolve (sessão, nome, precisa_senha)."""
    async def go():
        from telethon.errors import SessionPasswordNeededError
        client = _client(session)
        await client.connect()
        try:
            if not await client.is_user_authorized():
                try:
                    if code:
                        await client.sign_in(phone=phone, code=code, phone_code_hash=phone_code_hash)
                    elif password:
                        await client.sign_in(password=password)
                except SessionPasswordNeededError:
                    if not password:
                        return client.session.save(), "", True
                    await client.sign_in(password=password)
            me = await client.get_me()
            name = " ".join(x for x in (me.first_name, me.last_name) if x) or (me.username or "")
            return client.session.save(), name, False
        finally:
            await client.disconnect()
    return _run(go())


def log_out(session: str) -> None:
    async def go():
        client = _client(session)
        await client.connect()
        try:
            await client.log_out()
        finally:
            await client.disconnect()
    try:
        _run(go())
    except TelegramError:
        pass  # a sessão já não vale: basta apagar


def dialogs(session: str) -> list[dict]:
    """Canais e grupos da conta, com o endereço interno usado para ler depois."""
    async def go():
        client = _client(session)
        await client.connect()
        try:
            if not await client.is_user_authorized():
                raise TelegramError("A sessão do Telegram foi encerrada. Conecte a conta de novo.")
            rows = []
            async for d in client.iter_dialogs(limit=300):
                entity = d.entity
                kind = type(entity).__name__
                if kind == "Channel":
                    peer = f"channel:{entity.id}:{entity.access_hash}"
                elif kind == "Chat":
                    peer = f"chat:{entity.id}"
                else:
                    continue
                rows.append({"peer": peer, "title": d.name or "", "username": getattr(entity, "username", None) or "",
                             "broadcast": bool(getattr(entity, "broadcast", False))})
            return rows
        finally:
            await client.disconnect()
    return _run(go())


def _input_peer(peer: str):
    from telethon.tl.types import InputPeerChannel, InputPeerChat
    parts = peer.split(":")
    if parts[0] == "channel" and len(parts) == 3:
        return InputPeerChannel(int(parts[1]), int(parts[2]))
    if parts[0] == "chat" and len(parts) == 2:
        return InputPeerChat(int(parts[1]))
    raise TelegramError("Canal privado com endereço inválido. Exclua e adicione de novo.")


def fetch_private(session: str, peer: str, min_id: int, limit: int = 30) -> tuple[list[Message], str]:
    """Mensagens depois de `min_id` (da mais antiga para a mais nova) e o nome atual do canal."""
    async def go():
        client = _client(session)
        await client.connect()
        try:
            if not await client.is_user_authorized():
                raise TelegramError("A sessão do Telegram foi encerrada. Conecte a conta de novo.")
            entity = _input_peer(peer)
            title = ""
            try:
                title = getattr(await client.get_entity(entity), "title", "") or ""
            except Exception:
                pass
            rows = await client.get_messages(entity, limit=limit, min_id=min_id or 0)
            out = []
            for m in rows:
                text = m.message or ""
                hrefs = []
                for ent in m.entities or []:
                    if getattr(ent, "url", None):
                        hrefs.append(ent.url)
                for row in getattr(m.reply_markup, "rows", None) or []:
                    hrefs += [b.url for b in row.buttons if getattr(b, "url", None)]
                out.append(Message(m.id, text, links_in(text, hrefs), m.date))
            return sorted(out, key=lambda x: x.id), title
        finally:
            await client.disconnect()
    return _run(go())
