# Telegram API setup (one time, about 5 minutes)

The app talks to Telegram through Telegram's **official client API** (MTProto),
the same API the official desktop apps use. For that, Telegram requires an
**api_id** and **api_hash** tied to the account owner's phone number.

> Do this on a computer, signed in as the **same Telegram account** that will send
> the messages (the business owner's account).

## Steps

1. Go to **<https://my.telegram.org>**.
   `[Screenshot placeholder: my.telegram.org login page with phone field]`
2. Enter the phone number of the Telegram account, with country code
   (e.g. `+14255550100`), and click **Next**.
3. Telegram sends a confirmation code **inside the Telegram app** (not SMS).
   Type it on the website. *(This code is only for the website; it can't be used
   to log in to the account.)*
4. Click **API development tools**.
   `[Screenshot placeholder: my.telegram.org menu with "API development tools"]`
5. Fill the "Create new application" form:
   | Field | What to enter |
   |---|---|
   | App title | `OwnerIT Broadcast` (anything) |
   | Short name | `owneritbroadcast` (5 to 32 letters/numbers) |
   | URL | leave empty or `https://itfortheowner.com` |
   | Platform | **Desktop** |
   | Description | `Sends updates to my Telegram chats` |

   `[Screenshot placeholder: Create new application form]`
6. Click **Create application**. You'll see:
   - **App api_id**: a number like `1234567`
   - **App api_hash**: 32 letters/numbers like `0123456789abcdef0123456789abcdef`

   `[Screenshot placeholder: App configuration page with api_id and api_hash (blur them!)]`
7. Open OwnerIT Telegram Broadcast, type both into **Step 1 of 3**, and click **Next**.

## Keep them safe

* The **api_hash is a secret.** Don't email it, post it, or put it in a screenshot.
  The app stores it in **Windows Credential Manager** (Control Panel → Credential
  Manager → Windows Credentials → entries starting with *OwnerIT Telegram
  Broadcast*), not in a file.
* Each person/business should use **their own** api_id/api_hash. Don't share one
  between clients.

## Common problems

| Problem | Fix |
|---|---|
| my.telegram.org says **"ERROR"** when creating the app | Known Telegram quirk. Try a different browser, turn off VPN/ad-blockers, make the short name more unique, and try again later. |
| Code never arrives | It comes in the Telegram app from the "Telegram" chat, not by SMS. |
| "api_id must be a number" in the app | You pasted the hash into the id box, or added spaces. |

## Terms you're agreeing to

By creating an API app you accept Telegram's **API Terms of Service**
(<https://core.telegram.org/api/terms>). The main points relevant here are: no
spam or unsolicited bulk messages, and don't hide that messages come from you.
The app only messages people you already have an open chat with, sends slowly,
adds a STOP line and honors opt-outs. Even so, sending the same message to many
chats can be treated as spam, especially if people tap "Report spam", and the
account can be limited. Send things people actually want, and not too often.
