# -*- coding: utf-8 -*-
import unittest
import sys
import os
import sqlite3
import tempfile
import threading
from datetime import date
from unittest.mock import patch

import pandas as pd
from sqlalchemy import and_, select
from sqlalchemy.sql import func

# Ensure src module can be imported
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.config import Config
from src.storage import DatabaseManager, StockDaily

class TestStorage(unittest.TestCase):
    
    def test_parse_sniper_value(self):
        """测试解析狙击点位数值"""
        
        # 1. 正常数值
        self.assertEqual(DatabaseManager._parse_sniper_value(100), 100.0)
        self.assertEqual(DatabaseManager._parse_sniper_value(100.5), 100.5)
        self.assertEqual(DatabaseManager._parse_sniper_value("100"), 100.0)
        self.assertEqual(DatabaseManager._parse_sniper_value("100.5"), 100.5)
        
        # 2. 包含中文描述和"元"
        self.assertEqual(DatabaseManager._parse_sniper_value("建议在 100 元附近买入"), 100.0)
        self.assertEqual(DatabaseManager._parse_sniper_value("价格：100.5元"), 100.5)
        
        # 3. 包含干扰数字（修复的Bug场景）
        # 之前 "MA5" 会被错误提取为 5.0，现在应该提取 "元" 前面的 100
        text_bug = "无法给出。需等待MA5数据恢复，在股价回踩MA5且乖离率<2%时考虑100元"
        self.assertEqual(DatabaseManager._parse_sniper_value(text_bug), 100.0)
        
        # 4. 更多干扰场景
        text_complex = "MA10为20.5，建议在30元买入"
        self.assertEqual(DatabaseManager._parse_sniper_value(text_complex), 30.0)
        
        text_multiple = "支撑位10元，阻力位20元" # 应该提取最后一个"元"前面的数字，即20，或者更复杂的逻辑？
        # 当前逻辑是找最后一个冒号，然后找之后的第一个"元"，提取中间的数字。
        # 测试没有冒号的情况
        self.assertEqual(DatabaseManager._parse_sniper_value("30元"), 30.0)
        
        # 测试多个数字在"元"之前
        self.assertEqual(DatabaseManager._parse_sniper_value("MA5 10 20元"), 20.0)
        
        # 5. Fallback: no "元" character — extracts last non-MA number
        self.assertEqual(DatabaseManager._parse_sniper_value("102.10-103.00（MA5附近）"), 103.0)
        self.assertEqual(DatabaseManager._parse_sniper_value("97.62-98.50（MA10附近）"), 98.5)
        self.assertEqual(DatabaseManager._parse_sniper_value("93.40下方（MA20支撑）"), 93.4)
        self.assertEqual(DatabaseManager._parse_sniper_value("108.00-110.00（前期高点阻力）"), 110.0)

        # 6. 无效输入
        self.assertIsNone(DatabaseManager._parse_sniper_value(None))
        self.assertIsNone(DatabaseManager._parse_sniper_value(""))
        self.assertIsNone(DatabaseManager._parse_sniper_value("没有数字"))
        self.assertIsNone(DatabaseManager._parse_sniper_value("MA5但没有元"))

        # 7. 回归：括号内技术指标数字不应被提取
        self.assertNotEqual(DatabaseManager._parse_sniper_value("1.52-1.53 (回踩MA5/10附近)"), 10.0)
        self.assertNotEqual(DatabaseManager._parse_sniper_value("1.55-1.56(MA5/M20支撑)"), 20.0)
        self.assertNotEqual(DatabaseManager._parse_sniper_value("1.49-1.50(MA60附近企稳)"), 60.0)
        # 验证正确值在区间内
        self.assertIn(DatabaseManager._parse_sniper_value("1.52-1.53 (回踩MA5/10附近)"), [1.52, 1.53])
        self.assertIn(DatabaseManager._parse_sniper_value("1.55-1.56(MA5/M20支撑)"), [1.55, 1.56])
        self.assertIn(DatabaseManager._parse_sniper_value("1.49-1.50(MA60附近企稳)"), [1.49, 1.50])

    def test_get_chat_sessions_prefix_is_scoped_by_colon_boundary(self):
        DatabaseManager.reset_instance()
        db = DatabaseManager(db_url="sqlite:///:memory:")

        db.save_conversation_message("telegram_12345:chat", "user", "first user")
        db.save_conversation_message("telegram_123456:chat", "user", "second user")

        sessions = db.get_chat_sessions(session_prefix="telegram_12345")

        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0]["session_id"], "telegram_12345:chat")

        DatabaseManager.reset_instance()

    def test_get_chat_sessions_can_include_legacy_exact_session_id(self):
        DatabaseManager.reset_instance()
        db = DatabaseManager(db_url="sqlite:///:memory:")

        db.save_conversation_message("feishu_u1", "user", "legacy chat")
        db.save_conversation_message("feishu_u1:ask_600519", "user", "ask session")

        sessions = db.get_chat_sessions(
            session_prefix="feishu_u1:",
            extra_session_ids=["feishu_u1"],
        )

        self.assertEqual({item["session_id"] for item in sessions}, {"feishu_u1", "feishu_u1:ask_600519"})

        DatabaseManager.reset_instance()

    def test_file_sqlite_enables_wal_and_busy_timeout(self):
        temp_dir = tempfile.TemporaryDirectory()
        db_path = os.path.join(temp_dir.name, "sqlite_pragmas.db")
        original_env = {
            "DATABASE_PATH": os.environ.get("DATABASE_PATH"),
            "SQLITE_BUSY_TIMEOUT_MS": os.environ.get("SQLITE_BUSY_TIMEOUT_MS"),
            "SQLITE_WAL_ENABLED": os.environ.get("SQLITE_WAL_ENABLED"),
        }

        try:
            os.environ["DATABASE_PATH"] = db_path
            os.environ["SQLITE_BUSY_TIMEOUT_MS"] = "1234"
            os.environ["SQLITE_WAL_ENABLED"] = "true"
            Config.reset_instance()
            DatabaseManager.reset_instance()

            db = DatabaseManager.get_instance()
            with db.get_session() as session:
                journal_mode = session.connection().exec_driver_sql("PRAGMA journal_mode").scalar()
                busy_timeout = session.connection().exec_driver_sql("PRAGMA busy_timeout").scalar()

            self.assertEqual(str(journal_mode).lower(), "wal")
            self.assertEqual(int(busy_timeout), 1234)
        finally:
            DatabaseManager.reset_instance()
            Config.reset_instance()
            for key, value in original_env.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
            temp_dir.cleanup()

    def test_sqlite_write_transactions_begin_immediate(self):
        DatabaseManager.reset_instance()
        db = DatabaseManager(db_url="sqlite:///:memory:")
        session = db.get_session()
        connection = session.connection()

        try:
            with patch.object(db, "get_session", return_value=session):
                with patch.object(connection, "exec_driver_sql", wraps=connection.exec_driver_sql) as mock_exec:
                    result = db._run_write_transaction("unit-test", lambda current_session: 7)

            self.assertEqual(result, 7)
            self.assertTrue(
                any(call.args == ("BEGIN IMMEDIATE",) for call in mock_exec.call_args_list)
            )
        finally:
            DatabaseManager.reset_instance()

    def test_save_daily_data_sqlite_concurrent_same_code_date_counts_only_new_rows(self):
        DatabaseManager.reset_instance()
        temp_dir = tempfile.TemporaryDirectory()
        db_path = os.path.join(temp_dir.name, "sqlite_daily_concurrency.db")
        db = DatabaseManager(db_url=f"sqlite:///{db_path}")

        results = []
        results_lock = threading.Lock()
        start_barrier = threading.Barrier(2)

        def worker() -> None:
            start_barrier.wait()
            count = db.save_daily_data(
                pd.DataFrame(
                    [
                        {
                            'date': date(2026, 4, 1),
                            'open': 10,
                            'high': 11,
                            'low': 9,
                            'close': 10.5,
                            'volume': 100,
                            'amount': 1050,
                            'pct_chg': 1.2,
                            'ma5': 10.1,
                            'ma10': 10.2,
                            'ma20': 10.3,
                            'volume_ratio': 1.0,
                        }
                    ]
                ),
                code='600519',
                data_source='test',
            )
            with results_lock:
                results.append(count)

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        try:
            self.assertCountEqual(results, [1, 0])

            with db.get_session() as session:
                total = session.execute(
                    select(func.count()).select_from(StockDaily).where(
                        and_(
                            StockDaily.code == '600519',
                            StockDaily.date == date(2026, 4, 1),
                        )
                    )
                ).scalar()

            self.assertEqual(total, 1)
        finally:
            temp_dir.cleanup()
            DatabaseManager.reset_instance()

    def test_existing_sqlite_database_gets_new_optional_columns(self):
        DatabaseManager.reset_instance()
        temp_dir = tempfile.TemporaryDirectory()
        db_path = os.path.join(temp_dir.name, "legacy_schema.db")

        try:
            conn = sqlite3.connect(db_path)
            try:
                conn.executescript(
                    """
                    CREATE TABLE analysis_history (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        query_id VARCHAR(64),
                        code VARCHAR(10) NOT NULL,
                        name VARCHAR(50),
                        operation_advice VARCHAR(20),
                        created_at DATETIME
                    );
                    CREATE TABLE backtest_results (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        analysis_history_id INTEGER NOT NULL,
                        code VARCHAR(10) NOT NULL,
                        eval_window_days INTEGER NOT NULL DEFAULT 10,
                        engine_version VARCHAR(16) NOT NULL DEFAULT 'v1',
                        eval_status VARCHAR(16) NOT NULL DEFAULT 'pending'
                    );
                    CREATE TABLE backtest_summaries (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        scope VARCHAR(16) NOT NULL,
                        code VARCHAR(16),
                        eval_window_days INTEGER NOT NULL DEFAULT 10,
                        engine_version VARCHAR(16) NOT NULL DEFAULT 'v1'
                    );
                    """
                )
                conn.commit()
            finally:
                conn.close()

            db = DatabaseManager(db_url=f"sqlite:///{db_path}")

            with db.get_session() as session:
                analysis_columns = {
                    row[1] for row in session.connection().exec_driver_sql("PRAGMA table_info(analysis_history)")
                }
                result_columns = {
                    row[1] for row in session.connection().exec_driver_sql("PRAGMA table_info(backtest_results)")
                }
                summary_columns = {
                    row[1] for row in session.connection().exec_driver_sql("PRAGMA table_info(backtest_summaries)")
                }

            self.assertIn("algorithm_signal", analysis_columns)
            self.assertIn("signal_override", analysis_columns)
            self.assertIn("net_return_pct", result_columns)
            self.assertIn("signal_source", result_columns)
            self.assertIn("profit_factor", summary_columns)
            self.assertIn("profitable_count", summary_columns)
        finally:
            temp_dir.cleanup()
            DatabaseManager.reset_instance()

    def test_save_analysis_history_none_override_yields_sql_null(self):
        """P1: when AnalysisResult.signal_override is None, the DB column must be
        SQL NULL, not the string "null". Otherwise downstream queries like
        `WHERE signal_override IS NOT NULL` return false positives, breaking
        the llm_override source_attribution in backtest_compare_v2."""
        from sqlalchemy import select
        from src.analyzer import AnalysisResult
        from src.storage import AnalysisHistory

        DatabaseManager.reset_instance()
        db = DatabaseManager(db_url="sqlite:///:memory:")

        try:
            result = AnalysisResult(
                code="TEST",
                name="Test",
                sentiment_score=50,
                trend_prediction="震荡",
                operation_advice="持有",
                decision_type="hold",
                algorithm_signal=None,
                signal_override=None,
            )
            ok = db.save_analysis_history(
                result,
                query_id="qid-test",
                report_type="standard",
                news_content=None,
                save_snapshot=False,
            )
            self.assertEqual(ok, 1)

            with db.get_session() as session:
                row = session.execute(
                    select(AnalysisHistory).where(AnalysisHistory.code == "TEST")
                ).scalars().first()
                self.assertIsNotNone(row)
                # Critical assertion: must be Python None / SQL NULL, NOT "null" string
                self.assertIsNone(row.algorithm_signal,
                                  f"algorithm_signal should be NULL, got {row.algorithm_signal!r}")
                self.assertIsNone(row.signal_override,
                                  f"signal_override should be NULL, got {row.signal_override!r}")

            # Sanity: WHERE IS NOT NULL filter should NOT match this row
            with db.get_session() as session:
                count = session.execute(
                    select(func.count(AnalysisHistory.id))
                    .where(AnalysisHistory.signal_override.isnot(None))
                ).scalar()
                self.assertEqual(count, 0,
                                 "IS NOT NULL must not match rows written with None override")
        finally:
            DatabaseManager.reset_instance()


class TestDatabaseManagerSingleton(unittest.TestCase):
    """Regression tests for the DatabaseManager singleton lifecycle."""

    def setUp(self) -> None:
        DatabaseManager.reset_instance()

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()

    def test_get_instance_recovers_from_half_initialized_state(self) -> None:
        """If __init__ raised mid-way (or no one ever ran it), the next
        ``get_instance()`` call must finish initialization instead of returning
        a useless instance that raises 'DatabaseManager 未正确初始化' on every
        get_session() — which is what the API server hit when running for a
        long time across a config / env reload.
        """
        # Force a half-initialized state: __new__ returns an instance with
        # _initialized=False, but never calls __init__ on it.
        DatabaseManager._instance = DatabaseManager.__new__(DatabaseManager)
        DatabaseManager._instance._initialized = False
        self.assertFalse(getattr(DatabaseManager._instance, '_initialized', True))
        self.assertFalse(hasattr(DatabaseManager._instance, '_SessionLocal'))

        # get_instance() must recover and return a fully initialized instance.
        db = DatabaseManager.get_instance()
        self.assertTrue(db._initialized)
        self.assertTrue(hasattr(db, '_SessionLocal'))
        # And get_session() must work afterwards.
        with db.get_session() as session:
            self.assertIsNotNone(session)
            session.close()

    def test_get_instance_recovers_when_init_failed_once(self) -> None:
        """When __init__ raises on first attempt (e.g. transient bad config),
        the next get_instance() must retry initialization, not return the
        stale half-initialized object.
        """
        original_init = DatabaseManager.__init__
        call_count = {"n": 0}

        def failing_init(self, db_url=None):
            call_count["n"] += 1
            if call_count["n"] == 1:
                raise RuntimeError("simulated transient init failure")
            return original_init(self, db_url=db_url)

        with patch.object(DatabaseManager, '__init__', failing_init):
            with self.assertRaises(RuntimeError):
                DatabaseManager.get_instance()
            # After the failure, _instance still exists (created by __new__)
            # but is not initialized. Next call must re-init.
            db = DatabaseManager.get_instance()

        self.assertTrue(db._initialized)
        self.assertTrue(hasattr(db, '_SessionLocal'))


if __name__ == '__main__':
    unittest.main()
