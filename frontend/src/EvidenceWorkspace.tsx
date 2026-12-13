import { FormEvent, useEffect, useState } from "react";

type InputItem = {
  input_id: string;
  kind: string;
  original_name: string | null;
  source_uri: string | null;
  state: string;
  artifact_id: string | null;
  sha256: string | null;
  byte_length: number | null;
  failure_code: string | null;
  failure_detail: string | null;
};

type ExtractionItem = {
  extraction_id: string;
  source_id: string | null;
  extraction_artifact_id: string | null;
  status: string;
  extractor_version: string | null;
  segment_count: number | null;
  failure_code: string | null;
  created_at: string;
};

type SegmentItem = {
  segment_id: string;
  kind: string;
  locator_type: string;
  locator: Record<string, unknown>;
  metadata: Record<string, unknown>;
  value: unknown;
};

type EvidenceItem = {
  evidence_id: string;
  case_id: string;
  artifact_id: string;
  source_id: string | null;
  evidence_kind: string;
  locator: Record<string, unknown>;
  provenance: Record<string, unknown>;
  review_state: string;
  recorded_at: string;
  reviewed_at: string | null;
  reviewer_id: string | null;
  decision_id: string | null;
};

type EvidenceInspection = {
  evidence: EvidenceItem;
  segment: SegmentItem;
  source: Record<string, unknown>;
  extraction: Record<string, unknown>;
};

type ReviewEvent = {
  review_event_id: string;
  action: string;
  actor_id: string;
  reason: string;
  decision: Record<string, unknown>;
  created_at: string;
};

type NormalizationItem = {
  normalization_id: string;
  value_path: string;
  value_type: string;
  normalizer_id: string;
  normalizer_version: string;
  raw_value: unknown;
  normalized_value: unknown;
  input_sha256: string;
  output_sha256: string;
  source_locator: Record<string, unknown>;
  provenance: Record<string, unknown>;
  created_at: string;
};

type PageResponse<T> = {
  total: number;
  results: T[];
};

type ExtractionListResponse = {
  total: number;
  results: ExtractionItem[];
};

type SegmentListResponse = {
  total: number;
  segments: SegmentItem[];
};

async function readApi<T>(response: Response): Promise<T> {
  if (!response.ok) {
    let message = "Request failed (" + response.status + ")";
    try {
      const body = await response.json();
      if (typeof body.detail === "string") message = body.detail;
    } catch {
      // Keep the status message if the response is not JSON.
    }
    throw new Error(message);
  }
  return response.json() as Promise<T>;
}

function apiCasePath(caseId: string): string {
  return "/api/cases/" + encodeURIComponent(caseId);
}

function pretty(value: unknown): string {
  return JSON.stringify(value, null, 2);
}

function dateLabel(value: string | null | undefined): string {
  if (!value) return "—";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString();
}

const fieldClass =
  "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100";
const actionClass =
  "rounded-lg bg-indigo-700 px-3 py-2 text-sm font-semibold text-white hover:bg-indigo-600 disabled:cursor-not-allowed disabled:opacity-50";
const secondaryClass =
  "rounded-lg border border-slate-300 px-3 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50";

type Props = { caseId: string };

export default function EvidenceWorkspace({ caseId }: Props) {
  const [inputs, setInputs] = useState<InputItem[]>([]);
  const [selectedInputId, setSelectedInputId] = useState("");
  const [extractions, setExtractions] = useState<ExtractionItem[]>([]);
  const [selectedExtractionId, setSelectedExtractionId] = useState("");
  const [segments, setSegments] = useState<SegmentItem[]>([]);
  const [selectedSegmentId, setSelectedSegmentId] = useState("");
  const [evidence, setEvidence] = useState<EvidenceItem[]>([]);
  const [selectedEvidenceId, setSelectedEvidenceId] = useState("");
  const [inspection, setInspection] = useState<EvidenceInspection | null>(null);
  const [reviewEvents, setReviewEvents] = useState<ReviewEvent[]>([]);
  const [normalizations, setNormalizations] = useState<NormalizationItem[]>([]);
  const [reviewAction, setReviewAction] = useState<"accept" | "reject">("reject");
  const [reviewReason, setReviewReason] = useState("");
  const [decisionPayload, setDecisionPayload] = useState("{}");
  const [valuePath, setValuePath] = useState("segment.value");
  const [valueType, setValueType] = useState("identifier");
  const [loading, setLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  async function loadInputs(caseKey: string, selectFirst: boolean) {
    const response = await fetch(apiCasePath(caseKey) + "/inputs?limit=100");
    const loaded = await readApi<InputItem[]>(response);
    setInputs(loaded);
    if (selectFirst) setSelectedInputId(loaded[0]?.input_id ?? "");
    return loaded;
  }

  async function loadEvidence(caseKey: string, preferredId?: string) {
    const response = await fetch(apiCasePath(caseKey) + "/evidence?limit=100&offset=0");
    const loaded = await readApi<PageResponse<EvidenceItem>>(response);
    setEvidence(loaded.results);
    const nextId =
      preferredId && loaded.results.some((item) => item.evidence_id === preferredId)
        ? preferredId
        : loaded.results.some((item) => item.evidence_id === selectedEvidenceId)
          ? selectedEvidenceId
          : loaded.results[0]?.evidence_id ?? "";
    setSelectedEvidenceId(nextId);
    return loaded.results;
  }

  async function loadExtractions(caseKey: string, inputId: string, selectLatest = true) {
    const response = await fetch(
      apiCasePath(caseKey) + "/inputs/" + encodeURIComponent(inputId) + "/extractions",
    );
    const loaded = await readApi<ExtractionListResponse>(response);
    setExtractions(loaded.results);
    const eligible = loaded.results.filter((item) =>
      item.status === "extracted" || item.status === "partial"
    );
    const nextId = selectLatest ? (eligible[eligible.length - 1]?.extraction_id ?? "") : selectedExtractionId;
    setSelectedExtractionId(nextId);
    if (!nextId) {
      setSegments([]);
      setSelectedSegmentId("");
    }
    return loaded.results;
  }

  async function loadSegments(caseKey: string, inputId: string, extractionId: string) {
    const response = await fetch(
      apiCasePath(caseKey) +
        "/inputs/" + encodeURIComponent(inputId) +
        "/extractions/" + encodeURIComponent(extractionId) + "/segments",
    );
    const loaded = await readApi<SegmentListResponse>(response);
    setSegments(loaded.segments);
    setSelectedSegmentId((current) =>
      loaded.segments.some((item) => item.segment_id === current)
        ? current
        : loaded.segments[0]?.segment_id ?? ""
    );
    return loaded.segments;
  }

  async function refreshEvidenceDetail(caseKey: string, evidenceId: string) {
    const path = apiCasePath(caseKey) + "/evidence/" + encodeURIComponent(evidenceId);
    const [inspectionResponse, reviewResponse, normalizationResponse] = await Promise.all([
      fetch(path + "/inspection"),
      fetch(path + "/review-events?limit=100&offset=0"),
      fetch(path + "/normalizations?limit=100&offset=0"),
    ]);
    const [detail, reviewPage, normalizationPage] = await Promise.all([
      readApi<EvidenceInspection>(inspectionResponse),
      readApi<PageResponse<ReviewEvent>>(reviewResponse),
      readApi<PageResponse<NormalizationItem>>(normalizationResponse),
    ]);
    setInspection(detail);
    setReviewEvents(reviewPage.results);
    setNormalizations(normalizationPage.results);
  }

  useEffect(() => {
    let cancelled = false;
    setInputs([]);
    setSelectedInputId("");
    setExtractions([]);
    setSelectedExtractionId("");
    setSegments([]);
    setSelectedSegmentId("");
    setEvidence([]);
    setSelectedEvidenceId("");
    setInspection(null);
    setReviewEvents([]);
    setNormalizations([]);
    setError("");
    setNotice("");

    if (!caseId) return () => { cancelled = true; };

    setLoading(true);
    void Promise.all([loadInputs(caseId, true), loadEvidence(caseId)])
      .catch((reason: unknown) => {
        if (!cancelled) setError(reason instanceof Error ? reason.message : "Could not load evidence workspace.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => { cancelled = true; };
    // This effect is intentionally scoped to case changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [caseId]);

  useEffect(() => {
    let cancelled = false;
    setExtractions([]);
    setSelectedExtractionId("");
    setSegments([]);
    setSelectedSegmentId("");
    if (!caseId || !selectedInputId) return () => { cancelled = true; };
    setLoading(true);
    void loadExtractions(caseId, selectedInputId)
      .catch((reason: unknown) => {
        if (!cancelled) setError(reason instanceof Error ? reason.message : "Could not load extractions.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => { cancelled = true; };
    // Selection changes drive the extraction list.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [caseId, selectedInputId]);

  useEffect(() => {
    let cancelled = false;
    setSegments([]);
    setSelectedSegmentId("");
    if (!caseId || !selectedInputId || !selectedExtractionId) return () => { cancelled = true; };
    setLoading(true);
    void loadSegments(caseId, selectedInputId, selectedExtractionId)
      .catch((reason: unknown) => {
        if (!cancelled) setError(reason instanceof Error ? reason.message : "Could not load extraction segments.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => { cancelled = true; };
    // Extraction selection drives the segment list.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [caseId, selectedInputId, selectedExtractionId]);

  useEffect(() => {
    let cancelled = false;
    setInspection(null);
    setReviewEvents([]);
    setNormalizations([]);
    if (!caseId || !selectedEvidenceId) return () => { cancelled = true; };
    setLoading(true);
    void refreshEvidenceDetail(caseId, selectedEvidenceId)
      .catch((reason: unknown) => {
        if (!cancelled) {
          setInspection(null);
          setError(reason instanceof Error ? reason.message : "Could not inspect evidence.");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => { cancelled = true; };
    // Selection changes drive the evidence inspection and histories.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [caseId, selectedEvidenceId]);

  async function refreshWorkspace() {
    if (!caseId) return;
    setLoading(true);
    setError("");
    try {
      await Promise.all([
        loadInputs(caseId, false),
        loadEvidence(caseId, selectedEvidenceId || undefined),
      ]);
      if (selectedInputId) await loadExtractions(caseId, selectedInputId, false);
      if (selectedInputId && selectedExtractionId) {
        await loadSegments(caseId, selectedInputId, selectedExtractionId);
      }
      setNotice("Evidence workspace refreshed.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not refresh evidence workspace.");
    } finally {
      setLoading(false);
    }
  }

  async function queueExtraction() {
    if (!caseId || !selectedInputId) return;
    setSubmitting(true);
    setError("");
    setNotice("");
    try {
      const response = await fetch(
        apiCasePath(caseId) + "/inputs/" + encodeURIComponent(selectedInputId) + "/extractions",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({}),
        },
      );
      const queued = await readApi<{ job_count: number }>(response);
      setNotice(
        "Queued " + queued.job_count + " extraction job(s). Refresh the extraction list after the worker processes them.",
      );
      await loadExtractions(caseId, selectedInputId);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not queue extraction.");
    } finally {
      setSubmitting(false);
    }
  }

  async function registerSelectedSegment() {
    if (!caseId || !selectedInputId || !selectedExtractionId || !selectedSegmentId) return;
    setSubmitting(true);
    setError("");
    setNotice("");
    try {
      const response = await fetch(apiCasePath(caseId) + "/evidence", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          input_id: selectedInputId,
          extraction_id: selectedExtractionId,
          segment_id: selectedSegmentId,
        }),
      });
      const created = await readApi<{ evidence_id: string; idempotent_replay: boolean }>(response);
      await loadEvidence(caseId, created.evidence_id);
      setNotice(created.idempotent_replay ? "This evidence record already existed." : "Evidence registered as pending.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not register evidence.");
    } finally {
      setSubmitting(false);
    }
  }

  async function submitReview(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!caseId || !selectedEvidenceId || !reviewReason.trim()) return;
    setSubmitting(true);
    setError("");
    setNotice("");
    try {
      let payload: unknown;
      try {
        payload = JSON.parse(decisionPayload);
      } catch {
        throw new Error("Decision details must be valid JSON.");
      }
      if (typeof payload !== "object" || payload === null || Array.isArray(payload)) {
        throw new Error("Decision details must be a JSON object.");
      }
      const response = await fetch(
        apiCasePath(caseId) + "/evidence/" + encodeURIComponent(selectedEvidenceId) + "/review",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            action: reviewAction,
            reason: reviewReason.trim(),
            decision_payload: payload,
          }),
        },
      );
      await readApi(response);
      setReviewReason("");
      setNotice(reviewAction === "accept"
        ? "Recorded: the evidence supports the required result."
        : "Recorded: the evidence does not establish the required result.");
      await loadEvidence(caseId, selectedEvidenceId);
      await refreshEvidenceDetail(caseId, selectedEvidenceId);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not record the review outcome.");
    } finally {
      setSubmitting(false);
    }
  }

  async function normalizeSelectedEvidence(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!caseId || !selectedEvidenceId || !valuePath.trim()) return;
    setSubmitting(true);
    setError("");
    setNotice("");
    try {
      const response = await fetch(
        apiCasePath(caseId) + "/evidence/" + encodeURIComponent(selectedEvidenceId) + "/normalizations",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            value_path: valuePath.trim(),
            value_type: valueType,
          }),
        },
      );
      await readApi(response);
      setNotice("Normalization recorded from the verified extracted segment.");
      await refreshEvidenceDetail(caseId, selectedEvidenceId);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not normalize this segment.");
    } finally {
      setSubmitting(false);
    }
  }

  const selectedInput = inputs.find((item) => item.input_id === selectedInputId);
  const selectedExtraction = extractions.find((item) => item.extraction_id === selectedExtractionId);
  const selectedSegment = segments.find((item) => item.segment_id === selectedSegmentId);
  const canReview = inspection?.evidence.review_state === "pending";

  return (
    <section className="flex flex-col gap-5 rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">Evidence inspection</h2>
          <p className="mt-1 max-w-3xl text-sm leading-6 text-slate-600">
            Follow source intake through extraction, register exact segments, and inspect the factual result with its source lineage.
            Values are normalized from the stored extraction, never entered by the reviewer.
          </p>
        </div>
        <button type="button" className={secondaryClass} disabled={!caseId || loading || submitting} onClick={() => void refreshWorkspace()}>
          Refresh workspace
        </button>
      </div>

      {!caseId ? (
        <p className="rounded-lg border border-dashed border-slate-300 p-4 text-sm text-slate-500">
          Select a case above to inspect its inputs and evidence.
        </p>
      ) : (
        <>
          {error && <div role="alert" className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-800">{error}</div>}
          {notice && <div role="status" className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-900">{notice}</div>}

          <div className="grid gap-4 lg:grid-cols-3">
            <div className="flex flex-col gap-3 rounded-lg border border-slate-200 p-4">
              <div>
                <h3 className="font-semibold text-slate-900">1. Source input</h3>
                <p className="mt-1 text-xs text-slate-500">Choose an acquired file or source capture.</p>
              </div>
              <label className="text-xs font-semibold text-slate-600">
                Input
                <select className={fieldClass + " mt-1"} value={selectedInputId} onChange={(event) => setSelectedInputId(event.target.value)}>
                  <option value="">Select input</option>
                  {inputs.map((item) => (
                    <option key={item.input_id} value={item.input_id}>
                      {(item.original_name || item.source_uri || item.input_id) + " · " + item.state}
                    </option>
                  ))}
                </select>
              </label>
              {selectedInput && (
                <div className="break-all text-xs leading-5 text-slate-500">
                  <p>Kind: {selectedInput.kind}</p>
                  <p>State: {selectedInput.state}</p>
                  {selectedInput.sha256 && <p>SHA-256: {selectedInput.sha256}</p>}
                  {selectedInput.failure_detail && <p className="text-rose-700">{selectedInput.failure_detail}</p>}
                </div>
              )}
              <button type="button" className={actionClass} disabled={!selectedInputId || submitting || loading} onClick={() => void queueExtraction()}>
                Queue extraction
              </button>
            </div>

            <div className="flex flex-col gap-3 rounded-lg border border-slate-200 p-4">
              <div>
                <h3 className="font-semibold text-slate-900">2. Extraction</h3>
                <p className="mt-1 text-xs text-slate-500">Extraction runs in the CEE worker. Refresh after it completes.</p>
              </div>
              <label className="text-xs font-semibold text-slate-600">
                Extraction result
                <select className={fieldClass + " mt-1"} value={selectedExtractionId} onChange={(event) => setSelectedExtractionId(event.target.value)}>
                  <option value="">Select extraction</option>
                  {extractions.map((item) => (
                    <option key={item.extraction_id} value={item.extraction_id}>
                      {item.extraction_id + " · " + item.status}
                    </option>
                  ))}
                </select>
              </label>
              {selectedExtraction && (
                <div className="break-all text-xs leading-5 text-slate-500">
                  <p>Status: {selectedExtraction.status}</p>
                  <p>Segments: {selectedExtraction.segment_count ?? 0}</p>
                  <p>Extractor: {selectedExtraction.extractor_version ?? "—"}</p>
                  {selectedExtraction.failure_code && <p className="text-rose-700">{selectedExtraction.failure_code}</p>}
                </div>
              )}
              <button type="button" className={secondaryClass} disabled={!selectedInputId || loading || submitting} onClick={() => void loadExtractions(caseId, selectedInputId, false).catch((reason: unknown) => setError(reason instanceof Error ? reason.message : "Could not refresh extractions."))}>
                Refresh extractions
              </button>
            </div>

            <div className="flex flex-col gap-3 rounded-lg border border-slate-200 p-4">
              <div>
                <h3 className="font-semibold text-slate-900">3. Extracted segment</h3>
                <p className="mt-1 text-xs text-slate-500">Register the exact segment and its existing source locator.</p>
              </div>
              <label className="text-xs font-semibold text-slate-600">
                Segment
                <select className={fieldClass + " mt-1"} value={selectedSegmentId} onChange={(event) => setSelectedSegmentId(event.target.value)}>
                  <option value="">Select segment</option>
                  {segments.map((item) => (
                    <option key={item.segment_id} value={item.segment_id}>
                      {item.kind + " · " + item.segment_id}
                    </option>
                  ))}
                </select>
              </label>
              {selectedSegment && (
                <pre className="max-h-28 overflow-auto whitespace-pre-wrap break-words rounded-md bg-slate-50 p-2 text-[11px] text-slate-700">{pretty(selectedSegment.value)}</pre>
              )}
              <button type="button" className={actionClass} disabled={!selectedSegmentId || submitting || loading} onClick={() => void registerSelectedSegment()}>
                Register selected evidence
              </button>
            </div>
          </div>

          <div className="grid gap-4 lg:grid-cols-[minmax(240px,0.8fr)_minmax(0,1.7fr)]">
            <div className="rounded-lg border border-slate-200 p-4">
              <div className="mb-3 flex items-center justify-between gap-2">
                <h3 className="font-semibold text-slate-900">Registered evidence</h3>
                <span className="text-xs text-slate-500">{evidence.length} records</span>
              </div>
              {evidence.length === 0 ? (
                <p className="text-sm text-slate-500">No evidence registered in this case.</p>
              ) : (
                <div className="flex flex-col gap-2">
                  {evidence.map((item) => (
                    <button
                      key={item.evidence_id}
                      type="button"
                      onClick={() => setSelectedEvidenceId(item.evidence_id)}
                      className={
                        "rounded-lg border p-3 text-left transition " +
                        (selectedEvidenceId === item.evidence_id
                          ? "border-indigo-400 bg-indigo-50"
                          : "border-slate-200 hover:bg-slate-50")
                      }
                    >
                      <p className="break-all font-mono text-[11px] text-slate-800">{item.evidence_id}</p>
                      <p className="mt-1 text-xs text-slate-500">{item.evidence_kind} · {item.review_state}</p>
                      <p className="mt-1 text-[11px] text-slate-400">{dateLabel(item.recorded_at)}</p>
                    </button>
                  ))}
                </div>
              )}
            </div>

            <div className="flex min-w-0 flex-col gap-4 rounded-lg border border-slate-200 p-4">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <h3 className="font-semibold text-slate-900">Evidence record</h3>
                  <p className="mt-1 break-all font-mono text-[11px] text-slate-500">{selectedEvidenceId || "Select an evidence record"}</p>
                </div>
                {inspection && (
                  <span className={
                    "rounded-full px-2.5 py-1 text-xs font-semibold " +
                    (inspection.evidence.review_state === "accepted"
                      ? "bg-emerald-100 text-emerald-800"
                      : inspection.evidence.review_state === "rejected"
                        ? "bg-amber-100 text-amber-800"
                        : "bg-slate-100 text-slate-700")
                  }>
                    {inspection.evidence.review_state}
                  </span>
                )}
              </div>

              {inspection ? (
                <>
                  <div className="grid gap-3 sm:grid-cols-2">
                    <div className="rounded-lg bg-slate-50 p-3">
                      <p className="text-xs font-semibold text-slate-500">Source lineage</p>
                      <p className="mt-1 break-all font-mono text-[11px]">{String(inspection.source.source_id ?? "—")}</p>
                      <p className="mt-1 text-xs text-slate-600">Kind: {String(inspection.source.source_kind ?? "—")}</p>
                      <p className="break-all text-[11px] text-slate-500">SHA-256: {String(inspection.source.artifact_sha256 ?? "—")}</p>
                      {typeof inspection.source.artifact_id === "string" && (
                        <a
                          className="mt-2 inline-block text-xs font-semibold text-indigo-700 underline"
                          href={apiCasePath(caseId) + "/artifacts/" + encodeURIComponent(inspection.source.artifact_id) + "/content"}
                        >
                          Download original source
                        </a>
                      )}
                    </div>
                    <div className="rounded-lg bg-slate-50 p-3">
                      <p className="text-xs font-semibold text-slate-500">Extraction lineage</p>
                      <p className="mt-1 break-all font-mono text-[11px]">{String(inspection.extraction.extraction_id ?? "—")}</p>
                      <p className="mt-1 text-xs text-slate-600">Extractor: {String(inspection.extraction.extractor_version ?? "—")}</p>
                      <p className="break-all text-[11px] text-slate-500">SHA-256: {String(inspection.extraction.artifact_sha256 ?? "—")}</p>
                      {typeof inspection.extraction.artifact_id === "string" && (
                        <a
                          className="mt-2 inline-block text-xs font-semibold text-indigo-700 underline"
                          href={apiCasePath(caseId) + "/artifacts/" + encodeURIComponent(inspection.extraction.artifact_id) + "/content"}
                        >
                          Download extraction package
                        </a>
                      )}
                    </div>
                  </div>

                  <div className="rounded-lg border border-slate-200 p-3">
                    <p className="text-xs font-semibold text-slate-500">Exact extracted segment · {inspection.segment.kind}</p>
                    <p className="mt-1 break-all text-[11px] text-slate-500">Segment: {inspection.segment.segment_id} · Locator: {inspection.segment.locator_type}</p>
                    <pre className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap break-words rounded-md bg-slate-50 p-3 text-xs text-slate-800">{pretty(inspection.segment.value)}</pre>
                  </div>

                  <div className="rounded-lg border border-slate-200 p-3">
                    <p className="text-xs font-semibold text-slate-500">Review history ({reviewEvents.length})</p>
                    {reviewEvents.length === 0 ? (
                      <p className="mt-2 text-sm text-slate-500">No review decision has been recorded. The evidence remains pending.</p>
                    ) : (
                      <div className="mt-2 flex flex-col gap-2">
                        {reviewEvents.map((item) => (
                          <div key={item.review_event_id} className="rounded-md bg-slate-50 p-3">
                            <p className="text-sm font-semibold text-slate-800">{item.action} · {dateLabel(item.created_at)}</p>
                            <p className="mt-1 text-xs text-slate-600">Reviewer: {item.actor_id}</p>
                            <p className="mt-1 whitespace-pre-wrap text-sm text-slate-700">{item.reason}</p>
                            <pre className="mt-2 max-h-32 overflow-auto whitespace-pre-wrap break-words text-[11px] text-slate-500">{pretty(item.decision)}</pre>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  <div className="rounded-lg border border-slate-200 p-3">
                    <p className="text-xs font-semibold text-slate-500">Normalization history ({normalizations.length})</p>
                    {normalizations.length === 0 ? (
                      <p className="mt-2 text-sm text-slate-500">No normalized value has been recorded.</p>
                    ) : (
                      <div className="mt-2 flex flex-col gap-2">
                        {normalizations.map((item) => (
                          <div key={item.normalization_id} className="rounded-md bg-slate-50 p-3">
                            <p className="break-all font-mono text-[11px] text-slate-500">{item.normalizer_id} · v{item.normalizer_version}</p>
                            <p className="mt-1 text-sm font-semibold text-slate-800">{item.value_path} · {item.value_type}</p>
                            <div className="mt-2 grid gap-2 sm:grid-cols-2">
                              <div>
                                <p className="text-[11px] font-semibold text-slate-500">Raw extracted value</p>
                                <pre className="mt-1 max-h-32 overflow-auto whitespace-pre-wrap break-words rounded bg-white p-2 text-[11px]">{pretty(item.raw_value)}</pre>
                              </div>
                              <div>
                                <p className="text-[11px] font-semibold text-slate-500">Normalized value</p>
                                <pre className="mt-1 max-h-32 overflow-auto whitespace-pre-wrap break-words rounded bg-white p-2 text-[11px]">{pretty(item.normalized_value)}</pre>
                              </div>
                            </div>
                            <p className="mt-2 break-all font-mono text-[10px] text-slate-500">Input: {item.input_sha256}</p>
                            <p className="break-all font-mono text-[10px] text-slate-500">Output: {item.output_sha256}</p>
                            <details className="mt-2 rounded border border-slate-200 bg-white p-2">
                              <summary className="cursor-pointer text-xs font-semibold text-slate-600">Transformation and provenance</summary>
                              <pre className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap break-words text-[10px] text-slate-600">{pretty(item.provenance)}</pre>
                              <p className="mt-2 text-[10px] font-semibold text-slate-500">Exact source locator</p>
                              <pre className="mt-1 max-h-24 overflow-auto whitespace-pre-wrap break-words text-[10px] text-slate-600">{pretty(item.source_locator)}</pre>
                            </details>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  <div className="grid gap-4 md:grid-cols-2">
                    <form onSubmit={normalizeSelectedEvidence} className="flex flex-col gap-3 rounded-lg border border-slate-200 p-3">
                      <div>
                        <h4 className="text-sm font-semibold text-slate-900">Normalize this segment</h4>
                        <p className="mt-1 text-xs text-slate-500">The API reads the value from the verified extraction package. This form does not accept a raw value.</p>
                      </div>
                      <label className="text-xs font-semibold text-slate-600">
                        Value path
                        <input className={fieldClass + " mt-1"} maxLength={512} value={valuePath} onChange={(event) => setValuePath(event.target.value)} />
                      </label>
                      <label className="text-xs font-semibold text-slate-600">
                        Value type
                        <select className={fieldClass + " mt-1"} value={valueType} onChange={(event) => setValueType(event.target.value)}>
                          <option value="date">Date</option>
                          <option value="datetime">Date and time</option>
                          <option value="quantity">Quantity</option>
                          <option value="currency">Currency</option>
                          <option value="identifier">Identifier / text</option>
                          <option value="party">Party</option>
                          <option value="event">Event</option>
                        </select>
                      </label>
                      <button className={actionClass} disabled={submitting || !valuePath.trim()}>
                        {submitting ? "Working…" : "Record normalization"}
                      </button>
                    </form>

                    <form onSubmit={submitReview} className="flex flex-col gap-3 rounded-lg border border-slate-200 p-3">
                      <div>
                        <h4 className="text-sm font-semibold text-slate-900">Record evidence outcome</h4>
                        <p className="mt-1 text-xs text-slate-500">This records what the evidence establishes; it does not judge the submitter. One outcome is recorded for this evidence item.</p>
                      </div>
                      <label className="text-xs font-semibold text-slate-600">
                        Outcome
                        <select className={fieldClass + " mt-1"} value={reviewAction} onChange={(event) => setReviewAction(event.target.value as "accept" | "reject")}>
                          <option value="accept">Evidence supports the required result</option>
                          <option value="reject">Evidence does not establish the required result</option>
                        </select>
                      </label>
                      <label className="text-xs font-semibold text-slate-600">
                        Factual note
                        <textarea className={fieldClass + " mt-1"} rows={3} maxLength={2000} value={reviewReason} onChange={(event) => setReviewReason(event.target.value)} placeholder="Describe only what the evidence establishes or does not establish." />
                      </label>
                      <label className="text-xs font-semibold text-slate-600">
                        Factual details (JSON object)
                        <textarea className={fieldClass + " mt-1 font-mono text-xs"} rows={4} value={decisionPayload} onChange={(event) => setDecisionPayload(event.target.value)} spellCheck={false} />
                      </label>
                      <button className={actionClass} disabled={!canReview || submitting || !reviewReason.trim()}>
                        {canReview ? "Record outcome" : "Outcome already recorded"}
                      </button>
                    </form>
                  </div>
                </>
              ) : (
                <p className="text-sm text-slate-500">
                  {selectedEvidenceId ? "Loading source-verified inspection…" : "Select a registered evidence record to inspect its source, segment, review, and normalization history."}
                </p>
              )}
            </div>
          </div>
        </>
      )}
    </section>
  );
}
