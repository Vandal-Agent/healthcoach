from datetime import date, timedelta
from unittest import TestCase
from food.daily_score import daily_score
from food.daily_workouts import workout_for_day

TODAY=date(2027,1,5)


def row(day, total, complete=True, started=True, completion="workout"):
    return {"day":day, "score":{"total":total,"complete":complete,
        "parts":[{"label":"Food logging","points":10},{"label":"Workout / recovery","points":20 if completion else 0},
                 {"label":"Sleep","points":15 if complete else None}]},
        "readings":{}, "completion":completion,"scoring_started":started}


class DailyRecapTests(TestCase):
    def render(self, rows):
        from food.daily_game_recap import format_game_recap
        return format_game_recap(today=TODAY,rows=rows)

    def test_no_records_no_fake_zero_workout_and_checkoff_link(self):
        empty=self.render([])
        self.assertIn("not yet available",empty)
        self.assertNotIn("0/100",empty)
        workout=workout_for_day(TODAY)
        self.assertIn(workout["title"],empty)
        self.assertIn(workout["url"],empty)
        self.assertIn(workout["duration"],empty)
        self.assertIn("https://healthcoach.tcpbotlab.com/",empty)
        yesterday=TODAY-timedelta(days=1)
        missing={"day":yesterday,"score":daily_score([],{},False),"readings":{},
            "completion":None,"scoring_started":True}
        self.assertNotIn("0/100",self.render([missing]))
        self.assertIn("not yet available",self.render([missing]))

    def test_partial_score_pending_not_best(self):
        r=row(TODAY-timedelta(days=1),35,False)
        text=self.render([r,row(TODAY-timedelta(days=2),10)])
        self.assertIn("35/100",text)
        self.assertIn("pending",text.lower())
        self.assertNotIn("New 90-day best",text)
        self.assertIn("90-day best score: 10/100",text)

    def test_best_tie_first_and_90_day_boundary(self):
        y=TODAY-timedelta(days=1)
        previous=row(TODAY-timedelta(days=2),80)
        stale=row(TODAY-timedelta(days=91),100)
        ineligible=row(TODAY-timedelta(days=3),99,False)
        before=row(TODAY-timedelta(days=4),100,True,False)
        future=row(TODAY,100)
        text=self.render([row(y,85),previous,stale,ineligible,before,future])
        self.assertIn("85/100",text)
        self.assertIn("New 90-day best",text)
        text=self.render([row(y,80),previous])
        self.assertIn("Tied your 90-day best",text)
        lower=self.render([row(y,70),previous])
        self.assertNotIn("New 90-day best",lower)
        self.assertIn("90-day best score: 80/100",lower)
        self.assertIn("First complete score",self.render([row(y,85)]))

    def test_prelaunch_or_no_yesterday_never_score_wrong_day(self):
        previous=row(TODAY-timedelta(days=2),90)
        self.assertIn("not yet available",self.render([previous]))
        self.assertNotIn("Yesterday: 90/100",self.render([previous]))
        self.assertIn("90-day best score: 90/100",self.render([previous]))
        self.assertIn("not yet available",self.render([row(TODAY-timedelta(days=1),90,True,False)]))

    def test_confirmed_recovery_is_credit_even_without_other_data(self):
        y=TODAY-timedelta(days=1)
        r={"day":y,"score":daily_score([],{},True),"readings":{},"completion":"recovery","scoring_started":True}
        text=self.render([r])
        self.assertIn("20/100",text)
        self.assertIn("pending",text.lower())
