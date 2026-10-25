// Answers and attachments have independent receipts. No network response alone
// is permission to delete the only full local copy.
window.arfsaFieldTransport = (config, paused) => {
  const encoder = new TextEncoder();
  const digest = async (text) => Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", encoder.encode(text))))
    .map((byte) => byte.toString(16).padStart(2, "0")).join("");
  const refreshSession = async () => {
    try {
      const response = await fetch(config.sessionUrl, { credentials: "same-origin", cache: "no-store", signal: AbortSignal.timeout(20000), headers: { Accept: "application/json" } });
      if (!response.ok || response.redirected) {
        const error = new Error(response.status === 401 || response.redirected
          ? "Your sign-in has expired. Sign in online in this browser, then retry. Saved entries and drafts remain on this tablet."
          : `Could not check sign-in (HTTP ${response.status}). Saved entries remain on this tablet.`);
        error.retryable = response.status >= 500 || response.status === 429;
        throw error;
      }
      const session = await response.json();
      if (session.username !== config.username || session.environment !== config.environment || session.assignedCbf !== config.assignedCbf) {
        throw new Error("The signed-in account or mode changed. Reopen the Field App. Your saved entries and drafts have not been deleted.");
      }
      config.csrfToken = session.csrfToken;
    } catch (error) {
      error.retryable ||= error instanceof TypeError || error.name === "AbortError" || error.name === "TimeoutError";
      throw error;
    }
  };
  const post = async (url, body) => {
    let refreshed = false;
    for (let attempt = 0; attempt < 3; attempt += 1) {
      if (paused()) throw new Error("Uploads paused for recovery.");
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 120000);
      try {
        const response = await fetch(url, { method: "POST", credentials: "same-origin", signal: controller.signal,
          headers: { "Content-Type": "application/json", Accept: "application/json", "X-CSRF-Token": config.csrfToken },
          body: JSON.stringify(body) });
        const payload = await response.json().catch(() => ({}));
        if (response.status === 400 && payload.code === "invalid_csrf" && !refreshed) {
          refreshed = true;
          await refreshSession();
          attempt -= 1;
          continue;
        }
        if (response.status === 401 || response.redirected) throw new Error("Your sign-in has expired. Sign in online in this browser, then retry. Saved entries remain on this tablet.");
        if (!response.ok) {
          const error = new Error(payload.error || `Server returned HTTP ${response.status}. The entry remains on the tablet.`);
          error.retryable = response.status >= 500 || response.status === 429;
          throw error;
        }
        return payload;
      } catch (error) {
        error.retryable ||= error instanceof TypeError || error.name === "AbortError";
        if (!error.retryable || attempt === 2 || !navigator.onLine) throw error;
        await new Promise((resolve) => setTimeout(resolve, 500 * (2 ** attempt)));
      } finally { clearTimeout(timeout); }
    }
  };
  const prepare = async (submission) => {
    const core = structuredClone(submission);
    for (const key of ["status", "error", "syncError", "summary", "beneficiaryName"]) delete core[key];
    const photos = [];
    for (const [question, answer] of Object.entries(core.answers || {})) {
      if (!Array.isArray(answer) || !answer.some((item) => item && typeof item === "object" && item.data)) continue;
      for (const [slot, photo] of answer.entries()) {
        photos.push({ question, slot, name: String(photo.name || "photo").slice(0, 255), photoHash: await digest(photo.data) });
      }
      core.answers[question] = [];
    }
    if (photos.length) core.pendingPhotos = photos;
    const wire = JSON.stringify(core);
    return { wire, bytes: encoder.encode(JSON.stringify(wire)).length, hash: await digest(wire), photos };
  };
  const chunks = async (wire, context, purpose) => {
    const bytes = encoder.encode(wire);
    const hash = await digest(wire);
    const submission = JSON.parse(wire);
    const totalParts = Math.ceil(bytes.length / (256 * 1024));
    let uploadId;
    let received = new Set();
    for (let index = 0; index < totalParts; index += 1) {
      if (received.has(index)) continue;
      const part = bytes.subarray(index * 256 * 1024, (index + 1) * 256 * 1024);
      let binary = "";
      for (let start = 0; start < part.length; start += 8192) binary += String.fromCharCode(...part.subarray(start, start + 8192));
      const payload = await post(config.chunkUrl, { ...context, purpose, submissionId: submission.id,
        payloadHash: hash, totalBytes: bytes.length, totalParts, index, data: btoa(binary) });
      if (payload.result) return { results: [payload.result] };
      if (!payload.ok || !payload.uploadId || !Array.isArray(payload.received)) throw new Error("Server did not confirm this upload part. The entry remains saved.");
      uploadId = payload.uploadId;
      received = new Set(payload.received);
    }
    return post(config.completeUrl, { ...context, purpose, uploadId });
  };
  const send = async (prepared, context) => prepared.length === 1 && prepared[0].bytes > 512 * 1024
    ? chunks(prepared[0].wire, context, "answers")
    : post(config.syncUrl, { ...context, encodedSubmissions: prepared.map((item) => item.wire) });
  const sendPhoto = async (archive, manifest, context) => {
    const photo = archive.answers?.[manifest.question]?.[manifest.slot];
    if (!photo?.data || await digest(photo.data) !== manifest.photoHash) throw new Error("The original photo could not be verified. Its saved copy has not been deleted.");
    const id = `photo-${await digest(`${archive.id}:${manifest.question}:${manifest.slot}:${manifest.photoHash}`)}`;
    const wire = JSON.stringify({ id, visitId: archive.id, eventId: archive.eventId, environment: context.environment,
      question: manifest.question, slot: manifest.slot, photo: { ...photo, name: manifest.name } });
    const payload = await chunks(wire, context, "photo");
    const receipt = payload.results?.[0];
    if (payload.results?.length !== 1 || receipt.id !== id || !["accepted", "duplicate"].includes(receipt.status)
        || receipt.eventId !== archive.eventId || receipt.payloadHash !== await digest(wire)) {
      throw new Error(payload.error || receipt?.message || "The server has not confirmed this photo. It remains saved on this tablet.");
    }
    return receipt;
  };
  return { prepare, send, sendPhoto, refreshSession };
};
