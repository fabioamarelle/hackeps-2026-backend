# Frontend integration guide

This guide documents the current API contracts for the HackEPS frontend: local email/password authentication, class management, class tasks, AI tutoring, and class analytics. Accounts are created directly in this API; no external identity provider or Google sign-in is used.

## Configuration

Configure the frontend with these values:

- **API base URL:** the address where this FastAPI app is reachable, for example `http://localhost:5000` during local development.
- **Allowed browser origin:** add the exact frontend origin to backend `CORS_ALLOWED_ORIGINS` (JSON list), such as `["http://localhost:5173"]`.

`JWT_SECRET_KEY`, the database URL, and the OpenAI key are backend-only secrets. Never include them in frontend code. The frontend receives a signed bearer token from signup/login and sends it to protected API routes.

## Authentication and profile flow

1. For a new account, call `POST /auth/signup` with email, password, role, and full name. This creates a local API account; there is no Auth0, OAuth, or Google sign-in step.
2. For an existing account, call `POST /auth/login` with email and password.
3. Both endpoints return `{ "user": ..., "token": "..." }`. Keep the token in memory where practical and include it as `Authorization: Bearer <token>` on subsequent API requests. The token is a signed JWT and expires after 24 hours by default; the backend can configure a shorter lifetime with `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` (1–1440 minutes).
4. There is no refresh-token or server-side logout/revocation endpoint. On logout, discard the token in the frontend; after expiry, the user must log in again.

Passwords are hashed by the backend and must be at least 8 characters and no more than 72 UTF-8 bytes (bcrypt limit). The API normalizes emails to lowercase and rejects duplicate addresses. Password reset and email verification are not implemented yet. Role selection is currently provided by the client, so production deployments should add a trusted teacher-approval policy; do not treat a frontend-selected `teacher` role as proof of staff status.

## Endpoints

All paths below are relative to the API base URL. Only signup and login are public; every other endpoint requires `Authorization: Bearer <token>`. Protected routes require a local user profile.

### `POST /auth/signup`

Creates a local account and returns a signed token.

Request:

```http
POST /auth/signup
Content-Type: application/json
```

```json
{
  "email": "ada@example.com",
  "password": "a-long-password",
  "role": "student",
  "full_name": "Ada Lovelace"
}
```

`email` must be a valid email address, `password` must contain at least 8 characters and no more than 72 UTF-8 bytes, `role` must be `student` or `teacher`, and `full_name` must contain 1–150 non-whitespace characters. Email is normalized to lowercase.

Success: `201 Created`, with the response shown under [Auth response](#auth-response). Existing email: `409 Conflict`.

### `POST /auth/login`

Authenticates with the local email and password, then returns a new signed token.

```http
POST /auth/login
Content-Type: application/json
```

```json
{"email": "ada@example.com", "password": "a-long-password"}
```

Success: `200 OK`. Invalid credentials: `401` with a generic message.

### Auth response

Both successful endpoints return the same shape:

```json
{
  "user": {
    "id": "f47ac10b-58cc-4372-a567-0e02b2c3d479",
    "email": "ada@example.com",
    "full_name": "Ada Lovelace",
    "avatar_url": null,
    "role": "student",
    "created_at": "2026-01-15T12:30:00Z"
  },
  "token": "<signed-jwt>"
}
```

The JWT is signed with HS256 and contains the user's UUID as `sub`, plus `role`, `email`, issue time, and expiration. Authorization checks load the current user and role from PostgreSQL; do not rely on the role claim for permissions. `avatar_url`, `role`, and `created_at` may be `null` according to the response schema.

## Classes

Class endpoints authorize access using the user's local profile role and, where relevant, class membership or admin status. Successful write requests are committed to the configured PostgreSQL database.

### `POST /classes`

Creates a class. Only users with the `teacher` role can call this endpoint. The creating teacher is automatically a class admin.

Request:

```json
{
  "name": "Biology 101"
}
```

`name` is trimmed and must contain 1–150 characters. Success: `201 Created`.

```json
{
  "id": "f47ac10b-58cc-4372-a567-0e02b2c3d479",
  "teacher_id": "a47ac10b-58cc-4372-a567-0e02b2c3d480",
  "name": "Biology 101",
  "join_code": "A1B2C3D4",
  "created_at": "2026-01-15T12:30:00Z"
}
```

Show `join_code` to students so they can enroll. It is an eight-character alphanumeric code; users may enter it in either case.

### `POST /classes/join`

Enrolls the authenticated student in the class matching the code. Only users with the `student` role can call this endpoint.

Request:

```json
{
  "join_code": "a1b2c3d4"
}
```

The API trims and uppercases the code. Success: `201 Created`.

```json
{
  "class_id": "f47ac10b-58cc-4372-a567-0e02b2c3d479",
  "student_id": "b47ac10b-58cc-4372-a567-0e02b2c3d481",
  "joined_at": "2026-01-15T12:30:00Z"
}
```

The response contains IDs and the enrollment timestamp, not the class details. Use `GET /classes/enrolled` to refresh the student's class list after joining.

### `GET /classes/enrolled`

Lists classes for the authenticated student, newest enrollment first. Only users with the `student` role can call this endpoint. Success: `200 OK`.

```json
[
  {
    "id": "f47ac10b-58cc-4372-a567-0e02b2c3d479",
    "teacher_id": "a47ac10b-58cc-4372-a567-0e02b2c3d480",
    "name": "Biology 101",
    "created_at": "2026-01-15T12:30:00Z",
    "joined_at": "2026-01-16T09:00:00Z"
  }
]
```

### `GET /classes/managed`

Lists classes where the authenticated teacher is a class admin, including the creator's classes. Each class includes its enrolled students. Only teachers can call this endpoint. Success: `200 OK`.

```json
[
  {
    "id": "f47ac10b-58cc-4372-a567-0e02b2c3d479",
    "teacher_id": "a47ac10b-58cc-4372-a567-0e02b2c3d480",
    "name": "Biology 101",
    "join_code": "A1B2C3D4",
    "created_at": "2026-01-15T12:30:00Z",
    "participants": [
      {
        "id": "b47ac10b-58cc-4372-a567-0e02b2c3d481",
        "full_name": "Ada Lovelace",
        "email": "ada@example.com",
        "avatar_url": null,
        "joined_at": "2026-01-16T09:00:00Z"
      }
    ]
  }
]
```

An empty array means the user has not enrolled in any classes or does not administer any classes, respectively.

### `GET /classes/{class_id}`

Opens a class's basic details. A student must be enrolled; a teacher must be an admin of that class. Other users receive `403 Forbidden`, and an unknown class returns `404 Not Found`. Success: `200 OK`.

```json
{
  "id": "f47ac10b-58cc-4372-a567-0e02b2c3d479",
  "teacher_id": "a47ac10b-58cc-4372-a567-0e02b2c3d480",
  "name": "Biology 101",
  "created_at": "2026-01-15T12:30:00Z"
}
```

The detail endpoint returns class metadata only. Use the task endpoints below to retrieve assignments. Teachers can get the participant list from `GET /classes/managed`.

### `POST /classes/{class_id}/admins`

Appoints an existing registered teacher as an admin of the specified class. The caller must have the `teacher` role and already be an admin of that class (the creator is an admin automatically).

Request:

```json
{
  "email": "teacher@example.com"
}
```

The email is trimmed and matched case-insensitively. The target must already have a local profile with the `teacher` role. Success: `201 Created`.

```json
{
  "class_id": "f47ac10b-58cc-4372-a567-0e02b2c3d479",
  "teacher_id": "c47ac10b-58cc-4372-a567-0e02b2c3d482",
  "assigned_at": "2026-01-15T12:30:00Z"
}
```

The API currently has no endpoint to list class admins, remove admins, leave a class, or edit/delete a class.

## Tasks and AI tutoring

All task and tutoring routes require a bearer access token and a local user profile. Teachers must be admins of the specified class; students must be enrolled in it. Newly created tasks are visible to class members immediately. Apply `migrations/002_task_theory.sql` before using these routes; the existing `tasks` and `student_ai_sessions` tables must already exist.

### `POST /classes/{class_id}/tasks`

Creates a task in a class. Only a teacher who is an admin of that class can create one. A task is available to enrolled students as soon as the request succeeds (`201 Created`).

```json
{
  "title": "Count the items",
  "description": "Build a graph program that counts the items in a list.",
  "theory": "A loop processes items one at a time. A counter stores how many items have been processed.",
  "concept_tag": "loops",
  "starter_graph": {"nodes": [], "edges": []},
  "reference_graph": {"nodes": [], "edges": []},
  "test_cases": [{"input": {"items": [1, 2, 3]}, "expected_output": 3}],
  "due_date": "2026-12-01T23:59:00Z"
}
```

`title`, `description`, and `theory` are required. `concept_tag`, `starter_graph`, `reference_graph`, `test_cases`, and `due_date` are optional; the due date must be an ISO 8601 timestamp with a timezone. Graph data and test cases are limited in size. Task responses include `test_cases` for the frontend's current local runner, but omit `reference_graph`. Since students receive the expected outputs in `test_cases`, those values are inspectable in the browser and must not be treated as secret or as trusted evaluation; backend graph execution is not implemented.

When a task is created, each object in `starter_graph.nodes` is also stored as one row in `task_initial_nodes`, preserving its array order and complete JSON in `node_data`. String `id`/`type` values are copied to searchable columns; finite top-level numeric `x` and `y` values are saved as `position_x` and `position_y`. The API still returns the original `starter_graph` shape. This is persistence only: it does not define or execute the graph language.

### `GET /classes/{class_id}/tasks` and `GET /classes/{class_id}/tasks/{task_id}`

List all tasks in a class or retrieve one task. Both class admins and enrolled students can read task content. The list is ordered newest first; an empty class returns `[]`.

### AI question and hint flow

These endpoints require a student enrolled in the task's class and an `OPENAI_API_KEY` configured on the backend. The tutor session is persisted per student and task.

1. `POST /tasks/{task_id}/hints/question` asks one question about the task and the student's current work. `graph_snapshot` is required and must contain a non-empty `nodes` array; send the latest graph from the editor. `error_context` is optional (up to 3,000 characters), but it comes from the client and is not verified by this backend.

   ```json
   {
     "graph_snapshot": {"nodes": [{"id": "n1", "type": "repeat"}], "edges": []},
     "error_context": "The latest run did not produce the expected count."
   }
   ```

   Response: `{"question":"What changes after each item is processed?","hint_count":0}`. The question is stored together with the graph and feedback snapshot that produced it.

2. The student answers the pending question with `POST /tasks/{task_id}/hints/unlock`:

   ```json
   {
     "answer": "The counter should increase for each item.",
     "graph_snapshot": {"nodes": [{"id": "n1", "type": "repeat"}], "edges": []},
     "error_context": "The latest run did not produce the expected count."
   }
   ```

   Response: `{"hint":"Check where the counter is updated during each repetition.","hint_count":1}`.

3. After receiving the hint, the student can request another question. The graph and `error_context` submitted to unlock the hint must exactly match those used for its question; if either changed, the API returns `409 Conflict`, so request a fresh question using the current graph first. Requesting the same question twice without changing that context, or unlocking without a pending question, also returns `409 Conflict`.

`GET /tasks/{task_id}/tutor-session` reloads the student's saved `messages` and `hint_count`. Messages have `role` (`ai` or `student`), `type` (`question`, `answer`, or `hint`), `content`, and `timestamp`. There is no fixed pedagogical hint limit; every question and hint makes an OpenAI request and therefore adds latency and API cost.

The submitted graph and `error_context` currently provide context to the AI only. This backend does not yet execute or validate student graphs, so frontend-provided error text is not an authoritative evaluation result or teacher metric. The API requires a non-empty graph, anchors each pending question/hint to the same snapshot, instructs the model to guide rather than solve, and rejects obvious code or direct-answer patterns. These checks reduce risk but cannot guarantee that natural-language AI output will never reveal a solution; the API fails with `502` rather than returning a response that trips its safety checks.

## Class analytics and teacher recommendations

### `GET /classes/{class_id}/analytics`

Returns one row for every student currently enrolled in the class, including students with no tutor activity. The caller must be a teacher and a `ClassAdmin` for this class. The optional `task_id` must belong to the class; `start_at` and `end_at` must be ISO 8601 timestamps that include a timezone. The period is start-inclusive and end-exclusive; either boundary can be omitted.

```http
GET /classes/4b1b8268-4d10-4d61-9496-3e9b9f1f0c58/analytics
Authorization: Bearer <token>
```

The report contains class totals, per-task totals, and per-student totals with a per-task breakdown. Example (shortened):

```json
{
  "class_id": "4b1b8268-4d10-4d61-9496-3e9b9f1f0c58",
  "filters": {"task_id": null, "start_at": null, "end_at": null},
  "totals": {
    "enrolled_students": 2,
    "active_students": 1,
    "total_tasks": 1,
    "tasks_with_activity": 1,
    "students_with_any_activity": 1,
    "tasks_with_any_activity": 1,
    "tutor_sessions": 1,
    "question_count": 2,
    "answer_count": 1,
    "hint_count": 1,
    "execution_runs": 0,
    "execution_errors": 0,
    "common_errors": [],
    "average_time_to_solve_seconds": null
  },
  "tasks": [{
    "task_id": "4b1b8268-4d10-4d61-9496-3e9b9f1f0c59",
    "title": "Count the items",
    "concept_tag": "loops",
    "active_students": 1,
    "tutor_sessions": 1,
    "question_count": 2,
    "answer_count": 1,
    "hint_count": 1,
    "execution_runs": 0,
    "execution_errors": 0,
    "execution_metrics_available": false,
    "common_errors": [],
    "average_time_to_solve_seconds": null
  }],
  "students": [{
    "student_id": "4b1b8268-4d10-4d61-9496-3e9b9f1f0c60",
    "full_name": "Ada Lovelace",
    "tasks_with_tutor_activity": 1,
    "tutor_sessions": 1,
    "question_count": 2,
    "answer_count": 1,
    "hint_count": 1,
    "execution_runs": 0,
    "execution_errors": 0,
    "execution_metrics_available": false,
    "average_time_to_solve_seconds": null,
    "common_errors": [],
    "tasks": [{
      "task_id": "4b1b8268-4d10-4d61-9496-3e9b9f1f0c59",
      "title": "Count the items",
      "tutor_session_started": true,
      "question_count": 2,
      "answer_count": 1,
      "hint_count": 1,
      "execution_runs": 0,
      "execution_errors": 0,
      "execution_metrics_available": false,
      "errors": [],
      "time_to_solve_seconds": null,
      "teacher_grade": 8.5,
      "teacher_feedback": "Good reasoning",
      "graded_at": "2026-11-28T18:00:00Z"
    }]
  }],
  "insight": {
    "status": "available",
    "refresh_status": "generated",
    "objective_summary": "Students are using guided reflection while studying loops.",
    "detected_patterns": [
      {
        "kind": "participation",
        "pattern": "Students with recorded tutor activity",
        "affected_students": 1
      },
      {
        "kind": "tutor_activity",
        "pattern": "Tutor activity recorded for a class task",
        "task_label": "task_1",
        "concept_tag": "loops",
        "affected_students": 1,
        "question_count": 2,
        "answer_count": 1,
        "hint_count": 1
      },
      {
        "kind": "recommendation",
        "pattern": "Revisit how repetition supports a task goal."
      }
    ],
    "recommendations": ["Revisit how repetition supports a task goal."],
    "analyzed_events_count": 4,
    "created_at": "2026-11-28T18:00:00Z"
  },
  "execution_metrics_available": false,
  "duration_metrics_available": false,
  "unavailable_metrics": ["execution_runs", "execution_errors", "time_to_solve"]
}
```

Counter semantics:

- `enrolled_students` is the current enrollment count; all enrolled students are returned regardless of activity.
- `active_students` counts distinct enrolled students with a tutor session (all-time) or a timestamped tutor message in the requested period.
- `students_with_any_activity` and `tasks_with_any_activity` also include persisted run events and task start/completion timestamps; the existing `active_students` and `tasks_with_activity` fields remain tutor-activity counts.
- `tutor_sessions` counts distinct student/task tutor sessions, not individual messages. `tasks_with_activity` counts tasks with at least one such session.
- `question_count` counts persisted AI tutor messages with `type: "question"`; `answer_count` counts student messages with `type: "answer"`.
- `hint_count` uses `current_hint_level` for all-time reports. With a time filter, it counts persisted `type: "hint"` messages whose timestamps are within the requested period.
- The task and student `tutor_sessions` values are the same student/task-pair count for that task. A student's `tasks` array includes zero-valued entries for every task in the report.
- `execution_runs` counts persisted `RUN_SUCCESS` and `RUN_ERROR` rows in `task_events`; `execution_errors` counts `RUN_ERROR` rows. `common_errors` groups error rows by `error_category` and `error_node_id`. These values count database records only; the API does not validate their source or execute graphs.
- `execution_metrics_available` is false when the selected report has no run events; in that case, zero error counts mean "no telemetry available", not "the student made zero errors". When it is true, zero errors means no `RUN_ERROR` row was found in the selected period.
- `time_to_solve_seconds` is calculated from the first recorded task opening to `solved_at`, and is null if either timestamp is absent or invalid. Opening a task as a student records `started_at`; only a trusted evaluator should set `solved_at`. `average_time_to_solve_seconds` averages only tasks with both timestamps.
- `teacher_grade` is the current teacher-entered grade on a 0–10 scale (one decimal place); it is null until assigned. `teacher_feedback` and `graded_at` accompany it. Current grades are shown regardless of date filters.

`insight.status` is `available`, `insufficient_data`, `not_configured`, or `generation_failed`. `refresh_status` is `generated`, `cached`, `below_threshold`, `not_configured`, `generation_failed`, or `filtered`. If no note exists yet, `objective_summary` is `null`, `recommendations` and `detected_patterns` are empty, and `analyzed_events_count` is `0`. `analyzed_events_count` counts the question, answer, and hint messages used for the saved snapshot. A cached class-wide note may still be returned when filters are used; filtered requests do not trigger a new note.

AI analysis is attempted while loading an unfiltered class report after at least `ANALYTICS_MIN_EVENTS` tutor messages and `ANALYTICS_MIN_ACTIVE_STUDENTS` distinct active students have been recorded, and only after `ANALYTICS_MIN_NEW_EVENTS` additional messages since the previous snapshot. Defaults are 12 events, 3 active students, and 8 new events; the backend can override them in its environment. This is request-triggered, not a background job. OpenAI receives only aggregate counts and task concept tags, never student names, emails, IDs, or tutor transcripts. The AI supplies qualitative guidance; all counts are calculated by the backend, and recommendations do not create or publish tasks. If OpenAI is unavailable or generation fails, statistics still return and the latest saved note is retained when one exists.

The backend still has no graph interpreter or run-recording endpoint. Therefore, execution metrics and solve durations remain unavailable until a trusted backend evaluator writes `task_events` and sets `student_task_progress.solved_at`; do not submit browser-provided error details as authoritative data. Recommendation generation continues to use tutor aggregates only and never assigns grades.

### Teacher-assigned task grade

`PUT /classes/{class_id}/tasks/{task_id}/students/{student_id}/grade` lets a class administrator set or update a student's grade. The task must belong to the class and the student must be enrolled. The grade is manual, between 0 and 10 inclusive, with at most one decimal place; feedback is optional.

```http
PUT /classes/4b1b8268-4d10-4d61-9496-3e9b9f1f0c58/tasks/4b1b8268-4d10-4d61-9496-3e9b9f1f0c59/students/4b1b8268-4d10-4d61-9496-3e9b9f1f0c60/grade
Authorization: Bearer <teacher-token>
Content-Type: application/json

{"grade": 8.5, "feedback": "Good reasoning"}
```

The response contains `class_id`, `task_id`, `student_id`, `grade`, `feedback`, `graded_by`, and `graded_at`. A `403` means the caller is not a class administrator; `404` means the class, task, or enrollment does not exist; `422` means the grade or feedback is invalid.

Errors: `401` for a missing/invalid token, `403` if the caller is not a class admin, `404` if the class or selected task is not found, and `422` for a timezone-less or invalid period. An AI failure is reported in `insight.refresh_status`, not as an HTTP error.

## Example using `fetch`

Replace the API URL with the configured base URL. Keep the token returned by login/signup and attach it only to protected requests.

```javascript
const apiBaseUrl = "http://localhost:5000";

async function signup(email, password, role, fullName) {
  const response = await fetch(`${apiBaseUrl}/auth/signup`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password, role, full_name: fullName }),
  });

  const result = await response.json();
  if (!response.ok) {
    throw new Error(result.detail ?? `Request failed (${response.status})`);
  }
  return result;
}

async function login(email, password) {
  const response = await fetch(`${apiBaseUrl}/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });

  const result = await response.json();
  if (!response.ok) {
    throw new Error(result.detail ?? `Request failed (${response.status})`);
  }
  return result;
}

async function createClass(token, name) {
  return apiRequest("/classes", token, {
    method: "POST",
    body: JSON.stringify({ name }),
  });
}

async function joinClass(token, joinCode) {
  return apiRequest("/classes/join", token, {
    method: "POST",
    body: JSON.stringify({ join_code: joinCode }),
  });
}

async function getEnrolledClasses(token) {
  return apiRequest("/classes/enrolled", token);
}

async function getManagedClasses(token) {
  return apiRequest("/classes/managed", token);
}

async function openClass(token, classId) {
  return apiRequest(`/classes/${classId}`, token);
}

async function getClassTasks(token, classId) {
  return apiRequest(`/classes/${classId}/tasks`, token);
}

async function createClassTask(token, classId, task) {
  return apiRequest(`/classes/${classId}/tasks`, token, {
    method: "POST",
    body: JSON.stringify(task),
  });
}

async function getClassAnalytics(token, classId, filters = {}) {
  const query = new URLSearchParams();
  if (filters.taskId) query.set("task_id", filters.taskId);
  if (filters.startAt) query.set("start_at", new Date(filters.startAt).toISOString());
  if (filters.endAt) query.set("end_at", new Date(filters.endAt).toISOString());
  const suffix = query.toString() ? `?${query.toString()}` : "";
  return apiRequest(`/classes/${classId}/analytics${suffix}`, token);
}

async function requestHintQuestion(token, taskId, graphSnapshot) {
  return apiRequest(`/tasks/${taskId}/hints/question`, token, {
    method: "POST",
    body: JSON.stringify({ graph_snapshot: graphSnapshot }),
  });
}

async function unlockHint(token, taskId, answer, graphSnapshot) {
  return apiRequest(`/tasks/${taskId}/hints/unlock`, token, {
    method: "POST",
    body: JSON.stringify({ answer, graph_snapshot: graphSnapshot }),
  });
}

async function getTutorSession(token, taskId) {
  return apiRequest(`/tasks/${taskId}/tutor-session`, token);
}

async function addClassAdmin(token, classId, email) {
  return apiRequest(`/classes/${classId}/admins`, token, {
    method: "POST",
    body: JSON.stringify({ email }),
  });
}

async function apiRequest(path, token, options = {}) {
  const response = await fetch(`${apiBaseUrl}${path}`, {
    ...options,
    headers: {
      Authorization: `Bearer ${token}`,
      ...(options.body ? { "Content-Type": "application/json" } : {}),
      ...options.headers,
    },
  });

  const result = await response.json();
  if (!response.ok) {
    throw new Error(result.detail ?? `Request failed (${response.status})`);
  }
  return result;
}
```

## Error handling

Most API errors use a JSON object with a `detail` field. Handle status codes rather than relying only on the message text.

| Status | Meaning | Suggested frontend behavior |
| --- | --- | --- |
| `401` | Incorrect email/password or missing, invalid, or expired bearer token | Show a generic login error for credentials; otherwise ask the user to log in again. |
| `404` | Requested profile, class, or task was not found | Show a not-found message and refresh the relevant view if appropriate. |
| `409` | Email already registered, membership already exists, or hint-flow conflict | Ask the user to log in for an existing account, or refresh the current flow. |
| `422` | Invalid signup/login fields or malformed request | Show field-level validation feedback. |
| `503` | AI tutoring is not configured, or a class code could not be generated | Show a temporary service error and allow retry. |

For class endpoints, also handle these responses:

| Status | Meaning | Suggested frontend behavior |
| --- | --- | --- |
| `403` | The profile has the wrong role, or the caller is not an admin of this class | Show an authorization message; do not assume hiding a button replaces server authorization. |
| `404` | Invalid join code, missing class, missing profile, or no registered teacher with the supplied email | Show a contextual not-found message and allow correction. |
| `409` | Student is already enrolled, teacher is already an admin, or a create operation conflicted | Refresh the relevant UI state or explain that the membership already exists. |
| `422` | Invalid class name, join code, email, or request body | Show field-level validation feedback. |

For task and tutoring endpoints, also handle these responses:

| Status | Meaning | Suggested frontend behavior |
| --- | --- | --- |
| `403` | Caller is not a class admin/enrolled student, or has the wrong role | Hide unavailable actions, but still handle the server authorization error. |
| `404` | Class, task, or local user profile was not found | Show a not-found message and refresh the class/task view if appropriate. |
| `409` | The student must answer the pending question before continuing the hint flow | Keep the current question visible and submit its answer. |
| `422` | Invalid task fields, timezone, graph size, or tutoring request | Display field-level validation feedback. |
| `502` | The AI provider failed or returned an unusable response | Keep the conversation state and let the student retry. |
| `503` | AI tutoring is not configured on the backend | Show that tutoring is temporarily unavailable; task viewing still works. |

For `GET /classes/{class_id}/analytics`, a recommendation-generation issue does not fail the request; check `insight.status` and `insight.refresh_status`. A `403` means the teacher is not an admin of that class, `404` means the class/task filter does not exist, and `422` means the period is invalid or missing a timezone. The grade route has the same authorization rule and may return `404` for a non-enrolled student or `422` for a grade outside 0–10.

FastAPI may return a structured `detail` array for request-validation errors (`422`), rather than a string.

## Local development and API docs

The default API base URL is `http://localhost:5000`. The interactive API reference is available at `http://localhost:5000/docs` when the backend is running.

The backend enables CORS for the origins in `CORS_ALLOWED_ORIGINS` (default: `http://localhost:3000` and `http://localhost:5173`). Configure the exact frontend origin in the backend environment; do not use a wildcard in production.

The database schema must already be applied to PostgreSQL; the API does not create or migrate tables automatically. The `users`, `classes`, `class_enrollments`, `tasks`, `student_ai_sessions`, `student_task_progress`, `task_events`, and `class_ai_insights` tables must exist. Apply `migrations/001_class_admins.sql` for class administration, `migrations/002_task_theory.sql` before using task endpoints, `migrations/003_local_password_auth.sql` before starting the local-auth version, `migrations/004_class_analytics_insights.sql` to allow class-wide snapshots, `migrations/005_student_analytics_grading.sql` to add first-open and teacher-grade fields, and `migrations/006_task_initial_nodes.sql` to create and backfill `task_initial_nodes`. The API stores `task_id = null` for a class-wide insight. Apply migrations manually before deploying the updated API.