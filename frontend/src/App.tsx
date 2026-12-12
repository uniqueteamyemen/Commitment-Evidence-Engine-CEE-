import { FormEvent, useEffect, useState } from "react";

type CaseItem = {
  case_id: string;
  tenant_id: string;
  title: string;
  profile_id: string;
  profile_version: string;
  state: string;
  created_at: string;
};

type BatchInputResult = {
  index: number;
  input_id: string | null;
  original_name: string;
  kind: string;
  outcome: string;
  state: string | null;
  artifact_id: string | null;
  byte_length: number | null;
  sha256: string | null;
  duplicate: boolean;
  idempotent_replay: boolean;
  failure_code: string | null;
  failure_detail: string | null;
};

type BatchUploadResponse = {
  case_id: string;
  summary: {
    total: number;
    acquired: number;
    rejected: number;
    failed: number;
    conflicts: number;
    replayed: number;
  };
  results: BatchInputResult[];
};

async function readResponse<T>(response: Response): Promise<T> {
  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    try {
      const body = await response.json();
      if (typeof body.detail === "string") message = body.detail;
    } catch {
      // Keep the status-based message when the response is not JSON.
    }
    throw new Error(message);
  }
  return response.json() as Promise<T>;
}

export default function App() {
  const [cases, setCases] = useState<CaseItem[]>([]);
  const [selectedCaseId, setSelectedCaseId] = useState("");
  const [caseTitle, setCaseTitle] = useState("");
  const [profileId, setProfileId] = useState("");
  const [profileVersion, setProfileVersion] = useState("0.1");
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [uploadResults, setUploadResults] = useState<BatchInputResult[]>([]);
  const [uploadSummary, setUploadSummary] = useState<BatchUploadResponse["summary"] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  async function refreshCases(preferredCaseId?: string) {
    const response = await fetch("/api/cases");
    const loaded = await readResponse<CaseItem[]>(response);
    setCases(loaded);
    const nextId =
      preferredCaseId ??
      (loaded.some((item) => item.case_id === selectedCaseId)
        ? selectedCaseId
        : loaded[0]?.case_id ?? "");
    setSelectedCaseId(nextId);
  }

  useEffect(() => {
    void refreshCases().catch((reason: unknown) => {
      setError(reason instanceof Error ? reason.message : "Could not load cases.");
    });
    // Initial load only; refresh is invoked explicitly after creating a case.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function createCase(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const response = await fetch("/api/cases", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: caseTitle,
          profile_id: profileId,
          profile_version: profileVersion,
        }),
      });
      const created = await readResponse<CaseItem>(response);
      setCaseTitle("");
      await refreshCases(created.case_id);
      setUploadResults([]);
      setUploadSummary(null);
      setNotice("Case created.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not create the case.");
    } finally {
      setBusy(false);
    }
  }

  async function uploadFiles(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedCaseId || selectedFiles.length === 0) {
      setError("Select a case and at least one file first.");
      return;
    }

    setBusy(true);
    setError("");
    setNotice("");
    setUploadResults([]);
    setUploadSummary(null);
    try {
      const body = new FormData();
      selectedFiles.forEach((file) => {
        body.append("files", file);
        body.append("idempotency_keys", crypto.randomUUID());
      });

      const response = await fetch(
        `/api/cases/${encodeURIComponent(selectedCaseId)}/inputs/batch`,
        { method: "POST", body },
      );
      const result = await readResponse<BatchUploadResponse>(response);
      setUploadResults(result.results);
      setUploadSummary(result.summary);
      setSelectedFiles([]);
      setNotice(
        `Processed ${result.summary.total} files: ${result.summary.acquired} acquired, ${result.summary.rejected} rejected, ${result.summary.failed} failed.`,
      );
      const picker = document.getElementById("file-picker") as HTMLInputElement | null;
      if (picker) picker.value = "";
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "File upload failed.");
    } finally {
      setBusy(false);
    }
  }

  const activeCase = cases.find((item) => item.case_id === selectedCaseId);

  return (
    <main className="mx-auto flex min-h-screen w-full max-w-5xl flex-col gap-8 px-5 py-10 md:px-8">
      <header className="flex flex-col gap-2 border-b border-slate-200 pb-6">
        <p className="text-sm font-semibold uppercase tracking-[0.18em] text-indigo-700">
          Commitment Evidence Engine
        </p>
        <h1 className="text-3xl font-semibold tracking-tight text-slate-950">
          Evidence workspace
        </h1>
        <p className="max-w-2xl text-sm leading-6 text-slate-600">
          Create a case, submit a source file, and retrieve the stored original.
          Tenant identity is provided by the server; it is not selected here.
        </p>
      </header>

      {error && (
        <div role="alert" className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">
          {error}
        </div>
      )}
      {notice && (
        <div role="status" className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900">
          {notice}
        </div>
      )}

      <section className="grid gap-6 md:grid-cols-2">
        <form onSubmit={createCase} className="flex flex-col gap-4 rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <div>
            <h2 className="text-lg font-semibold text-slate-900">Create a case</h2>
            <p className="mt-1 text-sm text-slate-500">A domain-neutral workspace for a set of inputs.</p>
          </div>
          <label className="flex flex-col gap-1.5 text-sm font-medium text-slate-700">
            Case title
            <input
              required
              maxLength={300}
              value={caseTitle}
              onChange={(event) => setCaseTitle(event.target.value)}
              placeholder="Enter a case title"
              className="rounded-lg border border-slate-300 px-3 py-2.5 font-normal outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100"
            />
          </label>
          <label className="flex flex-col gap-1.5 text-sm font-medium text-slate-700">
            Profile ID
            <input
              required
              maxLength={160}
              value={profileId}
              onChange={(event) => setProfileId(event.target.value)}
              placeholder="Profile identifier"
              className="rounded-lg border border-slate-300 px-3 py-2.5 font-normal outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100"
            />
          </label>
          <label className="flex flex-col gap-1.5 text-sm font-medium text-slate-700">
            Profile version
            <input
              required
              maxLength={40}
              value={profileVersion}
              onChange={(event) => setProfileVersion(event.target.value)}
              className="rounded-lg border border-slate-300 px-3 py-2.5 font-normal outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100"
            />
          </label>
          <button
            disabled={busy}
            className="mt-1 rounded-lg bg-slate-900 px-4 py-2.5 text-sm font-semibold text-white hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-50"
          >
            Create case
          </button>
        </form>

        <form onSubmit={uploadFiles} className="flex flex-col gap-4 rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <div>
            <h2 className="text-lg font-semibold text-slate-900">Upload source files</h2>
            <p className="mt-1 text-sm text-slate-500">Choose multiple originals. CSV, XLSX, and JSON are registered as structured inputs without extraction.</p>
          </div>
          <label className="flex flex-col gap-1.5 text-sm font-medium text-slate-700">
            Destination case
            <select
              required
              value={selectedCaseId}
              onChange={(event) => {
                setSelectedCaseId(event.target.value);
                setUploadResults([]);
      setUploadSummary(null);
              }}
              className="rounded-lg border border-slate-300 bg-white px-3 py-2.5 font-normal outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100"
            >
              <option value="">Select a case</option>
              {cases.map((item) => (
                <option key={item.case_id} value={item.case_id}>
                  {item.title}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1.5 text-sm font-medium text-slate-700">
            Source file
            <input
              id="file-picker"
              required
              multiple
              type="file"
              accept=".csv,.xlsx,.json,.pdf,.docx,.txt,.html,.htm"
              onChange={(event) => setSelectedFiles(Array.from(event.target.files ?? []))}
              className="block w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm file:mr-3 file:rounded-md file:border-0 file:bg-slate-100 file:px-3 file:py-1.5 file:text-sm file:font-semibold file:text-slate-700"
            />
          </label>
          {selectedFiles.length > 0 && (
            <div className="max-h-36 overflow-y-auto rounded-lg border border-slate-200 p-3 text-xs text-slate-600">
              <p className="mb-2 font-semibold text-slate-800">{selectedFiles.length} selected</p>
              {selectedFiles.map((file, index) => (
                <p key={`${file.name}-${file.size}-${index}`} className="break-all py-0.5">
                  {file.name} · {file.size.toLocaleString()} bytes
                </p>
              ))}
            </div>
          )}
          <button
            disabled={busy || !selectedCaseId || selectedFiles.length === 0}
            className="mt-auto rounded-lg bg-indigo-700 px-4 py-2.5 text-sm font-semibold text-white hover:bg-indigo-600 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {busy ? "Working…" : `Upload ${selectedFiles.length || ""} files`}
          </button>
        </form>
      </section>

      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-lg font-semibold text-slate-900">Current case</h2>
            <p className="mt-1 text-sm text-slate-500">
              {activeCase ? activeCase.title : "No case selected"}
            </p>
          </div>
          <button
            type="button"
            onClick={() => void refreshCases().catch((reason: unknown) => setError(
              reason instanceof Error ? reason.message : "Could not refresh cases.",
            ))}
            className="rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            Refresh
          </button>
        </div>

        {uploadSummary && (
          <div className="mt-5 border-t border-slate-100 pt-5">
            <div className="mb-4 flex flex-wrap gap-3 text-sm">
              <span className="font-semibold text-slate-900">{uploadSummary.total} inputs</span>
              <span className="text-emerald-700">{uploadSummary.acquired} acquired</span>
              <span className="text-amber-700">{uploadSummary.rejected} rejected</span>
              <span className="text-rose-700">{uploadSummary.failed} failed</span>
              {uploadSummary.conflicts > 0 && (
                <span className="text-rose-700">{uploadSummary.conflicts} conflicts</span>
              )}
              {uploadSummary.replayed > 0 && (
                <span className="text-slate-600">{uploadSummary.replayed} replays</span>
              )}
            </div>
            <div className="divide-y divide-slate-100">
              {uploadResults.map((item) => (
                <div key={`${item.index}-${item.input_id ?? item.original_name}`} className="grid gap-2 py-3 text-sm md:grid-cols-[minmax(0,1fr)_auto]">
                  <div className="min-w-0">
                    <p className="break-all font-medium text-slate-900">{item.original_name}</p>
                    <p className="mt-1 text-xs text-slate-500">
                      {item.kind} · {item.state ?? item.outcome}
                      {item.byte_length !== null ? ` · ${item.byte_length.toLocaleString()} bytes` : ""}
                    </p>
                    {item.failure_detail && (
                      <p className="mt-1 text-xs text-rose-700">{item.failure_code}: {item.failure_detail}</p>
                    )}
                    {item.sha256 && (
                      <p className="mt-1 break-all font-mono text-[11px] text-slate-500">SHA-256: {item.sha256}</p>
                    )}
                  </div>
                  {item.artifact_id && (
                    <a
                      href={`/api/cases/${encodeURIComponent(selectedCaseId)}/artifacts/${encodeURIComponent(item.artifact_id)}/content`}
                      className="self-start rounded-lg border border-slate-300 px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                    >
                      Download original
                    </a>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}
      </section>

      <footer className="text-xs leading-5 text-slate-500">
        Development interface for local multi-file intake. Web acquisition,
        extraction, review, and profile execution are separate platform increments.
      </footer>
    </main>
  );
}
