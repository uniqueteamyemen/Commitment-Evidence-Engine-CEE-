# CEE Web

React development workspace for the CEE case, intake, extraction, evidence, review, and normalization slices.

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

## Included workflow

- List cases and create a case with a profile identifier and version.
- Upload multiple source files and register URL/Sitemap sources.
- Inspect input state, queue extraction jobs, refresh extraction observations, and select exact extracted segments.
- Register immutable evidence from a selected extraction segment.
- Inspect the source-verified segment, source and extraction lineage, SHA-256 values, and download links.
- View append-only review history and normalization history.
- Record one factual evidence outcome (`accept` or `reject`) while the evidence is pending.
- Normalize the exact extracted value through a versioned normalizer; the browser cannot supply or replace the raw value.

## Current boundaries

- Extraction is queued; the durable worker must be running to process jobs. The interface exposes refresh actions rather than claiming a queued job has completed.
- The review action records what the evidence establishes, not a judgment of the submitter. There is no correction/resubmission flow.
- Normalization rejects unsupported structure and does not infer values, convert units/currencies, or resolve party identity.
- The workspace does not yet run domain profiles, produce assessment results, or export/replay a complete case run.
- The trusted server-side request context is development configuration, not a production authentication/tenant-membership implementation.
