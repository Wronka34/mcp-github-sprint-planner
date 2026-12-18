import os
import base64
import asyncio
from typing import Optional
from urllib.parse import quote
import httpx
from dotenv import load_dotenv
import re

load_dotenv()


class GitHubClient:
    BASE_URL = "https://api.github.com"

    def __init__(self, token: Optional[str] = None):
        self.token = token if token is not None else os.getenv("GITHUB_TOKEN")
        self.dry_run = not bool(self.token)
        self._client: Optional[httpx.AsyncClient] = None
        self._dry_run_milestone_seq = 0
        self._dry_run_issue_seq = 0

    def _get_headers(self) -> dict:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def _get_client(self) -> httpx.AsyncClient:
        """Zwraca współdzieloną instancję klienta HTTP (connection pooling)."""
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self.BASE_URL,
                headers=self._get_headers(),
                timeout=15.0,
            )
        return self._client

    async def close(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()
    async def push_file(
        self,
        owner: str,
        repo: str,
        file_path: str,
        content: str,
        commit_message: str,
        branch: str | None = None,
    ) -> dict:
        if self.dry_run:
            return {"dry_run": True, "path": file_path, "message": f"Zasymulowano zapis {file_path}."}

        client = self._get_client()
        api_path = f"/repos/{owner}/{repo}/contents/{file_path.lstrip('/')}"
        encoded_content = base64.b64encode(content.encode("utf-8")).decode("utf-8")

        sha = None
        params = {"ref": branch} if branch else None
        get_resp = await client.get(api_path, params=params)
        if get_resp.status_code == 200:
            sha = get_resp.json().get("sha")
        elif get_resp.status_code != 404:
            return self._handle_http_error(get_resp, context=f"sprawdzanie pliku {file_path}")

        payload = {
            "message": commit_message,
            "content": encoded_content,
        }
        if sha:
            payload["sha"] = sha
        if branch:
            payload["branch"] = branch

        put_resp = await client.put(api_path, json=payload)
        if not put_resp.is_success:
            return self._handle_http_error(put_resp, context=f"zapis pliku {file_path}")

        branch_info = f" na gałęzi {branch}" if branch else ""
        return {"dry_run": False, "path": file_path, "message": f"Zapisano plik {file_path}{branch_info}."}

    def _handle_http_error(self, resp: httpx.Response, context: str = "") -> dict:
        """Rozróżnia przyczyny błędów HTTP i odczytuje nagłówek Retry-After (dla 429 oraz 403)."""
        status = resp.status_code
        retry_after = resp.headers.get("Retry-After")
        wait_msg = f" Spróbuj ponownie za {retry_after} s." if retry_after else ""

        if status == 429:
            return {"error": f"Przekroczono limit żądań GitHub API (HTTP 429).{wait_msg}"}
        if status == 403:
            remaining = resp.headers.get("X-RateLimit-Remaining")
            if remaining == "0":
                return {"error": f"Wyczerpano godzinowy limit zapytań GitHub API (HTTP 403 Rate Limit).{wait_msg}"}
            if retry_after:
                return {"error": f"Ograniczenie częstotliwości zapytań GitHub API (HTTP 403 Secondary Rate Limit).{wait_msg}"}
            return {
                "error": (
                    f"Brak uprawnień lub dostęp zabroniony przez GitHub API (HTTP 403) przy: {context}. "
                    f"Sprawdź zakres tokena (scope 'repo')."
                )
            }
        if status == 404:
            return {"error": f"Nie znaleziono zasobu na GitHubie (HTTP 404): {context}."}
        if status == 422:
            try:
                detail = resp.json().get("message", "Nieprawidłowe dane wejściowe")
            except ValueError:
                detail = "Nieprawidłowe dane wejściowe"
            return {"error": f"Błąd walidacji danych GitHub API (HTTP 422) przy {context}: {detail}."}

        return {"error": f"Nieoczekiwany błąd HTTP {status} przy: {context}."}

    async def get_existing_task_issues(self, owner: str, repo: str) -> dict:
        """
        Pobiera wszystkie Issues z repozytorium (z obsługą paginacji) i zwraca:
        {"issues": {task_id: html_url}} lub {"error": "..."} w razie błędu API.
        """
        if self.dry_run:
            return {"issues": {}}

        client = self._get_client()
        mapping: dict[int, str] = {}
        pattern = re.compile(r"<!--\s*mcp-task-id:\s*(\d+)\s*-->")
        page = 1
        per_page = 100

        while True:
            resp = await client.get(
                f"/repos/{owner}/{repo}/issues",
                params={"state": "all", "per_page": per_page, "page": page},
            )
            if not resp.is_success:
                return self._handle_http_error(
                    resp,
                    context=f"pobieranie istniejących Issues w {owner}/{repo} (strona {page})",
                )

            items = resp.json()
            for item in items:
                if "pull_request" in item:
                    continue
                body = item.get("body") or ""
                match = pattern.search(body)
                if match:
                    task_id = int(match.group(1))
                    mapping[task_id] = item["html_url"]

            if len(items) < per_page:
                break
            page += 1

        return {"issues": mapping}
    async def get_authenticated_user(self) -> str:
        """Pobiera login zalogowanego użytkownika."""
        if self.dry_run:
            return "dry-run-user"

        client = self._get_client()
        resp = await client.get("/user")
        resp.raise_for_status()
        return resp.json()["login"]

    async def create_repository(self, name: str, description: str, private: bool = False) -> dict:
        """Tworzy nowe repozytorium na GitHubie."""
        if self.dry_run:
            return {
                "dry_run": True,
                "name": name,
                "html_url": f"https://github.com/dry-run-user/{name}",
                "owner": "dry-run-user",
                "message": "Tryb Dry-Run (brak GITHUB_TOKEN) – zasymulowano utworzenie repozytorium.",
            }

        client = self._get_client()
        payload = {
            "name": name,
            "description": description,
            "private": private,
            "auto_init": True,
        }

        resp = await client.post("/user/repos", json=payload)
        if not resp.is_success:
            return self._handle_http_error(resp, context=f"tworzenie repozytorium '{name}'")

        data = resp.json()
        return {
            "dry_run": False,
            "name": data["name"],
            "html_url": data["html_url"],
            "owner": data["owner"]["login"],
        }

    async def push_readme(self, owner: str, repo: str, content: str) -> dict:
        """Tworzy lub aktualizuje plik README.md w repozytorium."""
        if self.dry_run:
            return {"dry_run": True, "message": "Zasymulowano zapis pliku README.md."}

        client = self._get_client()
        path = f"/repos/{owner}/{repo}/contents/README.md"
        encoded_content = base64.b64encode(content.encode("utf-8")).decode("utf-8")

        sha = None
        get_resp = await client.get(path)

        if get_resp.status_code == 200:
            sha = get_resp.json().get("sha")
        elif get_resp.status_code != 404:
            return self._handle_http_error(
                get_resp,
                context=f"sprawdzanie README.md w {owner}/{repo}",
            )

        payload = {
            "message": "docs: generate initial project README via MCP",
            "content": encoded_content,
        }
        if sha:
            payload["sha"] = sha

        put_resp = await client.put(path, json=payload)
        if not put_resp.is_success:
            return self._handle_http_error(put_resp, context=f"zapis README.md w {owner}/{repo}")

        return {"dry_run": False, "message": "Zaktualizowano plik README.md w repozytorium."}
    async def create_branch(
        self,
        owner: str,
        repo: str,
        new_branch: str,
        base_branch: str = "main",
    ) -> dict:
        """Tworzy nową gałąź w repozytorium GitHub na podstawie base_branch."""
        if self.dry_run:
            return {"dry_run": True, "branch": new_branch, "base": base_branch}

        client = self._get_client()
        # 1. Pobranie SHA z gałęzi bazowej
        ref_resp = await client.get(f"/repos/{owner}/{repo}/git/ref/heads/{base_branch}")
        if not ref_resp.is_success:
            return self._handle_http_error(ref_resp, context=f"pobieranie ref {base_branch} w {owner}/{repo}")
        base_sha = ref_resp.json()["object"]["sha"]

        # 2. Utworzenie nowej gałęzi
        create_resp = await client.post(
            f"/repos/{owner}/{repo}/git/refs",
            json={"ref": f"refs/heads/{new_branch}", "sha": base_sha},
        )
        if not create_resp.is_success:
            return self._handle_http_error(create_resp, context=f"tworzenie gałęzi {new_branch} w {owner}/{repo}")

        return {"created": True, "branch": new_branch, "base": base_branch, "sha": base_sha}

    async def create_pull_request(
        self,
        owner: str,
        repo: str,
        title: str,
        body: str,
        head: str,
        base: str = "main",
        draft: bool = False,
    ) -> dict:
        """Tworzy Pull Request w repozytorium GitHub."""
        if self.dry_run:
            return {
                "dry_run": True,
                "number": 0,
                "html_url": f"https://github.com/{owner}/{repo}/pull/0",
                "title": title,
                "head": head,
                "base": base,
            }

        client = self._get_client()
        resp = await client.post(
            f"/repos/{owner}/{repo}/pulls",
            json={
                "title": title,
                "body": body,
                "head": head,
                "base": base,
                "draft": draft,
            },
        )
        if not resp.is_success:
            return self._handle_http_error(
                resp,
                context=f"tworzenie Pull Requesta ({head} -> {base}) w {owner}/{repo}",
            )

        data = resp.json()
        return {
            "number": data["number"],
            "html_url": data["html_url"],
            "state": data["state"],
            "head": head,
            "base": base,
        }
    

    async def ensure_label(self, owner: str, repo: str, name: str, color: str = "0e8a16") -> Optional[dict]:
        """Sprawdza GET-em, czy etykieta istnieje; tworzy ją tylko wtedy, gdy jej brak."""
        if self.dry_run:
            return None

        client = self._get_client()
        encoded_name = quote(name, safe="")
        check_resp = await client.get(f"/repos/{owner}/{repo}/labels/{encoded_name}")

        if check_resp.status_code == 200:
            return None

        if check_resp.status_code != 404:
            return self._handle_http_error(check_resp, context=f"sprawdzanie etykiety '{name}'")

        create_resp = await client.post(
            f"/repos/{owner}/{repo}/labels",
            json={"name": name, "color": color},
        )
        if not create_resp.is_success:
            return self._handle_http_error(create_resp, context=f"tworzenie etykiety '{name}'")

        return None

    async def create_milestone(self, owner: str, repo: str, title: str, description: str) -> dict:
        """Tworzy Milestone (Sprint) i zwraca słownik z jego numerem lub błędem."""
        if self.dry_run:
            self._dry_run_milestone_seq += 1
            return {"dry_run": True, "number": self._dry_run_milestone_seq}

        client = self._get_client()
        resp = await client.post(
            f"/repos/{owner}/{repo}/milestones",
            json={"title": title, "description": description},
        )
        if not resp.is_success:
            return self._handle_http_error(resp, context=f"tworzenie Milestone '{title}'")

        return {"dry_run": False, "number": resp.json()["number"]}
    async def get_existing_epic_issues(self, owner: str, repo: str) -> dict:
        
        if self.dry_run:
            return {"epics": {}}

        client = self._get_client()
        mapping: dict[str, dict] = {}
        pattern = re.compile(r"<!--\s*mcp-epic:\s*([a-zA-Z0-9_-]+)\s*-->")
        page = 1
        per_page = 100

        while True:
            resp = await client.get(
                f"/repos/{owner}/{repo}/issues",
                params={"state": "all", "per_page": per_page, "page": page},
            )
            if not resp.is_success:
                return self._handle_http_error(
                    resp,
                    context=f"pobieranie istniejących Epików w {owner}/{repo} (strona {page})",
                )

            items = resp.json()
            for item in items:
                if "pull_request" in item:
                    continue
                body = item.get("body") or ""
                match = pattern.search(body)
                if match:
                    slug = match.group(1)
                    mapping[slug] = {
                        "number": item["number"],
                        "html_url": item["html_url"],
                    }

            if len(items) < per_page:
                break
            page += 1

        return {"epics": mapping}

    async def get_task_issues_with_state(self, owner: str, repo: str) -> dict:
        """
        Pobiera wszystkie Issues z repozytorium (z paginacją) wraz z ich stanem (open/closed).
        Zwraca: {"issues": {task_id: {"state": "open"|"closed", "html_url": str, "number": int}}}
        """
        if self.dry_run:
            return {"issues": {}}

        client = self._get_client()
        mapping: dict[int, dict] = {}
        pattern = re.compile(r"<!--\s*mcp-task-id:\s*(\d+)\s*-->")
        page = 1
        per_page = 100

        while True:
            resp = await client.get(
                f"/repos/{owner}/{repo}/issues",
                params={"state": "all", "per_page": per_page, "page": page},
            )
            if not resp.is_success:
                return self._handle_http_error(
                    resp,
                    context=f"pobieranie stanu Issues w {owner}/{repo} (strona {page})",
                )

            items = resp.json()
            for item in items:
                if "pull_request" in item:
                    continue
                body = item.get("body") or ""
                match = pattern.search(body)
                if match:
                    task_id = int(match.group(1))
                    mapping[task_id] = {
                        "state": item.get("state", "open"),
                        "html_url": item["html_url"],
                        "number": item["number"],
                    }

            if len(items) < per_page:
                break
            page += 1

        return {"issues": mapping}


    async def update_issue_body(self, owner: str, repo: str, issue_number: int, body: str) -> Optional[dict]:
        """Aktualizuje treść istniejącego Issue (np. listę User Stories wewnątrz Epika)."""
        if self.dry_run:
            return None

        client = self._get_client()
        resp = await client.patch(
            f"/repos/{owner}/{repo}/issues/{issue_number}",
            json={"body": body},
        )
        if not resp.is_success:
            return self._handle_http_error(
                resp,
                context=f"aktualizacja treści Issue #{issue_number} w {owner}/{repo}",
            )
        return None

    async def create_issue(
        self,
        owner: str,
        repo: str,
        title: str,
        body: str,
        labels: Optional[list[str]] = None,
        milestone: Optional[int] = None,
    ) -> dict:
        """Tworzy pojedyncze Issue z bezpieczną obsługą Retry-After oraz opóźnieniem."""
        if self.dry_run:
            self._dry_run_issue_seq += 1
            return {
                "dry_run": True,
                "number": self._dry_run_issue_seq,
                "html_url": f"https://github.com/{owner}/{repo}/issues/{self._dry_run_issue_seq}",
                "title": title,
            }

        await asyncio.sleep(0.5)

        client = self._get_client()
        payload = {"title": title, "body": body}
        if labels:
            payload["labels"] = labels
        if milestone:
            payload["milestone"] = milestone

        resp = await client.post(f"/repos/{owner}/{repo}/issues", json=payload)

        # Bezpieczna obsługa nagłówka Retry-After przy HTTP 429
        if resp.status_code == 429 or (resp.status_code == 403 and resp.headers.get("Retry-After")):
            try:
                delay = min(int(resp.headers.get("Retry-After", "5")), 10)
            except (ValueError, TypeError):
                delay = 5
            await asyncio.sleep(delay)
            resp = await client.post(f"/repos/{owner}/{repo}/issues", json=payload)

        if not resp.is_success:
            return self._handle_http_error(resp, context=f"tworzenie Issue '{title}'")

        data = resp.json()
        return {"dry_run": False, "html_url": data["html_url"], "number": data["number"]}

    async def get_public_repo_stats(self, owner: str, repo: str) -> dict:
        """Pobiera statystyki publicznego repozytorium (działa zawsze bez tokena!)."""
        client = self._get_client()
        resp = await client.get(f"/repos/{owner}/{repo}")
        if not resp.is_success:
            return self._handle_http_error(resp, context=f"pobieranie danych {owner}/{repo}")

        data = resp.json()
        return {
            "full_name": data["full_name"],
            "description": data["description"],
            "language": data["language"],
            "stars": data["stargazers_count"],
            "open_issues_count": data["open_issues_count"],
            "html_url": data["html_url"],
        }
