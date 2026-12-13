from hardware_doctor.agent.service import (
    AgentService,
    AgentReply,
    OllamaStatus,
    compact_auto_doctor_report,
    extract_message_text,
    extract_tool_names,
    generation_settings,
    model_is_available,
    _should_search_knowledge,
)


def test_model_name_matches_explicit_tag():
    assert model_is_available("qwen3:8b", ["llama3:latest", "qwen3:8b"])


def test_model_name_without_tag_matches_latest():
    assert model_is_available("qwen3", ["qwen3:latest"])


def test_model_name_does_not_match_different_size():
    assert not model_is_available("qwen3:8b", ["qwen3:4b"])


def test_extract_message_text_removes_thinking_block():
    text = extract_message_text("<think>internal reasoning</think>Готово: проверка завершена.")
    assert text == "Готово: проверка завершена."


def test_extract_message_text_supports_content_blocks():
    text = extract_message_text([{"type": "text", "text": "Первая строка"}, {"text": "Вторая строка"}])
    assert text == "Первая строка\nВторая строка"


def test_extract_tool_names_deduplicates_names():
    messages = [
        {"type": "ai", "tool_calls": [{"name": "run_full_diagnostics"}]},
        {"type": "tool", "name": "run_full_diagnostics"},
        {"type": "tool", "name": "read_diagnostic_skill"},
    ]
    assert extract_tool_names(messages) == ("run_full_diagnostics", "read_diagnostic_skill")


def test_extract_message_text_removes_empty_thinking_block():
    assert extract_message_text("<think>long hidden reasoning</think>  Готово") == "Готово"


def test_fast_generation_settings_disable_reasoning_and_keep_short_output():
    settings = generation_settings(False)
    assert settings["reasoning"] is False
    assert settings["temperature"] == 0
    assert settings["num_predict"] == 512
    assert settings["num_ctx"] == 4096


def test_think_generation_settings_enable_reasoning_and_use_qwen3_sampling():
    settings = generation_settings(True)
    assert settings["reasoning"] is True
    assert settings["temperature"] == 0.6
    assert settings["top_p"] == 0.95
    assert settings["top_k"] == 20
    assert settings["num_predict"] == 2048
    assert settings["num_ctx"] == 4096


def test_agent_is_rebuilt_when_reasoning_mode_changes(monkeypatch):
    service = AgentService()
    monkeypatch.setattr(
        service,
        "check_status",
        lambda: OllamaStatus(True, True, "qwen3:8b"),
    )

    built_modes = []

    class FakeAgent:
        def invoke(self, payload, config):
            return {"messages": [{"type": "ai", "content": "Готово"}]}

    def fake_build_agent(think_mode=False):
        built_modes.append(think_mode)
        return FakeAgent()

    monkeypatch.setattr(service, "_build_agent", fake_build_agent)

    fast_reply = service.ask([{"role": "user", "content": "Привет"}], think_mode=False)
    think_reply = service.ask([{"role": "user", "content": "Проанализируй сбой"}], think_mode=True)

    assert isinstance(fast_reply, AgentReply)
    assert fast_reply.think_mode is False
    assert think_reply.think_mode is True
    assert built_modes == [False, True]


def test_should_search_knowledge_for_uploaded_document_questions():
    assert _should_search_knowledge("Какая фраза записана в тестовом документе?")
    assert _should_search_knowledge("Найди температуру RTX 5070 в datasheet")
    assert not _should_search_knowledge("Привет, как дела?")


def test_agent_attaches_automatic_rag_context(monkeypatch):
    service = AgentService(rag_store=object())
    monkeypatch.setattr(
        service,
        "check_status",
        lambda: OllamaStatus(True, True, "qwen3:8b"),
    )

    captured = {}

    class FakeAgent:
        def invoke(self, payload, config):
            captured["messages"] = payload["messages"]
            return {"messages": [{"type": "ai", "content": "Фраза: BLUE-THERMAL-ORBIT-5070. Источник: rag_smoke_test.txt."}]}

    class FakeRAG:
        def list_documents(self):
            return [{"source_name": "rag_smoke_test.txt"}]

        def search(self, query, top_k=4):
            return [{
                "source": "rag_smoke_test.txt", "page": None, "chunk": 1,
                "score": 0.9, "content": "Unique verification phrase: BLUE-THERMAL-ORBIT-5070",
            }]

    service.rag_store = FakeRAG()
    monkeypatch.setattr(service, "_build_agent", lambda think_mode=False: FakeAgent())

    reply = service.ask([{"role": "user", "content": "Какая фраза в тестовом документе?"}])

    assert "BLUE-THERMAL-ORBIT-5070" in captured["messages"][-1]["content"]
    assert "rag_smoke_test.txt" in captured["messages"][-1]["content"]
    assert "search_hardware_knowledge (автопоиск)" in reply.tools_used


def test_compact_auto_report_keeps_summary_and_limits_raw_samples():
    report = {
        "report_created_at": "2026-12-06T14:00:00+03:00",
        "selected_interval_seconds": 1.0,
        "analysis": {
            "status": "attention",
            "samples": 100,
            "findings": [{"code": "ram_pressure", "severity": "warning"}],
            "metrics": {"ram_usage_percent": {"max": 98.0}},
        },
        "samples": [
            {"timestamp": 1000.0 + index, "gpu_temperature_c": 40.0 + index}
            for index in range(100)
        ],
    }

    compact = compact_auto_doctor_report(report, max_samples=8)

    assert compact["analysis"]["status"] == "attention"
    assert compact["analysis"]["metrics"]["ram_usage_percent"]["max"] == 98.0
    assert len(compact["time_series_excerpt"]) == 8
    assert compact["time_series_excerpt"][0]["seconds_from_start"] == 0.0
    assert compact["time_series_excerpt"][-1]["seconds_from_start"] == 99.0


def test_analyze_auto_doctor_report_uses_local_qwen_without_agent_tools(monkeypatch):
    import sys
    from types import ModuleType, SimpleNamespace

    service = AgentService()
    monkeypatch.setattr(
        service,
        "check_status",
        lambda: OllamaStatus(True, True, "qwen3:8b"),
    )
    captured = {}

    class FakeChatOllama:
        def __init__(self, **kwargs):
            captured["model_kwargs"] = kwargs

        def invoke(self, messages):
            captured["messages"] = messages
            return SimpleNamespace(content="## Итог\nRAM была почти полностью занята.")

    fake_module = ModuleType("langchain_ollama")
    fake_module.ChatOllama = FakeChatOllama
    monkeypatch.setitem(sys.modules, "langchain_ollama", fake_module)

    report = {
        "report_type": "auto_doctor_session",
        "analysis": {"status": "attention", "samples": 10, "findings": []},
        "samples": [{"timestamp": 100.0 + i, "ram_usage_percent": 98.0} for i in range(10)],
    }
    reply = service.analyze_auto_doctor_report(report)

    assert isinstance(reply, AgentReply)
    assert reply.model == "qwen3:8b"
    assert reply.think_mode is True
    assert "RAM была почти полностью занята" in reply.text
    assert "Не запускай инструменты" in captured["messages"][1][1]
    assert captured["model_kwargs"]["model"] == "qwen3:8b"
