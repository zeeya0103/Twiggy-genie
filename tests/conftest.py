import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import api, config  # noqa: E402
from app.main import create_app  # noqa: E402


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LLM_API_KEY", "")
    api._hits.clear()
    with TestClient(create_app(f"sqlite:///{tmp_path}/test.db")) as c:
        yield c


class Person:
    def __init__(self, client, **profile):
        self.client = client
        body = {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 500, **profile}
        self.token = client.post("/api/eval/token", json=body).json()["token"]
        self.headers = {"Authorization": f"Bearer {self.token}"}

    def mcp(self, tool, **args):
        """Call a tool over the real HTTP MCP endpoint. Returns (ok, data_or_error)."""
        response = self.client.post(
            "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}},
            headers={**self.headers, "Accept": "application/json, text/event-stream"})
        assert response.status_code == 200, response.text
        result = response.json()["result"]
        if result.get("isError"):
            return False, result["content"][0]["text"]
        return True, result["structuredContent"]

    def chat(self, message):
        response = self.client.post("/api/chat", json={"message": message}, headers=self.headers)
        events = [json.loads(line[6:]) for line in response.text.split("\n") if line.startswith("data: ")]
        return "".join(e["delta"] for e in events if e["type"] == "text"), events

    def orders(self):
        return self.client.get("/api/orders", headers=self.headers).json()


@pytest.fixture()
def person(client):
    return lambda **profile: Person(client, **profile)
