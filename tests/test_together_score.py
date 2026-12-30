from datetime import date
from unittest.mock import patch, Mock
import pytest
from food import together_score as t

def test_week_bounds_and_reset():
    assert t.week_start(date(2027,1,3)) == date(2026,12,28)
    assert t.week_start(date(2027,1,4)) == date(2027,1,4)
    assert t.select_week(None,date(2027,1,4)) == date(2027,1,4)
    for value in ("2027-01-05","2027-01-11","2026-12-14","invalid"):
        with pytest.raises(ValueError):
            t.select_week(value,date(2027,1,4))

def test_points_only_and_week_end():
    day=date(2026,12,29)
    start=t.week_start(day)
    entries=[{"meal_category":"breakfast","protein_g":90,"canonical_name":"Private food"}]
    reader=Mock(return_value={"sheet_available":True,"completed":{"records_by_date":{str(day):{"steps":6000,"sleep_hours":7,"weight":200}}}})
    with patch.object(t,"read_reviewed_food_days",return_value=({day:entries},set())), patch.object(t,"read_workout_completions",return_value={day:"workout"}), patch.object(t,"load_targets_for_range",return_value={day:{"protein":90,"steps":6000,"sleep":7}}):
        result=t.local_week(start,day,reader)
    assert result[str(day)] == [10,20,20,20,15]
    assert result["2026-12-30"] is None
    assert len(result)==7
    assert result["2026-12-28"] == [None,None,None,0,None]
    reader.assert_called_once_with(date(2026,12,30),"progress",7)

def test_consent_off_by_default_and_revocable(tmp_path):
    import sqlite3
    db=tmp_path/"food.db"
    sqlite3.connect(db).close()
    with patch.object(t.database,"DATABASE_PATH",db):
        assert not t.sharing_enabled()
        t.set_sharing(True)
        assert t.sharing_enabled()
        t.set_sharing(False)
        assert not t.sharing_enabled()

def test_validate_strict_point_shape():
    start=date(2026,12,28)
    rows={str(start+t.timedelta(days=i)):None for i in range(7)}
    rows[str(start)]=[25,20,20,20,15]
    assert t.validate_week(rows,start,date(2026,12,28))==rows
    for malformed in ([25,20,20,20,16],[True,20,20,20,15],{"weight":100}):
        with pytest.raises(ValueError):
            t.validate_week({**rows,str(start):malformed},start,start)
    with pytest.raises(ValueError):
        t.validate_week({**rows,"2026-12-29":[25,20,20,20,15]},start,start)
