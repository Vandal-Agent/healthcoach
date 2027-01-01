"""Private household challenge with a separately consented, bounded peer export."""
from datetime import date, timedelta
from secrets import compare_digest, token_hex
import json
import sqlite3
import requests
from urllib3.exceptions import HTTPError
from flask import abort, flash, redirect, render_template, request, url_for
from food.competition import (
    START, ACTIVITIES, GOAL_SOURCES, PARTS, MAXIMUM, select_week, week_start, editable_day,
    load_settings, save_settings, get_checkoffs, set_checkoff, sharing, set_sharing,
    build_week, validate_snapshot, reward_status, has_final,
)


def fetch_peer(config,start,current):
    try:
        with requests.Session() as session:
            session.trust_env=False
            with session.get(f"http://127.0.0.1:{config.peer_port}/internal/competition",
                    params={"week":str(start)},headers={"Host":config.peer_host,"Authorization":"Bearer "+config.token},
                    allow_redirects=False,timeout=(2,8),stream=True) as response:
                if response.status_code!=200: return None
                data=response.raw.read(24577,decode_content=True)
                if len(data)>24576: return None
                return validate_snapshot(json.loads(data),start,current)
    except (requests.RequestException,HTTPError,OSError,ValueError,TypeError,KeyError,OverflowError,AttributeError):
        return None


def register_competition_routes(app, *, config, today, reader, issue, consume, mutation_lock,
                                writable, activity_receipts=None, body_composition_reader=None):
    app.jinja_env.tests["contains"] = lambda container, item: item in container

    def requested_week(current,raw=None):
        try: return select_week(request.args.get("week") if raw is None else raw,current)
        except (ValueError,TypeError): abort(400,"Choose a valid Monday.")

    def local(start,current):
        try: return build_week(start,current,reader,activity_receipts)
        except (ValueError,OSError,TypeError,KeyError,sqlite3.Error):
            abort(503,"Competition data is temporarily unavailable.")

    def token(day,key,checked):
        return issue(("competition-check",str(day),key,checked))

    def close_due():
        current=today()
        start=week_start(current)-timedelta(days=7)
        if current.weekday()!=0 and start>=START and not has_final(start):
            with mutation_lock:
                build_week(start,current,reader,activity_receipts)

    # The production listeners call this after Monday's review window closes.
    # No background worker is started in a test or preview Flask application.
    app.extensions["competition_close_due"] = close_due

    @app.get("/competition")
    def competition():
        section=request.args.get("section")
        if section in ("settings","sharing"):
            return redirect(url_for("competition_preferences",section=section)+"#"+section)
        if section=="stretching":
            return redirect(url_for("exercise_home",section="stretching")+"#stretching")
        current=today(); start=requested_week(current)
        own=local(start,current)
        consent=sharing()
        peer=fetch_peer(config,start,current) if consent["scores"] else None
        consent=sharing()
        if not consent["scores"]: peer=None
        if peer and not consent["weights"]: peer={**peer,"weight":None}
        days=[]
        for i,own_day in enumerate(own["days"]):
            day=start+timedelta(days=i)
            other=peer["days"][i] if peer else None
            row={"day":day,"own":own_day,"peer":other,"actions":{},
                 "goal_actions":{},"editable":writable and editable_day(day,current)}
            if own_day and row["editable"]:
                for key in ACTIVITIES:
                    if key!="home_strength" and day!=current:
                        row["actions"][key]=token(day,key,key in own_day["activities"])
                for g in own["goals"]:
                    if g["source"]=="manual" and day!=current:
                        row["goal_actions"][g["id"]]=token(day,"goal:"+g["id"],str(day) in g["checked"])
            days.append(row)
        tracy=own if config.own_name=="Tracy" else peer
        combined=own["weekly"]+peer["weekly"] if peer else None
        loss=tracy["weight"]["loss"] if tracy and tracy["weight"] else None
        thresholds=tracy["thresholds"] if tracy else [1,1.5]
        reward_final=bool(peer and own["complete"] and peer["complete"] and loss is not None)
        rewards=reward_status(combined or 0,loss,reward_final,*thresholds)
        if rewards[-1]["eligible"]: rewards[-2]["eligible"]=False
        composition=None
        if body_composition_reader and config.own_name=="Trish" and start==week_start(current):
            try: composition=(body_composition_reader() or {}).get("lean_body_mass_lb")
            except Exception: pass
        def kroc_count(snapshot):
            return sum(bool(day and any(a.startswith("kroc_") for a in day["activities"])) for day in snapshot["days"]) if snapshot else None
        return render_template("competition.html",own=own,peer=peer,own_name=config.own_name,peer_name=config.peer_name,
            own_kroc=kroc_count(own),peer_kroc=kroc_count(peer),
            days=days,today_row=next((row for row in days if row["day"]==current),None),
            current=current,start=start,end=start+timedelta(days=6),parts=list(zip(PARTS,MAXIMUM)),
            activities=ACTIVITIES,consent=consent,combined=combined,rewards=rewards,reward_final=reward_final,
            loss=loss,
            previous=start-timedelta(days=7) if start>START else None,
            following=start+timedelta(days=7) if start<week_start(current) else None,
            review=week_start(current)-timedelta(days=7) if current.weekday()==0 and week_start(current)>START else None,
            composition=composition)

    @app.get("/settings/competition")
    def competition_preferences():
        current=today()
        next_week=week_start(current)+timedelta(days=7)
        setting=load_settings(next_week)
        consent=sharing()
        return render_template("competition_preferences.html",own_name=config.own_name,
            setting=setting,next_week=next_week,sources=GOAL_SOURCES,consent=consent,
            settings_action=issue(("competition-settings",str(current),setting)) if writable else None,
            sharing_action=issue(("competition-sharing",consent)) if writable else None)

    @app.post("/competition/check")
    def competition_check():
        if not writable: abort(403)
        try:
            day=date.fromisoformat(request.form.get("day",""))
            if str(day)!=request.form.get("day"): raise ValueError()
        except ValueError: abort(400)
        key=request.form.get("key",""); checked=request.form.get("checked")
        if checked not in ("yes","no"): abort(400)
        current=today()
        if not editable_day(day,current): abort(400,"This week is closed.")
        with mutation_lock:
            previous=key in get_checkoffs(day,day).get(day,set())
            consume(("competition-check",str(day),key,previous))
            if today()!=current: abort(409,"The date changed. Reload.")
            try: set_checkoff(day,current,key,checked=="yes")
            except ValueError as e: abort(400,str(e))
        if day==current:
            destination=request.form.get("return_to")
            if destination=="inputs" and key.startswith("goal:"):
                return redirect(url_for("daily_inputs")+"#personal-goals",code=303)
            if destination in ("inputs","exercise") and key in ACTIVITIES:
                return redirect(url_for("exercise_home")+"#workout",code=303)
        return redirect(url_for("competition",week=week_start(day),section="days",day=day)+"#day-"+str(day),code=303)

    @app.post("/competition/settings")
    def competition_settings():
        if not writable: abort(403)
        current=today()
        with mutation_lock:
            previous=load_settings(week_start(current)+timedelta(days=7))
            consume(("competition-settings",str(current),previous))
            if today()!=current: abort(409,"The date changed. Reload.")
            goals=[]
            try:
                for i in range(10):
                    name=request.form.get(f"name-{i}","").strip()
                    if not name: continue
                    goals.append({"id":request.form.get(f"id-{i}") or token_hex(8),"name":name,
                                  "days":int(request.form.get(f"days-{i}","")),"source":request.form.get(f"source-{i}")})
                targets={k:request.form.get(k) for k in ("protein","steps","sleep")}
                low,high=(request.form.get("pizza_loss"),request.form.get("higher_loss")) if config.own_name=="Tracy" else (previous["pizza_loss"],previous["higher_loss"])
                effective=save_settings(current,goals,targets,low,high)
            except (ValueError,TypeError) as exc: abort(400,str(exc))
        flash(f"Goals saved for the week of {effective}.","success")
        return redirect(url_for("competition_preferences",section="settings")+"#settings",code=303)

    @app.post("/competition/sharing")
    def competition_sharing():
        if not writable: abort(403)
        choice=request.form.get("choice")
        if choice not in ("off","scores","weights"): abort(400)
        with mutation_lock:
            consume(("competition-sharing",sharing()))
            set_sharing(choice!="off",choice=="weights")
        return redirect(url_for("competition_preferences",section="sharing")+"#sharing",code=303)

    @app.get("/internal/competition")
    def competition_peer():
        if request.is_secure or request.remote_addr!="127.0.0.1": abort(403)
        if not compare_digest(request.headers.get("Authorization","").encode(),("Bearer "+config.token).encode("ascii")): abort(401)
        if not sharing()["scores"]: abort(403)
        current=today()
        snapshot=local(requested_week(current),current)
        consent=sharing()
        if not consent["scores"]: abort(403)
        return {**snapshot,"weight":snapshot["weight"] if consent["weights"] else None,"burn":None}
