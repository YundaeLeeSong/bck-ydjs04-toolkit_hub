/* Modular frontend controller for PDF Studio (Split, Merge, Endorse). */
const PdfStudio = (() => {
  let stagedDocs = [];
  let mergeQueue = [];
  let previewDebounce = null;

  function formatBytes(bytes) {
    if (!bytes) return "0 B";
    const units = ["B", "KB", "MB", "GB"];
    let idx = 0;
    let val = bytes;
    while (val >= 1024 && idx < units.length - 1) {
      val /= 1024;
      idx += 1;
    }
    return `${val.toFixed(idx === 0 ? 0 : 1)} ${units[idx]}`;
  }

  function setAlert(elId, message, type = "info") {
    const el = document.getElementById(elId);
    if (!el) return;
    const cls = type === "error" ? "alert-danger" : (type === "success" ? "alert-success" : "alert-secondary");
    el.className = `alert ${cls} py-2 px-3 small mb-2`;
    el.textContent = message;
  }

  function renderResultLinks(elId, message, urls, zipUrl) {
    const el = document.getElementById(elId);
    if (!el) return;
    el.className = "alert alert-success py-2 px-3 small mt-3";
    const linksHtml = (urls || [])
      .map((u) => {
        const name = decodeURIComponent(u.split("/").slice(-2, -1)[0] || "file.pdf");
        return `<a href="${u}" class="btn btn-sm btn-outline-success me-2 mb-1"><i class="bi bi-download me-1"></i>${name}</a>`;
      })
      .join("");
    const zipHtml = zipUrl
      ? `<a href="${zipUrl}" class="btn btn-sm btn-success fw-semibold me-2 mb-1"><i class="bi bi-file-earmark-zip me-1"></i>Download All (.zip)</a>`
      : "";
    el.innerHTML = `<div class="fw-semibold mb-2">${message}</div><div>${zipHtml}${linksHtml}</div>`;
  }

  async function refreshFiles() {
    try {
      const res = await fetch("/api/pdf/files");
      stagedDocs = await res.json();
      updateBadges();
      renderFilesList();
      renderSplitSelector();
      renderMergePanels();
      renderEndorseCheckboxes();
    } catch (err) {
      setAlert("pdfStageFeedback", `Failed to load PDF workspace: ${err.message}`, "error");
    }
  }

  function updateBadges() {
    const count = String(stagedDocs.length);
    for (const id of ["pdfStagedCount", "statPdfsCount", "hubPdfsCount"]) {
      const el = document.getElementById(id);
      if (el) el.textContent = count;
    }
  }

  function renderFilesList() {
    const list = document.getElementById("pdfFilesList");
    if (!list) return;
    if (!stagedDocs.length) {
      list.innerHTML = `<div class="list-group-item text-muted small py-3 text-center">No PDF documents staged yet.</div>`;
      return;
    }
    list.innerHTML = stagedDocs
      .map(
        (doc) => `
      <div class="list-group-item d-flex flex-wrap justify-content-between align-items-center gap-2 py-2">
        <div class="d-flex align-items-center gap-2">
          <i class="bi bi-file-earmark-pdf text-danger fs-5"></i>
          <div>
            <div class="fw-semibold small">${doc.filename}</div>
            <div class="text-muted" style="font-size:0.75rem;">
              ${doc.page_count} page(s) &middot; ${formatBytes(doc.size_bytes)} &middot; <code>${doc.pdf_uid}</code>
            </div>
          </div>
        </div>
        <div class="btn-group btn-group-sm">
          <a href="/api/pdf/files/${encodeURIComponent(doc.filename)}/view" target="_blank" rel="noopener" class="btn btn-outline-secondary">
            <i class="bi bi-eye me-1"></i>View
          </a>
          <a href="/api/pdf/files/${encodeURIComponent(doc.filename)}/download" class="btn btn-outline-primary">
            <i class="bi bi-download"></i>
          </a>
          <button type="button" class="btn btn-outline-danger" onclick="PdfStudio.deletePdf('${doc.pdf_uid}')">
            <i class="bi bi-trash3"></i>
          </button>
        </div>
      </div>`
      )
      .join("");
  }

  function renderSplitSelector() {
    const sel = document.getElementById("pdfSplitSource");
    if (!sel) return;
    const prev = sel.value;
    if (!stagedDocs.length) {
      sel.innerHTML = `<option value="">-- Stage a PDF first --</option>`;
      return;
    }
    sel.innerHTML = stagedDocs
      .map((d) => `<option value="${d.filename}">${d.filename} (${d.page_count} pages)</option>`)
      .join("");
    if (prev && stagedDocs.some((d) => d.filename === prev)) sel.value = prev;
  }

  function renderMergePanels() {
    const pool = document.getElementById("pdfMergePool");
    const seq = document.getElementById("pdfMergeSequence");
    if (!pool || !seq) return;

    pool.innerHTML = stagedDocs.length
      ? stagedDocs
          .map(
            (d) => `
          <button type="button" class="list-group-item list-group-item-action d-flex justify-content-between align-items-center small py-2"
                  onclick="PdfStudio.addToMerge('${d.filename.replace(/'/g, "\\'")}')">
            <span><i class="bi bi-plus-circle text-primary me-2"></i>${d.filename}</span>
            <span class="badge bg-light text-secondary border">${d.page_count}p</span>
          </button>`
          )
          .join("")
      : `<div class="list-group-item text-muted small text-center py-3">No staged PDFs</div>`;

    seq.innerHTML = mergeQueue.length
      ? mergeQueue
          .map(
            (name, idx) => `
          <div class="list-group-item d-flex justify-content-between align-items-center small py-2">
            <span><strong>${idx + 1}.</strong> ${name}</span>
            <div class="btn-group btn-group-sm">
              <button type="button" class="btn btn-outline-secondary" onclick="PdfStudio.moveMergeItem(${idx}, -1)"><i class="bi bi-arrow-up"></i></button>
              <button type="button" class="btn btn-outline-secondary" onclick="PdfStudio.moveMergeItem(${idx}, 1)"><i class="bi bi-arrow-down"></i></button>
              <button type="button" class="btn btn-outline-danger" onclick="PdfStudio.removeMergeItem(${idx})"><i class="bi bi-x"></i></button>
            </div>
          </div>`
          )
          .join("")
      : `<div class="list-group-item text-muted small text-center py-3">Click PDFs on the left to build merge order</div>`;
  }

  function renderEndorseCheckboxes() {
    const box = document.getElementById("pdfEndorseCheckboxes");
    if (!box) return;
    if (!stagedDocs.length) {
      box.innerHTML = `<div class="text-muted small text-center py-2">No staged PDFs available.</div>`;
      return;
    }
    box.innerHTML = stagedDocs
      .map(
        (d, i) => `
      <div class="form-check small">
        <input class="form-check-input pdf-endorse-check" type="checkbox" value="${d.filename}" id="endorseChk_${i}">
        <label class="form-check-label" for="endorseChk_${i}">${d.filename} (${d.page_count} pages)</label>
      </div>`
      )
      .join("");
  }

  async function uploadSelected() {
    const input = document.getElementById("pdfUploadInput");
    if (!input || !input.files.length) {
      setAlert("pdfStageFeedback", "Choose one or more .pdf files first.", "error");
      return;
    }
    const fd = new FormData();
    for (const f of input.files) fd.append("files", f);
    const res = await fetch("/api/pdf/stage", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) {
      setAlert("pdfStageFeedback", data.error || "Upload failed.", "error");
      return;
    }
    input.value = "";
    setAlert("pdfStageFeedback", data.message, "success");
    await refreshFiles();
  }

  async function stagePath() {
    const input = document.getElementById("pdfPathInput");
    const path = (input ? input.value : "").trim();
    if (!path) {
      setAlert("pdfStageFeedback", "Enter a local PDF file path.", "error");
      return;
    }
    const res = await fetch("/api/pdf/stage", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path }),
    });
    const data = await res.json();
    if (!res.ok) {
      setAlert("pdfStageFeedback", data.error || "Staging failed.", "error");
      return;
    }
    input.value = "";
    setAlert("pdfStageFeedback", data.message, "success");
    await refreshFiles();
  }

  async function deletePdf(uid) {
    const res = await fetch(`/api/pdf/files/${encodeURIComponent(uid)}`, { method: "DELETE" });
    if (res.ok) await refreshFiles();
  }

  function toggleSplitMode() {
    const mode = document.getElementById("pdfSplitMode").value;
    document.getElementById("splitCutPointsPanel").classList.toggle("d-none", mode !== "cut_points");
    document.getElementById("splitPageRangesPanel").classList.toggle("d-none", mode !== "page_ranges");
  }

  function addCutPointRow(pageVal = "", suffixVal = "") {
    const container = document.getElementById("splitCutPointsRows");
    if (!container) return;
    const row = document.createElement("div");
    row.className = "input-group input-group-sm cut-point-row";
    row.innerHTML = `
      <span class="input-group-text">Start Page</span>
      <input type="number" class="form-control cut-page-input" min="1" placeholder="e.g. 4" value="${pageVal}">
      <span class="input-group-text">Suffix</span>
      <input type="text" class="form-control cut-suffix-input" placeholder="e.g. _part2" value="${suffixVal}">
      <button type="button" class="btn btn-outline-danger" onclick="this.parentElement.remove()"><i class="bi bi-x"></i></button>`;
    container.appendChild(row);
  }

  function addPageRangeRow(startVal = "", endVal = "", suffixVal = "") {
    const container = document.getElementById("splitPageRangesRows");
    if (!container) return;
    const row = document.createElement("div");
    row.className = "input-group input-group-sm page-range-row";
    row.innerHTML = `
      <span class="input-group-text">Start</span>
      <input type="number" class="form-control range-start-input" min="1" placeholder="1" value="${startVal}">
      <span class="input-group-text">End</span>
      <input type="number" class="form-control range-end-input" min="1" placeholder="3" value="${endVal}">
      <span class="input-group-text">Suffix</span>
      <input type="text" class="form-control range-suffix-input" placeholder="optional" value="${suffixVal}">
      <button type="button" class="btn btn-outline-danger" onclick="this.parentElement.remove()"><i class="bi bi-x"></i></button>`;
    container.appendChild(row);
  }

  async function runSplit() {
    const filename = document.getElementById("pdfSplitSource").value;
    const mode = document.getElementById("pdfSplitMode").value;
    const target_filename = document.getElementById("pdfSplitTarget").value.trim();
    const stage_output = document.getElementById("pdfSplitStageOutput").checked;
    const payload = { filename, mode, target_filename, stage_output };

    if (mode === "cut_points") {
      payload.cut_points = Array.from(document.querySelectorAll(".cut-point-row"))
        .map((row) => ({
          page: parseInt(row.querySelector(".cut-page-input").value, 10),
          suffix: row.querySelector(".cut-suffix-input").value.trim(),
        }))
        .filter((p) => !Number.isNaN(p.page));
    } else {
      payload.page_ranges = Array.from(document.querySelectorAll(".page-range-row"))
        .map((row) => ({
          start: parseInt(row.querySelector(".range-start-input").value, 10),
          end: parseInt(row.querySelector(".range-end-input").value, 10),
          suffix: row.querySelector(".range-suffix-input").value.trim(),
        }))
        .filter((r) => !Number.isNaN(r.start) && !Number.isNaN(r.end));
      payload.include_remaining = document.getElementById("pdfSplitIncludeRemaining").checked;
    }

    const res = await fetch("/api/pdf/split", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      setAlert("pdfSplitResult", data.error || "PDF split failed.", "error");
      return;
    }
    renderResultLinks("pdfSplitResult", data.message, data.download_urls, data.zip_download_url);
    if (stage_output) await refreshFiles();
  }

  function addToMerge(name) {
    mergeQueue.push(name);
    renderMergePanels();
  }

  function moveMergeItem(idx, delta) {
    const next = idx + delta;
    if (next < 0 || next >= mergeQueue.length) return;
    [mergeQueue[idx], mergeQueue[next]] = [mergeQueue[next], mergeQueue[idx]];
    renderMergePanels();
  }

  function removeMergeItem(idx) {
    mergeQueue.splice(idx, 1);
    renderMergePanels();
  }

  function shuffleMergeQueue() {
    for (let i = mergeQueue.length - 1; i > 0; i -= 1) {
      const j = Math.floor(Math.random() * (i + 1));
      [mergeQueue[i], mergeQueue[j]] = [mergeQueue[j], mergeQueue[i]];
    }
    renderMergePanels();
  }

  function clearMergeQueue() {
    mergeQueue = [];
    renderMergePanels();
  }

  async function runMerge() {
    const target_filename = document.getElementById("pdfMergeTarget").value.trim();
    const stage_output = document.getElementById("pdfMergeStageOutput").checked;
    const res = await fetch("/api/pdf/merge", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ filenames: mergeQueue, target_filename, stage_output }),
    });
    const data = await res.json();
    if (!res.ok) {
      setAlert("pdfMergeResult", data.error || "PDF merge failed.", "error");
      return;
    }
    renderResultLinks("pdfMergeResult", data.message, [data.download_url], null);
    if (stage_output) await refreshFiles();
  }

  function refreshStampPreview() {
    clearTimeout(previewDebounce);
    previewDebounce = setTimeout(() => {
      const text = encodeURIComponent(document.getElementById("pdfStampText").value || "ENDORSED");
      const color = encodeURIComponent(document.getElementById("pdfStampColor").value || "red");
      const rotation = encodeURIComponent(document.getElementById("pdfStampRotation").value || "-25");
      const img = document.getElementById("pdfStampPreviewImg");
      if (img) img.src = `/api/pdf/stamp-preview?text=${text}&color=${color}&rotation=${rotation}&_t=${Date.now()}`;
    }, 150);
  }

  function toggleCustomPages() {
    const scope = document.getElementById("pdfStampScope").value;
    document.getElementById("pdfStampCustomPages").disabled = scope !== "custom";
  }

  async function runEndorse() {
    const filenames = Array.from(document.querySelectorAll(".pdf-endorse-check:checked")).map((c) => c.value);
    const payload = {
      filenames,
      stamp_text: document.getElementById("pdfStampText").value.trim(),
      color: document.getElementById("pdfStampColor").value,
      rotation: parseInt(document.getElementById("pdfStampRotation").value, 10) || -25,
      stamp_scale: parseFloat(document.getElementById("pdfStampScale").value) || 0.8,
      margin_inch: parseFloat(document.getElementById("pdfStampMargin").value) || 0.15,
      page_scope: document.getElementById("pdfStampScope").value,
      custom_pages: document.getElementById("pdfStampCustomPages").value.trim(),
      stage_output: document.getElementById("pdfEndorseStageOutput").checked,
    };
    const res = await fetch("/api/pdf/endorse", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      setAlert("pdfEndorseResult", data.error || "PDF endorsement failed.", "error");
      return;
    }
    renderResultLinks("pdfEndorseResult", data.message, data.download_urls, data.zip_download_url);
    if (payload.stage_output) await refreshFiles();
  }

  document.addEventListener("DOMContentLoaded", () => {
    if (document.getElementById("pdfFilesList")) {
      addCutPointRow("2", "_part2");
      addPageRangeRow("1", "2", "_part01");
      refreshFiles();
    }
  });

  return {
    refreshFiles,
    uploadSelected,
    stagePath,
    deletePdf,
    toggleSplitMode,
    addCutPointRow,
    addPageRangeRow,
    runSplit,
    addToMerge,
    moveMergeItem,
    removeMergeItem,
    shuffleMergeQueue,
    clearMergeQueue,
    runMerge,
    refreshStampPreview,
    toggleCustomPages,
    runEndorse,
  };
})();
