# Deployment configuration

## Multi-provider AI gateway

The backend supports Google Gemini, Groq, Cerebras, and OpenRouter through
their official APIs. It also supports saved HTTPS OpenAI-compatible connectors,
including OmniRoute. All provider calls and keys remain server-side. The
Connectors view stores dashboard-entered keys using the existing encrypted
connector storage. For durable configuration on Render, add official provider
keys as backend Environment Variables; do not use `VITE_` variables or put keys
in frontend settings.

Set one or more of these in Render → your web service → Environment:

| Variable | Provider |
| --- | --- |
| `GEMINI_API_KEY` | Google Gemini |
| `GROQ_API_KEY` | Groq |
| `CEREBRAS_API_KEY` | Cerebras |
| `OPENROUTER_API_KEY` | OpenRouter |

After redeploying, open **Connectors → Multi-provider AI Gateway**:

1. Enable the provider(s) you configured.
2. Click **Load current models**. Model names are discovered using that API key; OpenRouter is filtered to models with zero input/output prices.
3. Choose a text model. Choose a vision model for any provider that should handle image analysis. If a provider does not publish modality information, confirm that model's image support with the provider before selecting it.
4. Set priority `1` for the preferred provider and higher values for fallbacks. Save settings, then click **Test provider**.
5. Requests use the selected model for each provider in priority order. A fallback is attempted only for throttling/quota, temporary server errors, or timeouts. Authentication and request/model errors are surfaced without retrying that provider or silently changing its model.

To use OmniRoute (or another OpenAI-compatible gateway), add it in **Connectors**
as **Custom OpenAI-Compatible API**, provide its HTTPS `/v1` base URL and API
key, then save and test the connection. It appears in **Multi-provider AI
Gateway**; load its current model catalog, choose a model, and save its
priority. The connector key is stored using the existing encrypted connector
storage. OmniRoute may route to paid models; check the selected model's costs
and limits with the relevant provider.

Provider keys set in Render take precedence over keys saved in the dashboard.
The API never returns key values. Dashboard key storage uses the existing
encrypted connector persistence; if Supabase persistence is configured, keep
`CONNECTOR_ENCRYPTION_KEY` stable across deploys. Otherwise, Render's
ephemeral filesystem may lose dashboard-stored values between deploys, so use
Render Environment Variables for durable secrets.

Optional request controls:

- `AI_PROVIDER_REQUEST_TIMEOUT_SECONDS` (default `45`)
- `AI_PROVIDER_COOLDOWN_SECONDS` (default `60`)
- `AI_AUTH_ERROR_COOLDOWN_SECONDS` (default `900`)
- `AI_CEREBRAS_MAX_COMPLETION_TOKENS` (default `4096`; caps output length to avoid Cerebras reserving its much larger default output budget)

These are request/cooldown controls, not provider quota settings. The gateway
reads current models and follows provider rate-limit `Retry-After` values
where supplied. It does not invent provider quota limits.

### Free-tier notes and official references

Free access, models, and account limits change; none of these APIs is
unlimited. Use keys from the provider's free tier and avoid attaching paid
billing if you do not want billable usage. The gateway does not claim that a
key is free or inspect account billing eligibility. Gemini's catalog API does
not expose per-model free-tier pricing, and Groq/Cerebras account availability
and limits are controlled by those providers. Cerebras free-trial eligibility
may require a verified payment method; do not add one if that is unacceptable.
OpenRouter's model dropdown is restricted to catalog entries whose IDs are
marked `:free` and whose current catalog input/output prices are both zero;
availability and limits can still vary by account.

- [Gemini API pricing and free-tier terms](https://ai.google.dev/gemini-api/docs/pricing)
- [Gemini model discovery](https://ai.google.dev/api/models)
- [Groq rate limits](https://console.groq.com/docs/rate-limits)
- [Groq model catalog](https://console.groq.com/docs/models)
- [Cerebras rate limits](https://inference-docs.cerebras.ai/support/rate-limits)
- [Cerebras chat completions](https://inference-docs.cerebras.ai/api-reference/chat-completions)
- [OpenRouter model catalog and pricing fields](https://openrouter.ai/docs/api-reference/models/list-all-models-and-their-properties)
- [OpenRouter free models](https://openrouter.ai/models?free=true)

Usage history records request counts, provider/model, response token metadata
when returned, and cost estimates only when the live model catalog supplies
pricing (currently OpenRouter). Other providers' estimated costs are shown as
unavailable rather than guessed. Local application usage is tracked in the
studio database; on Render's ephemeral filesystem, this history can reset on
restart or redeploy. It is not a substitute for provider billing dashboards.

## Google Drive video library

The gameplay library uses the existing YouTube Google OAuth client and
requests the narrow `https://www.googleapis.com/auth/drive.file` scope. In
Google Cloud Console, open Google Auth Platform → Data Access and add that
scope; keep the current authorized redirect URI and consent-screen audience.
No new OAuth client is needed. If the OAuth app is in Testing, ensure your
Google account is listed as a test user. In the deployed app, open Connectors
→ YouTube, click **Connect / Reconnect Google (YouTube + Drive Library)**,
and approve the added Drive permission. Existing Google tokens do not gain
new scopes until consent is granted again.

Gameplay uploads use resumable browser-to-Drive transfers in 16 MiB chunks.
Videos are stored in the `Lapemint_Background_Library` Drive folder. The app
downloads a temporary cache copy only when FFmpeg needs the selected file.
Google Drive OAuth credentials remain on the backend.

The videos themselves survive Render redeploys because they live in Drive.
Google refresh-token persistence still depends on the existing Supabase
connector-storage configuration; without it, you may need to reconnect Google
after a Render filesystem reset. Older gameplay clips uploaded to Render's
local filesystem are not migrated automatically; upload those clips to Drive
once from the library page.
