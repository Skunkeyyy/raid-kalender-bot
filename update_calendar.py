#!/usr/bin/env python3
"""Aktualisiert die Raidkalender-Nachricht in Discord.

Liest die Raid-Helper-Events aus den Raid-Channels (10er/20er/40er), baut daraus
eine Übersicht und bearbeitet die Kalendernachricht des Bots (oder postet sie
beim ersten Lauf). Nutzt nur die Python-Standardbibliothek.

Umgebungsvariablen (siehe README.md):
  DISCORD_BOT_TOKEN   Token des Bots (Secret)
  GUILD_ID            Server-ID
  CHANNEL_10          Channel-ID 10er-raid
  CHANNEL_20          Channel-ID 20er-raid
  CHANNEL_40          Channel-ID 40er-raid
  CALENDAR_CHANNEL_ID Channel-ID des Raidkalenders
Optional:
  RAID_HELPER_BOT_ID  Standard 579155972115660803
  CALENDAR_URL        Link zum Raid-Helper-Kalender
  GRACE_HOURS         Wie lange ein begonnener Raid noch gelistet wird (Standard 3)
  DEBUG=1             Gibt die gefundenen Nachrichten aus (zum Prüfen des Formats)
  DRY_RUN=1           Nur ausgeben, nichts in Discord ändern
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

API = "https://discord.com/api/v10"
MARKER = "RAIDKALENDER"          # steht in der ersten Zeile der Kalendernachricht
MAX_PER_CATEGORY = 10            # Schutz vor dem 2000-Zeichen-Limit
TS_RE = re.compile(r"<t:(\d{9,11})(?::[a-zA-Z])?>")

CATEGORIES = [
    ("CHANNEL_10", "1️⃣0️⃣ 10er-Raids"),
    ("CHANNEL_20", "2️⃣0️⃣ 20er-Raids"),
    ("CHANNEL_40", "4️⃣0️⃣ 40er-Raids"),
]


def env(name, default=None, required=False):
    value = os.environ.get(name, default)
    if required and not value:
        sys.exit(f"Fehlende Einstellung: {name}")
    return value


def api(method, path, token, body=None):
    """Einfacher Discord-REST-Aufruf mit Wiederholung bei Rate-Limit."""
    url = API + path
    data = json.dumps(body).encode() if body is not None else None
    for attempt in range(4):
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", f"Bot {token}")
        req.add_header("User-Agent", "DiscordBot (raid-kalender-bot, 1.0)")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as err:
            if err.code == 429:
                retry = 2.0
                try:
                    retry = float(json.loads(err.read()).get("retry_after", 2.0))
                except Exception:
                    pass
                time.sleep(retry + 0.5)
                continue
            detail = err.read().decode(errors="replace")[:300]
            sys.exit(f"Discord-Fehler {err.code} bei {method} {path}: {detail}")
    sys.exit(f"Zu viele Rate-Limits bei {method} {path}")


def embed_text(embed):
    """Alle Texte eines Embeds als ein String (zum Suchen nach Zeitstempeln)."""
    parts = [embed.get("title", ""), embed.get("description", "")]
    for field in embed.get("fields", []) or []:
        parts += [field.get("name", ""), field.get("value", "")]
    footer = embed.get("footer") or {}
    parts.append(footer.get("text", ""))
    return "\n".join(p for p in parts if p)


def clean_title(title):
    """Titel für die Übersicht aufräumen."""
    title = re.sub(r"[\[\]]", "", title)           # eckige Klammern brechen Links
    title = re.sub(r"<a?:\w+:\d+>", "", title)     # eigene Emojis entfernen
    title = re.sub(r"<(?:@[&!]?|#)\d+>", "", title)  # Erwähnungen (Rollen, Nutzer, Kanäle) entfernen
    title = title.replace("*", "").replace("_", " ")
    title = re.sub(r"\s+", " ", title).strip()
    return title


def read_events(token, guild_id, channel_id, raid_helper_id, debug=False):
    """Liest die Raid-Helper-Events eines Channels."""
    messages = api("GET", f"/channels/{channel_id}/messages?limit=100", token)
    events = []
    if debug:
        print(f"=== Channel {channel_id}: {len(messages or [])} Nachrichten ===")
    for msg in messages or []:
        author = msg.get("author", {})
        embeds = msg.get("embeds", []) or []
        if debug:
            print(f"--- Nachricht {msg['id']} | Autor {author.get('id')} "
                  f"({author.get('username')}, bot={author.get('bot')}) | "
                  f"Embeds: {len(embeds)} | Komponenten: {len(msg.get('components') or [])}")
            print("Inhalt:", (msg.get("content") or "")[:300])
            for emb in embeds:
                print("Embed:", json.dumps(emb, ensure_ascii=False)[:1500])
            if msg.get("components"):
                print("Komponenten:", json.dumps(msg["components"], ensure_ascii=False)[:800])
        if not author.get("bot"):
            continue
        # Alle Texte der Nachricht (Embeds, Inhalt, Komponenten) nach Zeitstempeln durchsuchen.
        texts = [embed_text(e) for e in embeds]
        texts.append(msg.get("content") or "")
        texts.append(json.dumps(msg.get("components") or [], ensure_ascii=False))
        text = "\n".join(t for t in texts if t)
        match = TS_RE.search(text)
        if not match:
            if debug:
                print("(kein Zeitstempel gefunden, übersprungen)")
            continue
        title = embeds[0].get("title", "") if embeds else ""
        if not title:
            title = (msg.get("content") or "").split("\n")[0]
        title = clean_title(title)
        if not title and embeds:
            title = clean_title((embeds[0].get("description") or "").split("\n")[0])[:60]
        events.append({
            "title": title or "Raid",
            "ts": int(match.group(1)),
            "url": f"https://discord.com/channels/{guild_id}/{channel_id}/{msg['id']}",
        })
    return events


def build_body(groups, calendar_url, now, grace_hours, max_per=MAX_PER_CATEGORY):
    lines = [
        f"# 🗓️ {MARKER}",
        "",
        "📅 **Gesamtkalender mit allen Terminen:**",
        f"👉 [Raid-Helper Kalender öffnen](<{calendar_url}>)",
        "",
        "━━━━━━━━━━━━━━━━━━━━━━",
    ]
    for label, events in groups:
        upcoming = sorted(
            (e for e in events if e["ts"] >= now - grace_hours * 3600),
            key=lambda e: e["ts"],
        )
        lines += ["", f"## {label}"]
        if not upcoming:
            lines.append("*Aktuell keine Termine geplant.*")
            continue
        for e in upcoming[:max_per]:
            lines.append(f"⚔️ [{e['title']}](<{e['url']}>) · <t:{e['ts']}:F> · <t:{e['ts']}:R>")
        if len(upcoming) > max_per:
            lines.append(f"*… und {len(upcoming) - max_per} weitere im Kalender.*")
    lines += [
        "",
        "━━━━━━━━━━━━━━━━━━━━━━",
        "",
        "ℹ️ **So funktioniert's:** Klick auf den Raid, um dich im jeweiligen Event anzumelden.",
        "",
        "ℹ️ **Aktualisierung:** Der Kalender wird automatisch etwa alle 5 Minuten aktualisiert.",
    ]
    return "\n".join(lines)


def find_own_message(token, channel_id, bot_id):
    messages = api("GET", f"/channels/{channel_id}/messages?limit=50", token)
    for msg in messages or []:
        if msg.get("author", {}).get("id") == bot_id and MARKER in msg.get("content", ""):
            return msg
    return None


def main():
    token = env("DISCORD_BOT_TOKEN", required=True)
    guild_id = env("GUILD_ID", required=True)
    calendar_channel = env("CALENDAR_CHANNEL_ID", required=True)
    raid_helper_id = env("RAID_HELPER_BOT_ID", "579155972115660803")
    calendar_url = env("CALENDAR_URL", f"https://raid-helper.xyz/calendar/{guild_id}")
    grace = float(env("GRACE_HOURS", "3"))
    debug = env("DEBUG") == "1"
    dry = env("DRY_RUN") == "1"

    groups = []
    for var, label in CATEGORIES:
        channel_id = env(var, required=True)
        groups.append((label, read_events(token, guild_id, channel_id, raid_helper_id, debug)))

    now = int(time.time())
    # Bei vielen Terminen schrittweise kürzen, bis die Nachricht ins 2000-Zeichen-Limit passt.
    for limit in range(MAX_PER_CATEGORY, 0, -1):
        body = build_body(groups, calendar_url, now, grace, limit)
        full = f"{body}\n🔄 *Zuletzt aktualisiert:* <t:{now}:f>"
        if len(full) <= 2000:
            break
    else:
        sys.exit(f"Nachricht zu lang ({len(full)} Zeichen), auch mit 1 Termin pro Kategorie.")

    if dry:
        print(full)
        return

    me = api("GET", "/users/@me", token)
    existing = find_own_message(token, calendar_channel, me["id"])
    payload = {"content": full, "flags": 4, "allowed_mentions": {"parse": []}}  # 4 = keine Link-Vorschau

    if existing is None:
        api("POST", f"/channels/{calendar_channel}/messages", token, payload)
        print("Kalendernachricht neu gepostet. Bitte im Channel anpinnen.")
    elif existing["content"].rsplit("\n", 1)[0] == body:
        print("Keine Änderung, nichts zu tun.")
    else:
        api("PATCH", f"/channels/{calendar_channel}/messages/{existing['id']}", token, payload)
        print("Kalendernachricht aktualisiert.")


if __name__ == "__main__":
    main()
#!/usr/bin/env python3
"""Aktualisiert die Raidkalender-Nachricht in Discord.

Liest die Raid-Helper-Events aus den Raid-Channels (10er/20er/40er), baut daraus
eine Übersicht und bearbeitet die Kalendernachricht des Bots (oder postet sie
beim ersten Lauf). Nutzt nur die Python-Standardbibliothek.

Umgebungsvariablen (siehe README.md):
  DISCORD_BOT_TOKEN   Token des Bots (Secret)
  GUILD_ID            Server-ID
  CHANNEL_10          Channel-ID 10er-raid
  CHANNEL_20          Channel-ID 20er-raid
  CHANNEL_40          Channel-ID 40er-raid
  CALENDAR_CHANNEL_ID Channel-ID des Raidkalenders
Optional:
  RAID_HELPER_BOT_ID  Standard 579155972115660803
  CALENDAR_URL        Link zum Raid-Helper-Kalender
  GRACE_HOURS         Wie lange ein begonnener Raid noch gelistet wird (Standard 3)
  DEBUG=1             Gibt die gefundenen Nachrichten aus (zum Prüfen des Formats)
  DRY_RUN=1           Nur ausgeben, nichts in Discord ändern
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

API = "https://discord.com/api/v10"
MARKER = "RAIDKALENDER"          # steht in der ersten Zeile der Kalendernachricht
MAX_PER_CATEGORY = 10            # Schutz vor dem 2000-Zeichen-Limit
TS_RE = re.compile(r"<t:(\d{9,11})(?::[a-zA-Z])?>")

CATEGORIES = [
    ("CHANNEL_10", "1️⃣0️⃣ 10er-Raids"),
    ("CHANNEL_20", "2️⃣0️⃣ 20er-Raids"),
    ("CHANNEL_40", "4️⃣0️⃣ 40er-Raids"),
]


def env(name, default=None, required=False):
    value = os.environ.get(name, default)
    if required and not value:
        sys.exit(f"Fehlende Einstellung: {name}")
    return value


def api(method, path, token, body=None):
    """Einfacher Discord-REST-Aufruf mit Wiederholung bei Rate-Limit."""
    url = API + path
    data = json.dumps(body).encode() if body is not None else None
    for attempt in range(4):
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", f"Bot {token}")
        req.add_header("User-Agent", "DiscordBot (raid-kalender-bot, 1.0)")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as err:
            if err.code == 429:
                retry = 2.0
                try:
                    retry = float(json.loads(err.read()).get("retry_after", 2.0))
                except Exception:
                    pass
                time.sleep(retry + 0.5)
                continue
            detail = err.read().decode(errors="replace")[:300]
            sys.exit(f"Discord-Fehler {err.code} bei {method} {path}: {detail}")
    sys.exit(f"Zu viele Rate-Limits bei {method} {path}")


def embed_text(embed):
    """Alle Texte eines Embeds als ein String (zum Suchen nach Zeitstempeln)."""
    parts = [embed.get("title", ""), embed.get("description", "")]
    for field in embed.get("fields", []) or []:
        parts += [field.get("name", ""), field.get("value", "")]
    footer = embed.get("footer") or {}
    parts.append(footer.get("text", ""))
    return "\n".join(p for p in parts if p)


def clean_title(title):
    """Titel für die Übersicht aufräumen."""
    title = re.sub(r"[\[\]]", "", title)           # eckige Klammern brechen Links
    title = re.sub(r"<a?:\w+:\d+>", "", title)     # eigene Emojis entfernen
    title = re.sub(r"<(?:@[&!]?|#)\d+>", "", title)  # Erwähnungen (Rollen, Nutzer, Kanäle) entfernen
    title = title.replace("*", "").replace("_", " ")
    title = re.sub(r"\s+", " ", title).strip()
    return title


def read_events(token, guild_id, channel_id, raid_helper_id, debug=False):
    """Liest die Raid-Helper-Events eines Channels."""
    messages = api("GET", f"/channels/{channel_id}/messages?limit=100", token)
    events = []
    if debug:
        print(f"=== Channel {channel_id}: {len(messages or [])} Nachrichten ===")
    for msg in messages or []:
        author = msg.get("author", {})
        embeds = msg.get("embeds", []) or []
        if debug:
            print(f"--- Nachricht {msg['id']} | Autor {author.get('id')} "
                  f"({author.get('username')}, bot={author.get('bot')}) | "
                  f"Embeds: {len(embeds)} | Komponenten: {len(msg.get('components') or [])}")
            print("Inhalt:", (msg.get("content") or "")[:300])
            for emb in embeds:
                print("Embed:", json.dumps(emb, ensure_ascii=False)[:1500])
            if msg.get("components"):
                print("Komponenten:", json.dumps(msg["components"], ensure_ascii=False)[:800])
        if not author.get("bot"):
            continue
        # Alle Texte der Nachricht (Embeds, Inhalt, Komponenten) nach Zeitstempeln durchsuchen.
        texts = [embed_text(e) for e in embeds]
        texts.append(msg.get("content") or "")
        texts.append(json.dumps(msg.get("components") or [], ensure_ascii=False))
        text = "\n".join(t for t in texts if t)
        match = TS_RE.search(text)
        if not match:
            if debug:
                print("(kein Zeitstempel gefunden, übersprungen)")
            continue
        title = embeds[0].get("title", "") if embeds else ""
        if not title:
            title = (msg.get("content") or "").split("\n")[0]
        title = clean_title(title)
        if not title and embeds:
            title = clean_title((embeds[0].get("description") or "").split("\n")[0])[:60]
        events.append({
            "title": title or "Raid",
            "ts": int(match.group(1)),
            "url": f"https://discord.com/channels/{guild_id}/{channel_id}/{msg['id']}",
        })
    return events


def build_body(groups, calendar_url, now, grace_hours, max_per=MAX_PER_CATEGORY):
    lines = [
        f"# 🗓️ {MARKER}",
        "",
        "📅 **Gesamtkalender mit allen Terminen:**",
        f"👉 [Raid-Helper Kalender öffnen](<{calendar_url}>)",
        "",
        "━━━━━━━━━━━━━━━━━━━━━━",
    ]
    for label, events in groups:
        upcoming = sorted(
            (e for e in events if e["ts"] >= now - grace_hours * 3600),
            key=lambda e: e["ts"],
        )
        lines += ["", f"## {label}"]
        if not upcoming:
            lines.append("*Aktuell keine Termine geplant.*")
            continue
        for e in upcoming[:max_per]:
            lines.append(f"⚔️ [{e['title']}](<{e['url']}>) · <t:{e['ts']}:F> · <t:{e['ts']}:R>")
        if len(upcoming) > max_per:
            lines.append(f"*… und {len(upcoming) - max_per} weitere im Kalender.*")
    lines += [
        "",
        "━━━━━━━━━━━━━━━━━━━━━━",
        "",
        "ℹ️ **So funktioniert's:** Klick auf den Raid, um dich im jeweiligen Event anzumelden.",
        "",
        "ℹ️ **Aktualisierung:** Der Kalender wird automatisch etwa alle 5 Minuten aktualisiert.",
    ]
    return "\n".join(lines)


def find_own_message(token, channel_id, bot_id):
    messages = api("GET", f"/channels/{channel_id}/messages?limit=50", token)
    for msg in messages or []:
        if msg.get("author", {}).get("id") == bot_id and MARKER in msg.get("content", ""):
            return msg
    return None


def main():
    token = env("DISCORD_BOT_TOKEN", required=True)
    guild_id = env("GUILD_ID", required=True)
    calendar_channel = env("CALENDAR_CHANNEL_ID", required=True)
    raid_helper_id = env("RAID_HELPER_BOT_ID", "579155972115660803")
    calendar_url = env("CALENDAR_URL", f"https://raid-helper.xyz/calendar/{guild_id}")
    grace = float(env("GRACE_HOURS", "3"))
    debug = env("DEBUG") == "1"
    dry = env("DRY_RUN") == "1"

    groups = []
    for var, label in CATEGORIES:
        channel_id = env(var, required=True)
        groups.append((label, read_events(token, guild_id, channel_id, raid_helper_id, debug)))

    now = int(time.time())
    # Bei vielen Terminen schrittweise kürzen, bis die Nachricht ins 2000-Zeichen-Limit passt.
    for limit in range(MAX_PER_CATEGORY, 0, -1):
        body = build_body(groups, calendar_url, now, grace, limit)
        full = f"{body}\n🔄 *Zuletzt aktualisiert:* <t:{now}:f>"
        if len(full) <= 2000:
            break
    else:
        sys.exit(f"Nachricht zu lang ({len(full)} Zeichen), auch mit 1 Termin pro Kategorie.")

    if dry:
        print(full)
        return

    me = api("GET", "/users/@me", token)
    existing = find_own_message(token, calendar_channel, me["id"])
    payload = {"content": full, "flags": 4, "allowed_mentions": {"parse": []}}  # 4 = keine Link-Vorschau

    if existing is None:
        api("POST", f"/channels/{calendar_channel}/messages", token, payload)
        print("Kalendernachricht neu gepostet. Bitte im Channel anpinnen.")
    elif existing["content"].rsplit("\n", 1)[0] == body:
        print("Keine Änderung, nichts zu tun.")
    else:
        api("PATCH", f"/channels/{calendar_channel}/messages/{existing['id']}", token, payload)
        print("Kalendernachricht aktualisiert.")


if __name__ == "__main__":
    main()
#!/usr/bin/env python3
"""Aktualisiert die Raidkalender-Nachricht in Discord.

Liest die Raid-Helper-Events aus den Raid-Channels (10er/20er/40er), baut daraus
eine Übersicht und bearbeitet die Kalendernachricht des Bots (oder postet sie
beim ersten Lauf). Nutzt nur die Python-Standardbibliothek.

Umgebungsvariablen (siehe README.md):
  DISCORD_BOT_TOKEN   Token des Bots (Secret)
  GUILD_ID            Server-ID
  CHANNEL_10          Channel-ID 10er-raid
  CHANNEL_20          Channel-ID 20er-raid
  CHANNEL_40          Channel-ID 40er-raid
  CALENDAR_CHANNEL_ID Channel-ID des Raidkalenders
Optional:
  RAID_HELPER_BOT_ID  Standard 579155972115660803
  CALENDAR_URL        Link zum Raid-Helper-Kalender
  GRACE_HOURS         Wie lange ein begonnener Raid noch gelistet wird (Standard 3)
  DEBUG=1             Gibt die gefundenen Nachrichten aus (zum Prüfen des Formats)
  DRY_RUN=1           Nur ausgeben, nichts in Discord ändern
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

API = "https://discord.com/api/v10"
MARKER = "RAIDKALENDER"          # steht in der ersten Zeile der Kalendernachricht
MAX_PER_CATEGORY = 10            # Schutz vor dem 2000-Zeichen-Limit
TS_RE = re.compile(r"<t:(\d{9,11})(?::[a-zA-Z])?>")

CATEGORIES = [
    ("CHANNEL_10", "1️⃣0️⃣ 10er-Raids"),
    ("CHANNEL_20", "2️⃣0️⃣ 20er-Raids"),
    ("CHANNEL_40", "4️⃣0️⃣ 40er-Raids"),
]


def env(name, default=None, required=False):
    value = os.environ.get(name, default)
    if required and not value:
        sys.exit(f"Fehlende Einstellung: {name}")
    return value


def api(method, path, token, body=None):
    """Einfacher Discord-REST-Aufruf mit Wiederholung bei Rate-Limit."""
    url = API + path
    data = json.dumps(body).encode() if body is not None else None
    for attempt in range(4):
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", f"Bot {token}")
        req.add_header("User-Agent", "DiscordBot (raid-kalender-bot, 1.0)")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as err:
            if err.code == 429:
                retry = 2.0
                try:
                    retry = float(json.loads(err.read()).get("retry_after", 2.0))
                except Exception:
                    pass
                time.sleep(retry + 0.5)
                continue
            detail = err.read().decode(errors="replace")[:300]
            sys.exit(f"Discord-Fehler {err.code} bei {method} {path}: {detail}")
    sys.exit(f"Zu viele Rate-Limits bei {method} {path}")


def embed_text(embed):
    """Alle Texte eines Embeds als ein String (zum Suchen nach Zeitstempeln)."""
    parts = [embed.get("title", ""), embed.get("description", "")]
    for field in embed.get("fields", []) or []:
        parts += [field.get("name", ""), field.get("value", "")]
    footer = embed.get("footer") or {}
    parts.append(footer.get("text", ""))
    return "\n".join(p for p in parts if p)


def clean_title(title):
    """Titel für die Übersicht aufräumen."""
    title = re.sub(r"[\[\]]", "", title)           # eckige Klammern brechen Links
    title = re.sub(r"<a?:\w+:\d+>", "", title)     # eigene Emojis entfernen
    title = re.sub(r"\s+", " ", title).strip()
    return title or "Raid"


def read_events(token, guild_id, channel_id, raid_helper_id, debug=False):
    """Liest die Raid-Helper-Events eines Channels."""
    messages = api("GET", f"/channels/{channel_id}/messages?limit=100", token)
    events = []
    if debug:
        print(f"=== Channel {channel_id}: {len(messages or [])} Nachrichten ===")
    for msg in messages or []:
        author = msg.get("author", {})
        embeds = msg.get("embeds", []) or []
        if debug:
            print(f"--- Nachricht {msg['id']} | Autor {author.get('id')} "
                  f"({author.get('username')}, bot={author.get('bot')}) | "
                  f"Embeds: {len(embeds)} | Komponenten: {len(msg.get('components') or [])}")
            print("Inhalt:", (msg.get("content") or "")[:300])
            for emb in embeds:
                print("Embed:", json.dumps(emb, ensure_ascii=False)[:1500])
            if msg.get("components"):
                print("Komponenten:", json.dumps(msg["components"], ensure_ascii=False)[:800])
        if not author.get("bot"):
            continue
        # Alle Texte der Nachricht (Embeds, Inhalt, Komponenten) nach Zeitstempeln durchsuchen.
        texts = [embed_text(e) for e in embeds]
        texts.append(msg.get("content") or "")
        texts.append(json.dumps(msg.get("components") or [], ensure_ascii=False))
        text = "\n".join(t for t in texts if t)
        match = TS_RE.search(text)
        if not match:
            if debug:
                print("(kein Zeitstempel gefunden, übersprungen)")
            continue
        title = embeds[0].get("title", "") if embeds else ""
        if not title:
            title = (msg.get("content") or "").split("\n")[0]
        events.append({
            "title": clean_title(title),
            "ts": int(match.group(1)),
            "url": f"https://discord.com/channels/{guild_id}/{channel_id}/{msg['id']}",
        })
    return events


def build_body(groups, calendar_url, now, grace_hours, max_per=MAX_PER_CATEGORY):
    lines = [
        f"# 🗓️ {MARKER}",
        "",
        "📅 **Gesamtkalender mit allen Terminen:**",
        f"👉 [Raid-Helper Kalender öffnen](<{calendar_url}>)",
        "",
        "━━━━━━━━━━━━━━━━━━━━━━",
    ]
    for label, events in groups:
        upcoming = sorted(
            (e for e in events if e["ts"] >= now - grace_hours * 3600),
            key=lambda e: e["ts"],
        )
        lines += ["", f"## {label}"]
        if not upcoming:
            lines.append("*Aktuell keine Termine geplant.*")
            continue
        for e in upcoming[:max_per]:
            lines.append(f"⚔️ [{e['title']}](<{e['url']}>) · <t:{e['ts']}:F> · <t:{e['ts']}:R>")
        if len(upcoming) > max_per:
            lines.append(f"*… und {len(upcoming) - max_per} weitere im Kalender.*")
    lines += [
        "",
        "━━━━━━━━━━━━━━━━━━━━━━",
        "",
        "ℹ️ **So funktioniert's:** Klick auf den Raid, um dich im jeweiligen Event anzumelden.",
        "",
        "ℹ️ **Aktualisierung:** Der Kalender wird automatisch etwa alle 10 Minuten aktualisiert.",
    ]
    return "\n".join(lines)


def find_own_message(token, channel_id, bot_id):
    messages = api("GET", f"/channels/{channel_id}/messages?limit=50", token)
    for msg in messages or []:
        if msg.get("author", {}).get("id") == bot_id and MARKER in msg.get("content", ""):
            return msg
    return None


def main():
    token = env("DISCORD_BOT_TOKEN", required=True)
    guild_id = env("GUILD_ID", required=True)
    calendar_channel = env("CALENDAR_CHANNEL_ID", required=True)
    raid_helper_id = env("RAID_HELPER_BOT_ID", "579155972115660803")
    calendar_url = env("CALENDAR_URL", f"https://raid-helper.xyz/calendar/{guild_id}")
    grace = float(env("GRACE_HOURS", "3"))
    debug = env("DEBUG") == "1"
    dry = env("DRY_RUN") == "1"

    groups = []
    for var, label in CATEGORIES:
        channel_id = env(var, required=True)
        groups.append((label, read_events(token, guild_id, channel_id, raid_helper_id, debug)))

    now = int(time.time())
    # Bei vielen Terminen schrittweise kürzen, bis die Nachricht ins 2000-Zeichen-Limit passt.
    for limit in range(MAX_PER_CATEGORY, 0, -1):
        body = build_body(groups, calendar_url, now, grace, limit)
        full = f"{body}\n🔄 *Zuletzt aktualisiert:* <t:{now}:f>"
        if len(full) <= 2000:
            break
    else:
        sys.exit(f"Nachricht zu lang ({len(full)} Zeichen), auch mit 1 Termin pro Kategorie.")

    if dry:
        print(full)
        return

    me = api("GET", "/users/@me", token)
    existing = find_own_message(token, calendar_channel, me["id"])
    payload = {"content": full, "flags": 4, "allowed_mentions": {"parse": []}}  # 4 = keine Link-Vorschau

    if existing is None:
        api("POST", f"/channels/{calendar_channel}/messages", token, payload)
        print("Kalendernachricht neu gepostet. Bitte im Channel anpinnen.")
    elif existing["content"].rsplit("\n", 1)[0] == body:
        print("Keine Änderung, nichts zu tun.")
    else:
        api("PATCH", f"/channels/{calendar_channel}/messages/{existing['id']}", token, payload)
        print("Kalendernachricht aktualisiert.")


if __name__ == "__main__":
    main()
