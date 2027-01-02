"""Run a fully featured second account without the legacy public listener."""
import os
import threading
from instance_settings import validate_isolated


def prepare():
    config = validate_isolated(os.environ)
    # Umask and private storage are established before any app modules import.
    os.umask(0o077)
    for name in ("data", "logs", "backups"):
        (config.root / name).mkdir(mode=0o700, exist_ok=True)
    import app as bot
    from food import database as food_db
    from memory import database as memory_db
    from private_web_runtime import make_live_app
    if (food_db.DATABASE_PATH != config.root / "data" / "healthcoach_food.db"
            or memory_db.DATABASE_PATH != config.root / "data" / "healthcoach_memory.db"
            or bot.INSTANCE_ROOT != config.root or not bot.ISOLATED_MODE):
        raise RuntimeError("Account storage is not isolated.")
    food_db.initialize_database()
    memory_db.initialize_database()
    web = make_live_app(bot, os.environ)
    if web is None:
        raise RuntimeError("Isolated private web application is required.")
    return bot, config, web


def main():
    bot, config, web = prepare()
    from private_web_runtime import make_private_server, start_competition_closer, start_reminder_scheduler
    server = make_private_server(web, config.port)
    start_competition_closer(web)
    start_reminder_scheduler(web)
    if config.telegram:
        # A separate bot and chat must be expressly configured. Neither loop is
        # launched for a web-only account; no legacy credentials are inherited.
        for target in (bot.telegram_poll_loop, bot.scheduler_loop):
            threading.Thread(target=target, daemon=True).start()
    server.run()


if __name__ == "__main__":
    main()
