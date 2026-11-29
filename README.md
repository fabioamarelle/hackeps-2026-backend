# HackEPS API

FastAPI backend with local email/password registration and login, async PostgreSQL access, class management, tasks, AI tutoring, and class analytics. Passwords are stored as salted bcrypt hashes; successful signup and login return a short-lived bearer token for the other API routes.

## Setup

1. Configure `.env` in the project root with `DATABASE_URL` and a new random `JWT_SECRET_KEY` of at least 32 bytes. For example, generate one with `openssl rand -hex 32`. Add `CORS_ALLOWED_ORIGINS` as a JSON list of the frontend origins, such as `["http://localhost:5173"]`. Add `OPENAI_API_KEY` to enable AI-generated tutor questions, hints, and class recommendations; optionally set `OPENAI_MODEL` (defaults to `gpt-4o-mini`). Keep `.env` private.
2. Install dependencies with `pip install -r requirements.txt`.
3. Start the server with `python -m app.main` (uses `PORT`) or `uvicorn app.main:app --reload --port 5000`.
4. Open `/docs` for the interactive API documentation.

`DATABASE_URL` may be a standard PostgreSQL URL with `sslmode=require`; the application converts it to the SQLAlchemy `asyncpg` URL format. The existing database schema must be applied separately; this starter does not create or migrate tables automatically.

## Auth endpoints

Neither endpoint requires a token. Both accept passwords over HTTPS; the backend never stores them in plaintext.

- `POST /auth/signup` creates a local account:

  ```json
  {"email": "ada@example.com", "password": "a-long-password", "role": "student", "full_name": "Ada Lovelace"}
  ```

- `POST /auth/login` accepts `{"email":"ada@example.com","password":"a-long-password"}`.

Both return `{ "user": ..., "token": "..." }`. Send the token as `Authorization: Bearer <token>` on class and task requests. Tokens use HS256 and expire after `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` (default 1440 minutes / one day, maximum 1440). Set `JWT_SECRET_KEY` to a private, random secret; signup requires a password of 8–72 UTF-8 bytes. Email addresses are normalized to lowercase, and duplicate emails return `409`.

Apply `migrations/003_local_password_auth.sql` before running the new auth code. It adds `password_hash`, removes the obsolete identity-subject column, and adds a case-insensitive email uniqueness index. Existing profiles are preserved, but accounts created through the former provider have no local password and cannot log in until a secure password recovery/onboarding process is provided; this API does not yet include password reset or email verification. The role is still selected during signup (`teacher` or `student`), so production deployments should add a trusted teacher-approval policy.

## Classes

Apply `migrations/001_class_admins.sql` once to the existing PostgreSQL database before using the class endpoints. It creates the `class_admins` table and makes every existing class creator an admin. The `classes` and `class_enrollments` tables must already exist as described by the database schema; the API does not run migrations automatically.

All class endpoints require a valid local bearer token and a local profile. A profile's `role` is checked in the database.

- `POST /classes` — teachers create a class with `{"name":"Biology 101"}`. The response includes the generated eight-character `join_code`; the creator is automatically added as a class admin.
- `POST /classes/join` — students join with `{"join_code":"A1B2C3D4"}`. Codes are case-insensitive. Rejoining returns `409`.
- `POST /classes/{class_id}/admins` — a class admin can appoint another registered teacher with `{"email":"teacher@example.com"}`. Students, unknown users, and non-admin teachers cannot be appointed.

Class creation returns `403` for non-teachers; joining returns `403` for non-students. An invalid class code or unknown class returns `404`.

## Tasks and AI tutoring

The existing `tasks` and `student_ai_sessions` tables must be present. Apply `migrations/002_task_theory.sql` once before using task routes; it adds the theory text field without replacing existing task data. Apply `migrations/006_task_initial_nodes.sql` to persist each starter-graph node and its initial coordinates in `task_initial_nodes` while preserving the original graph JSON response.

- `POST /classes/{class_id}/tasks` — a class admin creates a task with title, description, theory, optional concept tag, starter/reference graph, test cases, and due date.
- `GET /classes/{class_id}/tasks` and `GET /classes/{class_id}/tasks/{task_id}` — class admins and enrolled students view task content, including configured `test_cases` for the frontend runner. Responses omit `reference_graph`; because expected outputs are sent to the browser, they are not secret or authoritative evaluation results.
- `POST /tasks/{task_id}/hints/question` — asks one contextual question about the task and the student's latest non-empty graph snapshot.
- `POST /tasks/{task_id}/hints/unlock` — accepts the student's answer and returns an AI-generated hint. The graph and optional client-supplied error context must match the pending question; refresh the question after changing either.
- `GET /tasks/{task_id}/tutor-session` — loads the student's persisted question/answer/hint history.

`OPENAI_API_KEY` is optional for the rest of the API, but required to generate tutor questions, hints, and eligible class recommendations. `OPENAI_MODEL` optionally selects the model and defaults to `gpt-4o-mini`. Tutor calls use short output limits, bounded recent dialogue, and a 30-second request timeout to limit unnecessary token use and waiting. Each question and unlocked hint is a separate model request. Graph snapshots and error context are currently prompt context only: this backend does not yet execute or validate graphs, so they are not authoritative results. The tutor is instructed to ask about the student's graph and avoid revealing answers; local checks reject obvious code/direct-answer patterns and malformed questions. These measures reduce risk but cannot guarantee that a generative model will never reveal a solution.

## Class analytics

`GET /classes/{class_id}/analytics` provides per-student and aggregate tutoring activity, persisted run/error counts, solve durations when recorded, and common error categories to class admins. `PUT /classes/{class_id}/tasks/{task_id}/students/{student_id}/grade` lets a class admin assign or update a manual grade from 0 to 10. Recommendations are generated only after configurable tutoring activity thresholds are reached; the AI receives anonymous aggregate counts and task concept tags, not student identities or grades. Apply `migrations/004_class_analytics_insights.sql` for class-wide snapshots and `migrations/005_student_analytics_grading.sql` for task start and grade fields. The backend still does not execute graphs or write run/error events: metrics remain unavailable until a trusted evaluator persists `task_events` and `solved_at`; browser error reports are not authoritative.

## Tests

Run the test suite with `pytest -q`.

## Local API latency check

Start the API locally, then use `scripts/benchmark_api.py` to make one warm-up request followed by up to 25 sequential, read-only `GET` requests. It reports mean, p50, p95, min/max latency, status codes, and average response size. It only targets `127.0.0.1`; it has no configurable host, concurrency, or write endpoint. The analytics option applies a period filter so the GET does not trigger OpenAI recommendation generation. This measures the local API, database, network stack, and response transfer together; it is a smoke benchmark, not a production load test.

For protected routes, set `BENCHMARK_BEARER_TOKEN` to a short-lived local test token. For example, in PowerShell:

```powershell
$env:BENCHMARK_BEARER_TOKEN = "short-lived-token"
python scripts/benchmark_api.py --endpoint class-analytics --class-id 11111111-2222-4333-8444-555555555555 --iterations 10
Remove-Item Env:BENCHMARK_BEARER_TOKEN
```

Available endpoints are `openapi`, `classes-managed`, `classes-enrolled`, `class-tasks`, `class-analytics`, and `tutor-session`. Class/task IDs are required for the corresponding endpoint.