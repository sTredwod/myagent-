from hardware_doctor.agent.tools import build_diagnostic_tools


class FakeRAGStore:
    def search(self, query: str, top_k: int = 4):
        assert query == "RTX 5070 temperature"
        assert top_k == 4
        return [
            {
                "source": "gpu_manual.pdf",
                "page": 12,
                "chunk": 3,
                "score": 0.81,
                "content": "The GPU thermal target is described in this section.",
            }
        ]


def test_rag_tool_is_registered_only_when_store_is_available():
    tool_names = [tool.__name__ for tool in build_diagnostic_tools()]
    assert "search_hardware_knowledge" not in tool_names

    tools = build_diagnostic_tools(FakeRAGStore())
    assert tools[-1].__name__ == "search_hardware_knowledge"
    result = tools[-1]("RTX 5070 temperature")
    assert "gpu_manual.pdf" in result
    assert "стр. 12" in result
    assert "0.810" in result


def test_hardware_health_tool_is_registered():
    from hardware_doctor.agent.tools import build_diagnostic_tools
    tool_names = [tool.__name__ for tool in build_diagnostic_tools()]
    assert "get_hardware_health_report" in tool_names


def test_storage_and_memory_skills_are_available():
    from hardware_doctor.agent.tools import read_diagnostic_skill
    assert "SMART" in read_diagnostic_skill("storage")
    assert "оперативной памяти" in read_diagnostic_skill("memory")



def test_auto_diagnostic_tool_is_registered():
    names = {tool.__name__ for tool in build_diagnostic_tools()}
    assert "get_auto_diagnostic_report" in names


def test_auto_doctor_skill_is_available():
    from hardware_doctor.agent.tools import read_diagnostic_skill
    content = read_diagnostic_skill("auto")
    assert "троттлинг" in content
    assert "корреляция" in content



def test_get_auto_diagnostic_report_reads_recent_samples(monkeypatch):
    import json
    import hardware_doctor.agent.tools as tools

    class FakeStore:
        def load_since(self, seconds, limit):
            assert seconds == 600
            assert limit == 50000
            return [{
                "timestamp": 1000.0 + index,
                "cpu_usage_percent": 20.0,
                "cpu_temperature_c": 55.0,
                "ram_usage_percent": 45.0,
                "gpu_utilization_percent": 30.0,
                "gpu_temperature_c": 50.0,
                "gpu_memory_percent": 40.0,
                "gpu_core_clock_mhz": 2500.0,
            } for index in range(10)]

    monkeypatch.setattr(tools, "TelemetryStore", FakeStore)
    payload = json.loads(tools.get_auto_diagnostic_report(period_minutes=10))
    assert payload["samples"] == 10
    assert payload["period"] == "последние 10 минут"
    assert payload["status"] in {"ok", "watch", "attention"}
    assert "interpretation_limit" not in payload
