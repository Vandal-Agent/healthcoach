"""Named meal shortcuts in the Food DB; not recipes and never diary entries.

The optional additive tables are created transactionally on the first save.
Existing databases and read-only views need no schema changes at startup.
"""
from math import isfinite
from pathlib import Path

from food import database

MAX_GROUPS = 100
MAX_ITEMS = 20


def _storage_exists(conn):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='saved_meal_groups'"
    ).fetchone() is not None


def _ensure_storage(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS saved_meal_groups (
        group_id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE,
        revision INTEGER NOT NULL DEFAULT 1
    )""")
    # References are snapshots of IDs, not restrictive foreign keys to Foods:
    # Food Library cleanup may archive/consolidate a food; show it as stale rather
    # than blocking cleanup or silently choosing a replacement nutrition record.
    conn.execute("""CREATE TABLE IF NOT EXISTS saved_meal_items (
        group_id INTEGER NOT NULL REFERENCES saved_meal_groups(group_id) ON DELETE CASCADE,
        food_id INTEGER NOT NULL,
        saved_version_id INTEGER NOT NULL,
        saved_name TEXT NOT NULL, saved_serving TEXT NOT NULL,
        quantity REAL NOT NULL CHECK(quantity > 0 AND quantity <= 100),
        position INTEGER NOT NULL,
        PRIMARY KEY(group_id, food_id)
    )""")


def list_groups():
    """Read existing shortcuts only, including stale food snapshot labels."""
    if not Path(database.DATABASE_PATH).is_file():
        return []
    with database.get_connection(database.DATABASE_PATH) as conn:
        if not _storage_exists(conn):
            return []
        rows = conn.execute("""SELECT g.group_id, g.name, g.revision,
            i.food_id, i.saved_version_id, i.saved_name, i.saved_serving, i.quantity
            FROM saved_meal_groups g
            JOIN saved_meal_items i ON g.group_id=i.group_id
            ORDER BY g.name_key, g.group_id, i.position""").fetchall()
    groups = {}
    for row in rows:
        item = dict(row)
        group = groups.setdefault(item["group_id"], {
            "group_id": item.pop("group_id"), "name": item.pop("name"),
            "revision": item.pop("revision"), "items": [],
        })
        group["items"].append(item)
    return list(groups.values())


def get_group(group_id):
    return next((g for g in list_groups() if g["group_id"] == group_id), None)


def save_group(*, name, items, group_id=None, revision=None):
    """Validate current active nutrition and save/update shortcut atomically.

    items are (food_id, active_nutrition_version_id, default quantity), never
    nutrition values from form input. An outdated revision or duplicate name
    fails without changing any existing group.
    """
    name = " ".join(str(name or "").split())
    if not 1 <= len(name) <= 80:
        raise ValueError("Enter a meal name from 1 to 80 characters.")
    if not 1 <= len(items) <= MAX_ITEMS:
        raise ValueError("Choose between one and twenty foods.")
    seen = set()
    with database.get_connection(database.DATABASE_PATH) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _ensure_storage(conn)
        checked = []
        for fid, version, qty in items:
            if fid in seen or not isfinite(qty) or not 0 < qty <= 100:
                raise ValueError("Choose each food once and enter a valid amount.")
            seen.add(fid)
            row = conn.execute("""SELECT f.canonical_name, f.serving_description, n.calories
                FROM foods f JOIN nutrition_versions n
                  ON n.nutrition_version_id=f.active_nutrition_version_id AND n.food_id=f.food_id
                WHERE f.food_id=? AND f.active_nutrition_version_id=?
                  AND COALESCE(f.verification_source,'') NOT IN ('archived_user_food','quick_calorie_diary_only')
                  AND NOT EXISTS (SELECT 1 FROM food_consolidations c WHERE c.duplicate_food_id=f.food_id)
                """,(fid, version)).fetchone()
            if row is None or row["calories"] is None or not isfinite(row["calories"]) or row["calories"] < 0:
                raise ValueError("A selected food is no longer available. Refresh the picker.")
            checked.append((fid,version,row["canonical_name"],row["serving_description"] or "serving",qty))
        if conn.execute("SELECT 1 FROM saved_meal_groups WHERE name_key=? AND group_id!=?",
                        (name.casefold(), group_id or -1)).fetchone():
            raise ValueError("A saved meal already has that name.")
        if group_id is None:
            if conn.execute("SELECT COUNT(*) FROM saved_meal_groups").fetchone()[0] >= MAX_GROUPS:
                raise ValueError("Remove an unused saved meal before adding another.")
            group_id = conn.execute(
                "INSERT INTO saved_meal_groups(name,name_key) VALUES (?,?)",(name,name.casefold())
            ).lastrowid
        else:
            cursor = conn.execute("""UPDATE saved_meal_groups SET name=?,name_key=?,revision=revision+1
                WHERE group_id=? AND revision=?""",(name,name.casefold(),group_id,revision))
            if cursor.rowcount != 1:
                raise ValueError("This saved meal changed. Reopen it.")
            conn.execute("DELETE FROM saved_meal_items WHERE group_id=?",(group_id,))
        conn.executemany("""INSERT INTO saved_meal_items(group_id, food_id, saved_version_id,
            saved_name, saved_serving, quantity, position) VALUES (?,?,?,?,?,?,?)""",
            [(group_id,*item,i) for i,item in enumerate(checked)])
    return group_id


def delete_group(group_id,revision):
    """Delete only the shortcut; immutable food logs are not touched."""
    with database.get_connection(database.DATABASE_PATH) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not _storage_exists(conn) or conn.execute(
            "DELETE FROM saved_meal_groups WHERE group_id=? AND revision=?",(group_id,revision)
        ).rowcount != 1:
            raise ValueError("This saved meal changed. Reopen it.")
