"""Opt-in, catalog-only household storage. No personal-table data leaves its DB.

The canonical snapshot uses a recoverable two-phase publication protocol.
Each account can recover only its own pending transaction; flock serializes
both processes without crossing private filesystem boundaries.
"""
from __future__ import annotations

try:
    import fcntl
except ImportError:  # Standalone previews remain available on Windows.
    fcntl = None
import json
import os
import shutil
import sqlite3
import time
import uuid
from pathlib import Path
from contextlib import closing

QUICK = "quick_calorie_diary_only"
MARKER = "household_catalog_marker"
# Explicit allowlist. Personal usage counts and activity timestamps are scrubbed.
TABLES = {
    "foods": ("food_id",),
    "nutrition_versions": ("nutrition_version_id",),
    "food_aliases": ("food_alias_id",),
    "barcode_mappings": ("barcode_mapping_id",),
    "pantry_items": ("pantry_item_id",),
    "saved_recipes": ("saved_recipe_id",),
    "saved_recipe_ingredients": ("saved_recipe_ingredient_id",),
    "food_consolidations": ("duplicate_food_id",),
    "food_duplicate_reviews": ("first_food_id", "second_food_id"),
}
COLUMNS = {
    "foods": "food_id search_key canonical_name brand restaurant food_type serving_description serving_amount serving_unit verification_status verification_source source_item_id source_url last_verified_at uses_since_verification next_verification_due active_nutrition_version_id created_at updated_at",
    "nutrition_versions": "nutrition_version_id food_id version_number calories protein_g carbohydrates_g fat_g fiber_g sugar_g sodium_mg serving_amount serving_unit verification_status verification_source source_item_id source_url verified_at created_at",
    "food_aliases": "food_alias_id food_id alias_text normalized_alias created_at updated_at",
    "barcode_mappings": "barcode_mapping_id barcode_key barcode_text food_id created_at updated_at",
    "pantry_items": "pantry_item_id display_name normalized_name food_id source barcode_text storage_area food_category created_at updated_at",
    "saved_recipes": "saved_recipe_id food_id meal_type summary ingredients_json preparation_steps_json estimate_notes heart_healthy_pick heart_healthy_reason yield_servings created_at updated_at",
    "saved_recipe_ingredients": "saved_recipe_ingredient_id saved_recipe_id position food_id nutrition_version_id amount_description serving_multiplier created_at updated_at",
    "food_consolidations": "duplicate_food_id primary_food_id created_at",
    "food_duplicate_reviews": "first_food_id second_food_id decision created_at updated_at",
}
COLUMNS = {t: tuple(c.split()) for t,c in COLUMNS.items()}
AUTO = tuple(t for t in TABLES if t not in ("food_consolidations","food_duplicate_reviews"))


def _rows(conn, table):
    return [dict(r) for r in conn.execute(f"SELECT * FROM {table}")]


def _key(table, row):
    return tuple(row[k] for k in TABLES[table])


def _exists(conn, table):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def _validate_schema(conn):
    for t,columns in COLUMNS.items():
        if {r[1] for r in conn.execute(f"PRAGMA table_info({t})")} != set(columns):
            raise ValueError("Household sharing requires review of changed catalog schema.")


def snapshot(conn):
    _validate_schema(conn)
    private = {r["food_id"] for r in conn.execute(
        "SELECT food_id FROM foods WHERE verification_source=?", (QUICK,))}
    data = {}
    for table in TABLES:
        rows = []
        for row in (dict(r) for r in conn.execute(f"SELECT {','.join(COLUMNS[table])} FROM {table}")):
            if table == "foods":
                if row["food_id"] in private:
                    continue
                row["uses_since_verification"] = 0
                row["updated_at"] = row["last_verified_at"] or row["created_at"]
            elif any(row.get(k) in private for k in ("food_id","duplicate_food_id","primary_food_id","first_food_id","second_food_id")):
                # Only diary-only nutrition belongs to a private anchor. Other
                # dangling catalog references indicate an invalid local record.
                if table == "nutrition_versions":
                    continue
                raise ValueError("Private diary entry cannot be part of the shared catalog.")
            if table == "nutrition_versions" and row["verification_source"] == QUICK:
                raise ValueError("Diary-only nutrition cannot be shared.")
            rows.append(row)
        data[table] = sorted(rows, key=lambda r: _key(table,r))
    data["sequences"] = {t: int(r["seq"]) for r in conn.execute("SELECT name,seq FROM sqlite_sequence")
                         if (t:=r["name"]) in AUTO}
    return data


def encode(data):
    return json.dumps(data, separators=(",",":"), sort_keys=True, allow_nan=False)


def _set_sequences(conn, data):
    for table in AUTO:
        seq = data["sequences"].get(table, 0)
        row = conn.execute("SELECT seq FROM sqlite_sequence WHERE name=?", (table,)).fetchone()
        if row is None:
            conn.execute("INSERT INTO sqlite_sequence(name,seq) VALUES (?,?)",(table,seq))
        elif row[0] < seq:
            conn.execute("UPDATE sqlite_sequence SET seq=? WHERE name=?",(seq,table))


def _insert(conn, table, row, *, upsert=False):
    columns = tuple(row)
    # Snapshot column names are checked against the local, known schema before use.
    expected = set(COLUMNS[table])
    if set(columns) != expected:
        raise ValueError("Household catalog columns do not match local schema.")
    sql = f"INSERT INTO {table} ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})"
    if upsert:
        pk = TABLES[table]
        updates = ','.join(f"{k}=excluded.{k}" for k in columns if k not in pk)
        sql += f" ON CONFLICT ({','.join(pk)}) DO UPDATE SET {updates}"
    conn.execute(sql, tuple(row[k] for k in columns))


def _validate_payload(data):
    if set(data) != set(TABLES) | {"sequences"}:
        raise ValueError("Unexpected household catalog fields.")
    for t in TABLES:
        if any(set(row)!=set(COLUMNS[t]) for row in data[t]):
            raise ValueError("Unexpected household catalog columns.")
    if set(data["sequences"]) - set(AUTO) or any(type(v) is not int or v<0 for v in data["sequences"].values()):
        raise ValueError("Invalid household sequence counters.")
    ids = {r["food_id"] for r in data["foods"]}
    versions = {r["nutrition_version_id"]:r["food_id"] for r in data["nutrition_versions"]}
    for r in data["foods"]:
        if r["food_id"] <= 0 or r["verification_source"] == QUICK or r["uses_since_verification"] != 0:
            raise ValueError("Private or invalid food in household catalog.")
        active=r["active_nutrition_version_id"]
        if active is not None and versions.get(active) != r["food_id"]:
            raise ValueError("Invalid active nutrition reference.")
    for r in data["nutrition_versions"]:
        if r["nutrition_version_id"] <= 0 or r["food_id"] not in ids or r["verification_source"] == QUICK:
            raise ValueError("Private or invalid nutrition in household catalog.")
    recipe_ids={r["saved_recipe_id"] for r in data["saved_recipes"]}
    for r in data["saved_recipe_ingredients"]:
        if r["saved_recipe_id"] not in recipe_ids or versions.get(r["nutrition_version_id"])!=r["food_id"]:
            raise ValueError("Invalid household recipe ingredient reference.")
    for t in TABLES:
        if len({_key(t,r) for r in data[t]}) != len(data[t]):
            raise ValueError("Duplicate catalog identity.")
        for r in data[t]:
            for k in ("food_id","duplicate_food_id","primary_food_id","first_food_id","second_food_id"):
                if k in r and r[k] is not None and r[k] not in ids:
                    raise ValueError("Invalid household food reference.")


def apply_snapshot(conn, data, *, stage=False):
    """Replace only shared definitions; keep personal foreign keys and counters."""
    _validate_payload(data)
    previous = {r["food_id"]: r for r in _rows(conn,"foods") if r["verification_source"] != QUICK}
    if not stage:
        for table in ("foods","nutrition_versions"):
            prior = {_key(table,r) for r in snapshot(conn)[table]}
            if not prior.issubset({_key(table,r) for r in data[table]}):
                raise ValueError("Household catalog unexpectedly removed referenced food history.")
    for table in reversed(tuple(TABLES)):
        if table not in ("foods","nutrition_versions"):
            conn.execute(f"DELETE FROM {table}")
    if stage:
        conn.execute("DELETE FROM nutrition_versions WHERE food_id IN (SELECT food_id FROM foods WHERE COALESCE(verification_source,'') != ?)",(QUICK,))
        conn.execute("DELETE FROM foods WHERE COALESCE(verification_source,'') != ?",(QUICK,))
    for table in TABLES:
        for row in data[table]:
            row=dict(row)
            if table=="foods" and not stage and row["food_id"] in previous:
                old=previous[row["food_id"]]
                if old["active_nutrition_version_id"] == row["active_nutrition_version_id"]:
                    row["uses_since_verification"]=old["uses_since_verification"]
                    row["updated_at"]=old["updated_at"]
            _insert(conn,table,row,upsert=not stage and table in ("foods","nutrition_versions"))
    _set_sequences(conn,data)
    if conn.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("Household update violates private database references.")


def _lock(file):
    if fcntl is None:
        raise RuntimeError("Household sharing requires Linux filesystem locking.")
    start = time.monotonic()
    while True:
        try:
            fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic()-start > 15:
                raise TimeoutError("Household catalog busy; try again.")
            time.sleep(0.05)


def finalize(shared):
    shared.execute("""UPDATE catalog SET revision=pending_revision,payload=pending_payload,
                      pending_owner=NULL,pending_revision=NULL,pending_payload=NULL
                      WHERE singleton=1 AND pending_owner IS NOT NULL""")
    shared.commit()


def attach_catalog(conn, path):
    path=Path(path)
    if not path.is_absolute() or path.resolve()!=path or not path.is_file():
        raise ValueError("Configured household catalog is unavailable or invalid.")
    file=path.open("r+b")
    conn._household_lock=file
    _lock(file)
    shared_conn=sqlite3.connect(path.as_uri()+"?mode=rw",uri=True,timeout=15)
    conn._household_shared=shared_conn
    shared_conn.row_factory=sqlite3.Row
    if shared_conn.execute("PRAGMA journal_mode").fetchone()[0].lower() != "delete":
        raise ValueError("Household catalog requires rollback journal mode.")
    shared_conn.execute("PRAGMA synchronous=FULL")
    if not _exists(conn,MARKER):
        raise ValueError("Household catalog migration has not been staged for this account.")
    state=conn.execute(f"SELECT catalog_id,account_id,revision FROM {MARKER}").fetchone()
    shared=shared_conn.execute("SELECT * FROM catalog WHERE singleton=1").fetchone()
    if state is None or shared is None or state["catalog_id"]!=shared["catalog_id"]:
        raise ValueError("Household catalog does not match this account.")
    if shared["pending_owner"] is not None:
        if shared["pending_owner"]!=state["account_id"]:
            raise RuntimeError("Household update awaiting recovery by the other account. Try again shortly.")
        if state["revision"]==shared["pending_revision"]:
            # Local transaction committed; publish the already durable payload.
            finalize(shared_conn)
        elif state["revision"]==shared["revision"]:
            # Local transaction did not commit; discard the prepared update.
            shared_conn.execute("UPDATE catalog SET pending_owner=NULL,pending_revision=NULL,pending_payload=NULL WHERE singleton=1")
            shared_conn.commit()
        else:
            raise RuntimeError("Household catalog revision cannot be safely recovered.")
        shared=shared_conn.execute("SELECT * FROM catalog WHERE singleton=1").fetchone()
    if state["revision"]>shared["revision"]:
        raise ValueError("Household catalog is older than this account.")
    data=json.loads(shared["payload"])
    _validate_schema(conn)
    _validate_payload(data)
    if state["revision"]!=shared["revision"]:
        conn.execute("BEGIN IMMEDIATE")
        apply_snapshot(conn,data)
        conn.execute(f"UPDATE {MARKER} SET revision=?", (shared["revision"],))
        sqlite3.Connection.commit(conn)
    conn._household_base=shared["payload"]


def publish(conn):
    """Durably prepare shared values, then commit locally, then finalize.

    A crash between steps leaves a durable pending record. Other account
    cannot read/write stale catalog; original account resolves it from its
    marker automatically. No peer ever reads the other private database.
    """
    if not conn.in_transaction:
        return sqlite3.Connection.commit(conn)
    data=snapshot(conn)
    _validate_payload(data)
    encoded=encode(data)
    if encoded==conn._household_base:
        return sqlite3.Connection.commit(conn)
    old=json.loads(conn._household_base)
    for t in ("foods","nutrition_versions"):
        if not {_key(t,r) for r in old[t]}.issubset({_key(t,r) for r in data[t]}):
            raise ValueError("Shared foods and nutrition history cannot be permanently deleted.")
    old_versions={_key("nutrition_versions",r):r for r in old["nutrition_versions"]}
    new_versions={_key("nutrition_versions",r):r for r in data["nutrition_versions"]}
    if any(new_versions[k]!=v for k,v in old_versions.items()):
        raise ValueError("Historical nutrition versions cannot be rewritten.")
    state=conn.execute(f"SELECT account_id,revision FROM {MARKER}").fetchone()
    shared=conn._household_shared
    result=shared.execute("""UPDATE catalog SET pending_owner=?,pending_revision=revision+1,pending_payload=?
                            WHERE singleton=1 AND revision=? AND pending_owner IS NULL""",
                         (state["account_id"],encoded,state["revision"]))
    if result.rowcount!=1:
        shared.rollback()
        raise RuntimeError("Household catalog changed unexpectedly.")
    shared.commit()
    conn.execute(f"UPDATE {MARKER} SET revision=revision+1")
    sqlite3.Connection.commit(conn)
    finalize(shared)
    conn._household_base=encoded


def is_migrated(conn):
    return _exists(conn,MARKER)


def private_id(conn, table, column):
    """Explicit negative ID never bumps SQLite AUTOINCREMENT in shared mode."""
    if not getattr(conn,"_household_lock",None):
        return None
    return min(0,conn.execute(f"SELECT COALESCE(MIN({column}),0) FROM {table}").fetchone()[0])-1


def _backup(source,dest):
    with closing(sqlite3.connect(Path(source).resolve().as_uri()+"?mode=ro",uri=True)) as src:
        with closing(sqlite3.connect(dest)) as dst:
            src.backup(dst)
    if dest.is_symlink():
        raise ValueError("Invalid staged database.")


def _comparable(r, ignore):
    return {k:v for k,v in r.items() if k not in ignore}


def _merge(a,b):
    """Merge definitions conservatively and return secondary food/version maps."""
    _validate_payload(a)
    _validate_payload(b)
    data=json.loads(encode(a))
    for t in AUTO:
        data["sequences"][t]=max(a["sequences"].get(t,0),b["sequences"].get(t,0),
                                max((_key(t,r)[0] for r in a[t]+b[t]),default=0))
    def allocate(t):
        data["sequences"][t]+=1
        return data["sequences"][t]
    food_map={}
    version_map={}
    recipe_map={}
    pending=[]
    for r in b["foods"]:
        row=dict(r)
        old=row["food_id"]
        match=next((x for x in data["foods"] if x["search_key"]==row["search_key"]),None)
        if match:
            identity=("canonical_name","brand","restaurant","food_type","serving_description","serving_amount","serving_unit","verification_status","verification_source")
            if any(match[k]!=row[k] for k in identity):
                raise ValueError(f"Conflicting food identity: {row['canonical_name']}")
            food_map[old]=match["food_id"]
            pending.append((row,match))
        else:
            row["food_id"]=allocate("foods")
            food_map[old]=row["food_id"]
            data["foods"].append(row)
            pending.append((dict(r),row))
    versions_ignore={"nutrition_version_id","food_id","version_number","verified_at","created_at"}
    for r in b["nutrition_versions"]:
        row=dict(r)
        old=row["nutrition_version_id"]
        row["food_id"]=food_map[row["food_id"]]
        matched=next((x for x in data["nutrition_versions"] if x["food_id"]==row["food_id"] and
                      _comparable(x,versions_ignore)==_comparable(row,versions_ignore)),None)
        if matched:
            version_map[old]=matched["nutrition_version_id"]
        else:
            row["nutrition_version_id"]=allocate("nutrition_versions")
            row["version_number"]=1+max((x["version_number"] for x in data["nutrition_versions"] if x["food_id"]==row["food_id"]),default=0)
            version_map[old]=row["nutrition_version_id"]
            data["nutrition_versions"].append(row)
    primary_ids={r["food_id"] for r in a["foods"]}
    for old,new in pending:
        active=version_map.get(old["active_nutrition_version_id"])
        if new["food_id"] in primary_ids:
            if new["active_nutrition_version_id"] != active:
                raise ValueError(f"Conflicting nutrition: {old['canonical_name']}")
        else:
            new["active_nutrition_version_id"]=active
    natural={"food_aliases":("food_id","normalized_alias"),"barcode_mappings":("barcode_key",),
             "pantry_items":("normalized_name",),"saved_recipes":("food_id",),
             "saved_recipe_ingredients":("saved_recipe_id","position"),
             "food_consolidations":("duplicate_food_id",),"food_duplicate_reviews":("first_food_id","second_food_id")}
    for t in tuple(TABLES)[2:]:
        for r in b[t]:
            row=dict(r)
            for k in ("food_id","duplicate_food_id","primary_food_id","first_food_id","second_food_id"):
                if k in row and row[k] is not None: row[k]=food_map[row[k]]
            if t=="saved_recipe_ingredients":
                row["nutrition_version_id"]=version_map[row["nutrition_version_id"]]
                row["saved_recipe_id"]=recipe_map[row["saved_recipe_id"]]
            if t=="food_duplicate_reviews":
                row["first_food_id"],row["second_food_id"]=sorted((row["first_food_id"],row["second_food_id"]))
            match=next((x for x in data[t] if all(x[k]==row[k] for k in natural[t])),None)
            pk=TABLES[t][0]
            if match:
                ignore={"created_at","updated_at"} | ({pk} if t in AUTO else set())
                if _comparable(match,ignore)!=_comparable(row,ignore):
                    raise ValueError(f"Conflicting existing {t}; review before migration.")
                if t=="saved_recipes": recipe_map[r[pk]]=match[pk]
            else:
                if t in AUTO:
                    row[pk]=allocate(t)
                    if t=="saved_recipes": recipe_map[r[pk]]=row[pk]
                data[t].append(row)
    for t in TABLES:
        data[t].sort(key=lambda r:_key(t,r))
    _validate_payload(data)
    return data,food_map,version_map


def _remap(conn, food_map, version_map):
    """Only local IDs change. Preserve all actual diary values and confirmed reviews."""
    from food.day_reviews import _rows as review_rows, review_fingerprint
    from datetime import date
    confirmed=[]
    if _exists(conn,"food_day_reviews"):
        for r in _rows(conn,"food_day_reviews"):
            d=date.fromisoformat(r["entry_date"])
            if r["fingerprint"]==review_fingerprint(review_rows(conn,d,d).get(d,[])):
                confirmed.append(d)
    quick=[r for r in _rows(conn,"foods") if r["verification_source"]==QUICK]
    for r in quick:
        old=r["food_id"]
        food_map[old]=-abs(old)
        for n in conn.execute("SELECT nutrition_version_id FROM nutrition_versions WHERE food_id=?",(old,)):
            version_map[n[0]]=-abs(n[0])
    # Remap private foreign keys using temporary IDs first to avoid key collisions.
    for t,cols in {"food_entries":{"food_id":food_map,"nutrition_version_id":version_map},
                   "food_favorites":{"food_id": food_map},
                   "portion_profiles":{"food_id":food_map},
                   "saved_meal_items":{"food_id":food_map,"saved_version_id":version_map}}.items():
        if not _exists(conn,t): continue
        for col,mapping in cols.items():
            for old,new in mapping.items():
                if old!=new:
                    conn.execute(f"UPDATE {t} SET {col}=? WHERE {col}=?",(-10**15-old,old))
            for old,new in mapping.items():
                if old!=new:
                    conn.execute(f"UPDATE {t} SET {col}=? WHERE {col}=?",(new,-10**15-old))
    for r in quick:
        old=r["food_id"]
        conn.execute("UPDATE foods SET food_id=? WHERE food_id=?",(food_map[old],old))
        for n in conn.execute("SELECT nutrition_version_id FROM nutrition_versions WHERE food_id=?",(old,)).fetchall():
            conn.execute("UPDATE nutrition_versions SET food_id=?,nutrition_version_id=? WHERE nutrition_version_id=?",
                         (food_map[old],version_map[n[0]],n[0]))
    return confirmed


def stage_household(primary,secondary,output):
    """Produce three new SQLite files from two immutable source databases."""
    output=Path(output)
    output.mkdir(mode=0o700)
    a,b,shared=(output/"primary.db",output/"secondary.db",output/"catalog.db")
    try:
        if Path(primary).resolve()==Path(secondary).resolve():
            raise ValueError("Two distinct private databases required.")
        for source,dest in ((primary,a),(secondary,b)):
            _backup(source,dest)
        conns=[sqlite3.connect(p) for p in (a,b)]
        try:
            for c in conns:
                c.row_factory=sqlite3.Row
                if c.execute("PRAGMA integrity_check").fetchone()[0]!="ok" or is_migrated(c):
                    raise ValueError("Invalid or already migrated source.")
                if c.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]!=14:
                    raise ValueError("Unexpected food database schema version.")
                c.execute("PRAGMA journal_mode=DELETE")
                c.execute("PRAGMA foreign_keys=OFF")
            data,fm,vm=_merge(snapshot(conns[0]),snapshot(conns[1]))
            catalog_id=uuid.uuid4().hex
            for c,food_map,version_map in ((conns[0],{},{}),(conns[1],fm,vm)):
                usage={food_map.get(r["food_id"],r["food_id"]):(r["uses_since_verification"],r["updated_at"])
                       for r in _rows(c,"foods") if r["verification_source"]!=QUICK}
                confirm=_remap(c,food_map,version_map)
                apply_snapshot(c,data,stage=True)
                for fid,(count,updated) in usage.items():
                    c.execute("UPDATE foods SET uses_since_verification=?,updated_at=? WHERE food_id=?",(count,updated,fid))
                from food.day_reviews import _rows as review_rows, review_fingerprint
                for d in confirm:
                    c.execute("UPDATE food_day_reviews SET fingerprint=? WHERE entry_date=?",
                              (review_fingerprint(review_rows(c,d,d).get(d,[])),d.isoformat()))
                c.execute(f"CREATE TABLE {MARKER}(catalog_id TEXT NOT NULL,account_id TEXT NOT NULL,revision INTEGER NOT NULL)")
                c.execute(f"INSERT INTO {MARKER} VALUES (?,?,1)",(catalog_id,uuid.uuid4().hex))
                c.commit()
                if c.execute("PRAGMA integrity_check").fetchone()[0]!="ok" or c.execute("PRAGMA foreign_key_check").fetchone():
                    raise ValueError("Staged database integrity check failed.")
            with closing(sqlite3.connect(shared)) as c:
                c.execute("CREATE TABLE catalog(singleton INTEGER PRIMARY KEY CHECK(singleton=1),catalog_id TEXT NOT NULL,revision INTEGER NOT NULL,payload TEXT NOT NULL,pending_owner TEXT,pending_revision INTEGER,pending_payload TEXT)")
                c.execute("INSERT INTO catalog(singleton,catalog_id,revision,payload) VALUES (1,?,1,?)",(catalog_id,encode(data)))
                c.commit()
            return a,b,shared
        finally:
            for c in conns: c.close()
    except Exception:
        shutil.rmtree(output)
        raise
