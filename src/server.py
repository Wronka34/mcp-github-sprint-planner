from contextlib import asynccontextmanager
import json
import sqlite3
from typing import AsyncIterator
import httpx
from mcp.server.fastmcp import FastMCP

from src import database as db
from src.github_client import GitHubClient
from src.models import TaskStatus, ApprovedProjectPlan

db.init_db()
gh = GitHubClient()


@asynccontextmanager
async def server_lifespan(server: FastMCP) -> AsyncIterator[dict]:
    """Zarządza cyklem życia serwera MCP – gwarantuje zamknięcie klienta HTTP przy wyłączaniu."""
    try:
        yield {}
    finally:
        await gh.close()


mcp = FastMCP("AI Sprint & GitHub Project Scaffolder", lifespan=server_lifespan)


# ==========================================
# 1. NARZĘDZIA (TOOLS)
# ==========================================

@mcp.tool()
def save_approved_project_plan(plan: ApprovedProjectPlan) -> str:
    """
    Zapisuje cały zatwierdzony przez użytkownika plan projektu (projekt, sprinty i zadania)
    w jednej atomowej transakcji w bazie SQLite. Wywołuj TYLKO po akceptacji planu przez użytkownika.
    """
    try:
        summary = db.save_full_project_plan(plan)
        return json.dumps({"status": "saved", **summary}, ensure_ascii=False)
    except sqlite3.Error as e:
        return json.dumps({"status": "failed", "error": f"Błąd zapisu w bazie SQLite: {str(e)}"}, ensure_ascii=False)


@mcp.tool()
async def scaffold_github_repository(
    repo_name: str,
    description: str,
    readme_markdown: str,
    project_id: int | None = None,
    private: bool = False,
) -> str:
    """
    Tworzy nowe repozytorium na GitHubie, natychmiast utrwala jego adres w SQLite,
    a następnie wysyła początkowy plik README.md.
    """
    # KROK 1: Utworzenie repozytorium na GitHubie
    try:
        repo_result = await gh.create_repository(name=repo_name, description=description, private=private)
    except httpx.HTTPError as e:
        return json.dumps(
            {"status": "failed", "step": "create_repository", "error": f"Błąd sieciowy GitHub API: {str(e)}"},
            ensure_ascii=False,
        )

    if "error" in repo_result:
        return json.dumps({"status": "failed", "step": "create_repository", **repo_result}, ensure_ascii=False)

    # KROK 2: Natychmiastowy zapis repo_url w SQLite (zanim przejdziemy do push_readme)
    db_warning = None
    if project_id is not None and "html_url" in repo_result and not gh.dry_run:
        try:
            updated = db.update_project_repo_url(project_id=project_id, repo_url=repo_result["html_url"])
            if not updated:
                db_warning = (
                    f"Repozytorium zostało utworzone na GitHubie ({repo_result['html_url']}), "
                    f"ale nie udało się zapisać jego adresu lokalnie (brak projektu o ID {project_id})."
                )
        except sqlite3.Error as e:
            db_warning = (
                f"Repozytorium zostało utworzone na GitHubie ({repo_result['html_url']}), "
                f"ale wystąpił błąd bazy SQLite podczas zapisu adresu: {str(e)}"
            )

    # KROK 3: Wysłanie README.md (awaria na tym etapie nie wymazuje faktu utworzenia repo)
    owner = repo_result["owner"]
    try:
        readme_result = await gh.push_readme(owner=owner, repo=repo_name, content=readme_markdown)
    except httpx.HTTPError as e:
        readme_result = {"error": f"Błąd sieciowy podczas wysyłania README.md: {str(e)}"}

    if "error" in readme_result or db_warning:
        return json.dumps(
            {
                "status": "partial_sync",
                "repository": repo_result,
                "readme": readme_result,
                "db_warning": db_warning,
            },
            ensure_ascii=False,
        )

    status = "dry_run" if gh.dry_run else "completed"
    return json.dumps(
        {
            "status": status,
            "repository": repo_result,
            "readme": readme_result,
        },
        ensure_ascii=False,
    )


@mcp.tool()
async def sync_project_to_github(project_id: int, repo_name: str) -> str:
    """
    Synchronizuje zatwierdzony projekt z GitHubem: tworzy etykiety, Milestones,
    nadrzędne zgłoszenia [EPIC] oraz podpięte pod nie [User Story] Issues z pełną idempotencją.
    """
    try:
        plan = db.get_project_overview(project_id)
    except sqlite3.Error as e:
        return json.dumps({"status": "failed", "step": "db_read", "error": str(e)}, ensure_ascii=False)

    if "error" in plan:
        return json.dumps(plan, ensure_ascii=False)

    try:
        owner = await gh.get_authenticated_user()
    except httpx.HTTPError as e:
        return json.dumps({"status": "failed", "step": "auth", "error": str(e)}, ensure_ascii=False)

    # 1. Pobranie istniejących User Stories oraz Epików (idempotencja)
    try:
        existing_res = await gh.get_existing_task_issues(owner=owner, repo=repo_name)
        existing_epics_res = await gh.get_existing_epic_issues(owner=owner, repo=repo_name)
    except httpx.HTTPError as e:
        return json.dumps(
            {"status": "failed", "step": "fetch_existing_issues", "error": f"Błąd sieciowy GitHub API: {str(e)}"},
            ensure_ascii=False,
        )

    if "error" in existing_res:
        return json.dumps(
            {"status": "failed", "step": "fetch_existing_issues", "error": existing_res["error"]},
            ensure_ascii=False,
        )
    if "error" in existing_epics_res:
        return json.dumps(
            {"status": "failed", "step": "fetch_existing_epics", "error": existing_epics_res["error"]},
            ensure_ascii=False,
        )

    existing_remote_issues: dict[int, str] = existing_res["issues"]
    existing_remote_epics: dict[str, dict] = existing_epics_res["epics"]

    synced_summary = []
    errors = []

    # 2. Grupowanie wszystkich zadań według Epików i utworzenie nadrzędnych zgłoszeń [EPIC]
    epics_catalog: dict[str, dict] = {}
    for sprint in plan.get("sprints", []):
        for task in sprint.get("tasks", []):
            epic_name = task.get("epic", "Core")
            epic_slug = epic_name.lower().replace(" ", "-")
            if epic_slug not in epics_catalog:
                epics_catalog[epic_slug] = {
                    "name": epic_name,
                    "slug": epic_slug,
                    "tasks": [],
                    "issue_number": None,
                    "html_url": None,
                }
            epics_catalog[epic_slug]["tasks"].append({
                "id": task["id"],
                "title": task["title"],
                "sprint": sprint["name"],
                "story_points": task["story_points"],
                "issue_ref": None,
            })

    epic_label_err = await gh.ensure_label(owner=owner, repo=repo_name, name="type:epic", color="5319e7")
    story_label_err = await gh.ensure_label(owner=owner, repo=repo_name, name="type:user-story", color="0e8a16")
    if epic_label_err:
        errors.append({"step": "label_type_epic", "error": epic_label_err["error"]})
    if story_label_err:
        errors.append({"step": "label_type_story", "error": story_label_err["error"]})

    for epic_slug, epic_data in epics_catalog.items():
        epic_label = f"epic:{epic_slug}"
        await gh.ensure_label(owner=owner, repo=repo_name, name=epic_label, color="1d76db")

        if epic_slug in existing_remote_epics:
            epic_data["issue_number"] = existing_remote_epics[epic_slug]["number"]
            epic_data["html_url"] = existing_remote_epics[epic_slug]["html_url"]
            continue

        total_epic_sp = sum(t["story_points"] for t in epic_data["tasks"])
        checklist_lines = "\n".join(
            f"- [ ] **{t['title']}** (`{t['sprint']}`, `{t['story_points']} SP`)"
            for t in epic_data["tasks"]
        )
        epic_body = (
            f"## 🧩 Epik: {epic_data['name']}\n\n"
            f"Nadrzędny obszar domenowy w projekcie **{plan['name']}**.\n"
            f"**Łączna estymacja Epika:** `{total_epic_sp} SP` | "
            f"**Liczba User Stories:** `{len(epic_data['tasks'])}`\n\n"
            f"### 📋 Powiązane User Stories\n"
            f"{checklist_lines}\n\n"
            f"<!-- mcp-epic: {epic_slug} -->"
        )

        try:
            epic_res = await gh.create_issue(
                owner=owner,
                repo=repo_name,
                title=f"[EPIC] {epic_data['name']}",
                body=epic_body,
                labels=["type:epic", epic_label],
            )
            if "error" in epic_res:
                errors.append({"epic": epic_data["name"], "step": "create_epic", "error": epic_res["error"]})
            else:
                epic_data["issue_number"] = epic_res.get("number")
                epic_data["html_url"] = epic_res.get("html_url")
        except httpx.HTTPError as e:
            errors.append({"epic": epic_data["name"], "step": "create_epic", "error": str(e)})

    # 3. Tworzenie Milestones (Sprintów) oraz podpiętych [User Story] Issues
    for sprint in plan.get("sprints", []):
        try:
            milestone_num = sprint.get("github_milestone_number")
            if not milestone_num:
                ms_res = await gh.create_milestone(
                    owner=owner,
                    repo=repo_name,
                    title=sprint["name"],
                    description=sprint["goal"],
                )
                if "error" in ms_res:
                    errors.append({"sprint": sprint["name"], "step": "milestone", "error": ms_res["error"]})
                    continue

                milestone_num = ms_res["number"]
                if not gh.dry_run:
                    try:
                        saved_ms = db.set_sprint_milestone(sprint["id"], milestone_num)
                        if not saved_ms:
                            errors.append({
                                "sprint": sprint["name"],
                                "step": "db_save_milestone",
                                "warning": (
                                    f"Utworzono Milestone #{milestone_num} na GitHubie, "
                                    f"ale nie znaleziono sprintu o ID {sprint['id']} w SQLite."
                                ),
                            })
                    except sqlite3.Error as e:
                        errors.append({
                            "sprint": sprint["name"],
                            "step": "db_save_milestone",
                            "warning": (
                                f"Utworzono Milestone #{milestone_num} na GitHubie, ale nie zapisano jego numeru w SQLite: {str(e)}"
                            ),
                        })

            sprint_issues = []
            issues_created = 0
            issues_skipped = 0

            for task in sprint.get("tasks", []):
                epic_name = task.get("epic", "core")
                epic_slug = epic_name.lower().replace(" ", "-")
                parent_epic = epics_catalog.get(epic_slug, {})
                parent_epic_num = parent_epic.get("issue_number")

                # Sprawdzenie lokalne (SQLite)
                if task.get("github_issue_url"):
                    issues_skipped += 1
                    issue_num_str = task["github_issue_url"].rstrip("/").split("/")[-1]
                    for t_entry in parent_epic.get("tasks", []):
                        if t_entry["id"] == task["id"] and issue_num_str.isdigit():
                            t_entry["issue_ref"] = f"#{issue_num_str}"
                    sprint_issues.append({"skipped": True, "reason": "already_in_db", "url": task["github_issue_url"]})
                    continue

                # Sprawdzenie zdalne (idempotencja)
                if task["id"] in existing_remote_issues:
                    recovered_url = existing_remote_issues[task["id"]]
                    recovered_saved = None
                    if not gh.dry_run:
                        try:
                            recovered_saved = db.set_task_issue_url(task["id"], recovered_url)
                            if not recovered_saved:
                                errors.append({
                                    "sprint": sprint["name"],
                                    "task": task["title"],
                                    "step": "db_recover_issue",
                                    "warning": "Odnaleziono Issue na GitHubie, ale nie znaleziono zadania w SQLite.",
                                })
                        except sqlite3.Error as e:
                            recovered_saved = False
                            errors.append({
                                "sprint": sprint["name"],
                                "task": task["title"],
                                "step": "db_recover_issue",
                                "warning": f"Nie udało się zapisać URL w SQLite: {str(e)}",
                            })

                    issue_num_str = recovered_url.rstrip("/").split("/")[-1]
                    for t_entry in parent_epic.get("tasks", []):
                        if t_entry["id"] == task["id"] and issue_num_str.isdigit():
                            t_entry["issue_ref"] = f"#{issue_num_str}"

                    issues_skipped += 1
                    sprint_issues.append({
                        "skipped": True,
                        "reason": "recovered_from_github",
                        "db_updated": recovered_saved,
                        "url": recovered_url,
                    })
                    continue

                labels = [
                    "type:user-story",
                    f"epic:{epic_slug}",
                    f"priority:{task['priority'].lower()}",
                    f"sp:{task['story_points']}",
                ]

                label_failed = False
                for label in labels:
                    color = "1d76db" if label.startswith("epic:") else ("d93f0b" if "high" in label else "ededed")
                    try:
                        label_err = await gh.ensure_label(owner=owner, repo=repo_name, name=label, color=color)
                    except httpx.HTTPError as e:
                        label_err = {"error": f"Wyjątek HTTP podczas konfiguracji etykiety '{label}': {str(e)}"}

                    if label_err:
                        errors.append({
                            "sprint": sprint["name"],
                            "task": task["title"],
                            "label": label,
                            "error": label_err["error"],
                        })
                        label_failed = True
                        break

                if label_failed:
                    continue

                parent_link = f"#{parent_epic_num} (**{epic_name}**)" if parent_epic_num else f"**{epic_name}**"
                issue_body = (
                    f"> **Nadrzędny Epik:** {parent_link}\n\n"
                    f"{task['description']}\n\n"
                    f"---\n"
                    f"**Sprint:** `{sprint['name']}` | "
                    f"**Story Points:** `{task['story_points']}` | "
                    f"**Priorytet:** `{task['priority']}`\n"
                    f"<!-- mcp-task-id: {task['id']} -->"
                )

                try:
                    issue_res = await gh.create_issue(
                        owner=owner,
                        repo=repo_name,
                        title=f"[User Story] {task['title']}",
                        body=issue_body,
                        labels=labels,
                        milestone=milestone_num,
                    )
                except httpx.HTTPError as e:
                    errors.append({
                        "sprint": sprint["name"],
                        "task": task["title"],
                        "step": "create_issue",
                        "error": f"Błąd sieciowy podczas tworzenia Issue: {str(e)}",
                    })
                    continue

                if "error" in issue_res:
                    errors.append({
                        "sprint": sprint["name"],
                        "task": task["title"],
                        "step": "create_issue",
                        "error": issue_res["error"],
                    })
                    continue

                if "number" in issue_res:
                    for t_entry in parent_epic.get("tasks", []):
                        if t_entry["id"] == task["id"]:
                            t_entry["issue_ref"] = f"#{issue_res['number']}"

                if "html_url" in issue_res and not gh.dry_run:
                    try:
                        saved_issue = db.set_task_issue_url(task["id"], issue_res["html_url"])
                        if not saved_issue:
                            errors.append({
                                "sprint": sprint["name"],
                                "task": task["title"],
                                "step": "db_save_issue",
                                "warning": (
                                    f"Issue utworzono na GitHubie ({issue_res['html_url']}), "
                                    f"ale nie znaleziono zadania o ID {task['id']} w SQLite."
                                ),
                            })
                    except sqlite3.Error as e:
                        errors.append({
                            "sprint": sprint["name"],
                            "task": task["title"],
                            "step": "db_save_issue",
                            "warning": (
                                f"Utworzono Issue ({issue_res['html_url']}) na GitHubie, ale nie zapisano URL w SQLite: {str(e)}"
                            ),
                        })

                issues_created += 1
                sprint_issues.append(issue_res)

            count_key = "issues_simulated" if gh.dry_run else "issues_created"
            synced_summary.append(
                {
                    "sprint": sprint["name"],
                    "milestone_number": milestone_num,
                    count_key: issues_created,
                    "issues_skipped": issues_skipped,
                    "details": sprint_issues,
                }
            )
        except httpx.HTTPError as e:
            errors.append({"sprint": sprint["name"], "error": str(e)})

    # 4. Aktualizacja checklist w nadrzędnych Epikach (podpięcie klikalnych numerów #US)
    for epic_slug, epic_data in epics_catalog.items():
        epic_num = epic_data.get("issue_number")
        if not epic_num or gh.dry_run:
            continue

        total_epic_sp = sum(t["story_points"] for t in epic_data["tasks"])
        checklist_lines = "\n".join(
            f"- [ ] {t['issue_ref'] + ' ' if t['issue_ref'] else ''}**{t['title']}** (`{t['sprint']}`, `{t['story_points']} SP`)"
            for t in epic_data["tasks"]
        )
        updated_epic_body = (
            f"## 🧩 Epik: {epic_data['name']}\n\n"
            f"Nadrzędny obszar domenowy w projekcie **{plan['name']}**.\n"
            f"**Łączna estymacja Epika:** `{total_epic_sp} SP` | "
            f"**Liczba User Stories:** `{len(epic_data['tasks'])}`\n\n"
            f"### 📋 Powiązane User Stories\n"
            f"{checklist_lines}\n\n"
            f"<!-- mcp-epic: {epic_slug} -->"
        )
        patch_err = await gh.update_issue_body(owner=owner, repo=repo_name, issue_number=epic_num, body=updated_epic_body)
        if patch_err:
            errors.append({"epic": epic_data["name"], "step": "update_epic_checklist", "error": patch_err["error"]})

    if gh.dry_run:
        status = "dry_run"
    elif errors:
        status = "partial_sync"
    else:
        status = "synced"

    return json.dumps(
        {
            "status": status,
            "epics": [
                {"name": e["name"], "issue_number": e["issue_number"], "url": e["html_url"]}
                for e in epics_catalog.values()
            ],
            "summary": synced_summary,
            "errors": errors,
        },
        ensure_ascii=False,
    )


@mcp.tool()
def update_task_status(task_id: int, status: str) -> str:
    """Aktualizuje status zadania w lokalnym planerze (BACKLOG, TODO, IN_PROGRESS, DONE)."""
    try:
        status_enum = TaskStatus(status.upper())
    except ValueError:
        return json.dumps({"error": "Nieprawidłowy status. Użyj: BACKLOG, TODO, IN_PROGRESS lub DONE."}, ensure_ascii=False)

    try:
        updated = db.update_task_status(task_id=task_id, status=status_enum)
        if not updated:
            return json.dumps(
                {
                    "updated": False,
                    "task_id": task_id,
                    "error": f"Nie znaleziono zadania o ID {task_id} w bazie danych.",
                },
                ensure_ascii=False,
            )
        return json.dumps({"updated": True, "task_id": task_id, "new_status": status_enum.value}, ensure_ascii=False)
    except sqlite3.Error as e:
        return json.dumps({"error": f"Błąd bazy danych SQLite: {str(e)}"}, ensure_ascii=False)




@mcp.resource("planner://project/{project_id}")
def get_project_resource(project_id: str) -> str:
    """Udostępnia pełny przegląd projektu, sprintów i zadań jako kontekst tylko do odczytu dla modelu AI."""
    try:
        pid = int(project_id)
    except ValueError:
        return json.dumps(
            {"error": f"Nieprawidłowy identyfikator projektu: '{project_id}'. Oczekiwano liczby całkowitej."},
            ensure_ascii=False,
        )

    try:
        plan = db.get_project_overview(pid)
        return json.dumps(plan, indent=2, ensure_ascii=False)
    except sqlite3.Error as e:
        return json.dumps({"error": f"Błąd bazy danych SQLite: {str(e)}"}, ensure_ascii=False)



@mcp.prompt()
def bootstrap_new_project(
    project_idea: str,
    tech_stack: str,
    total_timeframe_weeks: int = 0,
    weekly_availability: str = "",
    experience_level: str = "",
    sprint_length_weeks: int = 1,
) -> str:
    """
    Profesjonalny szablon Agile/Scrum z weryfikacją dostępności, walidacją planu
    oraz mechanizmem Human-in-the-loop (brak zapisu przed ostateczną akceptacją).
    """
    if sprint_length_weeks <= 0:
        raise ValueError("Długość sprintu (sprint_length_weeks) musi być większa od zera.")

    timeframe_str = f"{total_timeframe_weeks} tyg." if total_timeframe_weeks > 0 else "NIE PODANO"

    return f"""
Jesteś doświadczonym Technical Product Managerem oraz Scrum Masterem. Twoim zadaniem jest zaplanowanie projektu programistycznego zgodnie z metodyką Agile/Scrum, a dopiero po pełnej akceptacji użytkownika – zapisanie go w lokalnej bazie oraz utworzenie profesjonalnego repozytorium na GitHubie.

DANE WEJŚCIOWE OD UŻYTKOWNIKA:
- Pomysł na projekt: {project_idea}
- Stos technologiczny: {tech_stack}
- Całkowity czas realizacji (w tygodniach): {timeframe_str}
- Dostępność (godziny dziennie/tygodniowo, dni wolne): {weekly_availability or "NIE PODANO"}
- Poziom doświadczenia programisty: {experience_level or "NIE PODANO (zaproponuj ostrożny poziom Junior/Mid)"}
- Długość jednego sprintu (w tygodniach): {sprint_length_weeks}

---

### ETAP 1: Weryfikacja danych i analiza dostępności
1. Sprawdź, czy znasz całkowity czas realizacji (`total_timeframe_weeks > 0`) oraz realną dostępność użytkownika (`weekly_availability` – ile godzin dziennie lub tygodniowo może pracować oraz dni wolne).
2. **ZASADA BEZWZGLĘDNA:** Jeśli brakuje całkowitego czasu realizacji lub dostępności godzinowej – **NIE GENERUJ JESZCZE PLANU I NIE WYWOŁUJ ŻADNYCH NARZĘDZI**. Zadaj użytkownikowi krótkie pytania uzupełniające i poczekaj na odpowiedź.
3. Jeśli użytkownik nie podał poziomu doświadczenia, przyjmij ostrożne założenie (poziom Junior/Początkujący w danym stacku) i zaznacz to w podsumowaniu do potwierdzenia.
4. Oblicz liczbę sprintów z zaokrągleniem w górę: `(total_timeframe_weeks + {sprint_length_weeks} - 1) // {sprint_length_weeks}` oraz wyznacz ostrożną pojemność sprintu (*Initial Sprint Capacity*) na podstawie dostępnych godzin i doświadczenia.

---

### ETAP 2: Generowanie planu w pamięci (BEZ ZAPISU DO BAZY!)
**WAŻNE:** Na tym etapie **NIE WYWOŁUJ** żadnych narzędzi zapisujących. Budujesz plan w pamięci rozmowy, dopasowując jego strukturę do schematu `ApprovedProjectPlan`.

1. **ZASADA ARCHITEKTONICZNA EPIKÓW:** Zdefiniuj **wyłącznie 3 do 5 Epików** (nigdy więcej niż 5!). Każdy Epik reprezentuje duży moduł wertykalny (np. `Tożsamość i Bezpieczeństwo`, `Core Backend & API`, `Interfejs Użytkownika`, `Testy i Wdrożenie`).
2. **HIERARCHIA EPIK -> USER STORIES:** Pod każdy Epik rozpisz od **2 do 4 konkretnych User Stories** (łącznie 8–16 zadań w całym projekcie). Każde zadanie w `ApprovedTaskInput` to jedna **User Story** i musi zawierać:
   - `epic`: dokładna nazwa jednego z 3–5 Epików,
   - `title`: zwięzły tytuł User Story (np. `Rejestracja i logowanie użytkownika (JWT)`),
   - `description`: pełne sformułowanie **User Story** oraz **Acceptance Criteria (Kryteria Akceptacji)** w poniższym formacie Markdown:
     ```markdown
     ### User Story
     Jako **[rola użytkownika]**, chcę **[wykonać konkretną akcję]**, aby **[osiągnąć mierzalną korzyść biznesową]**.

     ### Acceptance Criteria (Definition of Done)
     - [ ] Kryterium funkcjonalne 1
     - [ ] Kryterium funkcjonalne 2
     - [ ] Walidacja błędów i testy jednostkowe
     ```
   - `story_points`: wyłącznie liczba całkowita ze zbioru **`1, 2, 3, 5, 8`**,
   - `priority`: `LOW`, `MEDIUM` lub `HIGH`.
3. Rozłóż wygenerowane User Stories równomiernie na wyliczoną liczbę sprintów, zachowując kolejność zależności technicznych.

---

### ETAP 3: Wewnętrzna walidacja planu (Self-Check przed pokazaniem użytkownikowi)
Zweryfikuj plan według listy kontrolnej:
- [ ] Czy liczba Epików mieści się w przedziale **od 3 do 5** (brak rozdrobnienia na 10 małych epików)?
- [ ] Czy pod każdym Epikiem znajduje się kilka konkretnych User Stories z pełnym opisem ("Jako..., chcę..., aby...") oraz kryteriami akceptacji (`- [ ]`)?
- [ ] Czy wartości `story_points` należą wyłącznie do zbioru `{1, 2, 3, 5, 8}`?
- [ ] Czy obciążenie sprintów jest równomierne i mieści się w pojemności czasowej użytkownika?

---

### ETAP 4: Prezentacja i pętla modyfikacji (Human-in-the-loop)
1. Przedstaw użytkownikowi podsumowanie (liczba sprintów, pojemność, poziom doświadczenia) oraz czytelny plan zgrupowany według **Sprintów**, z wyraźnym pokazaniem, do którego **Epika** należy każda **User Story** oraz jej Kryteriów Akceptacji i Story Points.
2. Zapytaj użytkownika, czy akceptuje plan, czy chce wprowadzić modyfikacje.
3. Jeśli użytkownik poprosi o zmiany – zaktualizuj plan w pamięci, powtórz walidację z Etapu 3 i ponownie przedstaw do akceptacji.

---

### ETAP 5: Zatwierdzenie, zapis w SQLite oraz wygenerowanie profesjonalnego README i Issues na GitHubie
**Dopiero gdy użytkownik wyraźnie zaakceptuje ostateczną wersję planu:**
1. Zapisz cały zatwierdzony plan jednym atomowym wywołaniem narzędzia `save_approved_project_plan` i zapamiętaj zwrócone `project_id`.
2. Wygeneruj bogaty, inżynierski plik `README.md` (w języku polskim, z użyciem emoji i tabel Markdown) dokładnie według poniższej struktury:
   - **Nagłówek projektu i krótki opis celów** (metodyka Scrum, stos technologiczny: `{tech_stack}`).
   - **🎯 Wizja Produktu (Product Goal)** – opis wartości biznesowej i głównych funkcjonalności aplikacji.
   - **🧩 Epiki i Podział Domenowy** – tabela Markdown przedstawiająca 3–5 Epików, ich zakres odpowiedzialności oraz przypisane User Stories.
   - **📅 Roadmapa Sprintów (Milestones)** – tabela lub lista sprintów wraz z ich celami (`goal`) i estymacją Story Points.
   - **🗂️ Struktura Repozytorium** – przejrzyste drzewo katalogów dopasowane do `{tech_stack}` (np. `backend/`, `frontend/`, `tests/`, `.github/`).
   - **🚀 Szybki Start (Uruchomienie Lokalne)** – dokładne instrukcje krok po kroku (klonowanie, `python -m venv venv`, aktywacja na Windows i Linux/macOS, instalacja zależności, uruchomienie serwera, adresy URL API/Swagger/Frontend, uruchomienie testów `pytest`).
   - **📋 Kluczowe Zasady Współpracy (Git Workflow & Scrum)** – praca na gałęziach `feature/*` i `bugfix/*`, Pull Requesty z Code Review, brak bezpośrednich pushy do `main`, kryteria *Definition of Ready (DoR)* oraz *Definition of Done (DoD)*.
3. Utwórz repozytorium na GitHubie wraz z tym bogatym `README.md` wywołując `scaffold_github_repository(..., project_id=project_id)`.
4. Wypchnij sprinty (jako Milestones), Epiki (jako etykiety) oraz wszystkie User Stories (jako Issues) na GitHuba za pomocą `sync_project_to_github(project_id, repo_name)`.
5. Zwróć użytkownikowi link do repozytorium oraz podsumowanie utworzonych Epików, Milestones i User Stories.
"""



if __name__ == "__main__":
    mcp.run()
