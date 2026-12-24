# Putting Artilery online for free

Three accounts, none of which needs a credit card. The app is one free Render
service, a free Neon database and a free Vercel site.

Keys go only into the dashboards named below. Never commit them or send them in chat.

## 1. Database: Neon

1. Create a project at <https://neon.com>. Pick the Singapore region, close to the API.
2. Copy the connection string. It starts with `postgresql://`. The tables are created on first start.

## 2. AI key: Google AI Studio (optional)

Create a key at <https://aistudio.google.com/apikey>. Without one, failed deploys are
diagnosed by built-in rules and questions are answered with the matching data.
`LLM_CALLS_PER_DAY` limits use to 200 calls a day.

To keep your own quota for yourself, leave `GEMINI_API_KEY` empty in Render. Visitors can then add
their own key on the website, which is held in memory only and never saved.

## 3. API and agents: Render

1. At <https://dashboard.render.com> choose **New > Blueprint** and select this repository.
2. Fill in the values it asks for:
   - `DATABASE_URL`: the Neon connection string
   - `GEMINI_API_KEY`: your key, or leave it empty
   - `ALLOWED_ORIGINS`: `https://example.com` for now. Step 4 gives you the real value
3. When it is live, open `https://<your-service>.onrender.com/health`. It should say `ok`.

## 4. Website: Vercel

1. At <https://vercel.com/new> import this repository and set **Root Directory** to `frontend`.
2. Add the environment variable `NEXT_PUBLIC_API_URL` with the Render address, then deploy.
3. In Render, set `ALLOWED_ORIGINS` to the Vercel address, without a slash at the end.

After this, every push to the main branch goes live once CI passes on Render, and at once on Vercel.

## What the free plans mean

- Render sleeps after 15 minutes without visitors. The next visit takes about a minute, and the page says so.
- Neon sleeps too, and wakes by itself. The agents do not poll while idle, so they do not use up its hours.
- `ACTIONS_PER_HOUR`, `CHATS_PER_HOUR` and `ACTIONS_PER_DAY_TOTAL` keep one visitor from using everything.

## With real Kafka and Neo4j

Any server with Docker and about 4 GB of memory can run the full version:

```bash
export POSTGRES_PASSWORD=... NEO4J_PASSWORD=... GEMINI_API_KEY=...
export PUBLIC_API_URL=https://api.your-domain ALLOWED_ORIGINS=https://your-domain
docker compose -f compose.full.yml up --build --detach
```

Put a reverse proxy with HTTPS in front of ports 3000 and 8001, block both ports from
the internet, and set `CLIENT_IP_HEADER` to the header in which the proxy sends the
visitor's address.
