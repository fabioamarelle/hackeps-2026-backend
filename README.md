# HackEPS API starter

FastAPI starter for Auth0-backed login and signup with async PostgreSQL access. The API does not collect passwords: the client performs authentication and signup with Auth0 Universal Login, then sends the resulting access token to this API.

## Setup

1. Copy `.env.example` to `.env` and set the database URL, Auth0 domain, and API audience. Keep `.env` private; rotate any credentials that have been shared publicly.
2. Install dependencies with `pip install -r requirements.txt`.
3. Start the server with `python -m app.main` (uses `PORT`) or `uvicorn app.main:app --reload --port 5000`.
4. Open `/docs` for the interactive API documentation.

`DATABASE_URL` may be a standard PostgreSQL URL with `sslmode=require`; the application converts it to the SQLAlchemy `asyncpg` URL format. The existing database schema must be applied separately; this starter does not create or migrate tables automatically.

Configure an Auth0 API to use RS256 and set `AUTH0_AUDIENCE` to that API's identifier. When it is omitted, `APP_BASE_URL` is used as the expected token audience, so the Auth0 API identifier and the audience requested by the client must match that URL. `APP_BASE_URL` defaults to `http://localhost:5000`. The access token must contain `sub` and an email claim. If using a namespaced email claim, set `AUTH0_CLAIMS_NAMESPACE` to the namespace prefix. An optional namespaced `picture` claim is saved as `avatar_url`.

`AUTH0_CLIENT_SECRET` and `AUTH0_SECRET` are not used by this API: it validates Auth0 RS256 access tokens using the tenant's public JWKS and never uses a shared secret to verify tokens. Do not commit credentials or use an ID token in place of an API access token.

## Auth endpoints

Both endpoints require `Authorization: Bearer <Auth0 access token>`.

- `POST /auth/signup` creates the local `users` profile. The verified token supplies the Auth0 `sub` and email; the JSON body selects a role and provides the profile name:

  ```json
  {"role": "student", "full_name": "Ada Lovelace"}
  ```

- `POST /auth/login` finds and returns the existing profile for the token's Auth0 `sub`. It returns `404` until the local signup endpoint has created a profile.

The role is limited to `teacher` or `student`, matching the supplied `users` table. Duplicate Auth0 identities or emails return `409`. Access tokens are validated against the tenant's asynchronously fetched and cached JWKS, issuer, audience, expiry, and RS256 algorithm.

## Classes

Apply `migrations/001_class_admins.sql` once to the existing PostgreSQL database before using the class endpoints. It creates the `class_admins` table and makes every existing class creator an admin. The `classes` and `class_enrollments` tables must already exist as described by the database schema; the API does not run migrations automatically.

All class endpoints require an Auth0 bearer access token and a local profile. A profile's `role` is checked in the database.

- `POST /classes` — teachers create a class with `{"name":"Biology 101"}`. The response includes the generated eight-character `join_code`; the creator is automatically added as a class admin.
- `POST /classes/join` — students join with `{"join_code":"A1B2C3D4"}`. Codes are case-insensitive. Rejoining returns `409`.
- `POST /classes/{class_id}/admins` — a class admin can appoint another registered teacher with `{"email":"teacher@example.com"}`. Students, unknown users, and non-admin teachers cannot be appointed. 

Class creation returns `403` for non-teachers; joining returns `403` for non-students. An invalid class code or unknown class returns `404`.

`OPENAI_API_KEY` is optional. When configured, an `AsyncOpenAI` client is available at `app.state.openai_client` for future AI routes.

## Tests

Run the focused token-verification tests with `pytest`.
