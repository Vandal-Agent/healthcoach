from datetime import date
import re
from unittest.mock import Mock,patch
from werkzeug.security import generate_password_hash
import pytest
from food import database,finder,ledger,library,pantry,goals
from private_web import create_app

@pytest.fixture
def web(tmp_path,monkeypatch):
    db=tmp_path/"food.db"
    for module in (database,finder,ledger,library,pantry,goals):
        monkeypatch.setattr(module,"DATABASE_PATH",db)
    database.initialize_database(db)
    day=[date(2026,12,28)]
    def build(writable=True):
        app=create_app(secret="x"*64,password_hash=generate_password_hash("test-pw"),
            today=lambda:day[0], metrics=Mock(return_value={}),
            sync=Mock() if writable else None,secure=False)
        client=app.test_client()
        token=re.search(rb'name="csrf" value="([^"]+)"',client.get("/login").data)[1].decode()
        client.post("/login",data={"csrf":token,"password":"test-pw"})
        return app,client
    return day,build

def fields(result):
    form=re.search(rb'<form[^>]+action="/strength"[^>]*>.*?</form>',result.data,re.S)[0]
    return {k.decode():v.decode() for k,v in re.findall(rb'name="(csrf|action|day)" value="([^"]+)"',form)}

def sample(result,kind="finish",**override):
    return {**fields(result),"kind":kind,"resistance-chest-press":"Gray","rep-chest-press-1":"10",**override}

def test_dashboard_and_private_route(web):
    day,build=web
    app,client=build()
    home=client.get("/exercise")
    assert b"Tower 200" in home.data
    assert b"/strength" in home.data
    assert app.test_client().get("/strength").status_code==302
    assert b"Upper body A" in client.get("/strength").data
    day[0]=date(2026,12,30)
    html=client.get("/strength")
    assert b"Day 1" in html.data
    assert b"Upper body A" in html.data
    assert b"Monday" not in html.data
    assert b"Workout of the day" in client.get("/exercise").data

def test_record_finish_reopen_history_and_no_double_credit(web):
    from food.daily_workouts import read_workout_completions,set_workout_completion
    day,build=web
    _,client=build()
    page=client.get("/strength")
    post=sample(page,"save")
    saved=client.post("/strength",data=post,follow_redirects=True)
    assert saved.status_code==200
    assert b"Saved progress" in saved.data
    assert read_workout_completions(day[0],day[0])=={}
    assert client.post("/strength",data=post).status_code==409
    set_workout_completion(day[0],"recovery")
    finished=client.post("/strength",data=sample(saved),follow_redirects=True)
    assert finished.status_code==200
    assert b"Strength workout completed" in finished.data
    assert b"Strength workout completed" in client.get("/exercise").data
    assert read_workout_completions(day[0],day[0])=={day[0]:"workout"}
    reopened=client.post("/strength",data={**fields(finished),"kind":"reopen"},follow_redirects=True)
    assert reopened.status_code==200
    assert read_workout_completions(day[0],day[0])=={day[0]:"recovery"}
    assert b'value="Gray"' in reopened.data
    day[0]=date(2027,1,4)
    prior=client.get("/strength")
    assert b"Last recorded" in prior.data and b"Gray" in prior.data
    assert b"2026-12-28" in prior.data

def test_validation_and_stale_day(web):
    day,build=web
    _,client=build()
    page=client.get("/strength")
    assert client.post("/strength",data=sample(page,csrf="wrong")).status_code==400
    assert client.post("/strength",data=sample(page,**{"rep-chest-press-1":"1000"})).status_code==400
    day[0]=date(2026,12,29)
    assert client.post("/strength",data=sample(page)).status_code==400
    assert b'action="/strength"' not in client.get("/strength?day=2026-12-28").data

def test_preview_read_only(web):
    _,build=web
    _,client=build(False)
    page=client.get("/strength")
    assert page.status_code==200
    assert b'action="/strength"' not in page.data
    csrf=re.search(rb'name="csrf" value="([^"]+)"',page.data)[1].decode()
    assert client.post("/strength",data={"csrf":csrf}).status_code==403

def test_morning_recaps_show_optional_flexible_tower():
    from food.daily_game_recap import format_game_recap
    text=format_game_recap(today=date(2026,12,28),rows=[])
    assert "Tower 200" in text and "next workout" in text
    assert "https://healthcoach.tcpbotlab.com/strength" in text
    assert "Tower 200" in format_game_recap(today=date(2026,12,30),rows=[])

def test_two_forms_cannot_overwrite_newer_session(web):
    _,build=web
    _,client=build()
    first=client.get("/strength")
    second=client.get("/strength")
    assert client.post("/strength",data=sample(first,"save")).status_code==303
    assert client.post("/strength",data=sample(second,"finish")).status_code==409

def test_strength_and_recovery_report_single_award(web):
    from food.daily_workouts import set_workout_completion
    day,build=web
    _,client=build()
    set_workout_completion(day[0],"recovery")
    assert client.post("/strength",data=sample(client.get("/strength"))).status_code==303
    home=client.get("/exercise")
    assert home.data.count("completed · 20 points".encode())==1
    assert b"No extra points" in home.data

def test_completion_changes_next_session_not_weekday(web):
    day,build=web
    _,client=build()
    assert client.post("/strength",data=sample(client.get("/strength"))).status_code==303
    assert b"Day 1" in client.get("/strength").data
    day[0]=date(2026,12,30)
    html=client.get("/strength").data
    assert b"Day 2" in html and b"Lower body A" in html
    day[0]=date(2027,1,3)
    assert b"Lower body A" in client.get("/strength").data
    assert b"Upper body A" in client.get("/strength?day=2026-12-28").data
