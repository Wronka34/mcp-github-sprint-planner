import base64
import json

import httpx
import pytest

from src.github_client import GitHubClient


@pytest.fixture()
def server_module(monkeypatch):
    from src import database

    monkeypatch.setattr(database, "init_db", lambda: None)
    from src import server

    return server


@pytest.mark.asyncio
async def test_push_file_creates_missing_file():
    requests = []
    content = "name: CI\n"

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "GET":
            return httpx.Response(404, json={"message": "Not Found"})

        payload = json.loads(request.content)
        assert payload["message"] == "ci: add workflow"
        assert base64.b64decode(payload["content"]).decode("utf-8") == content
        assert "sha" not in payload
        return httpx.Response(201, json={"content": {"path": ".github/workflows/ci.yml"}})

    client = GitHubClient(token="test-token")
    client._client = httpx.AsyncClient(
        base_url=client.BASE_URL,
        transport=httpx.MockTransport(handler),
    )
    try:
        result = await client.push_file(
            "owner",
            "repo",
            ".github/workflows/ci.yml",
            content,
            "ci: add workflow",
        )
    finally:
        await client.close()

    assert result == {
        "dry_run": False,
        "path": ".github/workflows/ci.yml",
        "message": "Zapisano plik .github/workflows/ci.yml.",
    }
    assert [request.method for request in requests] == ["GET", "PUT"]


@pytest.mark.asyncio
async def test_push_file_updates_existing_file_with_sha():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "GET":
            return httpx.Response(200, json={"sha": "existing-sha"})

        payload = json.loads(request.content)
        assert payload["sha"] == "existing-sha"
        return httpx.Response(200, json={"content": {"path": "README.md"}})

    client = GitHubClient(token="test-token")
    client._client = httpx.AsyncClient(
        base_url=client.BASE_URL,
        transport=httpx.MockTransport(handler),
    )
    try:
        result = await client.push_file(
            "owner",
            "repo",
            "README.md",
            "updated",
            "docs: update README",
        )
    finally:
        await client.close()

    assert result["dry_run"] is False
    assert result["path"] == "README.md"
    assert [request.method for request in requests] == ["GET", "PUT"]


@pytest.mark.asyncio
async def test_push_repo_file_uses_authenticated_owner_and_default_commit_message(
    server_module, monkeypatch
):
    calls = []

    class StubGitHubClient:
        async def get_authenticated_user(self):
            return "owner"

        async def push_file(self, **kwargs):
            calls.append(kwargs)
            return {"path": kwargs["file_path"], "message": "saved"}

    monkeypatch.setattr(server_module, "gh", StubGitHubClient())

    result = json.loads(
        await server_module.push_repo_file(
            repo_name="repo",
            file_path=".github/workflows/ci.yml",
            content="name: CI\n",
        )
    )

    assert result == {
        "path": ".github/workflows/ci.yml",
        "message": "saved",
    }
    assert calls == [
        {
            "owner": "owner",
            "repo": "repo",
            "file_path": ".github/workflows/ci.yml",
            "content": "name: CI\n",
            "commit_message": "chore: add file via MCP",
        }
    ]


@pytest.mark.asyncio
async def test_push_repo_file_returns_network_errors_as_json(server_module, monkeypatch):
    class FailingGitHubClient:
        async def get_authenticated_user(self):
            raise httpx.ConnectError("connection unavailable")

    monkeypatch.setattr(server_module, "gh", FailingGitHubClient())

    result = json.loads(
        await server_module.push_repo_file(
            repo_name="repo",
            file_path=".github/workflows/ci.yml",
            content="name: CI\n",
        )
    )

    assert result == {
        "status": "failed",
        "error": "connection unavailable",
    }


@pytest.mark.asyncio
async def test_scaffold_pushes_default_pytest_workflow(server_module, monkeypatch):
    pushed_files = []

    class StubGitHubClient:
        dry_run = False

        async def create_repository(self, name, description, private):
            return {
                "owner": "owner",
                "html_url": f"https://github.com/owner/{name}",
            }

        async def push_readme(self, owner, repo, content):
            return {"path": "README.md"}

        async def push_file(
            self, owner, repo, file_path, content, commit_message
        ):
            pushed_files.append((file_path, content, commit_message))
            return {"path": file_path}

    monkeypatch.setattr(server_module, "gh", StubGitHubClient())
    monkeypatch.setattr(server_module, "load_issue_templates", lambda: {})

    result = json.loads(
        await server_module.scaffold_github_repository(
            repo_name="repo",
            description="Test repository",
            readme_markdown="# Test",
        )
    )

    workflow = next(
        file for file in pushed_files if file[0] == ".github/workflows/ci.yml"
    )
    assert result["status"] == "completed"
    assert ".github/workflows/ci.yml" in result["templates_pushed"]
    assert "actions/setup-python@v5" in workflow[1]
    assert "pytest -v" in workflow[1]
    assert workflow[2] == "chore: add .github/workflows/ci.yml"
