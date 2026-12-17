# User Guide: OwnerIT Telegram Broadcast

*For the person sending the messages. No technical knowledge needed.*

The app sends **one message to all of your open Telegram chats** (or just the
ones you pick), one person at a time, from your own Telegram account. You don't
need a channel. People see the message coming from you, in the chat they
already have with you.

Everyday use is five steps: **open the app → type → choose who → Preview → Send.**

> Pictures in this guide come from the app's **demo mode** (fake names, nothing
> is sent). Your screen will show your own chats.

---

## ⚠ Read this first: keeping your Telegram account safe

Telegram can restrict an account that sends the same message to lots of people,
just like it took your channels down. Two things trigger it most:

- **Many people tapping "Report spam"** on your message.
- **Sending too fast** (lots of messages in a short time).

**This app can't make that risk zero.** It lowers the risk like this:

1. **It goes one person at a time, spread over hours.** In **Settings** you choose
    **Messages per day** and **Send over (hours)** (default **40 a day over 8 hours**).
    The app works out the waits itself: about one message every 9 to 15 minutes, with
    random variation, and a longer break every 15 to 20 messages. It never goes
    closer than **90 seconds** between messages, whatever you type. That slow pace is
    on purpose. Leave the app open and do something else. Anything left over
    continues **automatically the next day** while the app is open.
2. **It greets each person by name** (`{first_name}`) so messages aren't all
    identical.
3. **It adds "Reply STOP to unsubscribe."** Anyone who replies **STOP** is
    removed automatically and never messaged again. That's much better than them
    tapping "Report spam".
4. **It stops and backs off if Telegram warns us.** If Telegram says the account is
    sending too much (**PEER_FLOOD**), the app stops everything and pauses sending
    (48 hours by default; you can change it in Settings). It also **lowers your daily
    limit to about half of what went out that day** (never below 10), for example
    "Telegram flagged the account after 40 today. Daily limit lowered to 20 to protect
    it." After 3 clean days of sending it raises the limit again, about 20% a day, but
    never above the number you set. Don't try to get around this.
    **Telegram, not this app, decides how many messages your account can send.** Cold
    chats (people who haven't written to you lately or don't have you saved) trip it
    fastest, so keep those numbers small.
5. **You see a preview first.** Nothing is sent until you check it and click Send.

**Tips that help the most:**
- Send to everyone only for things people actually want: a real sale, real news.
  Don't blast everyone every day.
- For follow-ups, use the **"They haven't replied in…"** filter (Step 3) so you
  only message the people you mean to.
- **Back up your network every week** (Step 6). If anything happens to your
  Telegram account, you still have everyone's details.

---

## Step 1: Open the app and log in (first time only)

1. Double-click **OwnerIT Telegram Broadcast** on your desktop.
2. Type the two "app keys" (**api_id** and **api_hash**). Whoever set up the app
    for you will give you these, or see *TELEGRAM_API_SETUP.md*. Click **Next**.

    ![Login: app keys](img/01_login_keys.png)

3. Type **your phone number** with the country code (e.g. `+1 425 555 0100`) and
    click **Send me a code**.

    ![Login: phone](img/02_login_phone.png)

4. Open Telegram on your phone. You'll get a message from **Telegram** with a
    code. Type it in and click **Log in**.

    ![Login: code](img/03_login_code.png)

5. If you set a **two-step verification password** in Telegram, the app asks for
    it next.

*You only do this once. Next time the app opens already logged in.*

> 🔒 Never give the login code to anyone, including someone claiming to be from
> Telegram or Owner IT.

After you log in, the app loads your chats. The first time can take a minute or
two if you have hundreds. It lists **one-to-one chats with people only**: no
groups, channels, bots, or deleted accounts.

---

## Step 2: Send a message to everyone (the everyday part)

1. Click the **✉ Send announcement** tab.
2. **Type your message** on the left.
    - Click **+ First name** to greet each person by name.
    - To make text **bold**, *italic*, underlined or ~~struck through~~: select the text, then click
      **Bold**, **Italic**, **Underline** or **Strikethrough** above the message box (or press Ctrl+B,
      Ctrl+I or Ctrl+U). Click the same button again to undo it. **Clear formatting** removes it.
      The Preview shows the formatting exactly as people will see it.
    - **Monospace** makes text fixed-width (good for codes and prices). **Font ▾** changes the look of
      the selected text (or the whole message) with styled letters such as 𝐀𝐁𝐂, 𝓐𝓑𝓒 or ᴀʙᴄ; pick
      **Normal** to change it back. `{first_name}` is never changed. **Clear formatting** also turns
      styled letters back to normal.
    - **😊 Emoji** opens a small emoji picker. Click an emoji to add it where the cursor is.
    - Click **📎 Add photo / video / file** to attach something (optional).
    - Leave **"Reply STOP to unsubscribe"** ticked.
3. On the right, **Show:** is set to **Everyone in my chats**, and everyone is
    already ticked. Untick anyone you want to skip. People who opted out are shown
    in grey and **left out automatically**.
    - **Sort by:** changes the order of the list (most recent activity, oldest activity, most recent
      reply, longest since they replied, name A → Z or Z → A). Messages are sent in the order shown.
    - Under the list you see **Estimated send time** for the people who are ticked.
4. Click **Preview & Send…**

![Send tab](img/04_send_tab.png)

5. The preview shows **exactly what people will see**, how many will get it,
    who is left out, and how long it will take. If anything looks wrong, click
    **Back to edit**.

    ![Preview](img/05_preview.png)

6. Tick **"I checked the message and the number of people. Send it."** and
    click **Send**.

That's it.

---

### Hot and Cold people

Next to **Hot / Cold:** you can choose **All**, **Hot only** or **Cold only**.

* **Hot** = they've messaged you before (at least once, ever).
* **Cold** = they never have.
* **Unknown** = the app couldn't check yet. This happens when Telegram asked the app to slow down
  (FloodWait) while it was looking up replies, or before the first **Refresh from Telegram** after
  updating. Unknown people are **not** treated as Cold: they show as "Unknown", are counted separately,
  and are left out of both "Hot only" and "Cold only". Click **🔄 Refresh from Telegram** to check them.

The counts next to the choice look like *Hot 312 · Cold 879*. Each person in the list, and in the
preview before sending, has a **Hot**, **Cold** or **Unknown** tag. The choice works together with
**Show:**, **Sort by:** and the automatic opt-out exclusion, and messages are still sent in the
**Sort by** order. Like the **Show:** choice, it lasts until you close the app.

**Telegram is much stricter about messaging Cold contacts.** Prefer Hot people, and keep Cold sends small.

### Picking several people at once

In the list of people (Send and Ask tabs):

* **Ctrl+click** adds or removes one person from the highlight. **Shift+click** highlights a whole range.
  **Ctrl+A** highlights everyone shown.
* Press **Space** to tick or untick everyone highlighted. Or **right-click** and choose **Tick selected**,
  **Untick selected**, **Tick all visible** or **Untick all visible**.
* Clicking the checkbox of a highlighted person applies the same tick to everyone highlighted.

"Highlighted" only marks rows; the **tick** is what decides who gets the message. People who opted out stay
greyed out and can never be ticked. The selected count and the estimated send time update as you go.

## Step 3: Follow up with people who went quiet

Use this when a conversation went stale and you want to check in.

1. On the **✉ Send announcement** tab, change **Show:** to one of these:
    - **They haven't replied in…**: they haven't messaged you in that many
     days (or never have).
    - **No messages either way in…**: nobody has written in that chat for
     that many days.
    - **I haven't messaged them in…**: you haven't written to them in that
     many days.
2. Pick the number of days: **7, 14, 30, 60 or 90**, or type your own number.
3. The list now shows just those people, all ticked. Each line shows
    **last reply** (when they last wrote to you) and **last message** (either way).
4. Type your follow-up, then **Preview & Send…** like in Step 2.

![Stale follow-up filter](img/04b_send_stale_filter.png)

Other **Show:** option: **Only people who said YES** (see Step 7, optional).

---

## Step 4: Watch it send (or don't)

A small window shows who got the message ✅ and who didn't ❌.

![Sending progress](img/06_progress.png)

- **⏸ Pause / ▶ Resume**: take a break at any time.
- **✖ Cancel**: stop. People not reached yet won't get it.
- **Hide (keeps sending)**: close the window; sending continues. Leave the app open.
- The countdown between messages is normal. It's what keeps your account safe.

If you close the whole app while it's sending, it **pauses**. Next time, go to
**History → Resume**. Nobody gets the message twice.

**Common "not delivered" reasons:** the person blocked you, deleted their
account, or their privacy settings block messages. There's nothing to fix.

---

## Step 5: Your people list

The **👥 People** tab shows everyone, with **Last reply from them**, **Last
message**, and a status:

- **Open chat**: you have a chat with them, so they can get your messages
- **Opted out**: replied STOP (or you opted them out), never messaged again
- **Said YES**: optional, see Step 7

![People tab](img/08_people_tab.png)

Click a column title to sort, for example by **Last reply from them**.

Buttons:

- **🔄 Refresh from Telegram**: load new chats, update the "last reply" times,
  and pick up STOP replies.
- **Opt out**: someone asked you to stop.
- **Edit details…**: add their **email** or **other contact** (WhatsApp, Signal,
  Instagram). That's your backup if Telegram ever restricts you.
- **Import CSV / Export CSV**: open your list in Excel or Google Sheets.

---

## Step 6: Back up your network (every week)

Click **💾 Backup my network** (top right). Pick a folder, ideally a USB
stick, OneDrive, or Google Drive, or email the file to yourself.

The file has everyone's name, **Telegram @username**, Telegram ID, phone (if
Telegram shares it), any email or other contact you added, and who opted out.
If your Telegram account is ever restricted or lost, you still have your network.

A yellow reminder appears if you haven't backed up in 7 days.

---

## Step 7 (optional): Ask people if they want your updates

You **don't need this to send**. It's an extra that helps:

- People who said YES almost never tap "Report spam".
- You can choose **Show: Only people who said YES** for your most important messages.

How:

1. Click the **🙋 Ask for permission** tab.
2. Edit the question if you like (it must mention **YES** and **STOP**).
3. Tick who to ask, then **Preview & Start asking…**

![Ask for permission tab](img/07_ask_tab.png)

**What happens next:**

- The app asks about **30 people a day**, slowly, and each person only once.
- A **YES** reply marks them "Said YES". **STOP** or **no** opts them out.
- You can also mark someone yourself: People tab → **Mark as said YES…** (write
  a short note about how they told you).

  ![Mark as said YES](img/09_mark_subscribed.png)

---

## History

The **🕘 History** tab lists everything you've sent: when, what, and how many
got it. The newest row is highlighted automatically. Double-click a line to see each person's result. **Send again (copy
text)** puts an old message back in the editor.

**Retry 'not delivered' (unreachable)** (new in v1.1.6) tries again for the people in that
broadcast who were *not delivered* with "Can't reach this person (ValueError)". Select the
broadcast in History, click that button and confirm. Only those people are tried again; people
who already got the message are never sent it twice. Before sending, you can also click
**🔄 Refresh from Telegram** on the People tab.

![History tab](img/10_history_tab.png)

## Saved groups

On the Send tab, tick some people and click **Save as group** (e.g. "VIP
customers"). Next time, pick the group from the drop-down to select them again.
People who opted out are left out automatically.

---

## If something goes wrong

| You see | What it means / what to do |
|---|---|
| Red banner: *"Telegram limited this account…"* | Telegram thinks you sent too much. Sending is paused (48 h by default) and the daily limit was lowered. In Telegram, message **@SpamBot** to check. Only use **Settings → Telegram limit protection → Clear pause…** after @SpamBot says the account is fine. Send to fewer people, less often, next time. |
| *"Telegram asked us to wait…"* | Normal slow-down. The app waits by itself, or pauses if the wait is long. Resume later from History. |
| *"Daily limit reached… continues tomorrow"* | Working as designed. Leave the app open tomorrow. |
| Someone isn't in the list | They have no open chat with you, they opted out, or the **Show:** filter hides them. Try **Show: Everyone in my chats** and **🔄 Refresh from Telegram**. |
| *"Can't connect"* | Check your internet, then **Settings → Log in again**. |
| Login code doesn't arrive | Look in the Telegram app (not SMS) for a message from "Telegram". Wait a few minutes before trying again. |
| "Can't reach this person (ValueError)" | The app couldn't identify that chat on this computer. Click **🔄 Refresh from Telegram**, then in **History** select the broadcast and click **Retry 'not delivered' (unreachable)**. |
| Anything else | **Help → Open log folder** and send the newest `app.log` to Owner IT. (It never contains your codes or passwords.) |

## Settings (usually leave alone)

The **⚙ Settings** tab has the sending pace, the Telegram limit protection, the
unsubscribe line, the short automatic replies sent when someone says YES or STOP,
and an optional switch **"Only send announcements to people who said YES"** (off by
default). **Restore safe defaults** puts everything back.

* **Pacing: Automatic (recommended).** Type **Messages per day** and **Send over
  (hours)** (1 to 24, default 8). A line under the boxes says what that means, for
  example *"About 1 message every 9–15 min, break every 20, done in ~8 hr"*. If
  your numbers would put messages closer than 90 seconds apart, you see a warning and
  the number is lowered to what fits. The estimated send times on the Send and Ask
  tabs, in the preview and in the progress window use these automatic numbers.
* **Pacing: Manual (advanced).** The old fields (wait between messages, break every N,
  break length). Nothing is lost if you switch back and forth.
* **Telegram limit protection.** The lines under it are shown separately for **Announcements** and **Permission requests**. They change straight away when you change **Messages per day** or untick the automatic lowering, and say *Not saved yet* until you click **Save settings**. After saving, a green **Settings saved** note appears next to the button. Shows the daily limit in force right now and why.
  After a PEER_FLOOD it drops to about half of that day's messages (minimum 10), then
  rises about 20% per clean day after 3 clean days, never above your own number.
  **Use my own daily limit again** overrides it, and you can switch it off. That button also saves any changes you typed in Settings but didn't save yet, and the Send tab uses your own number straight away. Changes typed in Settings are also saved for you when you leave the Settings tab, when you click Preview, and when you close the app, so the Send tab never keeps an old number.
  **Pause sending for this long after a flag** (1 to 72 hours, default 48) sets the
  cooldown, and **Clear pause…** lifts it early. Check **@SpamBot** in Telegram first.
* **Telegram flag log.** Every time Telegram flags the account, the app writes down the
  details: date and time, which broadcast and type, how many went out in that run and
  that day, how long after the first send, the last person who got a message and the
  one it failed on (name and chat id), the pacing in effect, the exact Telegram error
  text, the pause applied and the new daily limit. They are listed newest first under
  **Telegram limit protection**, with a one-line summary above (for example *"3 flags so
  far. Last: Dec 14 7:12 AM after 40 messages (40 today, 1 hr 52 min in)."*). **Export
  CSV…** saves the whole log as a spreadsheet you can send to support.

![Settings](img/11_settings_tab.png)

**Log out of Telegram** removes this computer's access. Your lists and history stay.

## Try it without sending anything

Start the app from the **Demo (practice, sends nothing)** shortcut in the Start
menu (or run `TelegramBroadcast.exe --demo`) to practice with fake contacts.
Nothing is sent to Telegram in demo mode.
