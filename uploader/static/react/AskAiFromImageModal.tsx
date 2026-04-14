import React, { useMemo, useState } from "react";

type AskImageResponse = {
  answer: string;
  text_found: string;
  description: string;
  confidence: "high" | "medium" | "low";
};

type AskAiFromImageModalProps = {
  isOpen: boolean;
  onClose: () => void;
};

export function AskAiFromImageModal({ isOpen, onClose }: AskAiFromImageModalProps) {
  const [file, setFile] = useState<File | null>(null);
  const [question, setQuestion] = useState("");
  const [loading, setLoading] = useState(false);
  const [response, setResponse] = useState<AskImageResponse | null>(null);
  const [error, setError] = useState("");

  const previewUrl = useMemo(() => (file ? URL.createObjectURL(file) : ""), [file]);

  if (!isOpen) return null;

  async function handleSubmit() {
    if (!file) {
      setError("Select an image first.");
      return;
    }

    setLoading(true);
    setError("");
    setResponse(null);

    const formData = new FormData();
    formData.append("image", file);
    formData.append("question", question || "Describe this image and answer the user question.");

    try {
      const result = await fetch("/api/ask-image/", {
        method: "POST",
        body: formData,
        credentials: "include",
      });
      const data = (await result.json()) as AskImageResponse & { error?: string };
      if (!result.ok) {
        throw new Error(data.error || "Unable to analyze image");
      }
      setResponse(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to analyze image");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/20 p-4">
      <div className="w-full max-w-3xl rounded-[20px] border border-slate-200 bg-white p-6 shadow-[0_18px_40px_rgba(15,23,42,0.12)]">
        <div className="mb-4 flex items-center justify-between gap-4">
          <div>
            <p className="text-xs font-bold uppercase tracking-[0.18em] text-orange-700">Vision assistant</p>
            <h2 className="text-2xl font-semibold text-slate-900">Ask AI from image</h2>
          </div>
          <button className="rounded-xl border border-slate-200 px-4 py-2 text-sm font-medium text-slate-700" onClick={onClose}>
            Close
          </button>
        </div>

        <div className="grid gap-4">
          <div>
            <label className="mb-2 block text-sm font-semibold text-slate-700">Select image</label>
            <input
              type="file"
              accept="image/*"
              onChange={(event) => setFile(event.target.files?.[0] || null)}
              className="w-full rounded-2xl border border-slate-200 bg-white px-4 py-3"
            />
          </div>

          {previewUrl ? (
            <div className="overflow-hidden rounded-2xl border border-slate-200">
              <img src={previewUrl} alt="Preview of uploaded image" className="max-h-60 w-full bg-slate-50 object-contain" />
            </div>
          ) : null}

          <div>
            <label className="mb-2 block text-sm font-semibold text-slate-700">Question</label>
            <textarea
              rows={4}
              value={question}
              onChange={(event) => setQuestion(event.target.value)}
              placeholder="Ask anything about this image (like ChatGPT)"
              className="w-full rounded-2xl border border-slate-200 bg-white px-4 py-3"
            />
          </div>

          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={handleSubmit}
              disabled={loading}
              className="rounded-2xl bg-orange-700 px-5 py-3 text-sm font-semibold text-white disabled:opacity-60"
            >
              {loading ? "Analyzing..." : "Ask AI"}
            </button>
            {error ? <span className="text-sm text-red-600">{error}</span> : null}
          </div>

          <div className="grid gap-3 rounded-2xl border border-slate-200 bg-slate-50 p-4">
            {!response && !loading ? (
              <div className="rounded-2xl bg-white p-4 text-sm text-slate-600">
                Upload an image and ask a question. The assistant will extract visible text, describe the image, and answer based on what it sees.
              </div>
            ) : null}

            {response ? (
              <>
                <div className="rounded-2xl bg-white p-4">
                  <div className="mb-2 text-xs font-bold uppercase tracking-[0.08em] text-orange-700">Answer</div>
                  <div className="text-sm leading-7 text-slate-700">{response.answer}</div>
                </div>
                <div className="rounded-2xl bg-white p-4">
                  <div className="mb-2 text-xs font-bold uppercase tracking-[0.08em] text-orange-700">Extracted text</div>
                  <div className="text-sm leading-7 text-slate-700">{response.text_found || "No clear text detected in the image."}</div>
                </div>
                <div className="rounded-2xl bg-white p-4">
                  <div className="mb-2 text-xs font-bold uppercase tracking-[0.08em] text-orange-700">Description</div>
                  <div className="text-sm leading-7 text-slate-700">{response.description}</div>
                </div>
                <div className="inline-flex w-fit rounded-full bg-orange-100 px-3 py-1 text-xs font-bold uppercase tracking-[0.08em] text-orange-800">
                  Confidence: {response.confidence}
                </div>
              </>
            ) : null}
          </div>
        </div>
      </div>
    </div>
  );
}
