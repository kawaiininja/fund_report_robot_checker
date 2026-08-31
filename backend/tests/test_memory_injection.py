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
            # 清单式审核（Task 8 起）：无匹配 section_requirement 的章节跳过 LLM，
            # 故此处必须给 sec1 配一条清单项才能走到记忆注入断言
            section_requirements=[
                SimpleNamespace(code="sec1", name="风险提示", content="应包含风险提示")
            ],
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


class TestChannelLInjection:
    def test_append_memory_block_order(self):
        from app.services import channel_l_runtime
        with patch("app.services.channel_l_runtime.load_memory_block", return_value="<MEMORY_BEGIN>m<MEMORY_END>"):
            content = channel_l_runtime._append_memory_block(
                channel_l_runtime._DISCOVER_GUARD_DIRECTIVE + "\n\n" + "技能prompt"
            )
        assert content.index("安全约束") < content.index("技能prompt") < content.index("<MEMORY_BEGIN>")

    def test_append_memory_block_empty(self):
        from app.services import channel_l_runtime
        with patch("app.services.channel_l_runtime.load_memory_block", return_value=""):
            assert channel_l_runtime._append_memory_block("原始") == "原始"

    async def test_review_item_system_includes_memory(self):
        from types import SimpleNamespace
        from app.services import channel_l_runtime
        version = SimpleNamespace(
            user_prompt_template="问题：{issue_title}",
            system_prompt="技能系统提示",
        )
        client = AsyncMock()
        client.chat_json = AsyncMock(return_value={"data": {"confirmed": True, "reasoning": "r", "confidence": 0.9}, "usage": {}})
        with patch("app.services.channel_l_runtime.get_audit_client", return_value=client), \
             patch("app.services.channel_l_runtime.load_memory_block", return_value="<MEMORY_BEGIN>m<MEMORY_END>"):
            await channel_l_runtime._llm_review_item(
                version=version,
                llm_cfg={"temperature": 0.1, "max_tokens": 100, "per_item_timeout_sec": 10},
                issue_title="t", issue_description="d", section_text="s", rule_description="r",
                review_fn=AsyncMock(),
            )
        messages = client.chat_json.call_args[0][0]
        assert messages[0]["role"] == "system"
        assert "技能系统提示" in messages[0]["content"]
        assert messages[0]["content"].endswith("<MEMORY_END>")
