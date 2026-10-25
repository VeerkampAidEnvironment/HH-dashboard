(() => {
  "use strict";

  const root = document.querySelector("[data-field-recovery]");
  if (!root) return;
  const config = JSON.parse(document.getElementById("field-recovery-config").textContent);
  const DB_NAME = "arfsa-ae-field-app";
  const PAUSE_KEY = "arfsa-field-recovery-paused";
  const STORE_NAMES = ["outbox", "followupResults", "meta", "drafts", "archive", "photoOutbox"];
  const $ = (selector) => root.querySelector(selector);
  const status = $("[data-recovery-status]");
  const exportButton = $("[data-export-recovery]");
  const retryButton = $("[data-recovery-retry]");
  const resumeButton = $("[data-recovery-resume]");
  const downloadStatus = $("[data-recovery-download]");
  let busy = false;
  let hasSnapshot = false;

  try {
    localStorage.setItem(PAUSE_KEY, "1");
    $("[data-recovery-pause]").textContent = "Uploads are paused in updated Field App windows in this browser. They stay paused until you choose Return to Field App and resume uploads.";
  } catch (_) {
    const notice = $("[data-recovery-pause]");
    notice.className = "field-alert field-alert-warning";
    notice.textContent = "Uploads cannot be paused in other windows. Close every other Field App window before exporting. This recovery page does not upload entries.";
  }

  const openExistingDatabase = async () => {
    // Enumerate where supported, and abort any attempted initial creation on
    // older browsers. Never create a database or upgrade an existing schema.
    if (typeof indexedDB.databases === "function") {
      const databases = await indexedDB.databases();
      if (!databases.some((item) => item.name === DB_NAME)) return null;
    }
    return new Promise((resolve, reject) => {
      const request = indexedDB.open(DB_NAME);
      let missing = false;
      let blocked = false;
      request.onupgradeneeded = () => {
        missing = true;
        request.transaction.abort();
      };
      request.onsuccess = () => {
        if (blocked) { request.result.close(); return; }
        request.result.onversionchange = () => request.result.close();
        resolve(request.result);
      };
      request.onerror = () => missing ? resolve(null) : reject(request.error);
      request.onblocked = () => {
        blocked = true;
        reject(new Error("Close other Field App windows, then choose Check again."));
      };
    });
  };

  const readSnapshot = async () => {
    const db = await openExistingDatabase();
    const data = Object.fromEntries(STORE_NAMES.map((name) => [name, []]));
    const stores = Object.fromEntries(STORE_NAMES.map((name) => [name, Boolean(db?.objectStoreNames.contains(name))]));
    if (!db) return { data, stores, databasePresent: false, databaseVersion: null };
    try {
      const names = STORE_NAMES.filter((name) => stores[name]);
      if (names.length) {
        // One transaction keeps pending payloads and their receipts consistent
        // if another browser window finishes a write while we are inspecting.
        await new Promise((resolve, reject) => {
          const transaction = db.transaction(names, "readonly");
          for (const name of names) {
            const request = transaction.objectStore(name).getAll();
            request.onsuccess = () => { data[name] = request.result; };
          }
          transaction.oncomplete = resolve;
          transaction.onabort = () => reject(transaction.error || new Error("Reading saved data was interrupted."));
          transaction.onerror = () => reject(transaction.error || new Error("Saved data could not be read."));
        });
      }
      return { data, stores, databasePresent: true, databaseVersion: db.version };
    } finally {
      db.close();
    }
  };

  const showSnapshot = (snapshot) => {
    const { outbox, followupResults } = snapshot.data;
    status.dataset.state = "ready";
    status.textContent = !snapshot.databasePresent
      ? "No Field App database exists in this browser for this website. Check the original browser, profile and website address."
      : outbox.length || followupResults.length
        ? `Read successfully: ${outbox.length} pending submissions and ${followupResults.length} saved follow-up results.`
        : "Read successfully: no pending submissions or saved follow-up results were found in this browser for this website.";
    if (snapshot.data.drafts.length || snapshot.data.archive.length || snapshot.data.photoOutbox.length) {
      status.textContent += ` Also retained: ${snapshot.data.drafts.length} drafts, ${snapshot.data.archive.length} full archived entries, ${snapshot.data.photoOutbox.length} visits awaiting photos.`;
    }
    if (snapshot.databasePresent && (!snapshot.stores.outbox || !snapshot.stores.followupResults)) {
      status.textContent += ` Missing saved-entry stores: ${["outbox", "followupResults"].filter((name) => !snapshot.stores[name]).join(", ")}. The existing database was left unchanged.`;
    }
    const groups = new Map();
    for (const store of ["outbox", "followupResults", "drafts", "archive", "photoOutbox"]) {
      for (const item of snapshot.data[store]) {
        const cbf = item?.cbf || "Unspecified CBF";
        const environment = item?.environment || "live";
        const key = JSON.stringify([cbf, environment]);
        if (!groups.has(key)) groups.set(key, { cbf, environment, outbox: 0, followupResults: 0, drafts: 0, archive: 0, photoOutbox: 0 });
        groups.get(key)[store]++;
      }
    }
    const rows = $("[data-recovery-groups]");
    rows.replaceChildren();
    for (const group of groups.values()) {
      const row = document.createElement("tr");
      for (const value of [group.cbf, group.environment, group.outbox, group.followupResults, group.drafts, group.archive, group.photoOutbox]) {
        const cell = document.createElement("td");
        cell.textContent = String(value);
        row.append(cell);
      }
      rows.append(row);
    }
    $("[data-recovery-summary]").hidden = !groups.size;
  };

  const inspect = async (download = false) => {
    if (busy) return;
    busy = true;
    hasSnapshot = false;
    exportButton.disabled = true;
    retryButton.disabled = true;
    resumeButton.disabled = true;
    downloadStatus.hidden = true;
    $("[data-recovery-summary]").hidden = true;
    status.dataset.state = "loading";
    status.textContent = "Reading this browser's saved data…";
    try {
      const snapshot = await readSnapshot();
      showSnapshot(snapshot);
      hasSnapshot = true;
      if (download) {
        const exportedAt = new Date().toISOString();
        const exportable = async (value) => {
          if (value instanceof Blob) return { name: value.name || "photo", type: value.type,
            data: await new Promise((resolve, reject) => { const reader = new FileReader(); reader.onload = () => resolve(reader.result); reader.onerror = reject; reader.readAsDataURL(value); }) };
          if (Array.isArray(value)) return Promise.all(value.map(exportable));
          if (value && typeof value === "object") return Object.fromEntries(await Promise.all(Object.entries(value).map(async ([key, item]) => [key, await exportable(item)])));
          return value;
        };
        const backup = {
          format: "arfsa-field-recovery", formatVersion: 1, exportedAt,
          source: {
            database: DB_NAME,
            databasePresent: snapshot.databasePresent,
            databaseVersion: snapshot.databaseVersion,
            appVersion: config.appVersion,
            origin: window.location.origin,
            deviceId: snapshot.data.meta.find((item) => item?.key === "deviceId")?.value || null,
            stores: snapshot.stores,
          },
          counts: { pending: snapshot.data.outbox.length, followupResults: snapshot.data.followupResults.length,
            drafts: snapshot.data.drafts.length, archive: snapshot.data.archive.length, photoOutbox: snapshot.data.photoOutbox.length },
          ...await exportable(snapshot.data),
        };
        const filename = `arfsa-field-recovery-${exportedAt.replace(/[:.]/g, "-")}.json`;
        const url = URL.createObjectURL(new Blob([JSON.stringify(backup, null, 2)], { type: "application/json" }));
        try {
          const link = document.createElement("a");
          link.href = url;
          link.download = filename;
          document.body.append(link);
          link.click();
          link.remove();
        } finally {
          setTimeout(() => URL.revokeObjectURL(url), 60000);
        }
        downloadStatus.textContent = `Download requested: ${filename}. Check Downloads for this file before resuming uploads. Saved entries are unchanged.`;
        downloadStatus.hidden = false;
      }
    } catch (_) {
      status.dataset.state = "error";
      status.textContent = hasSnapshot
        ? "Saved data was read, but the backup could not be downloaded. Check again and try exporting once more."
        : "Could not read this browser's saved data. This does not mean the entries were deleted. Close other Field App windows, then choose Check again. Do not clear browser storage.";
    } finally {
      exportButton.disabled = !hasSnapshot;
      retryButton.disabled = false;
      resumeButton.disabled = false;
      busy = false;
    }
  };

  exportButton.addEventListener("click", () => inspect(true));
  retryButton.addEventListener("click", () => inspect());
  resumeButton.addEventListener("click", (event) => {
    if (busy) return;
    try { localStorage.removeItem(PAUSE_KEY); }
    catch (_) {
      $("[data-recovery-pause]").textContent = "The upload pause could not be cleared. Please try returning to the Field App again.";
      return;
    }
    window.location.assign(event.currentTarget.dataset.appUrl);
  });
  inspect();
})();
