"""Private read-only adaptive weight check-in using existing tracker and goal state."""
from flask import render_template

from food import web_goal_planning
from food.adaptive_coaching import build_check_in
from food.daily_coaching import DAILY_PROTEIN_GOAL_G


def register_adaptive_coaching_routes(app, *, reader, today):
    @app.get("/reports/weight-check-in")
    def adaptive_coaching():
        day=today()
        try:
            report=reader(day,"progress",30) if reader else None
        except Exception:
            report=None
        try:
            state=web_goal_planning.goal_state()
        except Exception:
            state=None
        return render_template("adaptive_coaching.html",review=build_check_in(report,state,day),
            protein_goal=DAILY_PROTEIN_GOAL_G)
