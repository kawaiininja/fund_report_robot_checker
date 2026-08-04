"""记忆注入点测试"""
from unittest.mock import AsyncMock, patch


class TestRobotChatInjection:
    def test_memory_block_injected_as_system(self):
        with patch("app.services.robot_service.load_memory_block", return_value="引导语\n<MEMORY_BEGIN>\n### 记忆\n内容\n<MEMORY_END>"):
            from app.services.robot_service import build_chat_context
            messages = build_chat_context(session_id="", user_message="你好")
        memory_msgs = [m for m in messages if m["role"] == "system" and "<MEMORY_BEGIN>" in m["content"]]
        assert len(memory_msgs) == 1
        # 在 user 消息之前
        assert messages.index(memory_msgs[0]) < len(messages) - 1

    def test_empty_block_not_injected(self):
        with patch("app.services.robot_service.load_memory_block", return_value=""):
            from app.services.robot_service import build_chat_context
            messages = build_chat_context(session_id="", user_message="你好")
        assert all("<MEMORY_BEGIN>" not in m["content"] for m in messages)


class TestTextAuditInjection:
    def _snapshot(self):
        from types import SimpleNamespace
        return SimpleNamespace(
            report_type="",
            revision=0,
            dimensions=[],
            section_requirements=[],
            banned_words=[],
            prompt_segments={},
            exec_params={},
        )

    async def test_section_audit_prepends_system_memory(self):
        from app.services import text_auditor
        client = AsyncMock()
        client.chat_json = AsyncMock(return_value={"data": {"issues": []}, "usage": {}})
        with patch("app.services.text_auditor.load_memory_block", return_value="<MEMORY_BEGIN>x<MEMORY_END>"):
            await text_auditor._audit_single_section(
                client, "sec1", "重要提示", "正文", None,
                snapshot=self._snapshot(), max_chars=1000, llm_timeout_sec=10,
            )
        messages = client.chat_json.call_args[0][0]
        assert messages[0] == {"role": "system", "content": "<MEMORY_BEGIN>x<MEMORY_END>"}
        assert messages[1]["role"] == "user"

    async def test_empty_block_keeps_single_user_message(self):
        from app.services import text_auditor
        client = AsyncMock()
        client.chat_json = AsyncMock(return_value={"data": {"issues": []}, "usage": {}})
        with patch("app.services.text_auditor.load_memory_block", return_value=""):
            await text_auditor._audit_single_section(
                client, "sec1", "重要提示", "正文", None,
                snapshot=self._snapshot(), max_chars=1000, llm_timeout_sec=10,
            )
        messages = client.chat_json.call_args[0][0]
        assert len(messages) == 1 and messages[0]["role"] == "user"
