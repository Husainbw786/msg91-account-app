"""The mailboxes, through viaSocket's Gmail app (recon/viasocket.py). A connection may only list mail and reply; it is made
on viaSocket's own page, so this app never sees a Google password. A mailbox's script_id works like a password: it stays
on the server."""
from __future__ import annotations

import httpx

from recon import viasocket

APP = "gmail"
USER = "billing"                                    # the viaSocket user all billing mailboxes belong to
LIST, REPLY, PROFILE = ("List_all_Mails", "v5"), ("Reply_To_Thread", "v19"), ("Get_Profile", "v1")
_ACTION_IDS = ["row6xm9ah3xx", "rowpco656a3b", "rowuy36wurnn"]     # the same three, as the connect page names them
PAGE = 25


class NotSent(RuntimeError):
    """The email did not go out: safe to try again."""


class MaybeSent(RuntimeError):
    """No clear answer: the email may have gone out. A person checks Gmail's Sent folder first."""


def configured() -> bool:
    return viasocket.configured()


def connect_url(return_to: str, state: str) -> str:
    return viasocket.api_call(USER, "POST", "/embed/connect-link", {"app": APP, "return_to": return_to, "state": state,
                                                                     "actions": _ACTION_IDS, "limit_to_actions": True})["url"]


def open_mailbox(auth_id: str) -> dict:
    """{auth_id, script_id, email} for a connection just made; refuses one that is not ours."""
    if not any(c.get("id") == auth_id for c in viasocket.list_connections(USER)):
        raise viasocket.ViaSocketError("This mailbox connection was not found.")
    return _open(auth_id)


def finished(skip: set[str]) -> tuple[list[str], bool]:
    """(the Gmail connections made here that are not in skip, whether one was left before its last step).
    Asked of viaSocket itself, because its connect page does not always send the browser back to us."""
    gmail, new, half = viasocket.service_id_for(USER, APP), [], False
    for c in viasocket.list_connections(USER):
        if c.get("service_id") != gmail or not c.get("id") or c["id"] in skip or c.get("isExpired"):
            continue
        if c.get("limit_pending"):
            half = True
        else:
            new.append(c["id"])
    return new, half


def _open(auth_id: str) -> dict:
    script = viasocket.find_enabled_app(USER, APP, auth_id) or viasocket.enable_app(USER, APP, auth_id)
    who = viasocket.run_action(script, PROFILE[0], {}, PROFILE[1]) or {}
    if not who.get("emailAddress"):
        raise viasocket.ViaSocketError("The mailbox did not say which address it is.")
    return {"auth_id": auth_id, "script_id": script, "email": who["emailAddress"].lower()}


def page(script_id: str, token: str = "") -> tuple[list[dict], str]:
    """One page of mail, newest first, and the token of the next page ("" on the last)."""
    got = viasocket.run_action(script_id, LIST[0], {"max": PAGE, **({"pageToken": token} if token else {})}, LIST[1]) or {}
    if not isinstance(got, dict) or not ("emails" in got or "message" in got):
        raise viasocket.ViaSocketError("Gmail gave an answer this app does not understand.")
    return got.get("emails") or [], got.get("nextPageToken") or ""


def reply(script_id: str, thread_id: str, to: str, cc: str, text: str, attach: str = "") -> dict:
    """attach: the public address of a file to attach. Gmail leaves it out when it cannot be fetched, so the text has the link too."""
    data = {"threadId": thread_id, "replyMode": "specific", "to": to, "messageType": "text", "messageBody": text, **({"cc": cc} if cc else {}), **({"attachments": attach} if attach else {})}
    try:
        got = viasocket.run_action(script_id, REPLY[0], data, REPLY[1])
    except viasocket.ViaSocketError as exc:
        if exc.status >= 500:
            raise MaybeSent(str(exc)) from exc
        raise NotSent(str(exc)) from exc
    except httpx.ConnectError as exc:
        raise NotSent("Could not reach viaSocket.") from exc
    except httpx.HTTPError as exc:
        raise MaybeSent("The mail service did not answer in time.") from exc
    if not isinstance(got, dict) or not got.get("id"):
        raise MaybeSent("Gmail did not confirm the email.")
    return got
