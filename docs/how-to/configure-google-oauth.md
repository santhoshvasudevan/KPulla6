# Configure Google OAuth

## Google Cloud Console

Create an OAuth 2.0 **Web application** client.

| Setting | Local dev |
|---------|-----------|
| Authorized JavaScript origins | `http://localhost:5173`, `http://127.0.0.1:5173` |
| Authorized redirect URIs | `http://localhost:8000/accounts/google/login/callback/` |

Use **`localhost` consistently** for the callback — mixing `127.0.0.1` and `localhost` breaks token exchange.

## `.env`

```env
GOOGLE_CLIENT_ID=your-client-id.apps.googleusercontent.com
GOOGLE_CLIENT_SECRET=your-client-secret
GOOGLE_OAUTH_CALLBACK_URL=http://localhost:8000/accounts/google/login/callback/
DJANGO_SITE_DOMAIN=localhost:8000
DJANGO_SITE_NAME="Portfolio Insight Local"
FRONTEND_URL=http://localhost:5173
```

Run `make migrate` after changing site domain vars.

## Stable launch

`make stable` reads only `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and optional `GOOGLE_OAUTH_CALLBACK_URL` from the primary checkout `.env`. It does not copy that file into `../KPulla6-stable`, and it does not load Stable or frontend dotenv files. The approved callback is exactly `http://localhost:8000/accounts/google/login/callback/`. If the optional callback is omitted, Stable uses that default. A partial pair, placeholder value, or any other callback leaves Google sign-in disabled and does not change password sign-in.

The backend process receives those keys. The frontend, disk-migration probe, and launcher banner do not. Restart Stable after changing the primary `.env`. Existing Google Console redirect URIs must already include the localhost callback; this launch path does not change Console settings.

## Test

Login page → **Sign in with Google** → redirect back to `FRONTEND_URL/`.

Troubleshooting: [Google OAuth errors](../troubleshooting/google-oauth-errors.md)

Full spec: [auth.md](../auth.md)
