"""记忆注入点测试"""
from unittest.mock import patch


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
