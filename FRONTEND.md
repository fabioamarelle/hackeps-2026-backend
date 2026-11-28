# Frontend integration guide

This guide documents the current API contracts for building the HackEPS frontend: Auth0 authentication, local user profiles, class creation, joining a class, and appointing class admins. The API does not collect passwords or create Auth0 accounts; authentication and account creation happen through Auth0.

## Configuration

Configure the frontend with these public values:

- **API base URL:** the address where this FastAPI app is reachable, for example `http://localhost:5000` during local development.
- **Auth0 domain:** your Auth0 tenant domain.
- **Auth0 client ID:** the public client ID for your frontend application.
- **Auth0 API audience:** the API identifier configured in Auth0. Request an access token for this audience; it must match the backend's `AUTH0_AUDIENCE`. If the backend audience is not explicitly configured, it expects `APP_BASE_URL` (default: `http://localhost:5000`).

The Auth0 client secret, database URL, and other backend secrets must never be included in frontend code. The frontend needs an **access token** for the configured API audience, not an ID token.

## Authentication and profile flow

1. Use the Auth0 SDK / Universal Login to sign the user in or let them create an Auth0 account. Request an access token for the API audience.
2. For a first-time user, send the access token to `POST /auth/signup` with the selected role and display name. The API verifies the token and creates a local profile. The role is currently supplied by the client; do not treat frontend role selection as a security boundary. Production teacher approval/role assignment needs a trusted backend policy.
3. For an existing user, send the access token to `POST /auth/login` to retrieve their local profile.
4. Include the current access token as a bearer token on every API request. Refresh or re-acquire it through the Auth0 SDK when necessary.

Auth0 signup and API signup are separate: the API's signup route only creates the profile row associated with an already-authenticated Auth0 identity. There is no password-based login route.

## Endpoints

All paths below are relative to the API base URL. Every endpoint requires `Authorization: Bearer <access-token>` unless otherwise noted; use an Auth0 **access token** for the configured API audience, not an ID token. The API also requires a local profile for class operations.

### `POST /auth/signup`

Creates a local profile. The verified token must contain `sub` and an `email` claim (or the configured namespaced email claim).

Request:

```http
POST /auth/signup
Authorization: Bearer <access-token>
Content-Type: application/json
```

```json
{
  "role": "student",
  "full_name": "Ada Lovelace"
}
```

`role` must be `student` or `teacher`. `full_name` must contain 1–150 non-whitespace characters.

Success: `201 Created`, with a profile response (see [Profile response](#profile-response)).

### `POST /auth/login`

Looks up the local profile using the authenticated token's Auth0 `sub`. It takes no request body.

```http
POST /auth/login
Authorization: Bearer <access-token>
```

Success: `200 OK`, with a profile response. If the Auth0 user has not created a local profile, the endpoint responds `404`; the frontend should direct them through profile signup.

### Profile response

Both successful endpoints return:

```json
{
  "id": "f47ac10b-58cc-4372-a567-0e02b2c3d479",
  "email": "ada@example.com",
  "full_name": "Ada Lovelace",
  "avatar_url": null,
  "role": "student",
  "created_at": "2026-01-15T12:30:00Z"
}
```

`avatar_url`, `role`, and `created_at` may be `null` according to the response schema. Signup takes the email and Auth0 subject from the verified token; they are not accepted from the request body.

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

The detail endpoint currently returns class metadata only; assignment/task content is not implemented yet. Teachers can get the participant list from `GET /classes/managed`.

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

## Example using `fetch`

Pass the access token returned by the Auth0 SDK. Replace the API URL with the configured base URL.

```javascript
const apiBaseUrl = "http://localhost:5000";

async function createProfile(accessToken, role, fullName) {
  const response = await fetch(`${apiBaseUrl}/auth/signup`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${accessToken}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ role, full_name: fullName }),
  });

  const result = await response.json();
  if (!response.ok) {
    throw new Error(result.detail ?? `Request failed (${response.status})`);
  }
  return result;
}

async function getProfile(accessToken) {
  const response = await fetch(`${apiBaseUrl}/auth/login`, {
    method: "POST",
    headers: { Authorization: `Bearer ${accessToken}` },
  });

  const result = await response.json();
  if (!response.ok) {
    throw new Error(result.detail ?? `Request failed (${response.status})`);
  }
  return result;
}

async function createClass(accessToken, name) {
  return apiRequest("/classes", accessToken, {
    method: "POST",
    body: JSON.stringify({ name }),
  });
}

async function joinClass(accessToken, joinCode) {
  return apiRequest("/classes/join", accessToken, {
    method: "POST",
    body: JSON.stringify({ join_code: joinCode }),
  });
}

async function getEnrolledClasses(accessToken) {
  return apiRequest("/classes/enrolled", accessToken);
}

async function getManagedClasses(accessToken) {
  return apiRequest("/classes/managed", accessToken);
}

async function openClass(accessToken, classId) {
  return apiRequest(`/classes/${classId}`, accessToken);
}

async function addClassAdmin(accessToken, classId, email) {
  return apiRequest(`/classes/${classId}/admins`, accessToken, {
    method: "POST",
    body: JSON.stringify({ email }),
  });
}

async function apiRequest(path, accessToken, options = {}) {
  const response = await fetch(`${apiBaseUrl}${path}`, {
    ...options,
    headers: {
      Authorization: `Bearer ${accessToken}`,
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
| `401` | Missing or invalid access token | Re-authenticate or acquire a fresh Auth0 access token. |
| `404` | No local profile exists for login | Send the user through the profile signup flow. |
| `409` | An account with this Auth0 identity or email already exists | Treat signup as already completed; attempt login or show an account conflict. |
| `422` | Invalid request fields, or the token has no required email claim | Validate the form; if the email claim is missing, check the Auth0 token configuration. |
| `503` | The API could not retrieve Auth0 signing keys, or could not generate a unique class code | Show a temporary service error and allow retry. |

For class endpoints, also handle these responses:

| Status | Meaning | Suggested frontend behavior |
| --- | --- | --- |
| `403` | The profile has the wrong role, or the caller is not an admin of this class | Show an authorization message; do not assume hiding a button replaces server authorization. |
| `404` | Invalid join code, missing class, missing profile, or no registered teacher with the supplied email | Show a contextual not-found message and allow correction. |
| `409` | Student is already enrolled, teacher is already an admin, or a create operation conflicted | Refresh the relevant UI state or explain that the membership already exists. |
| `422` | Invalid class name, join code, email, or request body | Show field-level validation feedback. |

FastAPI may return a structured `detail` array for request-validation errors (`422`), rather than a string.

## Local development and API docs

The default API base URL is `http://localhost:5000`. The interactive API reference is available at `http://localhost:5000/docs` when the backend is running.

The backend currently does not configure CORS middleware. If the frontend runs on a different origin, use a development proxy or configure the backend to allow the frontend origin before making browser requests directly.

The database schema must already be applied to PostgreSQL; the API does not create or migrate tables automatically. The `users`, `classes`, and `class_enrollments` tables must exist, and `migrations/001_class_admins.sql` must be applied before using the class endpoints. The migration creates `class_admins` and registers existing class creators as admins.