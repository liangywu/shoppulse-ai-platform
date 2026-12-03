import tempfile
import unittest
from pathlib import Path

from config.settings import Settings
from eval.run_rag_eval import run_eval as run_rag_eval
from eval.run_self_improvement import run_comparison as run_self_improvement
from src.agents.orchestrator import MultiAgentOrchestrator
from src.harness.permissions import PermissionDecision, PermissionGuard
from src.harness.state_store import SQLiteStateStore
from src.mcp_servers.mcp_client import MCPClientManager
from src.monitoring.telemetry import TelemetryManager


class TestShopPulsePlatform(unittest.TestCase):
    def test_permission_guard_matrix(self):
        guard = PermissionGuard(refund_approval_threshold_twd=1000.0)
        self.assertEqual(guard.authorize("lookup_order", {"order_id": "ORD-1001"}).decision, PermissionDecision.ALLOW)
        self.assertEqual(guard.authorize("process_refund", {"amount": 850}).decision, PermissionDecision.ALLOW)
        self.assertEqual(guard.authorize("process_refund", {"amount": 3200}).decision, PermissionDecision.REQUIRE_APPROVAL)
        self.assertEqual(
            guard.authorize("process_refund", {"amount": 3200}, approval_token="SUPERVISOR_APPROVED").decision,
            PermissionDecision.ALLOW,
        )
        self.assertEqual(guard.authorize("drop_database", {}).decision, PermissionDecision.DENY)

    def test_mcp_servers_and_state_persistence(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            state_db = str(tmp / "state.db")
            ecom_db = str(tmp / "ecom.db")
            vec_dir = str(tmp / "vec")
            settings = Settings(
                openai_api_key="",
                langfuse_enabled=False,
                state_db_path=state_db,
                ecommerce_db_path=ecom_db,
                vector_store_dir=vec_dir,
            )
            env_overrides = {"ECOMMERCE_DB_PATH": ecom_db, "VECTOR_STORE_DIR": vec_dir}
            with MCPClientManager(env_overrides=env_overrides) as mcp:
                self.assertIn("kb_rag", mcp.servers)
                self.assertIn("ecommerce_ops", mcp.servers)
                store = SQLiteStateStore(state_db)
                telemetry = TelemetryManager(settings)
                orch = MultiAgentOrchestrator(settings, mcp, store, telemetry)

                res = orch.handle_request("我想退貨訂單 ORD-1001，簽收三天內未開封")
                self.assertEqual(res.status, "COMPLETED")
                history = store.get_session_history(res.session_id)
                self.assertIsNotNone(history)
                self.assertGreaterEqual(len(history["steps"]), 3)
                self.assertGreaterEqual(len(history["audit_logs"]), 2)

    def test_budget_step_limit_enforced(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            state_db = str(tmp / "state.db")
            ecom_db = str(tmp / "ecom.db")
            vec_dir = str(tmp / "vec")
            settings = Settings(
                openai_api_key="",
                langfuse_enabled=False,
                state_db_path=state_db,
                ecommerce_db_path=ecom_db,
                vector_store_dir=vec_dir,
            )
            env_overrides = {"ECOMMERCE_DB_PATH": ecom_db, "VECTOR_STORE_DIR": vec_dir}
            with MCPClientManager(env_overrides=env_overrides) as mcp:
                store = SQLiteStateStore(state_db)
                telemetry = TelemetryManager(settings)
                orch = MultiAgentOrchestrator(settings, mcp, store, telemetry)
                res = orch.handle_request("我想退貨訂單 ORD-1001", max_steps_override=1)
                self.assertEqual(res.status, "BUDGET_EXCEEDED")

    def test_rag_eval_recall_threshold(self):
        rep = run_rag_eval()
        self.assertGreaterEqual(rep["recall_at_3"], 0.90)

    def test_self_improvement_v1_to_v2(self):
        rep = run_self_improvement()
        self.assertLess(rep["baseline_v1"]["pass_rate"], 1.0)
        self.assertEqual(rep["improved_v2"]["pass_rate"], 1.0)


if __name__ == "__main__":
    unittest.main()
