# Persistent connector storage

Render Free discards local files when a service restarts, spins down, or deploys.
This optional Supabase integration stores connector settings and encrypted
credentials outside the Render filesystem. Other studio data remains in the
local SQLite file.

## Setup

1. Create a Supabase project on its Free plan.
2. In the Supabase SQL Editor, run [`connectors.sql`](./connectors.sql).
3. In the project settings, copy the Project URL and create a server-side Secret
   API key. Keep the key private.
4. Generate a Fernet key locally:

   ```powershell
   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```

5. Add these environment variables to the Render web service:
   - `SUPABASE_URL`: the Project URL
   - `SUPABASE_SECRET_KEY`: the server-side Secret API key
   - `CONNECTOR_ENCRYPTION_KEY`: the generated Fernet key
6. Save the variables and redeploy. If the Supabase table is empty, the service
   imports the connectors currently present in its local database. Reconnect any
   providers whose credentials had already disappeared from Render.

Do not put these values in source control or send them in chat. Changing
`CONNECTOR_ENCRYPTION_KEY` later makes the stored connector secrets unreadable.

Supabase Free projects can be paused after inactivity and have no free-plan
database backups. A paused project may need to be restored in the Supabase
dashboard. This provides persistence across Render restarts, but is not a
guarantee of uninterrupted availability or permanent backups.
