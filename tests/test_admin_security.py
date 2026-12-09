"""後台登入安全：失敗次數限制、預設密碼強制更換、舊明文密碼轉換。"""
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import create_app  # noqa: E402


def csrf_of(c, path="/"):
    html = c.get(path).get_data(as_text=True)
    return re.search(r'name="_csrf" value="([^"]+)"', html).group(1)


def login(c, token, password, **kwargs):
    return c.post("/admin/login", data={"_csrf": token, "password": password}, **kwargs)


def test_login_locks_after_five_failures(tmp_path):
    app = create_app(tmp_path / "lock.db")
    c = app.test_client()
    token = csrf_of(c)

    for _ in range(5):
        assert login(c, token, "wrong-password").status_code == 200

    # 第 6 次即使密碼正確，鎖定期間也不能登入
    r = login(c, token, "admin1234")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "嘗試次數過多" in html and "後再試" in html


def test_login_unlocks_after_lock_period(tmp_path):
    app = create_app(tmp_path / "unlock.db")
    app.config["LOGIN_LOCK_SECONDS"] = 1
    c = app.test_client()
    token = csrf_of(c)

    for _ in range(5):
        login(c, token, "wrong-password")
    assert "嘗試次數過多" in login(c, token, "admin1234").get_data(as_text=True)

    time.sleep(1.2)
    assert login(c, token, "admin1234").status_code == 302


def test_successful_login_clears_failure_count(tmp_path):
    app = create_app(tmp_path / "reset.db")
    c = app.test_client()
    token = csrf_of(c)

    for _ in range(4):
        login(c, token, "wrong-password")
    assert login(c, token, "admin1234").status_code == 302
    c.get("/admin/logout")

    # 前面成功登入已清零，再失敗 4 次仍不該被鎖
    for _ in range(4):
        login(c, token, "wrong-password")
    assert login(c, token, "admin1234").status_code == 302


def test_default_password_forces_change_before_admin_pages(tmp_path):
    app = create_app(tmp_path / "default.db")
    c = app.test_client()
    token = csrf_of(c)

    r = login(c, token, "admin1234")
    assert r.status_code == 302 and "/admin/change-password" in r.headers["Location"]
    r = c.get("/admin/games")
    assert r.status_code == 302 and "/admin/change-password" in r.headers["Location"]

    # 新密碼太短
    r = c.post("/admin/change-password", data={"_csrf": token, "current": "admin1234",
                                               "new": "short", "new2": "short"}, follow_redirects=True)
    assert "至少 8 碼" in r.get_data(as_text=True)
    # 不可沿用預設值
    r = c.post("/admin/change-password", data={"_csrf": token, "current": "admin1234",
                                               "new": "admin1234", "new2": "admin1234"}, follow_redirects=True)
    assert "不可使用預設值" in r.get_data(as_text=True)
    # 兩次不同
    r = c.post("/admin/change-password", data={"_csrf": token, "current": "admin1234",
                                               "new": "newpass99", "new2": "newpass98"}, follow_redirects=True)
    assert "兩次輸入的新密碼不同" in r.get_data(as_text=True)

    # 改成功後才能進後台
    r = c.post("/admin/change-password", data={"_csrf": token, "current": "admin1234",
                                               "new": "newpass99", "new2": "newpass99"})
    assert r.status_code == 302
    assert c.get("/admin").status_code == 200
    assert c.get("/admin/games").status_code == 200

    # 舊預設密碼不能再登入
    c.get("/admin/logout")
    assert login(c, token, "admin1234").status_code == 200
    assert login(c, token, "newpass99").status_code == 302


def test_legacy_plaintext_password_is_hashed_on_startup(tmp_path):
    p = tmp_path / "legacy.db"
    app = create_app(p)
    db = app.config["DB"]
    db.set_setting("admin_password_hash", "legacy-plain")
    db.set_setting("password_is_default", False)

    app2 = create_app(p)  # 再次啟動時自動轉換
    db2 = app2.config["DB"]
    stored = db2.get_setting("admin_password_hash")
    assert stored != "legacy-plain"
    assert stored.startswith(("pbkdf2:", "scrypt:", "argon2:"))

    c = app2.test_client()
    token = csrf_of(c)
    assert login(c, token, "legacy-plain").status_code == 302
    assert c.get("/admin").status_code == 200


def test_legacy_admin_password_key_is_migrated(tmp_path):
    p = tmp_path / "legacy-key.db"
    app = create_app(p)
    db = app.config["DB"]
    db.set_setting("admin_password_hash", None)
    db.set_setting("admin_password", "oldplain")

    app2 = create_app(p)
    db2 = app2.config["DB"]
    assert db2.get_setting("admin_password") is None
    assert db2.get_setting("admin_password_hash", "").startswith(("pbkdf2:", "scrypt:", "argon2:"))

    c = app2.test_client()
    token = csrf_of(c)
    assert login(c, token, "oldplain").status_code == 302
