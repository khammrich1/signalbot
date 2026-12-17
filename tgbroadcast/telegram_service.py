"""Telethon (official MTProto client API) wrapper running on its own asyncio thread.

Login uses api_id/api_hash from my.telegram.org + phone + code (+ 2FA password).
The session is a Telethon StringSession stored only in the OS credential store.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import threading
from typing import Callable, Optional

from . import __version__
from .consent import DECLINED, OPTED_OUT, SUBSCRIBED, process_reply
from .keywords import classify_reply
from .secrets_store import API_HASH, SESSION, SecretStore
from .sender import (MAX_CAPTION, AccountRestricted, FloodWait, PeerFlood, RecipientError)
from .storage import Contact, Storage

log = logging.getLogger("tgb.telegram")


class LoginError(Exception):
    pass


class AsyncWorker:
    """A background thread running an asyncio loop; submit coroutines from the GUI thread."""

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._run, name="telegram-worker", daemon=True)
        self.thread.start()

    def _run(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def submit(self, coro) -> concurrent.futures.Future:
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def stop(self):
        self.loop.call_soon_threadsafe(self.loop.stop)


def _map_error(e: Exception) -> Exception:
    from telethon import errors as te
    if isinstance(e, (te.FloodWaitError, te.SlowModeWaitError)):
        return FloodWait(getattr(e, "seconds", 60))
    if isinstance(e, te.PeerFloodError):
        return PeerFlood(f"PEER_FLOOD ({type(e).__name__}): {e}")
    if isinstance(e, (te.UserDeactivatedBanError, te.AuthKeyUnregisteredError, te.SessionRevokedError,
                      te.AuthKeyDuplicatedError, te.UserDeactivatedError)):
        return AccountRestricted(type(e).__name__)
    if isinstance(e, te.UserIsBlockedError):
        return RecipientError("This person has blocked you")
    if isinstance(e, te.YouBlockedUserError):
        return RecipientError("You have blocked this person")
    if isinstance(e, te.UserPrivacyRestrictedError):
        return RecipientError("Their privacy settings don't allow messages")
    if isinstance(e, te.InputUserDeactivatedError):
        return RecipientError("Their Telegram account was deleted")
    if isinstance(e, ValueError):
        return RecipientError("Can't reach this person (ValueError): Telegram couldn't identify this chat "
                              "on this computer. Click Refresh from Telegram, then retry the not-delivered people "
                              "from History.")
    if isinstance(e, (te.PeerIdInvalidError, te.ChatWriteForbiddenError)):
        return RecipientError(f"Can't reach this person ({type(e).__name__})")
    return e


def _formatting_entities(text: str):
    """Stored text -> (plain text, [Telethon entities] or None). Never raises for odd input."""
    from . import formatting as fmt
    if not fmt.is_formatted(text):
        return text, None
    from telethon import types
    kinds = {"b": types.MessageEntityBold, "i": types.MessageEntityItalic,
             "u": types.MessageEntityUnderline, "s": types.MessageEntityStrike,
             "tt": types.MessageEntityCode}
    try:
        plain, spans = fmt.to_plain_and_spans(text)
    except Exception:  # defensive: send the visible text rather than fail
        log.exception("could not read message formatting; sending without formatting")
        return fmt.plain_text(text), None
    ents = [kinds[st](off, ln) for st, off, ln in spans if ln > 0]
    return plain, (ents or None)


class TelegramService:
    def __init__(self, storage: Storage, secrets: SecretStore, worker: Optional[AsyncWorker] = None):
        self.storage = storage
        self.secrets = secrets
        self.worker = worker or AsyncWorker()
        self.client = None
        self._phone = ""
        self._code_hash = ""
        self._reply_callback: Optional[Callable[[str, str], None]] = None
        self._activity_callback: Optional[Callable[[], None]] = None

    def submit(self, coro) -> concurrent.futures.Future:
        return self.worker.submit(coro)

    # ------------------------------------------------------------------ login
    def has_saved_credentials(self) -> bool:
        return bool(self.storage.get_setting("api_id") and self.secrets.get(API_HASH))

    def save_api_credentials(self, api_id: str, api_hash: str) -> None:
        api_id = (api_id or "").strip()
        api_hash = (api_hash or "").strip()
        if not api_id.isdigit():
            raise LoginError("api_id must be a number (from my.telegram.org)")
        if len(api_hash) != 32 or any(ch not in "0123456789abcdef" for ch in api_hash.lower()):
            raise LoginError("api_hash should be 32 letters/numbers (from my.telegram.org)")
        self.storage.set_setting("api_id", api_id)
        self.secrets.set(API_HASH, api_hash)

    async def connect(self) -> bool:
        """Connect with saved credentials. Returns True if already logged in."""
        from telethon import TelegramClient
        from telethon.sessions import StringSession
        api_id = self.storage.get_setting("api_id")
        api_hash = self.secrets.get(API_HASH)
        if not api_id or not api_hash:
            raise LoginError("Telegram API credentials are not set up yet")
        if self.client is None:
            self.client = TelegramClient(
                StringSession(self.secrets.get(SESSION) or ""), int(api_id), api_hash,
                device_model="OwnerIT Broadcast", system_version="Windows",
                app_version=__version__, flood_sleep_threshold=20)  # tiny waits auto; longer ones reach our handler
            self.client.parse_mode = None  # send text exactly as typed
        if not self.client.is_connected():
            await self.client.connect()
        ok = await self.client.is_user_authorized()
        if ok:
            self._install_listener()
        return ok

    async def send_code(self, phone: str) -> None:
        from telethon import errors as te
        self._phone = phone.strip().replace(" ", "")
        try:
            r = await self.client.send_code_request(self._phone)
        except te.PhoneNumberInvalidError:
            raise LoginError("That phone number doesn't look right. Include the country code, e.g. +1 425 555 0100.")
        except te.FloodWaitError as e:
            raise LoginError(f"Too many login attempts. Telegram says wait {e.seconds // 60 + 1} minutes.")
        self._code_hash = r.phone_code_hash
        self.storage.set_setting("phone", self._phone)

    async def sign_in_code(self, code: str) -> str:
        """Returns 'ok' or 'password' (2FA needed)."""
        from telethon import errors as te
        try:
            await self.client.sign_in(self._phone, code.strip().replace(" ", ""), phone_code_hash=self._code_hash)
        except te.SessionPasswordNeededError:
            return "password"
        except (te.PhoneCodeInvalidError, te.PhoneCodeEmptyError):
            raise LoginError("That code is not correct. Check the code Telegram sent you and try again.")
        except te.PhoneCodeExpiredError:
            raise LoginError("That code expired. Click 'Send code' again.")
        self._after_login()
        return "ok"

    async def sign_in_password(self, password: str) -> None:
        from telethon import errors as te
        try:
            await self.client.sign_in(password=password)
        except te.PasswordHashInvalidError:
            raise LoginError("Wrong two-step verification password.")
        self._after_login()

    def _after_login(self):
        self.secrets.set(SESSION, self.client.session.save())
        self._install_listener()
        log.info("logged in")

    async def me_name(self) -> str:
        me = await self.client.get_me()
        name = " ".join(x for x in (me.first_name, me.last_name) if x)
        return name or (me.username or "me")

    async def logout(self) -> None:
        try:
            if self.client:
                await self.client.log_out()
        finally:
            self.secrets.delete(SESSION)
            self.client = None
            log.info("logged out")

    async def disconnect(self) -> None:
        if self.client:
            await self.client.disconnect()

    # ------------------------------------------------------------------ dialogs
    TELEGRAM_SERVICE_ID = 777000  # the official "Telegram" notifications account
    LOOKUP_PAUSE = 0.35           # seconds between "last reply from them" lookups

    @classmethod
    def is_person_chat(cls, d) -> bool:
        """Open 1:1 chat with a real person: not a group/channel, bot, yourself, deleted account or Telegram."""
        ent = d.entity
        return bool(d.is_user and not getattr(ent, "bot", False) and not getattr(ent, "is_self", False)
                    and not getattr(ent, "deleted", False) and not getattr(ent, "support", False)
                    and getattr(ent, "id", None) != cls.TELEGRAM_SERVICE_ID)

    async def sync_dialogs(self, progress: Optional[Callable[[str], None]] = None) -> dict:
        """Load every open 1:1 chat with a real person and its activity times.

        * last message either way + its direction come free with the dialog list;
        * when the last message is ours, one small lookup finds their last reply
          (only if the chat changed since the previous sync; stops at the first FloodWait);
        * the latest incoming message is checked for STOP / YES replies.
        Never grants consent and never sends anything.
        """
        from telethon import errors as te
        added, actions = 0, {OPTED_OUT: 0, SUBSCRIBED: 0, DECLINED: 0}
        seen, lookups_ok, n = [], True, 0
        async for d in self.client.iter_dialogs():
            if not self.is_person_chat(d):
                continue
            ent = d.entity
            n += 1
            seen.append(ent.id)
            before = self.storage.find_contact(tg_id=ent.id)
            cid = self.storage.upsert_telegram_contact(ent.id, ent.first_name or "", ent.last_name or "",
                                                       ent.username or "", ent.phone or "")
            if before is None:
                added += 1
            self.storage.set_access_hash(cid, getattr(ent, "access_hash", None))
            m = d.message
            if m is None:
                self.storage.mark_reply_checked(cid)      # empty chat: they never wrote (confirmed Cold)
                continue
            date = m.date
            changed = before is None or (before.last_msg_id or 0) != m.id
            if m.out:
                self.storage.set_activity(cid, last_out=date, last_msg=date, last_msg_id=m.id)
                known = self.storage.get_contact(cid)
                unchecked = not (known and (known.reply_checked or known.last_in_at))
                if (changed or unchecked) and lookups_ok:
                    try:
                        theirs = await self.client.get_messages(ent, limit=1, from_user=ent)
                        if theirs:
                            self.storage.set_activity(cid, last_in=theirs[0].date)
                        self.storage.mark_reply_checked(cid)   # lookup ran: Hot or confirmed Cold
                        await asyncio.sleep(self.LOOKUP_PAUSE)
                    except te.FloodWaitError as e:
                        lookups_ok = False
                        log.warning("FloodWait %ss during reply lookups; skipping the rest this time", e.seconds)
                    except Exception as e:
                        log.warning("reply lookup failed: %s", type(e).__name__)
            else:
                self.storage.set_activity(cid, last_in=date, last_msg=date, last_msg_id=m.id)   # marks it checked
                if getattr(m, "message", ""):
                    res = process_reply(self.storage, cid, m.message, date)
                    if res:
                        actions[res] += 1
            if progress and n % 25 == 0:
                progress(f"Loading chats… {n}")
        closed = self.storage.mark_open_dialogs(seen)
        log.info("dialog sync: %d open chats, %d new, %d closed, actions=%s, lookups_ok=%s",
                 n, added, closed, actions, lookups_ok)
        return {"added": added, "open": n, "closed": closed, **actions}

    # ------------------------------------------------------------------ live STOP / YES listener
    def set_reply_callback(self, cb: Callable[[str, str], None]) -> None:
        self._reply_callback = cb

    def set_activity_callback(self, cb: Callable[[], None]) -> None:
        self._activity_callback = cb

    def _install_listener(self):
        from telethon import events
        if getattr(self, "_listener_installed", False):
            return
        self.client.add_event_handler(self._on_incoming, events.NewMessage(incoming=True,
                                                                           func=lambda e: e.is_private))
        self._listener_installed = True

    async def _on_incoming(self, event):
        try:
            text = event.raw_text or ""
            sender = await event.get_sender()
            if sender is None or getattr(sender, "bot", False) or getattr(sender, "is_self", False) \
                    or getattr(sender, "id", None) == self.TELEGRAM_SERVICE_ID:
                return
            cid = self.storage.upsert_telegram_contact(sender.id, sender.first_name or "", sender.last_name or "",
                                                       sender.username or "", getattr(sender, "phone", "") or "")
            self.storage.set_activity(cid, last_in=event.date, last_msg=event.date)
            if self._activity_callback:
                self._activity_callback()
            if classify_reply(text) is None:
                return
            res = process_reply(self.storage, cid, text, event.date)
            if not res:
                return
            reply = ""
            if res in (OPTED_OUT, DECLINED) and self.storage.get_bool("confirm_optout_reply"):
                reply = self.storage.get_setting("optout_confirm_text")
            elif res == SUBSCRIBED and self.storage.get_bool("subscribe_confirm_reply"):
                reply = self.storage.get_setting("subscribe_confirm_text")
            if reply:
                try:
                    await event.respond(reply)
                except Exception as e:
                    log.warning("could not send confirmation: %s", type(e).__name__)
            name = " ".join(x for x in (sender.first_name, sender.last_name) if x) or str(sender.id)
            if self._reply_callback:
                self._reply_callback(res, name)
        except Exception:
            log.exception("error handling incoming message")

    # ------------------------------------------------------------------ sending (MessagingClient)
    async def warm_entity_cache(self) -> int:
        """Before a send run: load the dialog list so Telethon knows every open chat, and remember
        each person's access_hash in our database. Returns how many chats were seen."""
        n = 0
        if self.client is None:
            return 0
        try:
            async for d in self.client.iter_dialogs():
                ent = d.entity
                n += 1
                tg_id = getattr(ent, "id", None)
                h = getattr(ent, "access_hash", None)
                if tg_id is None or h is None:
                    continue
                c = self.storage.find_contact(tg_id=tg_id)
                if c is not None:
                    self.storage.set_access_hash(c.id, h)
        except Exception as e:
            log.warning("could not load chats before sending: %s", type(e).__name__)
        return n

    async def _resolve(self, contact: Contact):
        from telethon import types
        # 1) the access_hash saved from the dialog list: works even when Telethon's cache is empty
        h = self.storage.get_access_hash(contact.id) if contact.id else None
        if contact.tg_id and h:
            return types.InputPeerUser(int(contact.tg_id), int(h))
        last_err: Exception = ValueError("no identifier")
        for ident in (contact.tg_id, contact.username, contact.phone):
            if not ident:
                continue
            try:
                return await self.client.get_input_entity(ident)
            except Exception as e:  # ValueError when not in cache / not found
                last_err = e
        raise last_err

    async def _resolve_again(self, contact: Contact):
        """After a ValueError: reload the dialogs once, then try the saved hash, id, username, phone."""
        await self.warm_entity_cache()
        fresh = self.storage.get_contact(contact.id) or contact
        return await self._resolve(fresh)

    async def send(self, contact: Contact, text: str, attachment_path: str = "",
                   attachment_kind: str = "") -> Optional[int]:
        try:
            return await self._send_once(contact, text, attachment_path, attachment_kind)
        except ValueError:
            # e.g. a saved access_hash went stale: reload the chats once and try again
            await self.warm_entity_cache()
            fresh = self.storage.get_contact(contact.id) or contact
            try:
                return await self._send_once(fresh, text, attachment_path, attachment_kind, retry=False)
            except ValueError as e:
                raise _map_error(e) from e
        except Exception as e:
            mapped = _map_error(e)
            if mapped is e:
                raise
            raise mapped from e

    async def _send_once(self, contact: Contact, text: str, attachment_path: str = "",
                         attachment_kind: str = "", retry: bool = True) -> Optional[int]:
        # Formatted messages carry a marker; turn them into plain text + Telegram formatting entities.
        # Unformatted messages are sent exactly as typed, as before (parse_mode stays None).
        text, entities = _formatting_entities(text)
        fmt_kw = {"formatting_entities": entities} if entities else {}
        try:
            try:
                peer = await self._resolve(contact)
            except ValueError:
                if not retry:
                    raise
                peer = await self._resolve_again(contact)
            if attachment_path:
                kwargs = {}
                if attachment_kind == "video":
                    kwargs["supports_streaming"] = True
                elif attachment_kind == "file":
                    kwargs["force_document"] = True
                if len(text) <= MAX_CAPTION:
                    m = await self.client.send_file(peer, attachment_path, caption=text or None,
                                                   **({"formatting_entities": entities} if entities and text else {}),
                                                   **kwargs)
                else:
                    await self.client.send_file(peer, attachment_path, **kwargs)
                    m = await self.client.send_message(peer, text, link_preview=True, **fmt_kw)
            else:
                m = await self.client.send_message(peer, text, link_preview=True, **fmt_kw)
            return getattr(m, "id", None)
        except (FloodWait, PeerFlood, AccountRestricted, RecipientError, ValueError):
            raise
        except Exception as e:
            mapped = _map_error(e)
            if mapped is e:
                raise
            raise mapped from e
