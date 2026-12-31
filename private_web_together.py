"""Authenticated household score comparison; no direct access to peer storage."""
from dataclasses import dataclass
from datetime import timedelta
from secrets import compare_digest
import json
import re

from flask import abort, flash, redirect, render_template, request, url_for
import requests
from urllib3.exceptions import HTTPError

from food.together_score import (PARTS, SCORE_START, local_week, select_week,
    sharing_enabled, set_sharing, validate_week, week_start)


@dataclass(frozen=True)
class TogetherConfig:
    own_name: str
    peer_name: str
    peer_host: str
    peer_port: int
    token: str


def configuration(env):
    token=env.get("HEALTH_TOGETHER_TOKEN","")
    if not token:
        return None
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}",token) or token in (
        env.get("HEALTH_PRIVATE_WEB_SECRET"),env.get("HEALTH_SYNC_TOKEN")):
        raise ValueError("Together requires its own high-entropy credential.")
    hosts={
        "healthcoach.tcpbotlab.com":("Tracy","Trish","healthcoach-trish.tcpbotlab.com",5081),
        "healthcoach-trish.tcpbotlab.com":("Trish","Tracy","healthcoach.tcpbotlab.com",5080),
    }
    host=env.get("HEALTH_PRIVATE_WEB_HOST")
    if host not in hosts:
        raise ValueError("Together requires one of the two dedicated hosts.")
    return TogetherConfig(*hosts[host],token)


def fetch_peer(config,start,current):
    """Fixed loopback peer, no proxy, redirects, cookies, or unbounded body."""
    try:
        with requests.Session() as session:
            session.trust_env=False
            with session.get(f"http://127.0.0.1:{config.peer_port}/internal/together",
                    params={"week":str(start)},headers={"Host":config.peer_host,
                        "Authorization":"Bearer "+config.token},
                    allow_redirects=False,timeout=(2,8),stream=True) as response:
                if response.status_code != 200:
                    return None
                payload=response.raw.read(4097,decode_content=True)
                if len(payload)>4096:
                    return None
                return validate_week(json.loads(payload),start,current)
    except (requests.RequestException,HTTPError,OSError,ValueError,TypeError):
        return None


def _total(parts):
    if parts is None or all(p is None for p in parts):
        return None
    return sum(p for p in parts if p is not None)


def _weekly(rows):
    recorded=[_total(parts) for parts in rows.values()]
    totals=[v for v in recorded if v is not None]
    return sum(totals) if totals else None


def register_together_routes(app, *, config, today, reader, issue, consume, mutation_lock, writable):
    def requested_week(current):
        try:
            return select_week(request.args.get("week"),current)
        except ValueError:
            abort(400,"Choose a valid Monday in the scoring history.")

    @app.get("/together")
    def together_redirect():
        # The live Together link is now the single Competition page.
        from food.competition import START
        raw=request.args.get("week")
        if raw:
            try:
                start=select_week(raw,today())
                if start<START:
                    return redirect(url_for("together",week=start))
            except ValueError:
                abort(400,"Choose a valid Monday.")
        return redirect(url_for("competition",week=raw))

    @app.get("/together/history")
    def together():
        current=today()
        start=requested_week(current)
        consent=sharing_enabled()
        own=local_week(start,current,reader)
        peer=fetch_peer(config,start,current) if consent else None
        # Recheck after potentially slow peer call: opt-out racing this request
        # must not display a fresh peer response.
        consent=sharing_enabled()
        if not consent:
            peer=None
        other=peer or {day:None for day in own}
        days=[]
        for i in range(7):
            day=start+timedelta(days=i)
            a,b=own[str(day)],other[str(day)]
            days.append({"day":day,"own":a,"peer":b,"own_total":_total(a),"peer_total":_total(b),
                         "open":day==current or (current>start+timedelta(days=6) and i==0)})
        eligible=all(row["day"]<current and row["own"] is not None and row["peer"] is not None
                     and None not in row["own"] and None not in row["peer"] for row in days)
        return render_template("together.html",own_name=config.own_name,peer_name=config.peer_name,consent=consent,peer_available=peer is not None,
            action=issue(("together-sharing",consent)) if writable else None,current=current,start=start,
            end=start+timedelta(days=6),previous=start-timedelta(days=7) if start>week_start(SCORE_START) else None,
            following=start+timedelta(days=7) if start<week_start(current) else None,
            parts=PARTS,days=days,own_week=_weekly(own),peer_week=_weekly(other),complete=eligible)

    @app.post("/together/sharing")
    def together_sharing():
        if not writable:
            abort(403,"Sharing settings are read-only.")
        choice=request.form.get("choice")
        if choice not in ("enable","disable"):
            abort(400,"Choose whether to share.")
        with mutation_lock:
            consume(("together-sharing",sharing_enabled()))
            try:
                set_sharing(choice=="enable")
            except Exception:
                abort(503,"Could not save sharing settings.")
        flash("Points sharing enabled." if choice=="enable" else "Points sharing disabled.","success")
        return redirect(url_for("together"),code=303)

    @app.get("/internal/together")
    def together_peer():
        # This exact endpoint is exempted from the usual session only on
        # local HTTP. Cloudflare HTTPS and non-loopback callers are refused.
        if request.is_secure or request.remote_addr!="127.0.0.1":
            abort(403)
        if not compare_digest(request.headers.get("Authorization","").encode("utf-8"),
                              ("Bearer "+config.token).encode("ascii")):
            abort(401)
        if not sharing_enabled():
            abort(403)
        current=today()
        start=requested_week(current)
        rows=local_week(start,current,reader)
        if not sharing_enabled():
            abort(403)
        return rows
