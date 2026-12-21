#!/usr/bin/env python3
"""
HEINZisDead // LAST TRANSMISSION — switch engine.

Runs once a day on GitHub Actions. Standard library only, so nothing can rot.

  ACTION=run    daily check: look for a pulse, remind, fire, release due stages
  ACTION=pulse  "I'm alive": reset the clock (also undoes a false alarm)
  ACTION=test   send a preview of every message to the owner only; changes nothing

Secrets (GitHub → Settings → Secrets and variables → Actions):
  GMAIL_ADDRESS, GMAIL_APP_PASSWORD, MASTER_KEY, RECIPIENTS, SHARE_D
Going live: set "armed": true in docs/transmission.json. SITE_URL is worked out from the repo name.

Local simulation (no network): HZD_DRY=1 HZD_NOW=2027-03-01T00:00:00Z python3 engine/switch.py
"""
import base64, datetime as dt, email, hashlib, hmac, imaplib, json, os, smtplib, ssl, sys, html
from email.message import EmailMessage
from email.utils import parsedate_to_datetime, make_msgid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG_PATH = os.path.join(ROOT, "docs", "transmission.json")
STATE_PATH = os.path.join(ROOT, "state", "state.json")
STATUS_PATH = os.path.join(ROOT, "docs", "status.json")
VAULT = os.path.join(ROOT, "docs", "vault")
ENGINE_HEADER = "X-HZD-Engine"

DRY = os.environ.get("HZD_DRY") == "1"
NOW = (dt.datetime.strptime(os.environ["HZD_NOW"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
       if os.environ.get("HZD_NOW") else dt.datetime.now(dt.timezone.utc))
ACTION = (os.environ.get("ACTION") or "run").strip().lower()

OWNER = os.environ.get("GMAIL_ADDRESS", "owner@example.com").strip()
APP_PW = os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "")
MASTER = os.environ.get("MASTER_KEY", "").strip()
SHARE_D = os.environ.get("SHARE_D", "").strip()
_repo = os.environ.get("GITHUB_REPOSITORY", "")
SITE = (os.environ.get("SITE_URL") or (f"https://{_repo.split('/')[0].lower()}.github.io/{_repo.split('/')[1]}" if "/" in _repo else "")).rstrip("/")
# Backup mail route, used when Gmail refuses (revoked app password, locked or deleted account).
# Any SMTP server works: a second Gmail with its own app password, or a free relay (Brevo, etc.).
SMTP2 = {k: os.environ.get("SMTP2_" + k, "").strip() for k in ("HOST", "PORT", "USER", "PASS", "FROM")}
OUTBOX = []  # dry-run record
FAILS = []   # sends that failed on every route this run


# ───────────────────────── helpers ─────────────────────────
def iso(t): return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
def parse(s): return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
def nice(t): return t.astimezone(dt.timezone.utc).strftime("%B %-d, %Y")
def log(*a): print("[hzd]", *a, flush=True)

def b64u(b): return base64.urlsafe_b64encode(b).rstrip(b"=").decode()
def b64u_dec(s): return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))

SALT = b"HEINZisDead//v1"
def hkdf(master_b64u, info, length=32):
    """RFC 5869 HKDF-SHA256 — byte-identical to WebCrypto on the site."""
    ikm = b64u_dec(master_b64u)
    prk = hmac.new(SALT, ikm, hashlib.sha256).digest()
    okm, t, i = b"", b"", 1
    while len(okm) < length:
        t = hmac.new(prk, t + info.encode() + bytes([i]), hashlib.sha256).digest()
        okm += t; i += 1
    return okm[:length]

def envelope_key(eid): return b64u(hkdf(MASTER, "env:" + eid))
def fingerprint(master):
    h = hkdf(master, "fingerprint")[:6].hex().upper()
    return "-".join(h[i:i + 4] for i in range(0, 12, 4))

def load_json(p, default=None):
    try:
        with open(p) as f: return json.load(f)
    except FileNotFoundError:
        return default

def save_json(p, obj):
    tmp = p + ".tmp"
    with open(tmp, "w") as f: json.dump(obj, f, indent=2, sort_keys=True); f.write("\n")
    os.replace(tmp, p)


# ───────────────────────── config ─────────────────────────
CFG = load_json(CFG_PATH)
# Armed lives in transmission.json ("armed": true) so going live is a one-line edit; the ARMED variable can override.
ARMED = (os.environ.get("ARMED") or str(CFG.get("armed", False))).strip().lower() == "true"
STATE = load_json(STATE_PATH, {}) or {}
for k, v in {"last_pulse": None, "last_human_pulse": None, "fired_at": None, "reminders": [], "sent": {}, "published": {},
             "history": [], "failures": {}, "reported": {}}.items():
    STATE.setdefault(k, v)

def recipients():
    """RECIPIENTS secret: {"keeper-a": {"name": "...", "email": "..."}, "env-01": {...}, ...}"""
    raw = os.environ.get("RECIPIENTS", "").strip()
    if not raw: return {}
    try: return json.loads(raw)
    except json.JSONDecodeError as e:
        log(f"RECIPIENTS secret is not valid JSON ({e}); continuing with codenames only")
        return {}

PEOPLE = recipients()
KEEPERS = CFG["keepers"]
ENVELOPES = [e["id"] for e in CFG["envelopes"]]
CODENAME = {e["id"]: e["codename"] for e in CFG["envelopes"] + CFG["special_envelopes"]}

def who(pid): return PEOPLE.get(pid, {})
def name(pid): return who(pid).get("name") or CODENAME.get(pid, pid)
def keeper_names():
    n = [name(k) for k in KEEPERS]
    return ", ".join(n[:-1]) + " and " + n[-1] if len(n) > 1 else (n[0] if n else "the Keepers")

def audience(to):
    if to == "keepers": return list(KEEPERS)
    if to == "each": return list(ENVELOPES) + [k for k in KEEPERS if sealed(k)]
    if to == "everyone": return list(KEEPERS) + list(ENVELOPES)
    return []

def sealed(eid): return os.path.exists(os.path.join(VAULT, eid + ".enc"))
def open_link(eid): return f"{SITE}/open.html#{eid}.{envelope_key(eid)}"


# ───────────────────────── mail ─────────────────────────
def render_html(title, paragraphs, button=None):
    p = "".join(f'<p style="margin:0 0 14px">{x}</p>' for x in paragraphs)
    b = (f'<p style="margin:26px 0"><a href="{html.escape(button[1])}" style="background:#c0392b;color:#fff;'
         f'text-decoration:none;padding:12px 22px;font-family:monospace;letter-spacing:2px">{html.escape(button[0])}</a></p>') if button else ""
    return f"""<div style="background:#0b0b0b;padding:34px 0"><div style="max-width:560px;margin:auto;background:#111;
border:1px solid #2a2a2a;padding:30px;color:#e8e6e1;font-family:-apple-system,Helvetica,Arial,sans-serif;font-size:15px;line-height:1.6">
<div style="font-family:monospace;color:#c0392b;letter-spacing:4px;font-size:11px">HEINZisDead // LAST TRANSMISSION</div>
<h1 style="font-family:monospace;color:#fff;font-size:22px;border-bottom:2px solid #c0392b;padding-bottom:8px">{html.escape(title)}</h1>
{p}{b}<div style="font-family:monospace;color:#555;font-size:11px;margin-top:30px">Automated transmission. Adam set this up himself. Replies are not read.</div>
</div></div>"""

def send(pid, to_addr, subject, paragraphs, button=None, test=False):
    real = ARMED and not test
    rcpt = to_addr if real else OWNER
    subj = subject if real else f"[TEST → {name(pid)}] {subject}"
    if pid == "owner":
        rcpt, subj = OWNER, subject
    if not rcpt:
        k = f"noemail:{pid}"
        if k not in STATE.setdefault("skipped", {}):
            STATE["skipped"][k] = iso(NOW); log(f"SKIP {subject}: no email on file for {pid}")
        return False
    msg = EmailMessage()
    msg["From"] = f"HEINZisDead <{OWNER}>"
    msg["To"] = rcpt
    msg["Subject"] = subj
    msg["Message-ID"] = make_msgid(domain="heinzisdead")
    msg[ENGINE_HEADER] = "1"
    text = "\n\n".join(html.unescape(x.replace("<br>", "\n")) for x in paragraphs)
    if button: text += f"\n\n{button[0]}: {button[1]}"
    msg.set_content(text)
    msg.add_alternative(render_html(subject, paragraphs, button), subtype="html")
    if DRY:
        OUTBOX.append((pid, rcpt, subj)); log(f"DRY send → {pid} <{rcpt}>: {subj}"); return True
    if deliver(msg):
        log(f"sent → {pid}: {subj}"); STATE["failures"].pop(pid + ":" + subject, None); return True
    k = pid + ":" + subject
    STATE["failures"][k] = {"first": STATE["failures"].get(k, {}).get("first", iso(NOW)), "last": iso(NOW)}
    FAILS.append((pid, subject)); log(f"FAILED → {pid}: {subj} (will retry next run)")
    return False


_routes = {}
def _connect(route):
    if route == "gmail":
        if not APP_PW: raise RuntimeError("no Gmail app password")
        c = smtplib.SMTP("smtp.gmail.com", 587, timeout=60)
        c.starttls(context=ssl.create_default_context()); c.login(OWNER, APP_PW); return c
    if not SMTP2["HOST"]: raise RuntimeError("no backup SMTP configured")
    port = int(SMTP2["PORT"] or 587)
    if port == 465:
        c = smtplib.SMTP_SSL(SMTP2["HOST"], port, timeout=60, context=ssl.create_default_context())
    else:
        c = smtplib.SMTP(SMTP2["HOST"], port, timeout=60); c.starttls(context=ssl.create_default_context())
    if SMTP2["USER"]: c.login(SMTP2["USER"], SMTP2["PASS"])
    return c

def deliver(msg):
    """Try Gmail, then the backup route, three attempts each, reconnecting between tries."""
    import time
    for route in ("gmail", "backup"):
        if route == "backup":
            if not SMTP2["HOST"]: break
            sender = SMTP2["FROM"] or SMTP2["USER"]
            del msg["From"]; msg["From"] = f"HEINZisDead <{sender}>"
            if "Reply-To" not in msg: msg["Reply-To"] = OWNER
        for attempt in range(3):
            try:
                if route not in _routes: _routes[route] = _connect(route)
                _routes[route].send_message(msg); return True
            except Exception as e:
                log(f"{route} attempt {attempt + 1} failed: {type(e).__name__}: {e}")
                try: _routes.pop(route).quit()
                except Exception: pass
                if isinstance(e, smtplib.SMTPAuthenticationError) or "no " in str(e)[:3]: break
                time.sleep(5 * (attempt + 1))
    return False


def find_pulse(since):
    """A pulse is any email Adam sent himself (or anyone) with HEINZisDead in the subject,
    e.g. a reply to SIGNAL CHECK. The engine's own mail carries X-HZD-Engine and never counts."""
    if DRY:
        p = os.environ.get("HZD_FAKE_PULSE")
        return parse(p) if p else None
    if not APP_PW: return None
    try:
        return _imap_pulse(since)
    except Exception as e:
        # A dead mailbox must never stop the switch. No pulse found = the clock keeps running.
        log(f"pulse check failed ({type(e).__name__}: {e}); counting as no pulse")
        STATE["pulse_check_failed"] = iso(NOW)
        return None

def _imap_pulse(since):
    M = imaplib.IMAP4_SSL("imap.gmail.com", timeout=60)
    M.login(OWNER, APP_PW)
    sent_box = '"[Gmail]/Sent Mail"'
    typ, boxes = M.list()
    for b in boxes or []:
        line = b.decode(errors="ignore")
        if "\\Sent" in line:
            sent_box = line.split(' "/" ')[-1]; break
    M.select(sent_box, readonly=True)
    day = (since - dt.timedelta(days=1)).strftime("%d-%b-%Y")
    typ, data = M.search(None, "SINCE", day, "SUBJECT", '"HEINZisDead"')
    latest = None
    for num in (data[0].split() if data and data[0] else []):
        typ, msgdata = M.fetch(num, "(BODY.PEEK[HEADER.FIELDS (DATE SUBJECT X-HZD-ENGINE)])")
        hdr = email.message_from_bytes(msgdata[0][1])
        if hdr.get(ENGINE_HEADER): continue
        try: when = parsedate_to_datetime(hdr["Date"]).astimezone(dt.timezone.utc)
        except Exception: continue
        if when > since and (latest is None or when > latest): latest = when
    M.logout()
    return latest


# ───────────────────────── messages ─────────────────────────
def msg_signal(pid, silent_days):
    paras = [f"{html.escape(name(pid))},",
             f"This is a message Adam set up himself, years or days ago, to go out only if he stopped checking in. "
             f"He has been silent for {silent_days} days, and the switch has fired.",
             "If this is a mistake, he'll undo it and you'll hear so. If it isn't: he wanted you to hear it from him, not from a rumor.",
             f"The Keepers, {html.escape(keeper_names())}, have the full picture and his instructions. Ask them anything."]
    if pid in ENVELOPES:
        paras.append("He left something just for you. It unlocks in 30 days and will come to this address.")
    return "SIGNAL LOST", paras, ("THE SIGNAL", SITE) if SITE else None

def msg_envelope(pid, eid):
    if eid == "keepers":
        paras = [f"{html.escape(name(pid))},",
                 "You're a Keeper. This is everything: Read Me First, the Keeper Protocol, and the practical side of his affairs.",
                 "Nothing here waits on your decision. The machine releases each stage on its own schedule. Your job is to witness it and handle what software can't.",
                 "The link below is yours alone. Don't forward it."]
        return "THE KEEPERS // OPEN FIRST", paras, ("OPEN THE PACKAGE", open_link(eid))
    paras = [f"{html.escape(name(pid))},",
             f"Adam left this for you and only you. Codename: <b>{html.escape(CODENAME.get(eid, eid))}</b>.",
             "Nobody else has this link, and nobody else can open it. Find somewhere quiet first.",
             "The link below is the key. Keep this email."]
    return f"ENVELOPE // {CODENAME.get(eid, eid)}", paras, ("OPEN YOUR ENVELOPE", open_link(eid))

def msg_share(pid):
    paras = [f"{html.escape(name(pid))},",
             "Day 90. This is the machine's piece of the key to <b>The Fly on the Wall</b>.",
             f"<span style='font-family:monospace;color:#fff;background:#1d1d1d;padding:6px 10px;display:inline-block'>{html.escape(SHARE_D or '[SHARE D NOT SET]')}</span>",
             "Any two shares open it: this one plus any one Keeper's card. Combine them on the key page, then open the archive with 7-Zip.",
             "Follow each entry's instruction exactly: TELL, KEEP, or BURN. When it's done, destroy the cards."]
    return "THE FLY ON THE WALL", paras, ("COMBINE THE KEY", f"{SITE}/keys.html") if SITE else None

def msg_publish_notice(pid, label):
    paras = [f"{html.escape(name(pid))},", f"Something Adam made has just gone public: <b>{html.escape(label)}</b>. It's yours to play loud."]
    return label, paras, ("LISTEN", SITE) if SITE else None

def msg_false_alarm(pid):
    return "FALSE ALARM", [f"{html.escape(name(pid))},", "I'm alive. The switch fired by mistake and I've shut it down. Everything else stays sealed. Sorry for the scare. Call me."], None

def msg_reminder(silent, fires_at, final=False):
    subj = "[HEINZisDead] " + ("FINAL WARNING" if final else "SIGNAL CHECK")
    paras = [f"You've been silent for {silent} days.",
             f"If nothing changes, the switch fires on <b>{nice(fires_at)}</b> and the transmission begins.",
             "To reset the clock, just reply to this email. Anything works, even one word."]
    return subj, paras


# ───────────────────────── schedule ─────────────────────────
def stage_due(stage, fired):
    if "day" in stage: return fired + dt.timedelta(days=stage["day"])
    mm, dd = map(int, stage["annual"].split("-"))
    earliest = fired + dt.timedelta(days=stage.get("min_day", 0))
    y = earliest.year
    while True:
        cand = dt.datetime(y, mm, dd, 15, 0, tzinfo=dt.timezone.utc)
        if cand >= earliest: return cand
        y += 1

def record(key):
    STATE["sent"][key] = iso(NOW); save_json(STATE_PATH, STATE)

def release(stage, fired):
    sid, kind = stage["id"], stage["kind"]
    silent = (NOW - parse(STATE["last_pulse"])).days if STATE["last_pulse"] else 0
    if kind == "publish":
        eid = stage["envelope"]
        if not sealed(eid):
            log(f"stage {sid}: {eid}.enc not sealed yet, skipping publish"); return
        if eid not in STATE["published"]:
            STATE["published"][eid] = envelope_key(eid); save_json(STATE_PATH, STATE); log(f"published {eid}")
        for pid in audience(stage.get("notify", "")):
            k = f"{sid}:{pid}"
            if k in STATE["sent"]: continue
            if send(pid, who(pid).get("email"), *msg_publish_notice(pid, stage["label"])): record(k)
        return
    for pid in audience(stage["to"]):
        k = f"{sid}:{pid}"
        if k in STATE["sent"]: continue
        if kind == "signal":
            m = msg_signal(pid, silent)
        elif kind == "envelope":
            eid = stage.get("envelope") or pid
            if not sealed(eid):
                sk = f"unsealed:{sid}:{eid}"
                if sk not in STATE.setdefault("skipped", {}):
                    STATE["skipped"][sk] = iso(NOW); log(f"stage {sid}: {eid}.enc not sealed, nothing to send to {pid}")
                continue
            m = msg_envelope(pid, eid)
        elif kind == "share":
            m = msg_share(pid)
        else:
            continue
        if send(pid, who(pid).get("email"), *m): record(k)


# ───────────────────────── status for the site ─────────────────────────
def write_status(state_word, silent):
    fired = parse(STATE["fired_at"]) if STATE["fired_at"] else None
    timeline = []
    if fired:
        for st in CFG["stages"]:
            due = stage_due(st, fired)
            timeline.append({"id": st["id"], "label": st["label"], "date": iso(due), "released": NOW >= due})
    sealed_count = sum(1 for f in os.listdir(VAULT) if f.endswith(".enc")) if os.path.isdir(VAULT) else 0
    status = {
        "name": CFG["name"], "state": state_word, "armed": ARMED,
        "last_pulse": (STATE["last_pulse"][:10] if STATE["last_pulse"] and CFG.get("show_last_pulse") else None),
        "days_silent": silent if CFG.get("show_last_pulse") else None,
        "fired_at": STATE["fired_at"], "timeline": timeline,
        "public_keys": STATE["published"], "sealed": sealed_count,
        "checked_at": iso(NOW),
        "resurrected_at": next((h["at"] for h in reversed(STATE["history"]) if h["event"] == "resurrected"), None),
    }
    save_json(STATUS_PATH, status)


# ───────────────────────── health check ─────────────────────────
def preflight():
    problems = []
    if not MASTER: problems.append("MASTER_KEY secret is missing")
    elif CFG.get("master_fingerprint") and fingerprint(MASTER) != CFG["master_fingerprint"]:
        problems.append("MASTER_KEY does not match master_fingerprint in transmission.json")
    if not SITE: problems.append("SITE_URL variable is missing")
    if not SHARE_D: problems.append("SHARE_D secret is missing (Day 90 key share)")
    if not SMTP2["HOST"]: problems.append("no backup mail route (SMTP2_* secrets); if Gmail dies, nothing sends")
    if STATE.get("pulse_check_failed") and (NOW - parse(STATE["pulse_check_failed"])).days < 31:
        problems.append(f"Gmail pulse check failed on {STATE['pulse_check_failed'][:10]}; check the app password")
    for k, v in STATE["failures"].items(): problems.append(f"undelivered since {v['first'][:10]}: {k}")
    for pid in KEEPERS + ENVELOPES:
        if not who(pid).get("email"): problems.append(f"no email for {pid} ({CODENAME.get(pid, pid)})")
    for eid in ENVELOPES + [e["id"] for e in CFG["special_envelopes"] if not e.get("optional")]:
        if not sealed(eid): problems.append(f"{eid} ({CODENAME.get(eid)}) is not sealed yet")
    return problems


# ───────────────────────── main ─────────────────────────
def main():
    log(f"action={ACTION} armed={ARMED} now={iso(NOW)} dry={DRY}")
    if not DRY and not APP_PW and not SMTP2["HOST"]:
        log("WARNING: no mail route configured; the clock and the site still run")

    if ACTION == "test":
        test_preview(); return

    if STATE["last_pulse"] is None:
        STATE["last_pulse"] = iso(NOW); STATE["history"].append({"event": "born", "at": iso(NOW)})
    if STATE["last_human_pulse"] is None:
        STATE["last_human_pulse"] = STATE["last_pulse"]

    # 1) look for signs of life
    pulse = NOW if ACTION == "pulse" else find_pulse(parse(STATE["last_pulse"]))
    source = (os.environ.get("PULSE_SOURCE") or ("manual" if ACTION == "pulse" else "email"))[:80]
    automatic = source.lower().startswith(tuple(CFG.get("auto_sources", ["iphone"])))
    cap = CFG.get("auto_pulse_cap_days", 90)
    if pulse and automatic and (pulse - parse(STATE["last_human_pulse"])).days > cap:
        # The phone moving isn't proof it's Adam carrying it. Past the cap, only Adam himself counts.
        log(f"automatic pulse ignored: no human check-in for over {cap} days")
        STATE["auto_ignored"] = iso(pulse); pulse = None
    if pulse and pulse > parse(STATE["last_pulse"]):
        log(f"pulse detected at {iso(pulse)} ({source})")
        if not automatic: STATE["last_human_pulse"] = iso(pulse)
        STATE["last_pulse"] = iso(pulse); STATE["reminders"] = []
        STATE["last_pulse_source"] = source
        if STATE["fired_at"] and pulse > parse(STATE["fired_at"]):
            resurrect()

    last = parse(STATE["last_pulse"])
    silent = (NOW - last).days
    ci, grace = CFG["check_in_days"], CFG["grace_days"]
    fires_at = last + dt.timedelta(days=ci + grace)

    # 2) not fired yet: remind, or fire
    if not STATE["fired_at"]:
        if ARMED and NOW >= fires_at:
            STATE["fired_at"] = iso(NOW); STATE["history"].append({"event": "fired", "at": iso(NOW), "silent_days": silent})
            save_json(STATE_PATH, STATE); log("SWITCH FIRED")
        elif silent >= ci:
            days_left = (fires_at - NOW).days
            final = days_left <= 1
            last_rem = parse(STATE["reminders"][-1]) if STATE["reminders"] else None
            if final or last_rem is None or (NOW - last_rem).days >= 3:
                subj, paras = msg_reminder(silent, fires_at, final)
                send("owner", OWNER, subj, paras, test=True)  # always to Adam
                STATE["reminders"].append(iso(NOW))
        human_age = (NOW - parse(STATE["last_human_pulse"])).days
        if silent < ci and human_age >= cap - 14 and ACTION == "run":
            lr = STATE.get("human_reminded")
            if not lr or (NOW - parse(lr)).days >= 3:
                send("owner", OWNER, "[HEINZisDead] HUMAN CHECK-IN NEEDED",
                     [f"Your phone has been checking in for you, but you haven't personally checked in for {human_age} days.",
                      f"After {cap} days, phone pulses stop counting and the normal countdown starts. Reply to this email to reset."], test=True)
                STATE["human_reminded"] = iso(NOW)
        # monthly health report on the 1st
        if NOW.day == 1 and ACTION == "run":
            probs = preflight()
            send("owner", OWNER, "[HEINZisDead] MONTHLY SYSTEMS CHECK",
                 [f"Armed: <b>{'YES' if ARMED else 'NO (test mode)'}</b>. Last pulse {nice(last)}. Fires after {ci + grace} days of silence."] +
                 (["Needs attention:<br>" + "<br>".join("• " + html.escape(p) for p in probs)] if probs else ["All systems sealed and ready."]),
                 test=True)

    # 3) fired: release everything that's due
    if STATE["fired_at"]:
        fired = parse(STATE["fired_at"])
        for stage in CFG["stages"]:
            if NOW >= stage_due(stage, fired):
                release(stage, fired)

    if STATE["fired_at"]:
        delivery_report()

    word = "ENDED" if STATE["fired_at"] else ("SILENT" if silent >= ci else "LIVE")
    if not ARMED and not STATE["fired_at"]: word = "ARMING"
    rez = next((h["at"] for h in reversed(STATE["history"]) if h["event"] == "resurrected"), None)
    if not STATE["fired_at"] and rez and (NOW - parse(rez)).days < 14: word = "RESURRECTED"
    STATE["armed"] = ARMED
    save_json(STATE_PATH, STATE)
    write_status(word, silent)
    log(f"state={word} silent={silent}d fires_at={iso(fires_at)}")


def delivery_report():
    """After firing, the Keepers get a running delivery log. Anyone the machine couldn't reach
    (no email, bounced, mail route down) is listed so a Keeper can deliver it by hand."""
    misses = sorted({k for k in STATE["failures"] if not k.endswith(":DELIVERY REPORT")} |
                    {k for k in STATE.get("skipped", {}) if k.startswith("noemail:")})
    sig = hashlib.sha256(json.dumps(misses).encode()).hexdigest()[:12]
    if not misses or STATE["reported"].get("sig") == sig: return
    lines = []
    for m in misses:
        pid = m.split(":", 1)[1] if m.startswith("noemail:") else m.split(":", 1)[0]
        what = "no email on file" if m.startswith("noemail:") else m.split(":", 1)[1]
        lines.append(f"• {html.escape(name(pid))} ({html.escape(CODENAME.get(pid, pid))}): {html.escape(what)}")
    paras = ["The machine couldn't reach these people. It keeps retrying every day, but don't wait on it:", "<br>".join(lines),
             "Contact them yourself and point them to the site. Envelope links come from the machine only, so ask them to check spam and the address on file."]
    for k in KEEPERS:
        send(k, who(k).get("email"), "DELIVERY REPORT", [f"{html.escape(name(k))},"] + paras, ("THE SIGNAL", SITE) if SITE else None)
    STATE["reported"] = {"sig": sig, "at": iso(NOW)}


def resurrect():
    """A pulse after firing: stop everything, tell whoever already heard."""
    log("RESURRECTION: pulse after firing")
    heard = sorted({k.split(":", 1)[1] for k in STATE["sent"]})
    for pid in heard:
        if pid in PEOPLE or pid in KEEPERS + ENVELOPES:
            send(pid, who(pid).get("email"), *msg_false_alarm(pid))
    STATE["history"].append({"event": "resurrected", "at": iso(NOW), "fired_at": STATE["fired_at"], "notified": heard})
    STATE["fired_at"] = None; STATE["sent"] = {}; STATE["published"] = {}


def test_preview():
    """Every message type, sent to Adam only. Shows exactly what each person would get."""
    probs = preflight()
    send("owner", OWNER, "[HEINZisDead] TEST RUN // SYSTEMS CHECK",
         ["This is a preview. Every message below went to you only."] +
         (["Not ready yet:<br>" + "<br>".join("• " + html.escape(p) for p in probs)] if probs else ["All systems sealed and ready."]), test=True)
    send("owner", OWNER, *msg_reminder(CFG["check_in_days"], NOW + dt.timedelta(days=CFG["grace_days"])), test=True)
    k0 = KEEPERS[0]; e0 = ENVELOPES[0]
    send(k0, None, *msg_signal(k0, CFG["check_in_days"] + CFG["grace_days"]), test=True)
    if MASTER:
        send(k0, None, *msg_envelope(k0, "keepers"), test=True)
        send(e0, None, *msg_envelope(e0, e0), test=True)
    send(k0, None, *msg_share(k0), test=True)
    send(e0, None, *msg_publish_notice(e0, "LAST DROP"), test=True)


if __name__ == "__main__":
    try:
        main()
    finally:
        for c in _routes.values():
            try: c.quit()
            except Exception: pass
        if DRY:
            print(json.dumps({"outbox": len(OUTBOX)}))
