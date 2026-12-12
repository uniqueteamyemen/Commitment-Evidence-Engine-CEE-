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

type UploadResult = {
  input_id: string;
  case_id: string;
  artifact_id: string;
  original_name: string;
  media_type: string;
  byte_length: number;
  sha256: string;
  duplicate: boolean;
  idempotent_replay: boolean;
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
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [uploadResult, setUploadResult] = useState<UploadResult | null>(null);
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
      setUploadResult(null);
      setNotice("Case created.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not create the case.");
    } finally {
      setBusy(false);
    }
  }

  async function uploadFile(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedCaseId || !selectedFile) {
      setError("Select a case and a file first.");
      return;
    }

    setBusy(true);
    setError("");
    setNotice("");
    setUploadResult(null);
    try {
      const body = new FormData();
      body.append("file", selectedFile);
      body.append("idempotency_key", crypto.randomUUID());

      const response = await fetch(
        `/api/cases/${encodeURIComponent(selectedCaseId)}/inputs`,
        { method: "POST", body },
      );
      const result = await readResponse<UploadResult>(response);
      setUploadResult(result);
      setSelectedFile(null);
      setNotice(
        result.duplicate
          ? "This file already exists in this case. The new submission was linked to the existing artifact."
          : "File uploaded and stored.",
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

        <form onSubmit={uploadFile} className="flex flex-col gap-4 rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <div>
            <h2 className="text-lg font-semibold text-slate-900">Upload a source file</h2>
            <p className="mt-1 text-sm text-slate-500">The original is stored once per case and content digest.</p>
          </div>
          <label className="flex flex-col gap-1.5 text-sm font-medium text-slate-700">
            Destination case
            <select
              required
              value={selectedCaseId}
              onChange={(event) => {
                setSelectedCaseId(event.target.value);
                setUploadResult(null);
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
              type="file"
              onChange={(event) => setSelectedFile(event.target.files?.[0] ?? null)}
              className="block w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm file:mr-3 file:rounded-md file:border-0 file:bg-slate-100 file:px-3 file:py-1.5 file:text-sm file:font-semibold file:text-slate-700"
            />
          </label>
          {selectedFile && (
            <p className="text-xs text-slate-500">
              {selectedFile.name} · {selectedFile.size.toLocaleString()} bytes
            </p>
          )}
          <button
            disabled={busy || !selectedCaseId || !selectedFile}
            className="mt-auto rounded-lg bg-indigo-700 px-4 py-2.5 text-sm font-semibold text-white hover:bg-indigo-600 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {busy ? "Working…" : "Upload file"}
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

        {uploadResult && (
          <div className="mt-5 grid gap-3 border-t border-slate-100 pt-5 text-sm md:grid-cols-2">
            <div>
              <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">Submitted file</p>
              <p className="mt-1 break-words font-medium text-slate-900">{uploadResult.original_name}</p>
              <p className="mt-1 text-slate-500">{uploadResult.byte_length.toLocaleString()} bytes · {uploadResult.media_type}</p>
            </div>
            <div>
              <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">Artifact SHA-256</p>
              <p className="mt-1 break-all font-mono text-xs text-slate-700">{uploadResult.sha256}</p>
            </div>
            <div className="md:col-span-2">
              <a
                href={`/api/cases/${encodeURIComponent(uploadResult.case_id)}/artifacts/${encodeURIComponent(uploadResult.artifact_id)}/content`}
                className="inline-flex rounded-lg bg-slate-900 px-4 py-2.5 font-semibold text-white hover:bg-slate-700"
              >
                Download original
              </a>
            </div>
          </div>
        )}
      </section>

      <footer className="text-xs leading-5 text-slate-500">
        Development interface for the first file-intake slice. Authentication,
        source acquisition, extraction, review, and profile execution are separate
        platform increments.
      </footer>
    </main>
  );
}
