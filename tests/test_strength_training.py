import sqlite3
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch
import pytest

from food import database, daily_workouts

MON = date(2026,12,28)

@pytest.fixture
def store(tmp_path):
    db = tmp_path/"food.db"
    database.initialize_database(db)
    with patch.object(database,"DATABASE_PATH",db):
        yield db

def test_flexible_four_day_catalog(store):
    from food.strength_training import plan_for_day, save_session
    days=[MON,MON+timedelta(days=2),MON+timedelta(days=5),MON+timedelta(days=14)]
    ids=[]
    for i,day in enumerate(days,1):
        p=plan_for_day(day)
        assert p["number"]==i
        assert len(p["exercises"])==5
        assert all(e["instruction"] for e in p["exercises"])
        save_session(day,example(day),True)
        assert plan_for_day(day)==p
        ids.append(p["id"])
    assert len(set(ids))==4
    assert plan_for_day(days[-1]+timedelta(days=1))["number"]==1
    assert plan_for_day(MON)["number"]==1

def test_partial_and_recovery_do_not_advance(store):
    from food.strength_training import plan_for_day,save_session
    save_session(MON,example(),False)
    next_day=MON+timedelta(days=3)
    daily_workouts.set_workout_completion(next_day,"recovery")
    assert plan_for_day(next_day)["number"]==1
    save_session(next_day,example(next_day),True)
    assert plan_for_day(next_day+timedelta(days=1))["number"]==2
    save_session(next_day,example(next_day),False)
    assert plan_for_day(next_day+timedelta(days=1))["number"]==1

def example(day=MON):
    from food.strength_training import plan_for_day
    return {plan_for_day(day)["exercises"][0]["id"]: {"resistance":"Gray","reps":[10,12]}}

def test_save_partial_then_finish_and_undo(store):
    from food.strength_training import save_session, read_session, history, plan_for_day
    save_session(MON,example(),False)
    assert not read_session(MON)["completed"]
    assert not daily_workouts.read_workout_completions(MON,MON)
    save_session(MON,example(),True)
    assert daily_workouts.read_workout_completions(MON,MON)=={MON:"workout"}
    assert read_session(MON)["sets"]==example()
    assert history(MON)[0]["sets"]==example()
    assert plan_for_day(MON+timedelta(days=1))["number"]==2
    save_session(MON,example(),False)
    assert not daily_workouts.read_workout_completions(MON,MON)

def test_legacy_checkoff_and_strength_independent(store):
    from food.strength_training import save_session
    daily_workouts.set_workout_completion(MON,"recovery")
    save_session(MON,example(),True)
    assert daily_workouts.read_workout_completions(MON,MON)=={MON:"workout"}
    daily_workouts.set_workout_completion(MON,None)
    assert daily_workouts.read_workout_completions(MON,MON)=={MON:"workout"}
    daily_workouts.set_workout_completion(MON,"recovery")
    save_session(MON,example(),False)
    assert daily_workouts.read_workout_completions(MON,MON)=={MON:"recovery"}

def test_missing_store_fails_closed(store):
    from food.strength_training import read_session, save_session
    values=example()
    store.unlink()
    with pytest.raises(FileNotFoundError):
        read_session(MON)
    with pytest.raises(FileNotFoundError):
        save_session(MON,values,True)
    assert not store.exists()

def test_reads_do_not_create_table(store):
    from food.strength_training import read_session, history
    assert read_session(MON) is None
    assert history(MON)==[]
    with sqlite3.connect(store) as c:
        assert not c.execute("SELECT 1 FROM sqlite_master WHERE name='strength_sessions'").fetchone()

def test_account_isolation(store,tmp_path):
    from food.strength_training import save_session, history, plan_for_day
    save_session(MON,example(),True)
    other=tmp_path/"other.db"
    database.initialize_database(other)
    with patch.object(database,"DATABASE_PATH",other):
        assert plan_for_day(MON+timedelta(days=1))["number"]==1
        assert not history(MON)
        assert not daily_workouts.read_workout_completions(MON,MON)
        save_session(MON,{next(iter(example())):{"resistance":"Light","reps":[8]}},True)
    assert history(MON)[0]["sets"]==example()
    assert plan_for_day(MON+timedelta(days=1))["number"]==2

def test_invalid_inputs_cannot_award_points(store):
    from food.strength_training import save_session, read_session
    key=next(iter(example()))
    for day,values in [(MON,{}),(MON,{"bogus":{"reps":[12],"resistance":"x"}}),
        (MON,{key:{"reps":[0],"resistance":"x"}}),(MON,{key:{"reps":[True],"resistance":"x"}}),
        (MON,{key:{"reps":[8,8,8,8],"resistance":"x"}}),
        (MON-timedelta(days=1),{})]:
        with pytest.raises(ValueError):
            save_session(day,values,True)
    assert read_session(MON) is None
