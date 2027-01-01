"""New emails -> tickets. Runs on a timer (GET /tasks/billing-sync) or when someone clicks "Check email now".

Each mailbox is read newest first, back to the last complete check (with a day's overlap). Reading twice is harmless: a
ticket's id comes from the email itself, so the same email, also when it reached two of the mailboxes, is one ticket."""
from __future__ import annotations

import datetime as dt
import hashlib
import logging
import re
import threading
import time
import uuid
from email.utils import getaddresses

import httpx

from recon.ai import default_backend

from ..store import StoreError
from . import clients, extract, mail, reminders, rules, tickets

log = logging.getLogger("app.billing")
BUDGET = 200                                        # seconds one check may take (the timer allows 5 minutes)
BILLED = re.compile(r"invoice (?:is |has been )?(?:attached|enclosed|shared|sent)|(?:attached|enclosed|find|sharing) (?:the |your )?(?:tax )?invoice|payment (?:is |has been )?received|received (?:the |your )?payment", re.I)
SEEN = 4000                                         # email ids remembered per mailbox
BATCH = 300                                         # emails held in memory at once (the server has 256 MB)
COPY = dt.timedelta(minutes=10)                     # one email reaches two mailboxes within this time
SKIP_LABELS = {"DRAFT", "SPAM", "TRASH", "CHAT"}
_running = threading.Lock()


def _address(sender: str) -> str:
    return next((a.lower() for _, a in getaddresses([sender or ""]) if a), "")


def fingerprint(sender: str, subject: str, text: str, date: str) -> str:
    """The same for one email wherever it was delivered."""
    addr = _address(sender)
    return hashlib.sha256("|".join([addr, re.sub(r"\s+", " ", subject or "").strip().lower(), re.sub(r"\s+", "", text)[:4000], (date or "")[:10]]).encode()).hexdigest()


def ticket_id(fp: str, part: int = 0) -> str:
    """part: 1, 2 ... for the further clients of one email."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "billing:" + fp + (f":{part}" if part else "")))


def _date(value: str) -> dt.datetime:
    """An email with a date nobody can read counts as new, so that it is read and not lost."""
    try:
        d = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return tickets.now()
    return d.astimezone(dt.timezone.utc).replace(tzinfo=None) if d.tzinfo else d


def _allowed(sender: str, senders: list[str]) -> bool:
    """senders: addresses, or whole domains as '@company.com'. An empty list lets every sender through to the reading."""
    addr = _address(sender)
    return not senders or any(addr == s or (s.startswith("@") and addr.endswith(s)) for s in senders)


def asked_for_kyc(t: dict) -> bool:
    """KYC was asked for by email and is still open."""
    return t["status"] in rules.OPEN and not rules.kyc_ok(t) and any(d["kind"] == "kyc_request" and d["state"] == "sent" for d in t["drafts"])


class Check:
    """One pass over the mailboxes."""

    def __init__(self, began: float, since: dt.datetime | None):
        self.began, self.since = began, since
        self.conf, self.ai = tickets.settings(), default_backend()
        self.count = {"emails": 0, "tickets": 0, "replies": 0, "skipped": 0}
        self.by_thread, self.by_fp, self.by_client, self.boxes = {}, {}, {}, {}
        self.ours = {b["email"] for b in tickets.state()["mailboxes"]}
        for t in tickets.all_tickets():
            self._index(t)

    def _index(self, t: dict) -> None:
        self.boxes[t["id"]] = {s["mailbox"] for s in t["sources"]}
        for s in t["sources"]:                      # one email may ask for several clients: then its answers belong to each
            self.by_thread.setdefault((s["mailbox"], s["thread_id"]), {})[t["id"]] = 1
        for m in t["messages"]:
            dates = self.by_fp.setdefault(m["fp"], {}).setdefault(t["id"], [])
            if m.get("date") and m["date"] not in dates:
                dates.append(m["date"])
        if t.get("email") and asked_for_kyc(t):
            self.by_client.setdefault(t["email"].lower(), t["id"])

    def late(self) -> bool:
        return time.monotonic() - self.began > BUDGET

    def mailbox(self, box: dict) -> bool:
        """True when everything back to the starting point was read. What is left over is read by the next check."""
        began, me = tickets.now(), box["email"]
        if box.get("checked_to"):
            since = dt.datetime.fromisoformat(box["checked_to"]) - dt.timedelta(days=1)
        else:
            since = dt.datetime.fromisoformat(self.conf["start_from"]) if self.conf["start_from"] else began - dt.timedelta(days=2)
        older = [d for d in (self.since, box.get("older_from") and dt.datetime.fromisoformat(box["older_from"])) if d]
        if older:                                   # older mail was asked for: remembered until all of it is read
            since = min(since, *older)
            self._save_box(me, older_from=min(older).isoformat())
        seen = list(box.get("seen") or [])
        found, done = self._unread(box["script_id"], since, set(seen))
        for i, (when, e) in enumerate(reversed(found), 1):              # oldest first: a request before its replies
            if self.late():
                done = False
                break
            try:
                self.email(e, me, when)
            except (StoreError, httpx.HTTPError):   # our storage is down: stop, and read this email again next time
                self._save_box(me, seen=seen[-SEEN:])
                raise
            except Exception:                       # one odd email must not hold up the rest: list it for a person
                log.exception("billing: could not read email %s", e.get("id"))
                self._skip(e, when, "This email could not be read")
            seen.append(e["id"])
            if i % 10 == 0:
                self._save_box(me, seen=seen[-SEEN:])
        self._save_box(me, seen=seen[-SEEN:], error=None, **({"checked_to": began.isoformat(), "older_from": None} if done else {}))
        return done

    def _unread(self, script_id: str, since: dt.datetime, known: set) -> tuple[list, bool]:
        """[(date, email)] newest first, and whether the starting point was reached."""
        found, token = [], ""
        while time.monotonic() - self.began < BUDGET / 2 and len(found) < BATCH:
            emails, token = mail.page(script_id, token)
            for e in emails:
                when = _date(e.get("date"))
                if when < since:
                    return found, True
                if e["id"] not in known:
                    known.add(e["id"])
                    found.append((when, e))
            if not token:
                return found, True
        return found, False

    @staticmethod
    def _save_box(email: str, **fields) -> None:
        def fn(s):
            for b in s["mailboxes"]:
                if b["email"] == email:
                    b.update(fields)
        tickets.change_state(fn)

    def email(self, e: dict, me: str, when: dt.datetime) -> None:
        self.count["emails"] += 1
        labels, thread = set(e.get("labelIds") or []), (me, e["threadId"])
        own = "SENT" in labels                      # our answers are kept with their request, and never start one
        if SKIP_LABELS & labels or (own and thread not in self.by_thread):
            return
        body = e.get("body") or {}
        text, sender, subject = extract.plain(body.get("plain"), body.get("html")), e.get("from") or "", (e.get("subject") or "")[:300]
        fp, source = fingerprint(sender, subject, text, when.isoformat()), {"mailbox": me, "thread_id": e["threadId"]}
        msg = {"from": sender[:300], "to": (e.get("to") or "")[:1000], "cc": (e.get("cc") or "")[:1000], "subject": subject, "date": when.isoformat(),
               "text": text, "files": int(e.get("attachmentCount") or 0), "own": own, "url": e.get("emailUrl") if str(e.get("emailUrl") or "").startswith("https://") else "", "fp": fp}
        same = [tid for tid, dates in self.by_fp.get(fp, {}).items() if any(abs(when - _date(d)) <= COPY for d in dates)
                and (tid in self.by_thread.get(thread, {}) or me not in self.boxes[tid])]
        if same:                                    # read before, or the copy another mailbox received
            for tid in same:
                if tid not in self.by_thread.get(thread, {}):
                    self._index(tickets.change(tid, lambda t: t["sources"].append(source), "system"))
            return
        tids = list(self.by_thread.get(thread, {}))
        if not tids and msg["files"]:                # documents sent in a new email instead of a reply
            tid = self.by_client.get(_address(sender))
            if tid:
                tickets.change(tid, lambda t: t["sources"].append(source), "system")
                tids = [tid]
        if tids:
            for tid in tids:
                self._index(tickets.change(tid, lambda t: self._reply(t, dict(msg)), "system"))
            self.count["replies"] += not own
            return
        if not _allowed(sender, self.conf["senders"]) or not extract.KEYWORDS.search(subject + "\n" + text):
            return
        got = extract.read(subject, text, self.ai)
        if not got:
            self._skip(e, when, "")
            return
        again = fp if fp not in self.by_fp else f"{fp}@{e['id']}"      # the same words sent again are a request of their own; a person says whether it is the same order
        for i, fields in enumerate(got):
            self._index(tickets.create(ticket_id(again, i), msg, source, fields, "system"))
            self.count["tickets"] += 1

    def _skip(self, e: dict, when: dt.datetime, why: str) -> None:
        self.count["skipped"] += 1
        url = str(e.get("emailUrl") or "")
        row = {"from": str(e.get("from") or "")[:300], "subject": str(e.get("subject") or "")[:300], "date": when.isoformat(), "url": url if url.startswith("https://") else "", "why": why}
        tickets.change_state(lambda s: s.update(skipped=[row, *s["skipped"]][:50]))

    def _reply(self, t: dict, msg: dict) -> str | None:
        offer(t, msg, self.ours)
        t["messages"].append(msg)
        t["messages"].sort(key=lambda m: m.get("date") or "")
        t["messages"] = [t["messages"][0], *t["messages"][1:][-30:]]
        if msg["own"] or _address(msg["from"]) in self.ours:       # our own answer is not news, but may say it was billed
            if BILLED.search(msg["text"]):
                t["billed_hint"] = True
            return None if msg["own"] else f"Our own email from {msg['from']}"
        t["new_reply"] = True
        t["reply_amounts"] = sorted({*(t.get("reply_amounts") or []), *(a for a in extract.money_in(msg["text"]) if a != t.get("amount"))})[:8]
        if msg["files"] and asked_for_kyc(t):
            t["kyc_docs"] = True
        return f"New email from {msg['from']}"


def offer(t: dict, msg: dict, ours) -> None:
    """Accounts answered with a payment link in Gmail: kept, so that a person can use it here with one click. Only from our
    own mailboxes, the salesperson, or somebody they wrote to; never from the client or a stranger."""
    first = t["messages"][0]
    known = {a.lower() for _, a in getaddresses([first.get("from") or "", first.get("to") or "", first.get("cc") or ""])} - {(t.get("email") or "").lower(), ""}
    if not (msg.get("own") or _address(msg["from"]) in ours or _address(msg["from"]) in known):
        return
    link = extract.pay_link(msg["text"])
    if link and (msg.get("date") or "") >= ((t.get("offered") or {}).get("at") or ""):
        t["offered"] = {**link, "from": msg["from"], "at": msg.get("date") or ""}


def catch_up() -> None:
    """Requests that came in before the app looked at tax numbers, sums and links in replies: read once more, by rules."""
    every = [t for t in tickets.all_tickets() if t["status"] == "new" and "sum_check" not in t]
    ours = {m["email"] for m in tickets.state()["mailboxes"]}
    for one in every:
        first = one["messages"][0]
        text = f"{first.get('subject') or ''}\n\n{first.get('text') or ''}"
        alone = sum((t["messages"][0].get("fp"), t["messages"][0].get("date")) == (first.get("fp"), first.get("date")) for t in every) == 1

        def fn(t):
            t["offered"] = None
            t["sum_check"] = extract.sum_check(text, t.get("amount"), t.get("currency") or "") if alone else None
            for m in t["messages"][1:]:
                offer(t, m, ours)
            number = rules.tax_number(extract._one(text)["gstin"], t.get("country")) if alone and not t.get("gstin") else ""
            if number:
                t["gstin"] = number
                clients.link(t)
                return f"Tax number {number} found in the email"
        tickets.change(one["id"], fn, "system")


def run(since: dt.datetime | None = None) -> dict:
    """{busy} when a check is already running; otherwise the counts, whether all was read, and a problem per mailbox."""
    if not _running.acquire(blocking=False):
        return {"busy": True}
    try:
        try:
            catch_up()
        except Exception:                           # new mail matters more
            log.exception("billing: could not read older requests again")
        check, complete, errors = Check(time.monotonic(), since), True, {}
        for box in tickets.state()["mailboxes"]:
            try:
                complete = check.mailbox(box) and complete
            except Exception as exc:                # one broken mailbox does not stop the others
                log.exception("billing: could not read %s", box["email"])
                errors[box["email"]] = str(exc)[:300] or type(exc).__name__
                check._save_box(box["email"], error=errors[box["email"]])
        sent = reminders.run(check.late)            # after the mail, so that a reply that just came in stops the reminder
        return {"busy": False, **check.count, "reminders": sent, "complete": complete and not errors, "errors": errors}
    finally:
        _running.release()


def running() -> bool:
    return _running.locked()
