(() => {
  "use strict";
  const root = document.querySelector("[data-recovery-import]");
  if (!root) return;
  const config = JSON.parse(document.getElementById("recovery-import-config").textContent);
  const $ = (selector) => root.querySelector(selector);
  const fileInput = $("[data-import-file]");
  const previewButton = $("[data-import-preview]");
  const startButton = $("[data-import-start]");
  const stopButton = $("[data-import-stop]");
  let backup = null;
  let entries = [];
  let busy = false;
  let pauseRequested = false;

  const showStatus = (message, tone = "info") => {
    const node = $("[data-import-status]");
    node.textContent = message;
    node.className = `field-alert field-alert-${tone}`;
  };
  const pending = () => entries.filter((item) => ["ready", "unconfirmed"].includes(item.status));
  const updateControls = () => {
    fileInput.disabled = busy || config.testing;
    previewButton.disabled = busy || !backup || !entries.length || config.testing;
    startButton.disabled = busy || !pending().length || config.testing;
    startButton.textContent = entries.some((item) => item.status === "unconfirmed") ? "Retry remaining entries" : "Import ready entries";
    stopButton.hidden = !busy || !entries.some((item) => item.status === "sending");
    stopButton.disabled = pauseRequested;
  };
  const render = () => {
    const rows = $("[data-import-rows]");
    rows.replaceChildren();
    const labels = { ready: "Ready", accepted: "Saved on server", duplicate: "Already on server", rejected: "Needs attention", unconfirmed: "Receipt unconfirmed", sending: "Uploading…" };
    for (const item of entries) {
      const row = document.createElement("tr");
      row.dataset.importId = item.submission.id;
      row.dataset.importState = item.status;
      const values = [item.submission.cbf, item.serverName || item.submission.beneficiaryName || item.submission.summary || "Attendance",
        item.submission.eventDate, item.photos, `${(item.bytes / 1024 / 1024).toFixed(1)} MB`];
      for (const value of values) {
        const cell = document.createElement("td");
        cell.textContent = String(value ?? "");
        row.append(cell);
      }
      const cell = document.createElement("td");
      const title = document.createElement("strong");
      title.textContent = labels[item.status] || "Awaiting preview";
      const detail = document.createElement("p");
      detail.textContent = item.message || "";
      if (item.eventId) detail.textContent += ` Server event: ${item.eventId}.`;
      cell.append(title, detail);
      row.append(cell);
      rows.append(row);
    }
    const count = (status) => entries.filter((item) => item.status === status).length;
    $("[data-import-summary]").textContent = `${count("accepted")} newly saved · ${count("duplicate")} already on server · ${count("rejected")} needing attention · ${pending().length} remaining`;
    $("[data-import-review]").hidden = !entries.length;
    updateControls();
  };

  const api = async (url, body) => {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 120000);
    try {
      const response = await fetch(url, {
        method: "POST", credentials: "same-origin", signal: controller.signal,
        headers: { "Content-Type": "application/json", Accept: "application/json", "X-CSRF-Token": config.csrfToken },
        body: JSON.stringify(body),
      });
      const payload = await response.json().catch(() => ({}));
      if (response.status === 401 || response.redirected) throw new Error("Your sign-in expired. Sign in, reload this page, and select the same backup. Saved entries will be detected by their original IDs.");
      if (!response.ok) throw new Error(payload.error || `The server returned HTTP ${response.status}. Reload the page and preview this backup again.`);
      return payload;
    } catch (error) {
      if (error.name === "AbortError") throw new Error("Server receipt was not confirmed within two minutes. Preview or retry the same entry; it may already be saved.");
      if (error instanceof TypeError) throw new Error("The connection failed before receipt was confirmed. Preview or retry the same backup to check what was saved.");
      throw error;
    } finally { clearTimeout(timer); }
  };

  fileInput.addEventListener("change", async () => {
    backup = null;
    entries = [];
    $("[data-import-file-summary]").textContent = "";
    render();
    const file = fileInput.files[0];
    if (!file) return;
    busy = true;
    updateControls();
    showStatus("Reading recovery backup on this computer…");
    try {
      if (file.size > 200 * 1024 * 1024) throw new Error("This backup is larger than 200 MB. Keep it for investigation before importing.");
      const candidate = JSON.parse(await file.text());
      if (!candidate || candidate.format !== "arfsa-field-recovery" || candidate.formatVersion !== 1 || !Array.isArray(candidate.outbox)) throw new Error("Choose a valid Field App recovery JSON file.");
      if (candidate.source?.origin !== window.location.origin) throw new Error("This backup comes from a different website. Open its original server to import it.");
      if (typeof candidate.source.deviceId !== "string" || !candidate.source.deviceId.trim()) throw new Error("This backup has no original tablet ID. Keep it for investigation.");
      if (candidate.outbox.length > 1000) throw new Error("This backup has more than 1000 pending entries. Keep it for investigation before importing.");
      const seen = new Set();
      for (const submission of candidate.outbox) {
        if (!submission || typeof submission !== "object" || typeof submission.id !== "string" || seen.has(submission.id)) throw new Error("The backup contains invalid or repeated submission IDs. Keep it for investigation.");
        seen.add(submission.id);
        const photos = Object.values(submission.answers || {}).flat().filter((value) => value && typeof value === "object" && typeof value.data === "string").length;
        entries.push({ submission, photos, bytes: new Blob([JSON.stringify(submission)]).size, status: "unchecked", message: "" });
      }
      backup = candidate;
      $("[data-import-file-summary]").textContent = `${file.name}: ${entries.length} pending entries. ${Array.isArray(candidate.followupResults) ? candidate.followupResults.length : 0} saved result summaries will be excluded.`;
      showStatus(entries.length ? "File read. Preview against the server before importing." : "This backup contains no pending submissions. Result summaries alone cannot reconstruct original questionnaires.", entries.length ? "info" : "warning");
    } catch (error) {
      entries = [];
      $("[data-import-file-summary]").textContent = "";
      showStatus(error instanceof SyntaxError ? "This file could not be parsed as JSON. Select the original recovery backup." : error.message, "error");
    } finally { busy = false; render(); }
  });

  previewButton.addEventListener("click", async () => {
    if (busy || !backup || !entries.length) return;
    busy = true;
    updateControls();
    showStatus("Checking submission IDs and beneficiary assignments on the Live server…");
    try {
      const payload = await api(config.previewUrl, {
        source: backup.source,
        submissions: entries.map(({ submission }) => ({
          id: submission.id, cbf: submission.cbf, environment: submission.environment || "live", type: submission.type,
          eventDate: submission.eventDate, recordId: submission.recordId,
          recordIds: Array.isArray(submission.entries) ? submission.entries.map((item) => item?.recordId) : [],
          hasPayload: submission.type === "centralized" ? Boolean(submission.entries?.length) : Boolean(submission.answers && typeof submission.answers === "object" || submission.responses?.length),
        })),
      });
      if (!Array.isArray(payload.results) || payload.results.length !== entries.length) throw new Error("The server did not return a complete preview. Try previewing again.");
      const results = new Map(payload.results.map((item) => [item.id, item]));
      if (entries.some((item) => !["ready", "duplicate", "rejected"].includes(results.get(item.submission.id)?.status))) throw new Error("The server returned an invalid preview. Try previewing again.");
      for (const item of entries) {
        const result = results.get(item.submission.id);
        Object.assign(item, { status: result.status, message: result.message, serverName: result.beneficiaryName, eventId: result.eventId });
      }
      showStatus("Preview complete. Review the CBFs and visit dates, then import ready entries.", "success");
    } catch (error) { showStatus(error.message, "error"); }
    finally { busy = false; render(); }
  });

  startButton.addEventListener("click", async () => {
    if (busy || !pending().length) return;
    busy = true;
    pauseRequested = false;
    const queue = pending();
    try {
      for (let index = 0; index < queue.length; index++) {
        if (pauseRequested) break;
        const item = queue[index];
        item.status = "sending";
        item.message = "Keep this page open until the server confirms receipt.";
        render();
        showStatus(`Uploading visit ${index + 1} of ${queue.length}: ${item.submission.beneficiaryName || item.submission.summary || item.submission.id}…`);
        try {
          const payload = await api(config.importUrl, { source: backup.source, submission: item.submission });
          const result = payload.result;
          if (!result || result.id !== item.submission.id || !["accepted", "duplicate", "rejected"].includes(result.status)
              || (result.status !== "rejected" && !result.eventId)) throw new Error("The server returned an incomplete confirmation. Preview or retry this backup to check what was saved.");
          Object.assign(item, { status: result.status, message: result.message, eventId: result.eventId });
        } catch (error) {
          item.status = "unconfirmed";
          item.message = error.message;
          showStatus(error.message, "warning");
          return;
        }
      }
      showStatus(pauseRequested ? "Import paused. Confirmed entries remain saved; you can import the remaining entries later."
        : entries.some((item) => item.status === "rejected") ? "Import finished with entries needing attention. Read their server messages; keep the backup."
          : "Every pending entry in this backup is now confirmed on the server.", entries.some((item) => item.status === "rejected") ? "warning" : "success");
    } finally { busy = false; render(); }
  });
  stopButton.addEventListener("click", () => { pauseRequested = true; updateControls(); });
  window.addEventListener("beforeunload", (event) => {
    if (busy) { event.preventDefault(); event.returnValue = ""; }
  });
  if (config.testing) showStatus("Exit the testing environment to import Live recovery data.", "warning");
  updateControls();
})();
