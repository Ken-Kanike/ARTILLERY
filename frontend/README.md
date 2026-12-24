# Artilery website

The Next.js site for [Artilery](../README.md), live at <https://artillery-system.vercel.app>.

```bash
npm ci
npm run dev     # http://localhost:3000, expects the API on http://localhost:8001
npm run lint
npm run build
```

Set `NEXT_PUBLIC_API_URL` to use another API. It is read when the site is built, so rebuild after changing it.

| Path | Contents |
|---|---|
| `src/app/` | One folder per page |
| `src/components/track.tsx` | The track diagram |
| `src/components/agent-map.tsx` | The agents and the queue |
| `src/lib/session.tsx` | The visitor's session, kept up to date by polling |
