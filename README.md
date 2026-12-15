# 🚀 AI Sprint & Project Scaffolder (Serwer MCP)

Inteligentny serwer zgodny ze standardem **Model Context Protocol (MCP)**, który łączy asystentów AI (takich jak Claude Desktop czy VS Code Copilot) z **GitHub REST API** oraz lokalnym planerem sprintów opartym na **SQLite**.

Na podstawie opisu pomysłu na projekt i wymagań funkcjonalnych, serwer pozwala agentowi AI automatycznie utworzyć nowe repozytorium na GitHubie, wygenerować dokumentację startową, podzielić pracę na sprinty (Milestones), oszacować *Story Points* oraz założyć gotowe zadania (*Issues*) wraz z kryteriami akceptacji (*Acceptance Criteria*).

---

## ✨ Główne funkcjonalności

* **Automatyczne tworzenie szkieletu projektu (Repo Scaffolding):** Zakłada publiczne lub prywatne repozytoria na GitHubie i inicjalizuje je dopasowanymi plikami `README.md` oraz `.gitignore`.
* **Planowanie sprintów wspierane przez AI:** Rozbija wymagania projektowe na ustrukturyzowane sprinty z estymacją w *Story Points*, zapisując stan lokalnie w bazie **SQLite**.
* **Synchronizacja z GitHubem (Milestones & Issues):** Zamienia zaplanowane sprinty w kamienie milowe (*Milestones*) na GitHubie oraz tworzy zadania (*Issues*) z etykietami i listami kontrolnymi w Markdownie.
* **Tryb bezpieczny bez tokena (Dry-Run Mode):** Działa od razu po uruchomieniu bez konieczności podawania klucza API w trybie lokalnego planowania sprintów oraz podglądu publicznych repozytoriów; pełne funkcje zapisu odblokowują się po dodaniu zmiennej `GITHUB_TOKEN`.
* **Odporność na limity zapytań (Rate-Limit Resilience):** Wbudowane opóźnienia między żądaniami oraz obsługa błędów HTTP (`403`/`429`), zapewniające stabilne masowe tworzenie zadań bez blokady ze strony API GitHuba.

---

## 🛠️ Technologie (Tech Stack)

* **Protokół:** Model Context Protocol (MCP)
* **Język programowania:** Python 3.11+ / TypeScript *(wybierz swój język i usuń drugi)*
* **Baza danych:** SQLite (lokalna relacyjna baza danych dla sprintów, zadań i estymacji)
* **Zewnętrzne API:** GitHub REST API v3
* **Walidacja danych:** Pydantic / Zod
* **Testy i DevOps:** Pytest / Jest, Docker, MCP Inspector

---

## 🏗️ Architektura

```text
┌─────────────────────┐      MCP (stdio)      ┌──────────────────────────────┐
│      Klient AI      │ ◄───────────────────► │      Serwer MCP (Python)     │
│ (Claude / VS Code)  │                       │  - Tools (Repo, Sprint, Task)│
└─────────────────────┘                       │  - Resources (Aktywny Sprint)│
                                              │  - Prompts (Scaffolder)      │
                                              └───────┬──────────────┬───────┘
                                                      │              │
                                      SQLite (Lokalna)│              │ HTTPS (REST)
                                                      ▼              ▼
                                              ┌──────────────┐ ┌─────────────┐
                                              │  planner.db  │ │ GitHub API  │
                                              └──────────────┘ └─────────────┘
