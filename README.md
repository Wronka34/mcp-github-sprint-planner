# 🚀 AI Sprint & GitHub Project Scaffolder (Serwer MCP)

Inteligentny serwer zgodny ze standardem **Model Context Protocol (MCP)**, który łączy asystentów AI (np. GitHub Copilot w VS Code, Claude Desktop) z **GitHub REST API** oraz lokalnym planerem sprintów opartym na **SQLite**.

Na podstawie opisu pomysłu na projekt i wymagań funkcjonalnych serwer pozwala agentowi AI przejść cały cykl życia projektu: od zaplanowania sprintów i estymacji Story Points, przez automatyczne założenie repozytorium (szablony, CI/CD, kalendarz Scrum), aż po pracę na gałęziach, bezpieczne otwieranie Pull Requestów, synchronizację Velocity i generowanie raportów ze sprintu.

---

## ✨ Główne funkcjonalności

* **Automatyczne tworzenie szkieletu projektu (Repo Scaffolding):** Idempotentnie zakłada publiczne lub prywatne repozytoria na GitHubie (nie przerywa pracy, gdy repozytorium już istnieje) i inicjalizuje je plikami `README.md`, szablonami formularzy `.github/ISSUE_TEMPLATE/*.yml`, szablonem `.github/pull_request_template.md` (z checklistą *Definition of Done*) oraz workflow CI/CD (`.github/workflows/ci.yml`).
* **Planowanie sprintów wspierane przez AI (SQLite):** Rozbija wymagania projektowe na ustrukturyzowane sprinty i epiki z estymacją w Story Points oraz priorytetami, zapisując cały zatwierdzony plan atomowo w lokalnej bazie SQLite.
* **Pełna synchronizacja z GitHubem (Epics, Milestones & Issues):**
  * Tworzy kamienie milowe (**Milestones**), etykiety oraz nadrzędne zgłoszenia `[EPIC]` z klikalnymi listami kontrolnymi.
  * Zakłada zadania w podziale na typy: `USER_STORY`, `TASK`, `BUG`, `SPIKE` i `RISK`.
  * Zapewnia pełną idempotencję — rozpoznaje już utworzone zgłoszenia po ukrytym znaczniku `<!-- mcp-task-id: ... -->` i nie tworzy duplikatów.
* **Dwukierunkowa synchronizacja statusów i Velocity:** Pobiera stan zgłoszeń z GitHuba (`open`/`closed`), automatycznie aktualizuje statusy w lokalnej bazie SQLite (zamknięte $\rightarrow$ `DONE`) i wylicza **Velocity** (procent ukończonych Story Points) dla każdego sprintu.
* **Harmonogram ceremonii Scrum (`.ics`):** Generuje plik iCalendar (`docs/scrum_calendar.ics`) ze spotkaniami *Sprint Planning*, *Sprint Review* i *Sprint Retrospective* — gotowy do importu w Google Calendar / Outlook — i automatycznie wypycha go do repozytorium.
* **Raporty podsumowujące Sprint:** Generuje dokumenty Markdown (`docs/sprints/<sprint>-summary.md`) z metrykami Velocity, listą ukończonych zadań, listą *carry-over* oraz miejscem na notatki do Retrospektywy.
* **Bezpieczna praca na kodzie i Pull Requesty (Human-in-the-Loop):**
  * Tworzy nowe gałęzie robocze (`feature/...`) i commituje na nie pliki bezpośrednio przez GitHub API.
  * Proponuje i otwiera **Pull Requesty** powiązane z Issues (`Closes #<numer>`) — **wyłącznie po wcześniejszym zatwierdzeniu przez użytkownika**.
  * Serwer celowo **nie posiada narzędzia do mergowania** — Code Review i scalenie zmian do gałęzi głównej (`main`) zawsze należą do człowieka.
* **Tryb bezpieczny bez tokena (Dry-Run Mode):** Działa od razu po uruchomieniu bez klucza API w trybie lokalnego planowania sprintów oraz podglądu publicznych repozytoriów; pełne funkcje zapisu na GitHubie odblokowują się po dodaniu zmiennej `GITHUB_TOKEN`.
* **Odporność na limity zapytań (Rate-Limit Resilience):** Wbudowane opóźnienia między żądaniami, paginacja oraz obsługa błędów HTTP (`403` / `429` wraz z nagłówkiem `Retry-After`) zapewniają stabilną synchronizację nawet przy większej liczbie zgłoszeń.

---

## 🛠️ Narzędzia MCP (Tools)

| Narzędzie | Opis |
| :--- | :--- |
| `save_approved_project_plan` | Atomowo zapisuje zatwierdzony plan projektu (projekt, sprinty, zadania) w SQLite. |
| `scaffold_github_repository` | Tworzy/aktualizuje repozytorium i wrzuca `README.md`, szablony Issue/PR oraz `ci.yml`. |
| `sync_project_to_github` | Tworzy etykiety, Milestones, nadrzędne Epiki i podpięte zgłoszenia (idempotentnie). |
| `export_sprint_calendar` | Generuje `docs/scrum_calendar.ics` i opcjonalnie wypycha go na GitHuba. |
| `pull_status_from_github` | Synchronizuje statusy Issues z GitHuba do SQLite i oblicza Velocity sprintów. |
| `generate_sprint_report` | Tworzy raport `docs/sprints/<sprint>-summary.md` z podsumowaniem sprintu. |
| `create_github_branch` | Tworzy nową gałąź roboczą na podstawie `main` (lub innej wskazanej gałęzi). |
| `push_repo_file` | Tworzy lub aktualizuje pojedynczy plik w repozytorium (również na wybranej gałęzi). |
| `create_pull_request` | Otwiera Pull Request po wcześniejszej akceptacji propozycji przez użytkownika. |

---

## 🧰 Technologie (Tech Stack)

* **Protokół:** Model Context Protocol (MCP / FastMCP)
* **Język programowania:** Python 3.11+
* **Baza danych:** SQLite
* **Klient HTTP / Zewnętrzne API:** `httpx` (async), GitHub REST API v3
* **Walidacja danych:** Pydantic
* **Testy i CI/CD:** Pytest, GitHub Actions

---

## 🏗️ Architektura

```text
┌─────────────────────┐      MCP (stdio)      ┌──────────────────────────────────────┐
│      Klient AI      │ ◄───────────────────► │          Serwer MCP (Python)         │
│ (VS Code / Claude)  │                       │  - Tools (Repo, Sprint, PR, Reports) │
└─────────────────────┘                       │  - Resources (Aktywny Sprint)        │
                                              │  - Prompts (bootstrap_new_project)   │
                                              └──────────┬───────────────┬───────────┘
                                                         │               │
                                         SQLite (Lokalna)│               │ HTTPS (REST)
                                                         ▼               ▼
                                                 ┌──────────────┐ ┌──────────────┐
                                                 │  planner.db  │ │  GitHub API  │
                                                 └──────────────┘ └──────────────┘
