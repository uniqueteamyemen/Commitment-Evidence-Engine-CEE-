# CEE Web

Minimal React workspace for the first case and file-intake flow.

## Run locally

Start the FastAPI development service in one terminal, with the environment variables documented in [Phase A implementation](../docs/PHASE_A_FILE_INTAKE_IMPLEMENTATION.md).

In a second terminal:

```bash
cd frontend
npm install
npm run dev
```

Open the Vite URL printed in the terminal. The development server proxies `/api/*` to `http://127.0.0.1:8000`.

The browser never sends a tenant ID. The backend obtains tenant and actor context from its configured server-side provider.

## Included flow

- List cases for the current server-provided tenant.
- Create a case with a profile identifier and version.
- Upload one source file to the selected case.
- Display the captured byte length and SHA-256.
- Download the stored original through the tenant-scoped API.

This is the first vertical slice, not the complete platform UI.
