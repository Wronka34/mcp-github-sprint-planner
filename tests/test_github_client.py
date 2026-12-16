import httpx
import pytest
from src.github_client import GitHubClient


@pytest.mark.asyncio
async def test_dry_run_mode_generates_sequential_ids():
    """Bez tokena klient działa w trybie Dry-Run i nadaje kolejne numery zasobom."""
    client = GitHubClient(token="")
    assert client.dry_run is True

    ms1 = await client.create_milestone("owner", "repo", "Sprint 1", "Cel 1")
    ms2 = await client.create_milestone("owner", "repo", "Sprint 2", "Cel 2")
    assert ms1 == {"dry_run": True, "number": 1}
    assert ms2 == {"dry_run": True, "number": 2}

    issue1 = await client.create_issue("owner", "repo", "Task 1", "Body 1")
    issue2 = await client.create_issue("owner", "repo", "Task 2", "Body 2")
    assert issue1["number"] == 1
    assert issue2["number"] == 2
    assert issue2["html_url"].endswith("/issues/2")


@pytest.mark.asyncio
async def test_get_existing_task_issues_pagination_and_pr_filtering():
    """Sprawdza paginację wielu stron, pomijanie Pull Requestów i odczyt <!-- mcp-task-id: X -->."""
    page_1_items = [
        {"html_url": "https://github.com/o/r/issues/1", "body": "Opis\n<!-- mcp-task-id: 101 -->"},
        {"html_url": "https://github.com/o/r/pull/2", "pull_request": {}, "body": "<!-- mcp-task-id: 999 -->"},
    ] + [
        {"html_url": f"https://github.com/o/r/issues/{i}", "body": "Zwykłe issue bez tagu"}
        for i in range(3, 101)
    ]

    page_2_items = [
        {"html_url": "https://github.com/o/r/issues/105", "body": "Zadanie 2\n<!-- mcp-task-id: 202 -->"},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        page = request.url.params.get("page")
        if page == "1":
            return httpx.Response(200, json=page_1_items)
        return httpx.Response(200, json=page_2_items)

    gh = GitHubClient(token="fake-token")
    gh._client = httpx.AsyncClient(base_url=gh.BASE_URL, transport=httpx.MockTransport(handler))

    result = await gh.get_existing_task_issues("owner", "repo")
    await gh.close()

    assert "issues" in result
    assert result["issues"] == {
        101: "https://github.com/o/r/issues/1",
        202: "https://github.com/o/r/issues/105",
    }
    # PR (999) nie został uwzględniony
    assert 999 not in result["issues"]


@pytest.mark.asyncio
async def test_get_existing_task_issues_returns_error_on_api_failure():
    """Błąd HTTP nie może zostać zamieniony na pusty słownik (ochrona przed duplikatami)."""
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, headers={"X-RateLimit-Remaining": "0"}, json={"message": "Rate limit"})

    gh = GitHubClient(token="fake-token")
    gh._client = httpx.AsyncClient(base_url=gh.BASE_URL, transport=httpx.MockTransport(handler))

    result = await gh.get_existing_task_issues("owner", "repo")
    await gh.close()

    assert "error" in result
    assert "403" in result["error"]


@pytest.mark.asyncio
async def test_create_issue_retries_on_429_and_403_secondary_rate_limit():
    """Sprawdza jednorazowe ponowienie zapytania przy HTTP 403 z nagłówkiem Retry-After."""
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(403, headers={"Retry-After": "0"}, json={"message": "Secondary rate limit"})
        return httpx.Response(201, json={"html_url": "https://github.com/o/r/issues/7", "number": 7})

    gh = GitHubClient(token="fake-token")
    gh._client = httpx.AsyncClient(base_url=gh.BASE_URL, transport=httpx.MockTransport(handler))

    res = await gh.create_issue("owner", "repo", "Test Issue", "Opis")
    await gh.close()

    assert attempts == 2
    assert res == {"dry_run": False, "html_url": "https://github.com/o/r/issues/7", "number": 7}


@pytest.mark.asyncio
async def test_ensure_label_checks_existence_before_creating():
    """Sprawdza, że ensure_label wysyła POST tylko wtedy, gdy GET zwróci 404."""
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.raw_path.decode("utf-8")))
        if request.method == "GET" and request.url.path.endswith("/epic:existing"):
            return httpx.Response(200, json={"name": "epic:existing"})
        if request.method == "GET" and request.url.path.endswith("/epic:new"):
            return httpx.Response(404, json={"message": "Not Found"})
        if request.method == "POST":
            return httpx.Response(201, json={"name": "epic:new"})
        return httpx.Response(500)

    gh = GitHubClient(token="fake-token")
    gh._client = httpx.AsyncClient(base_url=gh.BASE_URL, transport=httpx.MockTransport(handler))

    err1 = await gh.ensure_label("owner", "repo", "epic:existing")
    err2 = await gh.ensure_label("owner", "repo", "epic:new")
    await gh.close()

    assert err1 is None
    assert err2 is None
    assert calls == [
        ("GET", "/repos/owner/repo/labels/epic%3Aexisting"),
        ("GET", "/repos/owner/repo/labels/epic%3Anew"),
        ("POST", "/repos/owner/repo/labels"),
    ]

