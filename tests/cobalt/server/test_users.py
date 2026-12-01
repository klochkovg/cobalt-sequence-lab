import sqlite3

import pytest

from cobalt.server.config import ServerConfig
from cobalt.server.db import DEFAULT_USER_NAME, MIGRATIONS, ROLES, SCHEMA_VERSION, Role
from cobalt.server.users import (
    KEY_PREFIX,
    UserStore,
    UserStoreError,
    hash_key,
    hash_password,
    role_by_name,
    users_db_path,
    verify_password,
)


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "users.sqlite3"


def test_new_store_has_default_user():
    store = UserStore()
    user = store.default_user()
    assert user.name == DEFAULT_USER_NAME
    assert user.is_default
    assert user.created_at.tzinfo is not None
    assert len(store) == 1
    assert not store.has_keys()


def test_add_user_key_resolves_to_user():
    store = UserStore()
    user, key = store.add_user("  ada  ")
    assert user.name == "ada"
    assert not user.is_default
    assert key.startswith(KEY_PREFIX)
    assert store.user_for_key(key) == user
    assert store.has_keys()


def test_unknown_key():
    store = UserStore()
    store.add_user("ada")
    assert store.user_for_key("cobalt_nope") is None
    assert store.user_for_key("") is None


def test_keys_are_unique_per_user():
    store = UserStore()
    _, key1 = store.add_user("ada")
    _, key2 = store.add_user("bob")
    assert key1 != key2
    assert store.user_for_key(key2).name == "bob"


def test_only_key_hash_is_stored(db_path):
    store = UserStore(db_path)
    _, key = store.add_user("ada")
    store.close()
    data = b"".join(p.read_bytes() for p in db_path.parent.glob("users.sqlite3*"))
    assert key.encode() not in data
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT key_hash FROM api_keys").fetchone()[0] == hash_key(key)


@pytest.mark.parametrize("name", ["", "   ", "x" * 101])
def test_add_user_invalid_name(name):
    with pytest.raises(UserStoreError):
        UserStore().add_user(name)


def test_add_user_duplicate_name():
    store = UserStore()
    store.add_user("ada")
    with pytest.raises(UserStoreError, match="already exists: ada"):
        store.add_user("ada")
    with pytest.raises(UserStoreError, match="already exists"):
        store.add_user(DEFAULT_USER_NAME)
    assert len(store) == 2


def test_list_users():
    store = UserStore()
    _, key = store.add_user("ada")
    infos = store.list_users()
    assert [info.user.name for info in infos] == ["ada", DEFAULT_USER_NAME]
    assert infos[0].key_hints == (key[:12],)
    assert infos[1].key_hints == ()


def test_rename_user():
    store = UserStore()
    _, key = store.add_user("ada")
    renamed = store.rename_user("ada", "Ada Lovelace")
    assert renamed.name == "Ada Lovelace"
    assert store.user_for_key(key) == renamed
    assert store.get("ada") is None


def test_rename_default_user():
    store = UserStore()
    store.rename_user(DEFAULT_USER_NAME, "Lab")
    assert store.default_user().name == "Lab"


def test_rename_errors():
    store = UserStore()
    store.add_user("ada")
    with pytest.raises(UserStoreError, match="no such user: bob"):
        store.rename_user("bob", "carl")
    with pytest.raises(UserStoreError, match="already exists"):
        store.rename_user("ada", DEFAULT_USER_NAME)


def test_remove_user_removes_keys():
    store = UserStore()
    _, key = store.add_user("ada")
    store.remove_user("ada")
    assert store.get("ada") is None
    assert store.user_for_key(key) is None
    assert not store.has_keys()


def test_remove_errors():
    store = UserStore()
    with pytest.raises(UserStoreError, match="no such user"):
        store.remove_user("ada")
    with pytest.raises(UserStoreError, match="default user can't be removed"):
        store.remove_user(DEFAULT_USER_NAME)


def test_store_survives_reopen(db_path):
    store = UserStore(db_path)
    _, key = store.add_user("ada")
    store.rename_user(DEFAULT_USER_NAME, "Lab")
    store.close()

    reopened = UserStore(db_path)
    assert reopened.user_for_key(key).name == "ada"
    assert reopened.default_user().name == "Lab"
    assert len(reopened) == 2


def test_schema_version_set(db_path):
    UserStore(db_path).close()
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


def test_newer_schema_refused(db_path):
    with sqlite3.connect(db_path) as conn:
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    with pytest.raises(UserStoreError, match="newer cobalt"):
        UserStore(db_path)


def test_unreadable_file_refused(db_path):
    db_path.write_text("not a database " * 100)
    with pytest.raises(UserStoreError, match="could not open database"):
        UserStore(db_path)


def test_two_stores_share_a_file(db_path):
    # The server and `cobalt-admin users ...` open the same file
    server = UserStore(db_path)
    admin = UserStore(db_path)
    _, key = admin.add_user("ada")
    assert server.user_for_key(key).name == "ada"


PASSWORD = "correct horse"


def test_password_hash_round_trip():
    stored = hash_password(PASSWORD)
    assert stored.startswith("scrypt$")
    assert PASSWORD not in stored
    assert verify_password(PASSWORD, stored)
    assert not verify_password("wrong password", stored)
    # A new salt each time
    assert hash_password(PASSWORD) != stored


@pytest.mark.parametrize("stored", ["", "plain", "md5$1$2$3$AA==$AA==", "scrypt$x$8$1$AA==$AA=="])
def test_verify_malformed_hash(stored):
    assert not verify_password(PASSWORD, stored)


def test_add_user_with_password():
    store = UserStore()
    store.add_user("ada", PASSWORD)
    assert store.check_password("ada", PASSWORD).name == "ada"
    assert store.check_password(" ada ", PASSWORD).name == "ada"
    assert store.check_password("ada", "wrong password") is None
    assert store.check_password("nobody", PASSWORD) is None


def test_add_user_short_password():
    store = UserStore()
    with pytest.raises(UserStoreError, match="at least 8"):
        store.add_user("ada", "short")
    assert store.get("ada") is None


def test_user_without_password_never_matches():
    store = UserStore()
    store.add_user("ada")
    assert store.check_password("ada", "") is None
    assert store.check_password("ada", PASSWORD) is None


def test_set_and_clear_password():
    store = UserStore()
    store.add_user("ada")
    store.set_password("ada", PASSWORD)
    assert store.check_password("ada", PASSWORD) is not None
    assert [info.has_password for info in store.list_users()] == [True, False]
    store.set_password("ada", None)
    assert store.check_password("ada", PASSWORD) is None
    assert [info.has_password for info in store.list_users()] == [False, False]


def test_set_password_errors():
    store = UserStore()
    store.add_user("ada")
    with pytest.raises(UserStoreError, match="no such user"):
        store.set_password("nobody", PASSWORD)
    with pytest.raises(UserStoreError, match="default user can't have a password"):
        store.set_password(DEFAULT_USER_NAME, PASSWORD)
    with pytest.raises(UserStoreError, match="at least 8"):
        store.set_password("ada", "short")


def test_rotate_key_revokes_old_keys():
    store = UserStore()
    user, old = store.add_user("ada")
    _, other = store.add_user("bob")
    new = store.rotate_key("ada")
    assert new != old
    assert store.user_for_key(old) is None
    assert store.user_for_key(new) == user
    assert store.user_for_key(other).name == "bob"
    assert store.list_users()[0].key_hints == (new[:12],)


def test_rotate_key_errors():
    store = UserStore()
    with pytest.raises(UserStoreError, match="no such user"):
        store.rotate_key("ada")
    with pytest.raises(UserStoreError, match="default user can't have API keys"):
        store.rotate_key(DEFAULT_USER_NAME)


def test_version_1_store_is_upgraded(db_path):
    # A store written before passwords existed
    with sqlite3.connect(db_path) as conn:
        for statement in MIGRATIONS[0]:
            conn.execute(statement)
        conn.execute(
            "INSERT INTO users (name, created_at) VALUES ('ada', '2026-01-01T00:00:00+00:00')"
        )
        conn.execute(
            "INSERT INTO api_keys (user_id, key_hash, hint, created_at) "
            "VALUES (2, ?, 'cobalt_abcde', '2026-01-01T00:00:00+00:00')",
            (hash_key("cobalt_old-key"),),
        )
        conn.execute("PRAGMA user_version = 1")
    conn.close()
    store = UserStore(db_path)
    assert store.user_for_key("cobalt_old-key").name == "ada"
    assert [info.has_password for info in store.list_users()] == [False, False]
    store.set_password("ada", PASSWORD)
    assert store.check_password("ada", PASSWORD) is not None
    store.close()
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 4
    conn.close()


def test_users_db_path(tmp_path):
    assert users_db_path(ServerConfig(storage_dir=tmp_path)) == tmp_path / "users.sqlite3"


def test_roles_are_seeded():
    store = UserStore()
    assert store.roles() == [Role(1, "admin"), Role(2, "user"), Role(3, "guest")]
    assert store.roles() == list(ROLES)
    store.close()


def test_users_have_user_role_and_empty_profile():
    store = UserStore()
    _, key = store.add_user("ada")
    for user in (store.default_user(), store.get("ada"), store.user_for_key(key)):
        assert user.role == Role(2, "user")
        assert user.email is None
        assert user.description == ""
    assert [info.user.role.name for info in store.list_users()] == ["user", "user"]
    store.close()


def test_version_2_store_is_upgraded(db_path):
    # A store written before roles existed
    with sqlite3.connect(db_path) as conn:
        for migration in MIGRATIONS[:2]:
            for statement in migration:
                conn.execute(statement)
        conn.execute(
            "INSERT INTO users (name, created_at) VALUES ('ada', '2026-01-01T00:00:00+00:00')"
        )
        conn.execute("PRAGMA user_version = 2")
    conn.close()
    store = UserStore(db_path)
    assert store.roles() == list(ROLES)
    assert store.get("ada").role == Role(2, "user")
    assert store.default_user().role == Role(2, "user")
    store.close()
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    conn.close()


def test_role_by_name():
    assert role_by_name("admin") == Role(1, "admin")
    with pytest.raises(UserStoreError, match=r"unknown role: root \(choose from admin, user"):
        role_by_name("root")


def test_add_user_with_profile():
    store = UserStore()
    user, _ = store.add_user("ada", role="admin", email=" ada@lab.org ", description=" PI ")
    assert (user.role, user.email, user.description) == (Role(1, "admin"), "ada@lab.org", "PI")
    store.close()


def test_update_user():
    store = UserStore()
    store.add_user("ada", email="ada@lab.org", description="PI")
    user = store.update_user("ada", role="guest")
    assert (user.role.name, user.email, user.description) == ("guest", "ada@lab.org", "PI")
    user = store.update_user("ada", email="a@b.c", description="")
    assert (user.role.name, user.email, user.description) == ("guest", "a@b.c", "")
    user = store.update_user("ada", role="admin", email=" ")
    assert (user.role.name, user.email, user.description) == ("admin", None, "")
    assert store.update_user(DEFAULT_USER_NAME, role="guest").role.name == "guest"
    store.close()


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({}, "nothing to change"),
        ({"role": "root"}, "unknown role: root"),
        ({"email": "no-at-sign"}, "invalid email"),
        ({"email": "a@b@c"}, "invalid email"),
        ({"email": "@lab.org"}, "invalid email"),
        ({"email": "ada@"}, "invalid email"),
        ({"email": "a" * 250 + "@lab.org"}, "invalid email"),
        ({"description": "x" * 501}, "longer than 500"),
    ],
)
def test_update_user_errors(kwargs, message):
    store = UserStore()
    store.add_user("ada")
    with pytest.raises(UserStoreError, match=message):
        store.update_user("ada", **kwargs)
    store.close()


def test_update_unknown_user():
    with pytest.raises(UserStoreError, match="no such user: nobody"):
        UserStore().update_user("nobody", role="admin")
