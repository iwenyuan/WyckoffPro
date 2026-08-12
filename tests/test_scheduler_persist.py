"""证伪调度器持久化。"""
import tempfile
import os
from data.storage import DataStorage
from ai.falsification_scheduler import FalsificationScheduler


def test_scheduler_persists_across_instances():
    with tempfile.TemporaryDirectory() as td:
        db = os.path.join(td, "t.db")
        storage = DataStorage(db)
        cfg = {"ai": {"falsification": {"hardening_consecutive": 3, "hardening_cooldown_days": 30}}}
        s1 = FalsificationScheduler(cfg, storage=storage)
        s1.record("000001.SZ", "FAILED")
        s1.record("000001.SZ", "FAILED")
        s1.record("000001.SZ", "FAILED")
        # 第三次连续 FAILED 后，再次 should_falsify 应进入冷却
        assert s1.should_falsify("000001.SZ", "DAILY") is False

        s2 = FalsificationScheduler(cfg, storage=storage)
        status = s2.get_status("000001.SZ")
        assert status["in_cooldown"] is True
        assert s2.should_falsify("000001.SZ", "DAILY") is False
        # 绕过触发器仍可用
        assert s2.should_falsify("000001.SZ", "USER_MANUAL") is True
