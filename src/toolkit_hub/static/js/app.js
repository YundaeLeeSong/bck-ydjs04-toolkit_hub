// [Application state and persistence]
//
// Synchronizes studio work state (target_filename, stage_all_flag, and partition_points)
// directly with the SQLite database via /api/media/<identifier>/state while caching the
// active chosenFilename in localStorage for instant cross-page restoration.
const STUDIO_ACTIVE_FILE_KEY = "toolkit_hub_active_media_v1"; // active media filename key
const MERGE_STATE_KEY = "toolkit_hub_merge_state_v1"; // merge sequence persistence key
let isArchiveView = false; // archive filter flag
let queueItems = []; // youtube queue records
let localFiles = []; // persisted media_objects records from SQLite
let chosenFilename = ""; // currently chosen file in Partition Studio Step 1
let chosenMediaDuration = 0; // total seconds of chosen media file
let partitionPoints = []; // array of { id, point_uid, time, stage } cut points
let stageAllFlag = false; // section-level flag to also stage partitioned clips (default false)
let nextPointId = 1; // unique client identifier counter for partition markers
let draggingMarkerId = null; // id of marker currently being dragged
let isDraggingPlayhead = false; // playhead scrub flag
let stateSyncTimer = null; // debounce timer for persisting work state to SQLite

// [Merge Studio state]
//
// Tracks the selected media type filter, ordered filenames in the merge sequence, and drag index.
let mergeSelectedTypeKey = ""; // e.g. 'video:mp4' or 'audio:mp3'
let mergeSequenceNames = []; // ordered list of filenames chosen for merging
let draggingMergeIndex = null; // source index during drag-and-drop reordering

// [Time & Schedule Manager state]
//
// Tracks registered tutoring students, scheduled sessions, detected browser IANA timezone,
// and the active student selected in the HTML Email Progress Report Composer.
let schedulerStudents = []; // persisted student records (std_<12-hex>)
let schedulerSessions = []; // persisted session schedule records (sch_<12-hex>)
let activeReportStudentId = null; // student id active in email report preview
let detectedLocalTimezone = "America/New_York"; // browser local IANA timezone
let isSchedulesArchiveView = false; // YouTube-queue-style Active vs Archive view flag for schedules
let isStudentsArchiveView = false; // YouTube-queue-style Active vs Archive view flag for students

function saveMergeStudioState() {
  try {
    const targetInput = document.getElementById("mergeTargetFilenameInput");
    const stageFlag = document.getElementById("mergeStageOutputFlag");
    localStorage.setItem(MERGE_STATE_KEY, JSON.stringify({
      typeKey: mergeSelectedTypeKey,
      sequence: mergeSequenceNames,
      targetFilename: targetInput ? targetInput.value : "",
      stageOutput: stageFlag ? Boolean(stageFlag.checked) : false
    }));
  } catch (e) { }
}

function restoreMergeStudioState() {
  try {
    const raw = localStorage.getItem(MERGE_STATE_KEY);
    if (!raw) return;
    const data = JSON.parse(raw);
    mergeSelectedTypeKey = data.typeKey || "";
    mergeSequenceNames = Array.isArray(data.sequence) ? data.sequence : [];
    const targetInput = document.getElementById("mergeTargetFilenameInput");
    if (targetInput && data.targetFilename !== undefined) {
      targetInput.value = data.targetFilename;
    }
    const stageFlag = document.getElementById("mergeStageOutputFlag");
    if (stageFlag && data.stageOutput !== undefined) {
      stageFlag.checked = Boolean(data.stageOutput);
    }
  } catch (e) { }
}

// [Persist work state to SQLite database]
//
// Sends a debounced PUT request to /api/media/<filename>/state so cut points,
// stage flags, and target_filename are stored durably in the SQLite database.
function scheduleDatabaseStateSync() {
  if (!chosenFilename) return;
  try {
    localStorage.setItem(STUDIO_ACTIVE_FILE_KEY, chosenFilename);
  } catch (e) { }

  const chosenObj = localFiles.find(f => f.name === chosenFilename);
  const targetInput = document.getElementById("targetFilenameInput");
  const currentTarget = targetInput ? targetInput.value : "";

  if (chosenObj) {
    chosenObj.target_filename = currentTarget;
    chosenObj.stage_all_flag = Boolean(stageAllFlag);
    chosenObj.partition_points = partitionPoints.map(p => ({
      id: p.id,
      point_uid: p.point_uid || null,
      time: p.time,
      stage: Boolean(p.stage)
    }));
  }

  if (stateSyncTimer) clearTimeout(stateSyncTimer);
  const targetFileToSync = chosenFilename;
  const payload = {
    target_filename: currentTarget,
    stage_all_flag: Boolean(stageAllFlag),
    partition_points: partitionPoints.map(p => ({
      point_uid: p.point_uid || undefined,
      time: p.time,
      stage: Boolean(p.stage)
    }))
  };

  stateSyncTimer = setTimeout(async () => {
    try {
      const res = await fetch(`/api/media/${encodeURIComponent(targetFileToSync)}/state`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      if (res.ok) {
        const data = await res.json();
        if (data.media_object && Array.isArray(data.media_object.partition_points)) {
          data.media_object.partition_points.forEach(savedPt => {
            const match = partitionPoints.find(p => Math.abs(p.time - savedPt.time) < 0.05);
            if (match && savedPt.point_uid) {
              match.point_uid = savedPt.point_uid;
            }
          });
        }
      }
    } catch (err) {
      console.error("Failed to sync media state to database", err);
    } finally {
      stateSyncTimer = null;
    }
  }, 250);
}

// [Load persisted work state from SQLite Media Object record]
//
// Restores target_filename, stage_all_flag, and partition_points from the database record.
function restoreFileStudioStateFromDb(mediaObj) {
  const targetInput = document.getElementById("targetFilenameInput");
  const stageAllCheckbox = document.getElementById("stageAllCutPointsFlag");

  if (mediaObj) {
    if (targetInput) targetInput.value = mediaObj.target_filename || "";
    stageAllFlag = Boolean(mediaObj.stage_all_flag);
    if (stageAllCheckbox) stageAllCheckbox.checked = stageAllFlag;
    partitionPoints = Array.isArray(mediaObj.partition_points)
      ? mediaObj.partition_points.map(pt => ({
        id: nextPointId++,
        point_uid: pt.point_uid || null,
        time: Number(pt.time) || 1,
        stage: Boolean(pt.stage)
      }))
      : [];
  } else {
    if (targetInput) targetInput.value = "";
    stageAllFlag = false;
    if (stageAllCheckbox) stageAllCheckbox.checked = false;
    partitionPoints = [];
  }
}

// [Duration formatting]
//
// Converts duration seconds into a zero-padded HH:MM:SS string.
function formatDuration(seconds) {
  if (seconds === null || seconds === undefined || Number.isNaN(seconds)) return "--:--:--";
  const total = Math.max(0, Math.floor(seconds)); // integer seconds
  const hrs = String(Math.floor(total / 3600)).padStart(2, "0"); // hours
  const mins = String(Math.floor((total % 3600) / 60)).padStart(2, "0"); // minutes
  const secs = String(total % 60).padStart(2, "0"); // seconds
  return `${hrs}:${mins}:${secs}`;
}

// [Size formatting]
//
// Formats a raw byte count into human-readable MB or KB units.
function formatSize(bytes) {
  if (!bytes) return "0 KB";
  const mb = bytes / (1024 * 1024); // megabytes
  return mb >= 1 ? `${mb.toFixed(1)} MB` : `${(bytes / 1024).toFixed(1)} KB`;
}

// [Status banner]
//
// Updates a feedback message container with semantic styling.
function setFeedback(elementId, message, tone) {
  const el = document.getElementById(elementId); // target banner
  if (!el) return;
  if (!message) {
    el.textContent = "";
    el.className = "small mt-2 d-none";
    return;
  }
  const toneClass = tone === "error"
    ? "text-danger fw-semibold"
    : tone === "success"
      ? "text-success fw-semibold"
      : "text-primary";
  el.className = `small mt-2 ${toneClass}`;
  el.textContent = message;
}

// [Active HTML5 media player helper]
//
// Returns the currently active <video> or <audio> element for the chosen file.
function getActivePlayer() {
  const chosen = localFiles.find(f => f.name === chosenFilename);
  if (!chosen) return null;
  return chosen.media_type === "video"
    ? document.getElementById("studioVideoPlayer")
    : document.getElementById("studioAudioPlayer");
}

// [Queue synchronization]
//
// Fetches the SQLite-backed YouTube URL queue from /api/queue.
async function fetchQueue() {
  try {
    const res = await fetch(`/api/queue?archived=${isArchiveView}`); // queue request
    queueItems = await res.json();
    if (document.getElementById("queueBody")) {
      renderQueue(queueItems);
    }
    const countEl = document.getElementById("statQueueCount");
    if (countEl) countEl.textContent = String(queueItems.length);
    const hubCountEl = document.getElementById("hubQueueCount");
    if (hubCountEl) hubCountEl.textContent = String(queueItems.length);
  } catch (err) {
    console.error(err);
  }
}

// [Queue rendering]
//
// Populates the YouTube queue table with unique queue_uid badges, format controls, and action buttons.
function renderQueue(items) {
  const body = document.getElementById("queueBody"); // table body
  if (!body) return;
  body.innerHTML = "";
  const selectAllEl = document.getElementById("selectAll");
  if (selectAllEl) selectAllEl.checked = false;

  if (items.length === 0) {
    body.innerHTML = "<tr><td colspan=\"5\" class=\"text-center py-4 text-muted\">No URLs in this queue view</td></tr>";
    return;
  }

  items.forEach(item => {
    const tr = document.createElement("tr"); // table row
    const title = item.title && item.title !== "Unknown Title" ? item.title : item.url;
    const uidBadge = item.queue_uid
      ? `<span class="badge bg-light text-secondary border font-monospace me-1">${item.queue_uid}</span>`
      : "";

    let statusBadge = "";
    if (item.status === "completed") {
      statusBadge = "<span class=\"status-badge status-completed\"><i class=\"bi bi-check-circle-fill\"></i>Completed</span>";
    } else if (item.status === "downloading") {
      statusBadge = "<span class=\"status-badge status-downloading\"><span class=\"spinner-border spinner-border-sm\" style=\"width:10px;height:10px;\"></span>Downloading</span>";
    } else if (item.status === "error") {
      statusBadge = "<span class=\"status-badge status-error\"><i class=\"bi bi-exclamation-triangle-fill\"></i>Error</span>";
    } else {
      statusBadge = "<span class=\"status-badge status-pending\">Pending</span>";
    }

    const formatControl = `
      <select class="form-select form-select-sm" style="width:88px;" onchange="updateFormatAndReset(${item.id}, this.value)">
        <option value="mp4" ${item.format_choice === "mp4" ? "selected" : ""}>MP4</option>
        <option value="mp3" ${item.format_choice === "mp3" ? "selected" : ""}>MP3</option>
        <option value="m4a" ${item.format_choice === "m4a" ? "selected" : ""}>M4A</option>
      </select>`;

    let primaryAction = "";
    if (item.status === "pending" || item.status === "error") {
      primaryAction = `<button class="btn btn-sm btn-primary px-2 py-1" onclick="startDownload(${item.id})">Download</button>`;
    } else if (item.status === "completed") {
      primaryAction = `<button class="btn-icon" title="Reset status to pending" onclick="resetItem(${item.id})"><i class="bi bi-arrow-counterclockwise"></i></button>`;
    }

    const archiveBtn = `
      <button class="btn-icon" title="${isArchiveView ? "Unarchive" : "Archive"}" onclick="updateArchive(${item.id}, ${isArchiveView ? 0 : 1})">
        <i class="bi bi-${isArchiveView ? "arrow-up-square" : "archive"}"></i>
      </button>`;

    const deleteBtn = `
      <button class="btn-icon btn-icon-danger" title="Remove from queue" onclick="deleteItem(${item.id})">
        <i class="bi bi-trash3"></i>
      </button>`;

    tr.innerHTML = `
      <td class="ps-3"><input type="checkbox" class="form-check-input row-checkbox" value="${item.id}"></td>
      <td>
        <div class="truncate-cell fw-medium" title="${title}">${uidBadge}${title}</div>
        <span class="url-subtext truncate-cell" title="${item.url}">${item.url}</span>
      </td>
      <td>${formatControl}</td>
      <td>${statusBadge}</td>
      <td class="text-end pe-3">
        <div class="d-inline-flex align-items-center gap-1">
          ${primaryAction}
          ${archiveBtn}
          ${deleteBtn}
        </div>
      </td>
    `;
    body.appendChild(tr);
  });
}

function toggleSelectAll() {
  const checked = document.getElementById("selectAll").checked; // header checkbox
  document.querySelectorAll(".row-checkbox").forEach(cb => { cb.checked = checked; });
}

function toggleView() {
  isArchiveView = !isArchiveView;
  document.getElementById("queueTitle").textContent = isArchiveView ? "Archived URL Queue" : "YouTube URL Queue";
  document.getElementById("toggleViewBtn").innerHTML = isArchiveView
    ? "<i class=\"bi bi-list-ul me-1\"></i>Active View"
    : "<i class=\"bi bi-archive me-1\"></i>Archive View";
  document.getElementById("bulkArchiveBtn").textContent = isArchiveView ? "Unarchive" : "Archive";
  fetchQueue();
}

async function bulkAction(action) {
  let effectiveAction = action;
  if (effectiveAction === "archive" && isArchiveView) effectiveAction = "unarchive";
  const ids = Array.from(document.querySelectorAll(".row-checkbox:checked")).map(cb => parseInt(cb.value, 10));
  if (ids.length === 0) return alert("Please select one or more queue items first.");
  if (effectiveAction === "delete" && !confirm(`Remove ${ids.length} item(s) from the URL queue?`)) return;

  await fetch("/api/bulk", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action: effectiveAction, item_ids: ids })
  });
  fetchQueue();
}

async function downloadAllPending() {
  const ids = queueItems.filter(i => i.status === "pending" || i.status === "error").map(i => i.id);
  if (ids.length === 0) return alert("No pending items in queue.");
  await fetch("/api/bulk", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action: "download", item_ids: ids })
  });
  fetchQueue();
}

async function resetItem(id) {
  await fetch(`/api/queue/${id}/reset`, { method: "POST" });
  fetchQueue();
}

async function startDownload(id) {
  const res = await fetch(`/api/download/${id}`, { method: "POST" });
  const data = await res.json();
  if (data.error) alert(data.error);
  fetchQueue();
}

async function updateFormatAndReset(id, formatChoice) {
  await fetch(`/api/queue/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ format_choice: formatChoice })
  });
  await fetch(`/api/queue/${id}/reset`, { method: "POST" });
  fetchQueue();
}

async function updateArchive(id, isArchived) {
  await fetch(`/api/queue/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ is_archived: isArchived })
  });
  fetchQueue();
}

async function deleteItem(id) {
  if (!confirm("Remove this URL from the queue?")) return;
  await fetch(`/api/queue/${id}`, { method: "DELETE" });
  fetchQueue();
}

// [Thumbnail markup helper]
//
// Builds either a video frame thumbnail image element or an audio waveform tile.
function buildThumbnailHtml(file) {
  if (file.media_type === "video") {
    const thumbUrl = `/api/files/${encodeURIComponent(file.name)}/thumbnail?t=${Math.floor(file.modified_at || 0)}`;
    return `<img src="${thumbUrl}" alt="${file.name}" loading="lazy" onerror="this.parentElement.classList.add('media-thumb-audio');this.replaceWith(Object.assign(document.createElement('i'),{className:'bi bi-film text-white fs-4'}))">`;
  }
  return "<i class=\"bi bi-soundwave\"></i>";
}

// [Local workspace synchronization]
//
// Loads all persisted media_objects from /api/files and updates Partition or Merge views.
async function fetchLocalFiles() {
  try {
    const res = await fetch("/api/files"); // DB-synced media objects list
    localFiles = await res.json();

    if (document.getElementById("localMediaList")) {
      if (!chosenFilename) {
        let savedActive = "";
        try {
          savedActive = localStorage.getItem(STUDIO_ACTIVE_FILE_KEY) || "";
        } catch (e) { }
        if (savedActive && localFiles.some(f => f.name === savedActive)) {
          chooseMediaFile(savedActive);
        }
      } else if (!localFiles.some(f => f.name === chosenFilename)) {
        chosenFilename = "";
        stopAllPlayers();
        try {
          localStorage.removeItem(STUDIO_ACTIVE_FILE_KEY);
        } catch (e) { }
        syncStep2Panel();
      }
      renderLocalFiles(localFiles);
    }

    if (document.getElementById("mergeStagePoolList")) {
      renderMergeStudio();
    }

    const countEl = document.getElementById("statFilesCount");
    if (countEl) countEl.textContent = String(localFiles.length);
    const hubCountEl = document.getElementById("hubFilesCount");
    if (hubCountEl) hubCountEl.textContent = String(localFiles.length);
  } catch (err) {
    console.error(err);
  }
}

// [Stop and reset players]
//
// Pauses both video and audio players when switching files.
function stopAllPlayers() {
  const vPlayer = document.getElementById("studioVideoPlayer");
  const aPlayer = document.getElementById("studioAudioPlayer");
  if (vPlayer) {
    vPlayer.pause();
    vPlayer.removeAttribute("src");
  }
  if (aPlayer) {
    aPlayer.pause();
    aPlayer.removeAttribute("src");
  }
  updatePlayPauseButton(true);
}

// [Choose 1 media item in Step 1 to advance to Step 2]
//
// Sets the chosen file, restores its SQLite-persisted cut points and target filename, and loads the player.
function chooseMediaFile(filename) {
  const isNewChoice = chosenFilename !== filename;
  chosenFilename = filename;
  const chosenObj = localFiles.find(f => f.name === filename);

  if (isNewChoice) {
    try {
      localStorage.setItem(STUDIO_ACTIVE_FILE_KEY, filename);
    } catch (e) { }
    restoreFileStudioStateFromDb(chosenObj);
    setFeedback("studioStatus", "", "info");
    const dlBox = document.getElementById("partitionDownloadsBox");
    if (dlBox) {
      dlBox.innerHTML = "";
      dlBox.classList.add("d-none");
    }
    loadChosenMediaIntoPlayer();
  }

  renderLocalFiles(localFiles);
  syncStep2Panel();
}

// [Load chosen file into HTML5 player]
//
// Configures either the <video> or <audio> player element to stream from /api/files/<name>/stream.
function loadChosenMediaIntoPlayer() {
  stopAllPlayers();
  const chosen = localFiles.find(f => f.name === chosenFilename);
  if (!chosen) return;

  chosenMediaDuration = chosen.duration || 0;
  const streamUrl = `/api/files/${encodeURIComponent(chosen.name)}/stream?t=${Math.floor(chosen.modified_at || 0)}`;
  const vPlayer = document.getElementById("studioVideoPlayer");
  const aStage = document.getElementById("studioAudioStage");
  const aPlayer = document.getElementById("studioAudioPlayer");

  if (!vPlayer || !aStage || !aPlayer) return;

  if (chosen.media_type === "video") {
    aStage.classList.add("d-none");
    vPlayer.classList.remove("d-none");
    vPlayer.src = streamUrl;
    vPlayer.load();
  } else {
    vPlayer.classList.add("d-none");
    aStage.classList.remove("d-none");
    const titleEl = document.getElementById("audioStageTitle");
    if (titleEl) titleEl.textContent = chosen.name;
    aPlayer.src = streamUrl;
    aPlayer.load();
  }

  updatePlayheadUI(0);
  updateTimelineScaleTicks();
  renderPartitionTimelineAndRows();
}

// [Transport controls]
//
// Toggles play/pause state on the active HTML5 media player.
function toggleMediaPlayback() {
  const player = getActivePlayer();
  if (!player) return;
  if (player.paused) {
    player.play().catch(() => { });
  } else {
    player.pause();
  }
}

function updatePlayPauseButton(isPaused) {
  const btn = document.getElementById("playPauseBtn");
  if (!btn) return;
  btn.innerHTML = isPaused
    ? "<i class=\"bi bi-play-fill me-1\"></i>Play"
    : "<i class=\"bi bi-pause-fill me-1\"></i>Pause";
}

function stepMediaTime(deltaSeconds) {
  const player = getActivePlayer();
  if (!player) return;
  const maxDur = getEffectiveDuration();
  const nextTime = Math.max(0, Math.min(maxDur, (player.currentTime || 0) + deltaSeconds));
  player.currentTime = nextTime;
  updatePlayheadUI(nextTime);
}

function getEffectiveDuration() {
  const player = getActivePlayer();
  if (player && Number.isFinite(player.duration) && player.duration > 0) {
    return player.duration;
  }
  return chosenMediaDuration > 0 ? chosenMediaDuration : 0;
}

// [Playhead and time readout update]
//
// Updates the playhead position on the timeline bar and the current/total time display.
function updatePlayheadUI(currentTime) {
  const duration = getEffectiveDuration();
  const pct = duration > 0 ? Math.max(0, Math.min(100, (currentTime / duration) * 100)) : 0;

  const playhead = document.getElementById("timelinePlayhead");
  const fill = document.getElementById("timelineProgressFill");
  if (playhead) playhead.style.left = `${pct}%`;
  if (fill) fill.style.width = `${pct}%`;

  const curEl = document.getElementById("currentTimeReadout");
  const totEl = document.getElementById("totalTimeReadout");
  if (curEl) curEl.textContent = formatDuration(currentTime);
  if (totEl) totEl.textContent = formatDuration(duration);
}

function updateTimelineScaleTicks() {
  const duration = getEffectiveDuration();
  const midEl = document.getElementById("timelineMidTick");
  const endEl = document.getElementById("timelineEndTick");
  if (midEl) midEl.textContent = duration > 0 ? formatDuration(duration / 2) : "--:--:--";
  if (endEl) endEl.textContent = duration > 0 ? formatDuration(duration) : "--:--:--";
}

// [Toggle section-level stage flag on Marked Partition Cut Points]
//
// Sets or clears the stage flag (default false) across all marked partition cut points and persists to SQLite.
function toggleStageAllCutPoints(isChecked) {
  stageAllFlag = Boolean(isChecked);
  partitionPoints.forEach(pt => {
    pt.stage = stageAllFlag;
  });
  scheduleDatabaseStateSync();
  renderPartitionTimelineAndRows();
}

// [Add or update partition cut point]
//
// Inserts a new partition cut point in seconds with stage defaulting to false and persists to SQLite.
function addPartitionPointAtTime(seconds) {
  const duration = getEffectiveDuration();
  const maxAllowed = duration > 0 ? Math.max(0.5, duration - 0.2) : 359999;
  const clamped = Math.max(0.2, Math.min(maxAllowed, Math.round(seconds)));

  const existing = partitionPoints.find(p => Math.abs(p.time - clamped) < 0.5);
  if (existing) {
    seekPlayerToTime(existing.time);
    return existing.id;
  }

  const newId = nextPointId++;
  partitionPoints.push({
    id: newId,
    point_uid: null,
    time: clamped,
    stage: Boolean(stageAllFlag)
  });
  partitionPoints.sort((a, b) => a.time - b.time);

  scheduleDatabaseStateSync();
  seekPlayerToTime(clamped);
  renderPartitionTimelineAndRows();
  return newId;
}

function markCurrentPlaybackTime() {
  const player = getActivePlayer();
  const cur = player ? (player.currentTime || 0) : 0;
  if (cur <= 0) {
    const dur = getEffectiveDuration();
    addPartitionPointAtTime(dur > 2 ? Math.floor(dur / 2) : 1);
  } else {
    addPartitionPointAtTime(cur);
  }
}

function addManualCutPoint() {
  const dur = getEffectiveDuration();
  const lastTime = partitionPoints.length > 0 ? partitionPoints[partitionPoints.length - 1].time : 0;
  const suggested = dur > 0
    ? Math.min(Math.max(1, Math.floor(dur - 1)), Math.floor(lastTime + Math.max(1, dur / 4)))
    : lastTime + 10;
  addPartitionPointAtTime(suggested);
}

function removePartitionPoint(pointId) {
  partitionPoints = partitionPoints.filter(p => p.id !== pointId);
  scheduleDatabaseStateSync();
  renderPartitionTimelineAndRows();
}

function seekPlayerToTime(seconds) {
  const player = getActivePlayer();
  if (player && Number.isFinite(seconds)) {
    try {
      player.currentTime = seconds;
    } catch (e) { }
  }
  updatePlayheadUI(seconds);
}

// [Render interactive timeline markers, clip segments, and synchronized H:M:S + Stage flag rows]
//
// Keeps the visual timeline pointers and the H:M:S + Stage flag list in two-way synchronization.
function renderPartitionTimelineAndRows() {
  const markersContainer = document.getElementById("timelineMarkers");
  const segmentsContainer = document.getElementById("timelineSegments");
  const rowsContainer = document.getElementById("timestampsContainer");
  const countBadge = document.getElementById("cutPointsCount");
  if (!markersContainer || !segmentsContainer || !rowsContainer) return;

  partitionPoints.sort((a, b) => a.time - b.time);
  const duration = getEffectiveDuration();
  if (countBadge) countBadge.textContent = String(partitionPoints.length);

  segmentsContainer.innerHTML = "";
  if (duration > 0) {
    const boundaries = [0, ...partitionPoints.map(p => Math.min(duration, Math.max(0, p.time))), duration];
    for (let i = 0; i < boundaries.length - 1; i++) {
      const start = boundaries[i];
      const end = boundaries[i + 1];
      if (end <= start) continue;
      const leftPct = (start / duration) * 100;
      const widthPct = ((end - start) / duration) * 100;
      const band = document.createElement("div");
      band.className = `timeline-segment-band ${i % 2 === 0 ? "timeline-segment-even" : "timeline-segment-odd"}`;
      band.style.left = `${leftPct}%`;
      band.style.width = `${widthPct}%`;
      if (widthPct >= 9) {
        band.textContent = `Clip ${i + 1}`;
      }
      segmentsContainer.appendChild(band);
    }
  }

  markersContainer.innerHTML = "";
  partitionPoints.forEach((pt, idx) => {
    const pct = duration > 0 ? Math.max(0, Math.min(100, (pt.time / duration) * 100)) : 0;
    const marker = document.createElement("div");
    marker.className = `timeline-marker ${draggingMarkerId === pt.id ? "dragging" : ""}`;
    marker.style.left = `${pct}%`;
    marker.dataset.pointId = String(pt.id);
    marker.title = `Cut #${idx + 1} (${formatDuration(pt.time)}) - Drag to move, Right-click to remove`;

    const handle = document.createElement("span");
    handle.className = "timeline-marker-handle";
    handle.textContent = `#${idx + 1} ${formatDuration(pt.time)}${pt.stage ? " [S]" : ""}`;
    marker.appendChild(handle);

    marker.addEventListener("mousedown", (e) => {
      if (e.button !== 0) return;
      e.stopPropagation();
      e.preventDefault();
      draggingMarkerId = pt.id;
      marker.classList.add("dragging");
    });

    marker.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      e.stopPropagation();
      removePartitionPoint(pt.id);
    });

    markersContainer.appendChild(marker);
  });

  rowsContainer.innerHTML = "";
  if (partitionPoints.length === 0) {
    rowsContainer.innerHTML = "<div class=\"small text-muted text-center py-2\">Right-click anywhere on the timeline bar above (or click \"Mark Cut at Current Time\") to add partition points.</div>";
    return;
  }

  partitionPoints.forEach((pt, idx) => {
    const totalSec = Math.max(0, Math.floor(pt.time));
    const hrs = Math.floor(totalSec / 3600);
    const mins = Math.floor((totalSec % 3600) / 60);
    const secs = totalSec % 60;

    const row = document.createElement("div");
    row.className = "d-flex flex-wrap align-items-center gap-2 ts-row";
    row.dataset.pointId = String(pt.id);
    row.innerHTML = `
      <span class="badge bg-danger font-monospace" style="width: 36px;">#${idx + 1}</span>
      <div class="input-group input-group-sm ts-spin-group">
        <span class="input-group-text">H</span>
        <input type="number" class="form-control ts-hour" min="0" max="99" value="${hrs}">
      </div>
      <div class="input-group input-group-sm ts-spin-group">
        <span class="input-group-text">M</span>
        <input type="number" class="form-control ts-min" min="0" max="59" value="${mins}">
      </div>
      <div class="input-group input-group-sm ts-spin-group">
        <span class="input-group-text">S</span>
        <input type="number" class="form-control ts-sec" min="0" max="59" value="${secs}">
      </div>
      <div class="form-check form-switch mb-0 ms-1" title="Also stage this partition into the app workspace (default off)">
        <input class="form-check-input ts-stage-flag" type="checkbox" id="stagePt_${pt.id}" ${pt.stage ? "checked" : ""}>
        <label class="form-check-label small text-secondary" for="stagePt_${pt.id}">Stage</label>
      </div>
      <button type="button" class="btn btn-sm btn-outline-secondary py-0 px-2" title="Preview at this cut point">
        <i class="bi bi-eye"></i>
      </button>
      <button type="button" class="btn btn-sm btn-outline-danger ms-auto px-2" title="Remove cut point">
        <i class="bi bi-x-lg"></i>
      </button>
    `;

    const syncFromSpinners = () => {
      const h = parseInt(row.querySelector(".ts-hour").value || "0", 10);
      const m = parseInt(row.querySelector(".ts-min").value || "0", 10);
      const s = parseInt(row.querySelector(".ts-sec").value || "0", 10);
      const newSec = Math.max(0.2, (h * 3600) + (m * 60) + s);
      const maxDur = getEffectiveDuration();
      pt.time = maxDur > 0 ? Math.min(maxDur - 0.1, newSec) : newSec;
      scheduleDatabaseStateSync();
      seekPlayerToTime(pt.time);
      renderPartitionTimelineAndRows();
    };

    row.querySelectorAll(".ts-hour, .ts-min, .ts-sec").forEach(inp => {
      inp.addEventListener("change", syncFromSpinners);
    });

    const stageCheck = row.querySelector(".ts-stage-flag");
    stageCheck.addEventListener("change", () => {
      pt.stage = Boolean(stageCheck.checked);
      const allChecked = partitionPoints.length > 0 && partitionPoints.every(p => p.stage);
      stageAllFlag = allChecked;
      const masterCheck = document.getElementById("stageAllCutPointsFlag");
      if (masterCheck) masterCheck.checked = allChecked;
      scheduleDatabaseStateSync();
      renderPartitionTimelineAndRows();
    });

    const buttons = row.querySelectorAll("button");
    buttons[0].onclick = () => seekPlayerToTime(pt.time);
    buttons[1].onclick = () => removePartitionPoint(pt.id);

    rowsContainer.appendChild(row);
  });
}

// [Update target naming preview]
//
// Shows the user how output clips will be named based on target_filename or original stem.
function updateTargetNamingPreview() {
  const chosen = localFiles.find(f => f.name === chosenFilename);
  const previewEl = document.getElementById("targetNamingPreview");
  const addonEl = document.getElementById("detectedExtAddon");
  const inputEl = document.getElementById("targetFilenameInput");
  if (!chosen || !previewEl || !addonEl || !inputEl) return;

  const rawTarget = (inputEl.value || "").trim();
  const baseStem = rawTarget ? rawTarget.replace(/\.[^/.]+$/, "") : chosen.stem;
  addonEl.textContent = `-1.${chosen.ext}`;
  previewEl.textContent = `Output clips will be named ${baseStem}-1.${chosen.ext}, ${baseStem}-2.${chosen.ext}, ... (${chosen.format_label} format preserved automatically)`;
}

// [Synchronize Step 2 panel with Step 1 choice]
//
// Adjusts Step 2 UI and stream logic notes automatically for Video vs Audio files.
function syncStep2Panel() {
  const emptyPrompt = document.getElementById("studioEmptyPrompt");
  const configPanel = document.getElementById("studioConfigPanel");
  if (!emptyPrompt || !configPanel) return;

  const chosen = localFiles.find(f => f.name === chosenFilename);
  if (!chosen) {
    emptyPrompt.classList.remove("d-none");
    configPanel.classList.add("d-none");
    return;
  }

  emptyPrompt.classList.add("d-none");
  configPanel.classList.remove("d-none");

  const typeBadge = document.getElementById("chosenTypeBadge");
  const isVideo = chosen.media_type === "video";
  typeBadge.className = `badge ${isVideo ? "badge-video" : "badge-audio"}`;
  typeBadge.innerHTML = isVideo
    ? "<i class=\"bi bi-camera-video-fill me-1\"></i>VIDEO"
    : "<i class=\"bi bi-music-note-beamed me-1\"></i>AUDIO";

  document.getElementById("chosenFormatBadge").textContent = chosen.format_label;
  document.getElementById("chosenDurationBadge").textContent = formatDuration(chosen.duration);

  const nameEl = document.getElementById("chosenFilenameText");
  nameEl.textContent = `${chosen.name} (${chosen.media_uid || ""})`;
  nameEl.title = chosen.name;

  document.getElementById("chosenStreamSummary").textContent = chosen.stream_summary || "";

  const logicNote = document.getElementById("chosenLogicNote");
  const splitBtnLabel = document.getElementById("splitBtnLabel");
  if (isVideo) {
    logicNote.innerHTML = "<i class=\"bi bi-cpu me-1 text-danger\"></i><strong>Video Partition Logic Active</strong> - Copies video and audio streams losslessly with keyframe timestamp normalization.";
    splitBtnLabel.textContent = `Partition & Download ${chosen.format_label} Video Clips`;
  } else {
    logicNote.innerHTML = "<i class=\"bi bi-cpu me-1 text-primary\"></i><strong>Audio Partition Logic Active</strong> - Strips non-audio picture tracks and copies pure audio stream losslessly.";
    splitBtnLabel.textContent = `Partition & Download ${chosen.format_label} Audio Clips`;
  }

  updateTargetNamingPreview();
}

// [Step 1 media list rendering for Partition Studio]
//
// Renders persisted local video and audio Media Objects with unique media_uid, thumbnails, and saved cut count.
function renderLocalFiles(files) {
  const listContainer = document.getElementById("localMediaList"); // cards container
  if (!listContainer) return;
  listContainer.innerHTML = "";

  if (files.length === 0) {
    listContainer.innerHTML = "<div class=\"text-center py-5 text-muted\">No local media objects staged yet. Attach a video or audio file above.</div>";
    return;
  }

  files.forEach(file => {
    const isSelected = file.name === chosenFilename;
    const isVideo = file.media_type === "video";
    const savedPointsCount = Array.isArray(file.partition_points) ? file.partition_points.length : 0;

    const card = document.createElement("div");
    card.className = `media-item-card d-flex align-items-center justify-content-between gap-3 ${isSelected ? "active" : ""}`;
    card.onclick = () => chooseMediaFile(file.name);

    const leftWrap = document.createElement("div");
    leftWrap.className = "d-flex align-items-center gap-3 overflow-hidden";

    const thumb = document.createElement("div");
    thumb.className = `media-thumb-box flex-shrink-0 ${isVideo ? "" : "media-thumb-audio"}`;
    thumb.innerHTML = buildThumbnailHtml(file);

    const metaWrap = document.createElement("div");
    metaWrap.className = "overflow-hidden";

    const uidHtml = file.media_uid
      ? `<span class="badge bg-light text-secondary border font-monospace">${file.media_uid}</span>`
      : "";
    const pointsHtml = savedPointsCount > 0
      ? `<span class="badge bg-danger-subtle text-danger border border-danger-subtle">${savedPointsCount} saved cut(s)</span>`
      : "";

    const badgesRow = document.createElement("div");
    badgesRow.className = "d-flex flex-wrap align-items-center gap-1 mb-1";
    badgesRow.innerHTML = `
      ${uidHtml}
      <span class="badge ${isVideo ? "badge-video" : "badge-audio"}">
        <i class="bi bi-${isVideo ? "camera-video-fill" : "music-note-beamed"} me-1"></i>${file.media_type.toUpperCase()}
      </span>
      <span class="badge bg-light text-dark border">${file.format_label}</span>
      <span class="badge bg-light text-secondary border font-monospace">${formatDuration(file.duration)}</span>
      ${pointsHtml}
      <span class="small text-muted ms-1">${formatSize(file.size_bytes)}</span>
    `;

    const titleDiv = document.createElement("div");
    titleDiv.className = "fw-semibold text-truncate";
    titleDiv.title = file.name;
    titleDiv.textContent = file.name;

    const streamDiv = document.createElement("div");
    streamDiv.className = "small text-muted text-truncate";
    streamDiv.textContent = `${file.stream_summary || ""} | Source: ${file.source_type || "manual_stage"}`;

    metaWrap.appendChild(badgesRow);
    metaWrap.appendChild(titleDiv);
    metaWrap.appendChild(streamDiv);

    leftWrap.appendChild(thumb);
    leftWrap.appendChild(metaWrap);

    const actionsWrap = document.createElement("div");
    actionsWrap.className = "d-flex align-items-center gap-1 flex-shrink-0";

    const chooseBtn = document.createElement("button");
    chooseBtn.type = "button";
    chooseBtn.className = `btn btn-sm ${isSelected ? "btn-brand" : "btn-outline-secondary"} px-3`;
    chooseBtn.innerHTML = isSelected
      ? "<i class=\"bi bi-check2 me-1\"></i>Chosen"
      : "Choose <i class=\"bi bi-arrow-right ms-1\"></i>";
    chooseBtn.onclick = (e) => {
      e.stopPropagation();
      chooseMediaFile(file.name);
    };

    const dlLink = document.createElement("a");
    dlLink.className = "btn-icon";
    dlLink.title = "Save / Download file";
    dlLink.href = `/api/files/${encodeURIComponent(file.name)}/download`;
    dlLink.innerHTML = "<i class=\"bi bi-download\"></i>";
    dlLink.onclick = (e) => e.stopPropagation();

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon btn-icon-danger";
    delBtn.title = "Delete media object from workspace and database";
    delBtn.innerHTML = "<i class=\"bi bi-trash3\"></i>";
    delBtn.onclick = (e) => {
      e.stopPropagation();
      deleteLocalFile(file.name);
    };

    actionsWrap.appendChild(chooseBtn);
    actionsWrap.appendChild(dlLink);
    actionsWrap.appendChild(delBtn);

    card.appendChild(leftWrap);
    card.appendChild(actionsWrap);
    listContainer.appendChild(card);
  });
}

// ============================================================================
// [Local Media Studio - (2) Merge Feature Client Logic]
// ============================================================================

function getFileTypeKey(file) {
  return `${file.media_type}:${file.ext}`;
}

function getFileTypeDisplay(typeKey) {
  if (!typeKey || !typeKey.includes(":")) return "All Detected Types";
  const [mType, mExt] = typeKey.split(":");
  return `${mType.toUpperCase()} - ${mExt.toUpperCase()}`;
}

function onMergeTypeFilterChange(newTypeKey) {
  if (mergeSequenceNames.length > 0 && newTypeKey && newTypeKey !== mergeSelectedTypeKey) {
    if (!confirm("Switching media type filter will clear the current Merge Sequence. Continue?")) {
      const sel = document.getElementById("mergeTypeSelect");
      if (sel) sel.value = mergeSelectedTypeKey;
      return;
    }
    mergeSequenceNames = [];
  }
  mergeSelectedTypeKey = newTypeKey || "";
  saveMergeStudioState();
  renderMergeStudio();
}

function addFileToMergeSequence(filename) {
  const file = localFiles.find(f => f.name === filename);
  if (!file) return;

  const fileKey = getFileTypeKey(file);
  if (mergeSelectedTypeKey && mergeSelectedTypeKey !== fileKey) {
    alert(`Only files of the chosen media type (${getFileTypeDisplay(mergeSelectedTypeKey)}) can be merged together.`);
    return;
  }

  if (!mergeSelectedTypeKey) {
    mergeSelectedTypeKey = fileKey;
  }

  if (!mergeSequenceNames.includes(filename)) {
    mergeSequenceNames.push(filename);
  }
  saveMergeStudioState();
  renderMergeStudio();
}

function removeFileFromMergeSequence(index) {
  if (index < 0 || index >= mergeSequenceNames.length) return;
  mergeSequenceNames.splice(index, 1);
  saveMergeStudioState();
  renderMergeStudio();
}

function moveMergeItem(index, delta) {
  const targetIdx = index + delta;
  if (targetIdx < 0 || targetIdx >= mergeSequenceNames.length) return;
  const temp = mergeSequenceNames[index];
  mergeSequenceNames[index] = mergeSequenceNames[targetIdx];
  mergeSequenceNames[targetIdx] = temp;
  saveMergeStudioState();
  renderMergeStudio();
}

// [Fisher-Yates shuffle for Merge Sequence]
//
// Randomizes the order of chosen media files in the merge sequence.
function shuffleMergeSequence() {
  if (mergeSequenceNames.length < 2) return;
  for (let i = mergeSequenceNames.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    const tmp = mergeSequenceNames[i];
    mergeSequenceNames[i] = mergeSequenceNames[j];
    mergeSequenceNames[j] = tmp;
  }
  saveMergeStudioState();
  renderMergeStudio();
}

function reverseMergeSequence() {
  if (mergeSequenceNames.length < 2) return;
  mergeSequenceNames.reverse();
  saveMergeStudioState();
  renderMergeStudio();
}

function clearMergeSequence() {
  mergeSequenceNames = [];
  setFeedback("mergeStatus", "", "info");
  const dlBox = document.getElementById("mergeDownloadsBox");
  if (dlBox) {
    dlBox.innerHTML = "";
    dlBox.classList.add("d-none");
  }
  saveMergeStudioState();
  renderMergeStudio();
}

function updateMergeNamingPreview() {
  const previewEl = document.getElementById("mergeNamingPreview");
  const addonEl = document.getElementById("mergeDetectedExtAddon");
  const inputEl = document.getElementById("mergeTargetFilenameInput");
  if (!previewEl || !addonEl || !inputEl) return;

  const firstFile = mergeSequenceNames.length > 0
    ? localFiles.find(f => f.name === mergeSequenceNames[0])
    : null;
  const activeExt = firstFile
    ? firstFile.ext
    : (mergeSelectedTypeKey.includes(":") ? mergeSelectedTypeKey.split(":")[1] : "mp4");

  addonEl.textContent = `.${activeExt}`;
  const rawTarget = (inputEl.value || "").trim();
  const baseStem = rawTarget
    ? rawTarget.replace(/\.[^/.]+$/, "")
    : (firstFile ? `${firstFile.stem}-merged` : "output-merged");
  previewEl.textContent = `Merged output will be named ${baseStem}.${activeExt}`;
}

function renderMergeStudio() {
  const poolContainer = document.getElementById("mergeStagePoolList");
  const seqContainer = document.getElementById("mergeSequenceContainer");
  const typeSelect = document.getElementById("mergeTypeSelect");
  if (!poolContainer || !seqContainer || !typeSelect) return;

  // Prune any filenames from mergeSequenceNames that no longer exist on disk
  mergeSequenceNames = mergeSequenceNames.filter(name => localFiles.some(f => f.name === name));

  // If sequence has files, enforce locked type key from the first file
  if (mergeSequenceNames.length > 0) {
    const firstObj = localFiles.find(f => f.name === mergeSequenceNames[0]);
    if (firstObj) {
      mergeSelectedTypeKey = getFileTypeKey(firstObj);
    }
  }

  // Populate media type selector options from detected files
  const distinctTypes = Array.from(new Set(localFiles.map(getFileTypeKey))).sort();
  typeSelect.innerHTML = "<option value=\"\">All Detected Types (Auto-locks on first add)</option>";
  distinctTypes.forEach(tKey => {
    const count = localFiles.filter(f => getFileTypeKey(f) === tKey).length;
    const opt = document.createElement("option");
    opt.value = tKey;
    opt.textContent = `${getFileTypeDisplay(tKey)} (${count} staged)`;
    if (tKey === mergeSelectedTypeKey) opt.selected = true;
    typeSelect.appendChild(opt);
  });

  // Update locked type badge
  const lockedBadge = document.getElementById("mergeLockedTypeBadge");
  if (lockedBadge) {
    if (mergeSelectedTypeKey) {
      const isVid = mergeSelectedTypeKey.startsWith("video:");
      lockedBadge.className = `badge ${isVid ? "badge-video" : "badge-audio"}`;
      lockedBadge.textContent = getFileTypeDisplay(mergeSelectedTypeKey);
    } else {
      lockedBadge.className = "badge bg-secondary";
      lockedBadge.textContent = "None (Choose or Right-Click in Step 1)";
    }
  }

  // 1. Render Step 1 Staged Media Pool (excluding files already moved into mergeSequenceNames, and filtering/dimming non-matching types)
  poolContainer.innerHTML = "";
  const availableStageFiles = localFiles.filter(f => !mergeSequenceNames.includes(f.name));

  if (availableStageFiles.length === 0) {
    poolContainer.innerHTML = "<div class=\"text-center py-5 text-muted\">All staged files of this type are in the Merge Sequence (or no files are staged). Right-click an item in Step 2 to move it back to Stage.</div>";
  } else {
    availableStageFiles.forEach(file => {
      const fileKey = getFileTypeKey(file);
      const isCompatible = !mergeSelectedTypeKey || mergeSelectedTypeKey === fileKey;
      const isVideo = file.media_type === "video";

      // When a specific type is chosen, only show matching type files
      if (mergeSelectedTypeKey && !isCompatible) {
        return;
      }

      const card = document.createElement("div");
      card.className = "media-item-card d-flex align-items-center justify-content-between gap-3";
      card.title = "Right-click to add to Merge Sequence";

      // Right-click moves item from Stage Pool to Merge Sequence
      card.addEventListener("contextmenu", (e) => {
        e.preventDefault();
        addFileToMergeSequence(file.name);
      });

      const leftWrap = document.createElement("div");
      leftWrap.className = "d-flex align-items-center gap-3 overflow-hidden";

      const thumb = document.createElement("div");
      thumb.className = `media-thumb-box flex-shrink-0 ${isVideo ? "" : "media-thumb-audio"}`;
      thumb.innerHTML = buildThumbnailHtml(file);

      const metaWrap = document.createElement("div");
      metaWrap.className = "overflow-hidden";

      const badgesRow = document.createElement("div");
      badgesRow.className = "d-flex flex-wrap align-items-center gap-1 mb-1";
      badgesRow.innerHTML = `
        <span class="badge ${isVideo ? "badge-video" : "badge-audio"}">${file.media_type.toUpperCase()}</span>
        <span class="badge bg-light text-dark border">${file.format_label}</span>
        <span class="badge bg-light text-secondary border font-monospace">${formatDuration(file.duration)}</span>
        <span class="small text-muted">${formatSize(file.size_bytes)}</span>
      `;

      const titleDiv = document.createElement("div");
      titleDiv.className = "fw-semibold text-truncate";
      titleDiv.title = file.name;
      titleDiv.textContent = file.name;

      metaWrap.appendChild(badgesRow);
      metaWrap.appendChild(titleDiv);

      leftWrap.appendChild(thumb);
      leftWrap.appendChild(metaWrap);

      const addBtn = document.createElement("button");
      addBtn.type = "button";
      addBtn.className = "btn btn-sm btn-outline-primary px-2 flex-shrink-0";
      addBtn.title = "Add to Merge Sequence (or Right-Click card)";
      addBtn.innerHTML = "Add <i class=\"bi bi-arrow-right ms-1\"></i>";
      addBtn.onclick = (e) => {
        e.stopPropagation();
        addFileToMergeSequence(file.name);
      };

      card.appendChild(leftWrap);
      card.appendChild(addBtn);
      poolContainer.appendChild(card);
    });

    if (poolContainer.children.length === 0) {
      poolContainer.innerHTML = `<div class="text-center py-4 text-muted">No remaining staged files matching <strong>${getFileTypeDisplay(mergeSelectedTypeKey)}</strong>.</div>`;
    }
  }

  // 2. Render Step 2 Merge Append Sequence
  const countBadge = document.getElementById("mergeCountBadge");
  if (countBadge) countBadge.textContent = String(mergeSequenceNames.length);

  seqContainer.innerHTML = "";
  let totalDur = 0;

  if (mergeSequenceNames.length === 0) {
    seqContainer.innerHTML = "<div class=\"text-center py-5 text-muted\">No files in Merge Sequence yet.<br><span class=\"small\">Right-click (or click Add on) 2 or more files of the same type in Step 1 to build your append sequence.</span></div>";
  } else {
    mergeSequenceNames.forEach((name, idx) => {
      const file = localFiles.find(f => f.name === name);
      if (!file) return;
      const startOffset = totalDur;
      totalDur += (file.duration || 0);
      const isVideo = file.media_type === "video";

      const row = document.createElement("div");
      row.className = "merge-item-card d-flex align-items-center justify-content-between gap-2";
      row.draggable = true;
      row.dataset.index = String(idx);
      row.title = "Drag to reorder | Right-click to remove back to Stage";

      // Right-click removes from Merge Sequence back to Stage Pool
      row.addEventListener("contextmenu", (e) => {
        e.preventDefault();
        removeFileFromMergeSequence(idx);
      });

      // Drag and drop reordering
      row.addEventListener("dragstart", (e) => {
        draggingMergeIndex = idx;
        e.dataTransfer.effectAllowed = "move";
      });
      row.addEventListener("dragover", (e) => {
        e.preventDefault();
        row.classList.add("drag-over-item");
      });
      row.addEventListener("dragleave", () => {
        row.classList.remove("drag-over-item");
      });
      row.addEventListener("drop", (e) => {
        e.preventDefault();
        row.classList.remove("drag-over-item");
        if (draggingMergeIndex === null || draggingMergeIndex === idx) return;
        const moved = mergeSequenceNames.splice(draggingMergeIndex, 1)[0];
        mergeSequenceNames.splice(idx, 0, moved);
        draggingMergeIndex = null;
        saveMergeStudioState();
        renderMergeStudio();
      });
      row.addEventListener("dragend", () => {
        draggingMergeIndex = null;
        document.querySelectorAll(".merge-item-card").forEach(el => el.classList.remove("drag-over-item"));
      });

      const leftPart = document.createElement("div");
      leftPart.className = "d-flex align-items-center gap-2 overflow-hidden";

      const orderBadge = document.createElement("span");
      orderBadge.className = "badge bg-primary font-monospace";
      orderBadge.style.width = "34px";
      orderBadge.textContent = `#${idx + 1}`;

      const thumb = document.createElement("div");
      thumb.className = `media-thumb-box flex-shrink-0 ${isVideo ? "" : "media-thumb-audio"}`;
      thumb.style.width = "64px";
      thumb.style.height = "40px";
      thumb.innerHTML = buildThumbnailHtml(file);

      const textWrap = document.createElement("div");
      textWrap.className = "overflow-hidden";
      textWrap.innerHTML = `
        <div class="fw-semibold small text-truncate" title="${file.name}">${file.name}</div>
        <div class="text-muted font-monospace" style="font-size: 0.73rem;">
          ${formatDuration(file.duration)} (at ${formatDuration(startOffset)} -> ${formatDuration(totalDur)})
        </div>
      `;

      leftPart.appendChild(orderBadge);
      leftPart.appendChild(thumb);
      leftPart.appendChild(textWrap);

      const controlsPart = document.createElement("div");
      controlsPart.className = "d-flex align-items-center gap-1 flex-shrink-0";

      const upBtn = document.createElement("button");
      upBtn.type = "button";
      upBtn.className = "btn btn-sm btn-light border py-0 px-2";
      upBtn.disabled = idx === 0;
      upBtn.title = "Move Up";
      upBtn.innerHTML = "<i class=\"bi bi-arrow-up\"></i>";
      upBtn.onclick = () => moveMergeItem(idx, -1);

      const downBtn = document.createElement("button");
      downBtn.type = "button";
      downBtn.className = "btn btn-sm btn-light border py-0 px-2";
      downBtn.disabled = idx === mergeSequenceNames.length - 1;
      downBtn.title = "Move Down";
      downBtn.innerHTML = "<i class=\"bi bi-arrow-down\"></i>";
      downBtn.onclick = () => moveMergeItem(idx, 1);

      const removeBtn = document.createElement("button");
      removeBtn.type = "button";
      removeBtn.className = "btn btn-sm btn-outline-danger py-0 px-2";
      removeBtn.title = "Return to Stage (or Right-Click item)";
      removeBtn.innerHTML = "<i class=\"bi bi-x-lg\"></i>";
      removeBtn.onclick = () => removeFileFromMergeSequence(idx);

      controlsPart.appendChild(upBtn);
      controlsPart.appendChild(downBtn);
      controlsPart.appendChild(removeBtn);

      row.appendChild(leftPart);
      row.appendChild(controlsPart);
      seqContainer.appendChild(row);
    });
  }

  const totalDurBadge = document.getElementById("mergeTotalDurationBadge");
  if (totalDurBadge) totalDurBadge.textContent = formatDuration(totalDur);

  updateMergeNamingPreview();
}

async function startMerging() {
  if (mergeSequenceNames.length < 2) {
    alert("Please add at least 2 staged media files of the same type to the Merge Sequence.");
    return;
  }

  const targetFilename = (document.getElementById("mergeTargetFilenameInput").value || "").trim();
  const stageOutput = Boolean(document.getElementById("mergeStageOutputFlag").checked);
  const btn = document.getElementById("mergeBtn");
  btn.disabled = true;
  setFeedback("mergeStatus", `Appending ${mergeSequenceNames.length} media files with FFmpeg and preparing download...`, "info");

  try {
    const res = await fetch("/api/merge", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        filenames: mergeSequenceNames,
        target_filename: targetFilename,
        stage_output: stageOutput
      })
    });
    const data = await res.json();
    if (!res.ok || data.error) {
      setFeedback("mergeStatus", data.error || "Merge failed.", "error");
    } else {
      setFeedback("mergeStatus", data.message, "success");
      const dlBox = document.getElementById("mergeDownloadsBox");
      if (dlBox && data.output) {
        dlBox.classList.remove("d-none");
        const url = `/api/files/${encodeURIComponent(data.output)}/download`;
        dlBox.innerHTML = `<div class="small fw-semibold text-secondary mb-1">Merged Output File (click to download again)</div><a href="${url}" download="${data.output}" class="btn btn-sm btn-outline-success py-0 px-2"><i class="bi bi-download me-1"></i>${data.output}</a>`;

        const link = document.createElement("a");
        link.href = url;
        link.download = data.output;
        link.style.display = "none";
        document.body.appendChild(link);
        link.click();
        setTimeout(() => link.remove(), 1000);
      }
      fetchLocalFiles();
    }
  } catch (err) {
    setFeedback("mergeStatus", "Merge request failed.", "error");
  } finally {
    btn.disabled = false;
  }
}

// ============================================================================
// [Shared Stage, Delete, and Partition Actions]
// ============================================================================

async function stageUploadedFiles(fileList) {
  if (!fileList || fileList.length === 0) return;
  const formData = new FormData(); // multipart payload
  Array.from(fileList).forEach(f => formData.append("files", f));

  setFeedback("stageStatus", "Attaching and registering media object(s)...", "info");
  try {
    const res = await fetch("/api/files/stage", {
      method: "POST",
      body: formData
    });
    const data = await res.json();
    if (!res.ok || data.error) {
      setFeedback("stageStatus", data.error || "Failed to stage files.", "error");
    } else {
      setFeedback("stageStatus", `${data.message} (${data.staged.join(", ")})`, "success");
      await fetchLocalFiles();
      if (data.staged.length > 0 && document.getElementById("localMediaList")) {
        chooseMediaFile(data.staged[0]);
      }
    }
  } catch (err) {
    setFeedback("stageStatus", "Network error while staging files.", "error");
  }
}

async function stageByLocalPath() {
  const input = document.getElementById("stagePathInput"); // path field
  const rawPath = (input.value || "").trim();
  if (!rawPath) return alert("Enter a local video or audio file path to attach.");

  setFeedback("stageStatus", "Copying and registering local media object...", "info");
  try {
    const res = await fetch("/api/files/stage", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: rawPath })
    });
    const data = await res.json();
    if (!res.ok || data.error) {
      setFeedback("stageStatus", data.error || "Could not stage path.", "error");
    } else {
      input.value = "";
      setFeedback("stageStatus", `${data.message} (${data.staged.join(", ")})`, "success");
      await fetchLocalFiles();
      if (data.staged.length > 0 && document.getElementById("localMediaList")) {
        chooseMediaFile(data.staged[0]);
      }
    }
  } catch (err) {
    setFeedback("stageStatus", "Request failed while staging path.", "error");
  }
}

async function deleteLocalFile(filename) {
  if (!confirm(`Delete "${filename}" from the workspace and database?`)) return;
  await fetch(`/api/files/${encodeURIComponent(filename)}`, { method: "DELETE" });
  if (chosenFilename === filename) {
    chosenFilename = "";
    stopAllPlayers();
    try {
      localStorage.removeItem(STUDIO_ACTIVE_FILE_KEY);
    } catch (e) { }
    syncStep2Panel();
  }
  fetchLocalFiles();
}

function clearSplitter() {
  partitionPoints = [];
  stageAllFlag = false;
  const masterCheck = document.getElementById("stageAllCutPointsFlag");
  if (masterCheck) masterCheck.checked = false;
  scheduleDatabaseStateSync();
  setFeedback("studioStatus", "", "info");
  const dlBox = document.getElementById("partitionDownloadsBox");
  if (dlBox) {
    dlBox.innerHTML = "";
    dlBox.classList.add("d-none");
  }
  renderPartitionTimelineAndRows();
}

function triggerClipBrowserDownloads(clipNames) {
  if (!Array.isArray(clipNames) || clipNames.length === 0) return;

  const dlBox = document.getElementById("partitionDownloadsBox");
  if (dlBox) {
    dlBox.classList.remove("d-none");
    const linksHtml = clipNames.map(name => {
      const url = `/api/files/${encodeURIComponent(name)}/download`;
      return `<a href="${url}" download="${name}" class="btn btn-sm btn-outline-success py-0 px-2"><i class="bi bi-download me-1"></i>${name}</a>`;
    }).join(" ");
    dlBox.innerHTML = `<div class="small fw-semibold text-secondary mb-1">Downloaded Clips (click any clip to download again)</div><div class="d-flex flex-wrap gap-1">${linksHtml}</div>`;
  }

  clipNames.forEach((name, index) => {
    setTimeout(() => {
      const link = document.createElement("a");
      link.href = `/api/files/${encodeURIComponent(name)}/download`;
      link.download = name;
      link.style.display = "none";
      document.body.appendChild(link);
      link.click();
      setTimeout(() => link.remove(), 1000);
    }, index * 350);
  });
}

async function startSplitting() {
  if (!chosenFilename) {
    alert("Please choose a media file in Step 1 first.");
    return;
  }

  const targetFilename = (document.getElementById("targetFilenameInput").value || "").trim();
  const timestamps = partitionPoints
    .filter(p => Math.round(p.time) > 0)
    .map(p => ({
      point_uid: p.point_uid || undefined,
      time: Math.round(p.time),
      stage: Boolean(p.stage) || Boolean(stageAllFlag)
    }));

  if (timestamps.length === 0) {
    alert("Please mark at least one partition point greater than 00:00:00 (right-click the timeline bar or click \"Mark Cut at Current Time\").");
    return;
  }

  const btn = document.getElementById("splitBtn");
  btn.disabled = true;
  setFeedback("studioStatus", `Partitioning "${chosenFilename}" with FFmpeg and downloading clips...`, "info");

  try {
    const res = await fetch("/api/split", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        filename: chosenFilename,
        target_filename: targetFilename,
        stage_output: Boolean(stageAllFlag),
        timestamps
      })
    });
    const data = await res.json();
    if (!res.ok || data.error) {
      setFeedback("studioStatus", data.error || "Partitioning failed.", "error");
    } else {
      setFeedback("studioStatus", `${data.message} (${data.clips.join(", ")})`, "success");
      triggerClipBrowserDownloads(data.clips);
      fetchLocalFiles();
    }
  } catch (err) {
    setFeedback("studioStatus", "Partition request failed.", "error");
  } finally {
    btn.disabled = false;
  }
}

function clientXToTimelineSeconds(clientX) {
  const track = document.getElementById("timelineTrack");
  if (!track) return 0;
  const rect = track.getBoundingClientRect();
  if (rect.width <= 0) return 0;
  const ratio = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
  return ratio * getEffectiveDuration();
}

// ============================================================================
// [Time & Schedule Manager Client Logic (/scheduler/sessions & /scheduler/students)]
// ============================================================================

// [Browser IANA timezone detection]
//
// Detects the user's local IANA timezone from the browser Intl API, updates the header badge,
// ensures select elements include the detected timezone, and initializes default local date/time inputs.
function initLocalTimezoneDefaults() {
  try {
    const resolved = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (resolved) {
      detectedLocalTimezone = resolved;
    }
  } catch (e) { }

  const badgeEl = document.getElementById("detectedLocalTzBadge");
  if (badgeEl) {
    badgeEl.textContent = detectedLocalTimezone;
  }

  ["schedTimezoneSelect", "studentTimezoneSelect"].forEach(selectId => {
    const sel = document.getElementById(selectId);
    if (!sel) return;
    const exists = Array.from(sel.options).some(opt => opt.value === detectedLocalTimezone);
    if (!exists) {
      const opt = document.createElement("option");
      opt.value = detectedLocalTimezone;
      opt.textContent = `${detectedLocalTimezone} (Browser Local)`;
      sel.insertBefore(opt, sel.firstChild);
    }
    sel.value = detectedLocalTimezone;
  });

  const dateInput = document.getElementById("schedDateInput");
  const timeInput = document.getElementById("schedTimeInput");
  if (dateInput && !dateInput.value) {
    const now = new Date();
    const yyyy = now.getFullYear();
    const mm = String(now.getMonth() + 1).padStart(2, "0");
    const dd = String(now.getDate()).padStart(2, "0");
    dateInput.value = `${yyyy}-${mm}-${dd}`;
  }
  if (timeInput && !timeInput.value) {
    const now = new Date();
    const nextHour = (now.getHours() + 1) % 24;
    timeInput.value = `${String(nextHour).padStart(2, "0")}:00`;
  }

  updateScheduleLocalPreview();
}

// [Duration preset button helper]
//
// Sets the session duration input in minutes and updates the local window preview.
function setScheduleDurationPreset(minutes) {
  const durInput = document.getElementById("schedDurationInput");
  if (!durInput) return;
  durInput.value = String(minutes);
  updateScheduleLocalPreview();
}

// [Live local time window preview]
//
// Computes and formats the local start-to-end time range and weekday in the chosen IANA timezone.
function updateScheduleLocalPreview() {
  const previewEl = document.getElementById("schedLocalRangePreview");
  const dateInput = document.getElementById("schedDateInput");
  const timeInput = document.getElementById("schedTimeInput");
  const tzSelect = document.getElementById("schedTimezoneSelect");
  const durInput = document.getElementById("schedDurationInput");
  if (!previewEl || !dateInput || !timeInput || !tzSelect || !durInput) return;

  const dateVal = dateInput.value;
  const timeVal = timeInput.value;
  const tzVal = tzSelect.value || detectedLocalTimezone;
  const durationMin = Math.max(5, parseInt(durInput.value || "60", 10));

  if (!dateVal || !timeVal) {
    previewEl.textContent = "Select a local date and start time above.";
    return;
  }

  const [year, month, day] = dateVal.split("-").map(Number);
  const [hour, minute] = timeVal.split(":").map(Number);
  const startDt = new Date(year, (month || 1) - 1, day || 1, hour || 0, minute || 0);
  const endDt = new Date(startDt.getTime() + durationMin * 60000);

  const weekdays = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  const weekday = weekdays[startDt.getDay()] || "";
  const endHH = String(endDt.getHours()).padStart(2, "0");
  const endMM = String(endDt.getMinutes()).padStart(2, "0");

  previewEl.innerHTML = `<i class="bi bi-clock me-1 text-success"></i><strong>${weekday}, ${dateVal}</strong> | ${timeVal} - ${endHH}:${endMM} (${durationMin}m) in <strong>${tzVal}</strong>`;
}

// [Global scheduler summary counts]
//
// Updates navbar and Service Hub counters for scheduled sessions and registered students.
async function fetchSchedulerSummary() {
  try {
    const [sessRes, studRes] = await Promise.all([
      fetch("/api/scheduler/sessions"),
      fetch("/api/scheduler/students")
    ]);
    if (sessRes.ok) {
      const sessions = await sessRes.json();
      schedulerSessions = sessions;
      const navCount = document.getElementById("statSchedulesCount");
      if (navCount) navCount.textContent = String(sessions.length);
      const hubCount = document.getElementById("hubSchedulesCount");
      if (hubCount) hubCount.textContent = String(sessions.length);
    }
    if (studRes.ok) {
      const students = await studRes.json();
      schedulerStudents = students;
      const hubStudCount = document.getElementById("hubStudentsCount");
      if (hubStudCount) hubStudCount.textContent = String(students.length);
    }
  } catch (err) {
    console.error("Failed to fetch scheduler summary", err);
  }
}

// [Populate student selector dropdowns]
//
// Synchronizes #schedStudentSelect (active students) and #schedFilterStudentSelect with registered students.
function populateStudentDropdowns() {
  const createSel = document.getElementById("schedStudentSelect");
  const filterSel = document.getElementById("schedFilterStudentSelect");
  const activeStudents = schedulerStudents.filter(st => !st.is_archived);

  if (createSel) {
    const prevVal = createSel.value;
    createSel.innerHTML = "<option value=\"\">-- Select an active student --</option>";
    activeStudents.forEach(st => {
      const opt = document.createElement("option");
      opt.value = String(st.id);
      opt.textContent = `${st.name}${st.username ? ` (${st.username})` : ""} [${st.timezone}]`;
      createSel.appendChild(opt);
    });
    if (prevVal && activeStudents.some(s => String(s.id) === String(prevVal))) {
      createSel.value = prevVal;
    } else if (activeStudents.length === 1) {
      createSel.value = String(activeStudents[0].id);
    }
  }

  if (filterSel) {
    const prevFilter = filterSel.value;
    filterSel.innerHTML = "<option value=\"\">All Students</option>";
    schedulerStudents.forEach(st => {
      const opt = document.createElement("option");
      opt.value = String(st.id);
      const archTag = st.is_archived ? " [Archived]" : "";
      opt.textContent = `${st.name}${archTag} (${st.total_sessions || 0})`;
      filterSel.appendChild(opt);
    });
    if (prevFilter && schedulerStudents.some(s => String(s.id) === String(prevFilter))) {
      filterSel.value = prevFilter;
    }
  }
}

function toggleSchedulesArchiveView() {
  isSchedulesArchiveView = !isSchedulesArchiveView;
  const titleEl = document.getElementById("schedulesViewTitle");
  if (titleEl) {
    titleEl.textContent = isSchedulesArchiveView ? "Archived Scheduled Sessions" : "Scheduled Sessions";
  }
  const toggleBtn = document.getElementById("toggleSchedulesViewBtn");
  if (toggleBtn) {
    toggleBtn.innerHTML = isSchedulesArchiveView
      ? "<i class=\"bi bi-list-ul me-1\"></i>Active View"
      : "<i class=\"bi bi-archive me-1\"></i>Archive View";
  }
  const bulkBtn = document.getElementById("bulkSchedulesArchiveBtn");
  if (bulkBtn) {
    bulkBtn.textContent = isSchedulesArchiveView ? "Unarchive" : "Archive";
  }
  fetchSchedules();
}

function toggleSelectAllSchedules() {
  const selectAllEl = document.getElementById("selectAllSchedules");
  const checked = selectAllEl ? Boolean(selectAllEl.checked) : false;
  document.querySelectorAll(".schedule-row-checkbox").forEach(cb => {
    cb.checked = checked;
  });
}

async function bulkSchedulesAction(action) {
  let effectiveAction = action;
  if (effectiveAction === "archive" && isSchedulesArchiveView) {
    effectiveAction = "unarchive";
  }
  const ids = Array.from(document.querySelectorAll(".schedule-row-checkbox:checked")).map(cb => parseInt(cb.value, 10));
  if (ids.length === 0) {
    alert("Please select one or more scheduled sessions first.");
    return;
  }
  if (effectiveAction === "delete" && !confirm(`Delete ${ids.length} selected session(s)?`)) {
    return;
  }
  await fetch("/api/scheduler/sessions/bulk", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action: effectiveAction, item_ids: ids })
  });
  fetchSchedules();
}

// [Fetch and render schedules on /scheduler/sessions]
//
// Loads students and filtered sessions from SQLite and updates the schedules table.
async function fetchSchedules() {
  try {
    const filterSel = document.getElementById("schedFilterStudentSelect");
    const studentId = filterSel ? filterSel.value : "";
    const params = new URLSearchParams();
    params.set("archived", String(isSchedulesArchiveView));
    if (studentId) params.set("student_id", studentId);

    const [studRes, sessRes] = await Promise.all([
      fetch("/api/scheduler/students?include_archived=true"),
      fetch(`/api/scheduler/sessions?${params.toString()}`)
    ]);

    if (studRes.ok) {
      schedulerStudents = await studRes.json();
      populateStudentDropdowns();
      const hubStudCount = document.getElementById("hubStudentsCount");
      if (hubStudCount) hubStudCount.textContent = String(schedulerStudents.filter(s => !s.is_archived).length);
    }

    if (sessRes.ok) {
      schedulerSessions = await sessRes.json();
      if (!studentId && !isSchedulesArchiveView) {
        const navCount = document.getElementById("statSchedulesCount");
        if (navCount) navCount.textContent = String(schedulerSessions.length);
        const hubCount = document.getElementById("hubSchedulesCount");
        if (hubCount) hubCount.textContent = String(schedulerSessions.length);
      }
      renderSchedulesTable(schedulerSessions);
    }
  } catch (err) {
    console.error("Failed to fetch schedules", err);
  }
}

// [Render scheduled sessions table]
//
// Populates #schedulesTableBody with localized datetime controls, Zoom links, Paid/Done switches, Archive/Unarchive, and +7d duplicate actions.
function renderSchedulesTable(sessions) {
  const tbody = document.getElementById("schedulesTableBody");
  if (!tbody) return;
  tbody.innerHTML = "";
  const selectAllEl = document.getElementById("selectAllSchedules");
  if (selectAllEl) selectAllEl.checked = false;

  if (!Array.isArray(sessions) || sessions.length === 0) {
    const emptyHint = isSchedulesArchiveView
      ? "No archived scheduled sessions in this view."
      : (schedulerStudents.length === 0
        ? "No students registered yet. <a href=\"/scheduler/students\" class=\"fw-semibold\">Register a student first</a>, then add sessions."
        : "No active scheduled sessions in this view. Use the panel above to add a localized session.");
    tbody.innerHTML = `<tr><td colspan="8" class="text-center py-5 text-muted">${emptyHint}</td></tr>`;
    return;
  }

  sessions.forEach(s => {
    const tr = document.createElement("tr");
    const safeNote = (s.note || "").replace(/"/g, "&quot;");
    const zoomHtml = s.zoom_join_url
      ? `<a href="${s.zoom_join_url}" target="_blank" rel="noopener" class="badge bg-primary-subtle text-primary border border-primary-subtle text-decoration-none px-2 py-1"><i class="bi bi-camera-video-fill me-1"></i>Zoom #${s.zoom_meeting_id || "Join"}</a>`
      : `<button type="button" class="btn btn-sm btn-outline-primary py-0 px-2" style="font-size: 0.75rem;" onclick="createSingleSessionZoom(${s.id})"><i class="bi bi-camera-video me-1"></i>Create Zoom</button>`;

    const archiveBtnHtml = `
      <button type="button" class="btn-icon" title="${isSchedulesArchiveView ? "Unarchive session" : "Archive session"}"
              onclick="updateScheduleField(${s.id}, { is_archived: ${!isSchedulesArchiveView} })">
        <i class="bi bi-${isSchedulesArchiveView ? "arrow-up-square" : "archive"}"></i>
      </button>`;

    tr.innerHTML = `
      <td class="ps-3">
        <input type="checkbox" class="form-check-input schedule-row-checkbox" value="${s.id}">
      </td>
      <td>
        <div class="d-flex flex-wrap align-items-center gap-1">
          <span class="badge bg-success-subtle text-success border border-success-subtle font-monospace">${s.topic_code || "Session"}</span>
          <span class="badge bg-light text-secondary border font-monospace">${s.schedule_uid || ""}</span>
        </div>
        <div class="fw-semibold text-dark mt-1">${s.student_name || "Student"}${s.student_username ? ` <span class="small text-muted fw-normal">(${s.student_username})</span>` : ""}</div>
      </td>
      <td>
        <input type="datetime-local" class="form-control form-control-sm font-monospace mb-1" style="max-width: 205px;" value="${s.start_time_local}" onchange="updateScheduleField(${s.id}, { start_time_local: this.value })">
        <div class="small text-secondary font-monospace" style="font-size: 0.75rem;">${s.display_local || `${s.start_time_local} (${s.timezone})`}</div>
      </td>
      <td>
        <div class="input-group input-group-sm" style="width: 88px;">
          <input type="number" class="form-control text-center px-1" min="10" max="480" step="5" value="${s.duration_min}" onchange="updateScheduleField(${s.id}, { duration_min: parseInt(this.value || '60', 10) })">
          <span class="input-group-text px-1">m</span>
        </div>
      </td>
      <td>
        <input type="text" class="form-control form-control-sm" placeholder="Internal note..." value="${safeNote}" onchange="updateScheduleField(${s.id}, { note: this.value })">
      </td>
      <td>
        ${zoomHtml}
      </td>
      <td>
        <div class="d-flex flex-column gap-1">
          <div class="form-check form-switch mb-0">
            <input class="form-check-input" type="checkbox" id="paidSwitch_${s.id}" ${s.is_paid ? "checked" : ""} onchange="updateScheduleField(${s.id}, { is_paid: this.checked })">
            <label class="form-check-label small ${s.is_paid ? "text-success fw-semibold" : "text-muted"}" for="paidSwitch_${s.id}">${s.is_paid ? "Paid" : "Unpaid"}</label>
          </div>
          <div class="form-check form-switch mb-0">
            <input class="form-check-input" type="checkbox" id="doneSwitch_${s.id}" ${s.is_done ? "checked" : ""} onchange="updateScheduleField(${s.id}, { is_done: this.checked })">
            <label class="form-check-label small ${s.is_done ? "text-primary fw-semibold" : "text-muted"}" for="doneSwitch_${s.id}">${s.is_done ? "Done" : "Pending"}</label>
          </div>
        </div>
      </td>
      <td class="text-end pe-3">
        <div class="d-inline-flex align-items-center gap-1">
          <button type="button" class="btn btn-sm btn-outline-secondary py-1 px-2" title="Duplicate session +7 days (next week at same local time)" onclick="duplicateScheduleNextWeek(${s.id})">
            +7d
          </button>
          ${archiveBtnHtml}
          <button type="button" class="btn-icon btn-icon-danger" title="Delete scheduled session" onclick="deleteScheduleItem(${s.id})">
            <i class="bi bi-trash3"></i>
          </button>
        </div>
      </td>
    `;
    tbody.appendChild(tr);
  });
}

async function updateScheduleField(scheduleId, patchData) {
  try {
    const res = await fetch(`/api/scheduler/sessions/${scheduleId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patchData)
    });
    const data = await res.json();
    if (!res.ok || data.error) {
      setFeedback("scheduleActionStatus", data.error || "Failed to update session.", "error");
    } else {
      setFeedback("scheduleActionStatus", `Updated session ${data.schedule.topic_code} (${data.schedule.display_local}).`, "success");
      fetchSchedules();
    }
  } catch (err) {
    setFeedback("scheduleActionStatus", "Network error while updating session.", "error");
  }
}

async function duplicateScheduleNextWeek(scheduleId) {
  try {
    const res = await fetch(`/api/scheduler/sessions/${scheduleId}/duplicate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ days: 7 })
    });
    const data = await res.json();
    if (!res.ok || data.error) {
      setFeedback("scheduleActionStatus", data.error || "Could not duplicate session.", "error");
    } else {
      setFeedback("scheduleActionStatus", `${data.message}: ${data.schedule.topic_code} (${data.schedule.display_local}).`, "success");
      fetchSchedules();
    }
  } catch (err) {
    setFeedback("scheduleActionStatus", "Request failed while duplicating session.", "error");
  }
}

async function deleteScheduleItem(scheduleId) {
  if (!confirm("Delete this scheduled session?")) return;
  try {
    const res = await fetch(`/api/scheduler/sessions/${scheduleId}`, { method: "DELETE" });
    if (res.ok) {
      setFeedback("scheduleActionStatus", "Scheduled session deleted.", "info");
      fetchSchedules();
    }
  } catch (err) {
    setFeedback("scheduleActionStatus", "Failed to delete session.", "error");
  }
}

async function createSingleSessionZoom(scheduleId) {
  setFeedback("scheduleActionStatus", "Creating Zoom meeting via Server-to-Server OAuth...", "info");
  try {
    const res = await fetch(`/api/scheduler/sessions/${scheduleId}/zoom`, { method: "POST" });
    const data = await res.json();
    if (res.status === 428 || data.prompt_setup) {
      setFeedback("scheduleActionStatus", data.error || "Required Zoom tokens are missing in SQLite.", "error");
      openTokenPromptModal("zoom", data.error, () => createSingleSessionZoom(scheduleId));
      return;
    }
    if (!res.ok || data.error) {
      setFeedback("scheduleActionStatus", data.error || "Zoom meeting creation failed.", "error");
    } else {
      const mId = (data.zoom && data.zoom.meeting_id) ? data.zoom.meeting_id : "Link";
      setFeedback("scheduleActionStatus", `${data.message} (#${mId}).`, "success");
      fetchSchedules();
      fetchPersistedTokens();
    }
  } catch (err) {
    setFeedback("scheduleActionStatus", "Network error while contacting Zoom endpoint.", "error");
  }
}

async function syncPendingZoomMeetings() {
  const filterSel = document.getElementById("schedFilterStudentSelect");
  const studentId = filterSel && filterSel.value ? parseInt(filterSel.value, 10) : null;
  const btn = document.getElementById("batchZoomBtn");
  if (btn) btn.disabled = true;
  setFeedback("scheduleActionStatus", "Synchronizing pending Zoom meetings (skipping completed and already-linked sessions)...", "info");

  try {
    const res = await fetch("/api/scheduler/zoom-sync", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ student_id: studentId })
    });
    const data = await res.json();
    if (res.status === 428 || data.prompt_setup) {
      setFeedback("scheduleActionStatus", data.error || "Required Zoom tokens are missing in SQLite.", "error");
      openTokenPromptModal("zoom", data.error, () => syncPendingZoomMeetings());
      return;
    }
    if (!res.ok || data.error) {
      setFeedback("scheduleActionStatus", data.error || "Batch Zoom sync failed.", "error");
    } else {
      const errResults = Array.isArray(data.results) ? data.results.filter(r => r.status === "error") : [];
      const errNote = errResults.length > 0
        ? ` | Errors: ${errResults.map(e => `${e.topic}: ${e.error}`).join("; ")}`
        : "";
      const tone = errResults.length > 0 && data.created_count === 0 ? "error" : "success";
      setFeedback("scheduleActionStatus", `${data.message}${errNote}`, tone);
      fetchSchedules();
      fetchPersistedTokens();
    }
  } catch (err) {
    setFeedback("scheduleActionStatus", "Request failed during batch Zoom sync.", "error");
  } finally {
    if (btn) btn.disabled = false;
  }
}

function downloadLocalTimezoneIcs() {
  const tzSelect = document.getElementById("schedTimezoneSelect");
  const filterSel = document.getElementById("schedFilterStudentSelect");
  const tz = (tzSelect && tzSelect.value) ? tzSelect.value : detectedLocalTimezone;
  const studentId = (filterSel && filterSel.value) ? filterSel.value : "";

  const params = new URLSearchParams();
  params.set("timezone", tz);
  if (studentId) params.set("student_id", studentId);

  const url = `/api/scheduler/ics?${params.toString()}`;
  const link = document.createElement("a");
  link.href = url;
  link.style.display = "none";
  document.body.appendChild(link);
  link.click();
  setTimeout(() => link.remove(), 1000);

  setFeedback("scheduleActionStatus", `Exported RFC 5545 .ics calendar anchored to local timezone ${tz} (DTSTART;TZID=${tz}).`, "success");
}

// ============================================================================
// [Guided SQLite API Token & Credential Setup Prompt Modal (api_tokens table)]
// ============================================================================

let tokenReadinessState = {
  zoom_ready: false,
  smtp_ready: false,
  missing_zoom_keys: [],
  missing_smtp_keys: [],
  email_noninteractive: false,
  configured_count: 0,
  total_count: 0,
  tokens: []
};
let tokenModalServiceFilter = "all";
let pendingTokenRetryCallback = null;

async function fetchPersistedTokens() {
  try {
    const res = await fetch("/api/scheduler/tokens/status?mask=true");
    if (!res.ok) return;
    tokenReadinessState = await res.json();
    updateTokenReadinessUI();
  } catch (err) {
    console.error("Failed to fetch token readiness status", err);
  }
}

function updateTokenReadinessUI() {
  const countBadge = document.getElementById("configuredTokensCountBadge");
  if (countBadge) {
    countBadge.textContent = `${tokenReadinessState.configured_count}/${tokenReadinessState.total_count}`;
  }

  const zoomBadge = document.getElementById("modalZoomReadyBadge");
  if (zoomBadge) {
    zoomBadge.textContent = tokenReadinessState.zoom_ready ? "Ready" : `${tokenReadinessState.missing_zoom_keys.length} missing`;
  }
  const smtpBadge = document.getElementById("modalSmtpReadyBadge");
  if (smtpBadge) {
    smtpBadge.textContent = tokenReadinessState.smtp_ready ? "Ready" : `${tokenReadinessState.missing_smtp_keys.length} missing`;
  }

  const banner = document.getElementById("schedulerTokenReadinessBanner");
  const bannerTitle = document.getElementById("schedulerTokenBannerTitle");
  const bannerText = document.getElementById("schedulerTokenBannerText");
  if (banner) {
    const isSessionsPage = Boolean(document.getElementById("schedulesTableBody"));
    const isStudentsPage = Boolean(document.getElementById("studentsListContainer"));
    if (isSessionsPage && !tokenReadinessState.zoom_ready) {
      banner.classList.remove("d-none");
      if (bannerTitle) bannerTitle.textContent = "Zoom OAuth Credentials Not Yet Configured in SQLite";
      if (bannerText) {
        bannerText.textContent = `Missing required SQLite tokens: ${tokenReadinessState.missing_zoom_keys.join(", ")}. You will be prompted when creating Zoom links, or click 'Prompt & Configure Tokens' now.`;
      }
    } else if (isStudentsPage && !tokenReadinessState.smtp_ready) {
      banner.classList.remove("d-none");
      if (bannerTitle) bannerTitle.textContent = "Gmail SMTP Credentials Not Yet Configured in SQLite";
      if (bannerText) {
        bannerText.textContent = `Trivial defaults (smtp.gmail.com, port 465, SSL) are already set in SQLite. Missing required tokens: ${tokenReadinessState.missing_smtp_keys.join(", ")}.`;
      }
    } else {
      banner.classList.add("d-none");
    }
  }
}

function openTokenPromptModal(serviceFilter = "all", promptReason = "", retryCallback = null) {
  tokenModalServiceFilter = serviceFilter || "all";
  pendingTokenRetryCallback = typeof retryCallback === "function" ? retryCallback : null;

  const modal = document.getElementById("tokenPromptModal");
  if (!modal) return;

  const alertBox = document.getElementById("tokenModalPromptAlert");
  if (alertBox) {
    if (promptReason) {
      alertBox.classList.remove("d-none");
      alertBox.innerHTML = `<i class="bi bi-shield-exclamation me-1"></i><strong>Action Prompted Credential Setup</strong> - ${promptReason}. Enter the required fields below to persist them in SQLite and continue.`;
    } else {
      alertBox.classList.add("d-none");
      alertBox.textContent = "";
    }
  }

  setFeedback("tokenModalStatus", "", "info");
  modal.classList.remove("d-none");
  fetchPersistedTokens().then(() => {
    setTokenModalServiceFilter(tokenModalServiceFilter);
  });
}

function closeTokenPromptModal() {
  const modal = document.getElementById("tokenPromptModal");
  if (modal) modal.classList.add("d-none");
  pendingTokenRetryCallback = null;
}

function setTokenModalServiceFilter(filter) {
  tokenModalServiceFilter = filter || "all";
  const tabMap = {
    all: document.getElementById("tokTabAll"),
    zoom: document.getElementById("tokTabZoom"),
    smtp: document.getElementById("tokTabSmtp")
  };
  Object.entries(tabMap).forEach(([key, btn]) => {
    if (!btn) return;
    btn.className = key === tokenModalServiceFilter ? "btn btn-dark" : "btn btn-outline-dark";
  });

  const titleEl = document.getElementById("tokenModalTitle");
  if (titleEl) {
    if (tokenModalServiceFilter === "zoom") {
      titleEl.textContent = "Zoom Server-to-Server OAuth Setup (Persisted in SQLite)";
    } else if (tokenModalServiceFilter === "smtp") {
      titleEl.textContent = "Gmail SMTP & Report Signature Setup (Persisted in SQLite)";
    } else {
      titleEl.textContent = "Configure Persisted API Tokens in SQLite (api_tokens)";
    }
  }
  const delLabelEl = document.getElementById("deleteServiceBtnLabel");
  if (delLabelEl) {
    delLabelEl.textContent = tokenModalServiceFilter === "zoom"
      ? "Zoom"
      : (tokenModalServiceFilter === "smtp" ? "Gmail SMTP" : "All");
  }
  renderTokenPromptModalFields();
}

function renderTokenPromptModalFields() {
  const grid = document.getElementById("tokenModalFieldsGrid");
  if (!grid) return;
  grid.innerHTML = "";

  const tokens = Array.isArray(tokenReadinessState.tokens) ? tokenReadinessState.tokens : [];
  const filtered = tokens.filter(t => tokenModalServiceFilter === "all" || t.service_name === tokenModalServiceFilter);

  filtered.forEach(tok => {
    const col = document.createElement("div");
    col.className = "col-md-6";

    let catBadge = "";
    if (tok.category === "required_credential") {
      catBadge = tok.is_configured
        ? "<span class=\"badge bg-success-subtle text-success border border-success-subtle\">Required (Persisted in DB)</span>"
        : "<span class=\"badge bg-danger-subtle text-danger border border-danger-subtle\">Required (Prompted - Empty)</span>";
    } else if (tok.category === "trivial_default") {
      catBadge = `<span class="badge bg-primary-subtle text-primary border border-primary-subtle">Trivial Default (${tok.default_value})</span>`;
    } else if (tok.category === "auto_cached_token") {
      catBadge = tok.is_configured
        ? "<span class=\"badge bg-info-subtle text-info-emphasis border border-info-subtle\">Cached OAuth Bearer Token</span>"
        : "<span class=\"badge bg-secondary-subtle text-secondary border\">Auto-Negotiated on Sync</span>";
    } else {
      catBadge = "<span class=\"badge bg-light text-secondary border\">Optional / Auto-Fallback</span>";
    }

    const expHtml = tok.expires_at
      ? `<div class="small font-monospace text-success mt-1"><i class="bi bi-clock-history me-1"></i>Cached in DB until ${tok.expires_at}</div>`
      : "";

    let inputControlHtml = "";
    if (tok.input_type === "select" && Array.isArray(tok.options)) {
      const currVal = tok.token_value || tok.default_value || "";
      const optsHtml = tok.options.map(opt => `<option value="${opt}" ${String(currVal) === String(opt) ? "selected" : ""}>${opt}</option>`).join("");
      inputControlHtml = `
        <select class="form-select form-select-sm font-monospace modal-token-input"
                data-token-key="${tok.token_key}"
                onchange="onModalTokenInputChanged('${tok.token_key}', this.value)">
          ${optsHtml}
        </select>`;
    } else if (tok.input_type === "readonly") {
      const disp = tok.is_configured ? `Cached in SQLite (${tok.masked_value})` : "Will be auto-populated by Zoom OAuth exchange";
      inputControlHtml = `
        <input type="text" class="form-control form-control-sm font-monospace bg-white" value="${disp}" readonly disabled>`;
    } else if (tok.is_secret) {
      const ph = tok.is_configured
        ? `Saved in SQLite (${tok.masked_value}) - leave blank to keep or type to replace`
        : (tok.placeholder || "Enter secret credential...");
      inputControlHtml = `
        <div class="input-group input-group-sm">
          <input type="password"
                 id="modalTokInput_${tok.token_key}"
                 class="form-control font-monospace modal-token-input"
                 data-token-key="${tok.token_key}"
                 value=""
                 placeholder="${ph}">
          <button class="btn btn-outline-secondary" type="button" title="Toggle secret visibility"
                  onclick="toggleSecretInputVisibility('modalTokInput_${tok.token_key}')">
            <i class="bi bi-eye"></i>
          </button>
        </div>`;
    } else {
      const currVal = (tok.token_value !== undefined && tok.token_value !== "") ? tok.token_value : (tok.default_value || "");
      inputControlHtml = `
        <input type="${tok.input_type === "number" ? "number" : "text"}"
               id="modalTokInput_${tok.token_key}"
               class="form-control form-control-sm font-monospace modal-token-input"
               data-token-key="${tok.token_key}"
               value="${String(currVal).replace(/"/g, "&quot;")}"
               placeholder="${(tok.placeholder || "").replace(/"/g, "&quot;")}"
               oninput="onModalTokenInputChanged('${tok.token_key}', this.value)">`;
    }

    const deleteSingleBtnHtml = tok.is_configured
      ? `<button type="button" class="btn-icon btn-icon-danger py-0 px-1" style="width:24px;height:24px;"
                 title="Delete / clear ${tok.token_key} from SQLite (use when token is reset or rotated)"
                 onclick="deleteSinglePersistedToken('${tok.token_key}')">
           <i class="bi bi-trash3" style="font-size:0.75rem;"></i>
         </button>`
      : "";

    col.innerHTML = `
      <div class="p-3 border rounded-3 h-100 ${tok.is_required && !tok.is_configured ? "border-warning bg-warning bg-opacity-10" : "bg-light"}">
        <div class="d-flex flex-wrap justify-content-between align-items-center gap-1 mb-1">
          <span class="badge bg-white text-secondary border font-monospace">${tok.token_uid}</span>
          <div class="d-flex align-items-center gap-1">
            ${catBadge}
            ${deleteSingleBtnHtml}
          </div>
        </div>
        <div class="fw-bold small text-dark">${tok.label} <span class="text-muted font-monospace fw-normal">(${tok.token_key})</span></div>
        <div class="my-2">${inputControlHtml}</div>
        <div class="text-secondary" style="font-size:0.76rem;line-height:1.35;">
          <i class="bi bi-lightbulb text-warning me-1"></i>${tok.help_text || ""}
        </div>
        ${expHtml}
      </div>
    `;
    grid.appendChild(col);
  });
}

async function deleteSinglePersistedToken(tokenKey) {
  if (!confirm(`Delete persisted credential "${tokenKey}" from SQLite?`)) {
    return;
  }
  setFeedback("tokenModalStatus", `Deleting ${tokenKey} from SQLite...`, "info");
  try {
    const res = await fetch(`/api/scheduler/tokens/${encodeURIComponent(tokenKey)}`, {
      method: "DELETE"
    });
    const data = await res.json();
    if (!res.ok || data.error) {
      setFeedback("tokenModalStatus", data.error || `Failed to delete ${tokenKey}.`, "error");
    } else {
      if (data.readiness) {
        tokenReadinessState = data.readiness;
      }
      updateTokenReadinessUI();
      renderTokenPromptModalFields();
      setFeedback("tokenModalStatus", data.message, "success");
    }
  } catch (err) {
    setFeedback("tokenModalStatus", `Network error while deleting ${tokenKey}.`, "error");
  }
}

async function deleteActiveServiceTokens() {
  const svc = tokenModalServiceFilter === "all" ? null : tokenModalServiceFilter;
  const label = svc === "zoom" ? "Zoom OAuth" : (svc === "smtp" ? "Gmail SMTP" : "All Zoom & Gmail");
  if (!confirm(`Delete persisted ${label} credentials from SQLite (trivial defaults such as smtp.gmail.com and port 465 will be preserved)?`)) {
    return;
  }
  setFeedback("tokenModalStatus", `Deleting ${label} credentials from SQLite...`, "info");
  try {
    const res = await fetch("/api/scheduler/tokens/reset", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ service_name: svc })
    });
    const data = await res.json();
    if (res.ok && data.readiness) {
      tokenReadinessState = data.readiness;
      updateTokenReadinessUI();
      renderTokenPromptModalFields();
      setFeedback("tokenModalStatus", `Deleted ${label} credentials in SQLite.`, "success");
    }
  } catch (err) {
    setFeedback("tokenModalStatus", "Failed to delete service credentials.", "error");
  }
}

function toggleSecretInputVisibility(inputId) {
  const el = document.getElementById(inputId);
  if (!el) return;
  el.type = el.type === "password" ? "text" : "password";
}

function onModalTokenInputChanged(tokenKey, newValue) {
  if (tokenKey === "SMTP_SECURITY") {
    const portInput = document.getElementById("modalTokInput_SMTP_PORT");
    if (portInput) {
      portInput.value = newValue === "STARTTLS" ? "587" : "465";
    }
  } else if (tokenKey === "SMTP_USERNAME") {
    const senderInput = document.getElementById("modalTokInput_SMTP_SENDER");
    if (senderInput && !senderInput.value.trim()) {
      senderInput.placeholder = `Auto-defaults to ${newValue || "SMTP_USERNAME"}`;
    }
  }
}

async function saveModalTokensAndContinue() {
  const inputs = document.querySelectorAll(".modal-token-input");
  const payload = {};
  inputs.forEach(inp => {
    const k = inp.dataset.tokenKey;
    if (k) {
      payload[k] = inp.value;
    }
  });

  const btn = document.getElementById("tokenModalSaveBtn");
  if (btn) btn.disabled = true;
  setFeedback("tokenModalStatus", "Persisting tokens and credentials to SQLite api_tokens table...", "info");

  try {
    const res = await fetch("/api/scheduler/tokens", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tokens: payload })
    });
    const data = await res.json();
    if (!res.ok || data.error) {
      setFeedback("tokenModalStatus", data.error || "Failed to save tokens.", "error");
    } else {
      if (data.readiness) {
        tokenReadinessState = data.readiness;
      }
      updateTokenReadinessUI();
      renderTokenPromptModalFields();
      setFeedback("tokenModalStatus", data.message, "success");

      if (activeReportStudentId) {
        refreshEmailReportPreview(false);
      }

      const retryFn = pendingTokenRetryCallback;
      const canRetryZoom = tokenModalServiceFilter === "zoom" && tokenReadinessState.zoom_ready;
      const canRetrySmtp = tokenModalServiceFilter === "smtp" && tokenReadinessState.smtp_ready;
      if (retryFn && (canRetryZoom || canRetrySmtp || tokenModalServiceFilter === "all")) {
        pendingTokenRetryCallback = null;
        setTimeout(() => {
          closeTokenPromptModal();
          retryFn();
        }, 450);
      }
    }
  } catch (err) {
    setFeedback("tokenModalStatus", "Network error while saving tokens to SQLite.", "error");
  } finally {
    if (btn) btn.disabled = false;
  }
}

// [Dynamic Recipient Email Input Rows for Register Student]
//
// Allows adding and removing individual email inputs via button click instead of typing raw CSV.
function addStudentEmailInputRow(initialValue = "") {
  const list = document.getElementById("studentEmailInputsList");
  if (!list) return;

  const col = document.createElement("div");
  col.className = "col-md-6 student-email-row-col";
  const safeVal = String(initialValue || "").replace(/"/g, "&quot;");
  col.innerHTML = `
    <div class="input-group input-group-sm">
      <span class="input-group-text bg-white"><i class="bi bi-envelope"></i></span>
      <input type="email" class="form-control student-email-row-input" placeholder="recipient@example.com" value="${safeVal}">
      <button type="button" class="btn btn-outline-danger" title="Remove email field" onclick="removeStudentEmailInputRow(this)">
        <i class="bi bi-x-lg"></i>
      </button>
    </div>
  `;
  list.appendChild(col);
  const input = col.querySelector("input");
  if (input && !initialValue) input.focus();
}

function removeStudentEmailInputRow(btnEl) {
  const list = document.getElementById("studentEmailInputsList");
  if (!list) return;
  const col = btnEl.closest(".student-email-row-col");
  if (!col) return;
  const allCols = list.querySelectorAll(".student-email-row-col");
  if (allCols.length <= 1) {
    const inp = col.querySelector(".student-email-row-input");
    if (inp) inp.value = "";
    return;
  }
  col.remove();
}

function resetStudentEmailInputRows() {
  const list = document.getElementById("studentEmailInputsList");
  if (!list) return;
  list.innerHTML = "";
  addStudentEmailInputRow("");
}

function collectStudentEmailInputs() {
  const inputs = document.querySelectorAll(".student-email-row-input");
  const emails = [];
  inputs.forEach(inp => {
    const val = (inp.value || "").trim();
    if (val && !emails.includes(val)) {
      emails.push(val);
    }
  });
  return emails;
}

async function promptAddEmailToExistingStudent(studentId) {
  const st = schedulerStudents.find(s => s.id === studentId);
  if (!st) return;
  const newEmail = (prompt(`Add recipient email address for ${st.name}:`) || "").trim();
  if (!newEmail) return;
  const current = Array.isArray(st.emails) ? st.emails : [];
  if (current.includes(newEmail)) return;
  const updatedEmails = [...current, newEmail];
  await fetch(`/api/scheduler/students/${studentId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ emails: updatedEmails })
  });
  await fetchStudents();
  if (activeReportStudentId === studentId) {
    refreshEmailReportPreview(false, false);
  }
}

async function removeEmailFromExistingStudent(studentId, emailToRemove) {
  const st = schedulerStudents.find(s => s.id === studentId);
  if (!st) return;
  const current = Array.isArray(st.emails) ? st.emails : [];
  const updatedEmails = current.filter(e => e !== emailToRemove);
  await fetch(`/api/scheduler/students/${studentId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ emails: updatedEmails })
  });
  await fetchStudents();
  if (activeReportStudentId === studentId) {
    refreshEmailReportPreview(false, false);
  }
}

// [Student Directory & HTML Email Report Composer on /scheduler/students]
//
// Loads registered students from SQLite and renders student cards (Active vs Archive View) and the report composer.
async function fetchStudents() {
  try {
    const res = await fetch("/api/scheduler/students?include_archived=true");
    if (!res.ok) return;
    schedulerStudents = await res.json();
    const hubStudCount = document.getElementById("hubStudentsCount");
    if (hubStudCount) hubStudCount.textContent = String(schedulerStudents.filter(s => !s.is_archived).length);

    if (document.getElementById("studentsListContainer")) {
      renderStudentsList(schedulerStudents);
    }
  } catch (err) {
    console.error("Failed to fetch students", err);
  }
}

function toggleStudentsArchiveView() {
  isStudentsArchiveView = !isStudentsArchiveView;
  const titleEl = document.getElementById("studentsDirectoryTitle");
  if (titleEl) {
    titleEl.textContent = isStudentsArchiveView ? "Archived Students" : "Active Students";
  }
  const toggleBtn = document.getElementById("toggleStudentsViewBtn");
  if (toggleBtn) {
    toggleBtn.innerHTML = isStudentsArchiveView
      ? "<i class=\"bi bi-list-ul me-1\"></i>Active View"
      : "<i class=\"bi bi-archive me-1\"></i>Archive View";
  }
  const bulkBtn = document.getElementById("bulkStudentsArchiveBtn");
  if (bulkBtn) {
    bulkBtn.textContent = isStudentsArchiveView ? "Unarchive" : "Archive";
  }
  renderStudentsList(schedulerStudents);
}

function toggleSelectAllStudents() {
  const selectAllEl = document.getElementById("selectAllStudents");
  const checked = selectAllEl ? Boolean(selectAllEl.checked) : false;
  document.querySelectorAll(".student-row-checkbox").forEach(cb => {
    cb.checked = checked;
  });
}

async function bulkStudentsAction(action) {
  let effectiveAction = action;
  if (effectiveAction === "archive" && isStudentsArchiveView) {
    effectiveAction = "unarchive";
  }
  const ids = Array.from(document.querySelectorAll(".student-row-checkbox:checked")).map(cb => parseInt(cb.value, 10));
  if (ids.length === 0) {
    alert("Please select one or more students first.");
    return;
  }
  if (effectiveAction === "delete" && !confirm(`Delete ${ids.length} selected student(s) and their scheduled sessions?`)) {
    return;
  }
  await fetch("/api/scheduler/students/bulk", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action: effectiveAction, item_ids: ids })
  });
  fetchStudents();
  fetchSchedulerSummary();
}

function renderStudentsList(students) {
  const container = document.getElementById("studentsListContainer");
  if (!container) return;
  container.innerHTML = "";
  const selectAllEl = document.getElementById("selectAllStudents");
  if (selectAllEl) selectAllEl.checked = false;

  const visibleStudents = Array.isArray(students)
    ? students.filter(st => Boolean(st.is_archived) === isStudentsArchiveView)
    : [];

  const visibleBadge = document.getElementById("studentsVisibleCountBadge");
  if (visibleBadge) {
    visibleBadge.textContent = String(visibleStudents.length);
  }

  if (visibleStudents.length === 0) {
    const emptyMsg = isStudentsArchiveView
      ? "No archived students in Archive View."
      : "No active students registered yet. Use the Register Student form above.";
    container.innerHTML = `<div class="text-center py-4 text-muted small">${emptyMsg}</div>`;
    return;
  }

  visibleStudents.forEach(st => {
    const isSelected = activeReportStudentId === st.id;
    const emailList = Array.isArray(st.emails) ? st.emails : [];
    const emailPillsHtml = emailList.length > 0
      ? emailList.map(em => {
          const safeEm = String(em).replace(/'/g, "\\'").replace(/"/g, "&quot;");
          return `<span class="badge bg-light text-dark border font-monospace d-inline-flex align-items-center gap-1"><i class="bi bi-envelope text-secondary"></i>${em}<button type="button" class="btn-close" style="font-size:0.5rem;" title="Remove ${em}" onclick="event.stopPropagation();removeEmailFromExistingStudent(${st.id}, '${safeEm}')"></button></span>`;
        }).join(" ")
      : "<span class=\"small text-muted\">No recipient email configured</span>";
    const archBadge = st.is_archived
      ? "<span class=\"badge bg-warning-subtle text-warning-emphasis border border-warning-subtle\">Archived</span>"
      : "";

    const card = document.createElement("div");
    card.className = `media-item-card d-flex align-items-center justify-content-between gap-2 ${isSelected ? "active" : ""}`;

    card.innerHTML = `
      <div class="d-flex align-items-center gap-2 overflow-hidden">
        <input type="checkbox" class="form-check-input student-row-checkbox flex-shrink-0 mt-0" value="${st.id}">
        <div class="overflow-hidden">
          <div class="d-flex flex-wrap align-items-center gap-1 mb-1">
            <span class="badge bg-light text-secondary border font-monospace">${st.student_uid}</span>
            <span class="badge bg-primary-subtle text-primary border border-primary-subtle font-monospace">${st.timezone}</span>
            <span class="badge bg-light text-dark border">${st.total_sessions || 0} sessions (${st.done_sessions || 0} completed)</span>
            ${archBadge}
          </div>
          <div class="fw-semibold text-dark text-truncate mb-1">${st.name}${st.username ? ` <span class="small text-muted fw-normal">(${st.username})</span>` : ""}</div>
          <div class="d-flex flex-wrap align-items-center gap-1">
            ${emailPillsHtml}
            <button type="button" class="btn btn-sm btn-light border py-0 px-2" style="font-size:0.72rem;" title="Add another recipient email to ${st.name}" onclick="event.stopPropagation();promptAddEmailToExistingStudent(${st.id})">
              <i class="bi bi-plus-lg"></i> Email
            </button>
          </div>
        </div>
      </div>
      <div class="d-flex align-items-center gap-1 flex-shrink-0">
        <button type="button" class="btn btn-sm ${isSelected ? "btn-brand" : "btn-outline-primary"} px-2" onclick="selectStudentForReport(${st.id})">
          <i class="bi bi-envelope-paper me-1"></i>Compose Report
        </button>
        <button type="button" class="btn-icon" title="${isStudentsArchiveView ? "Unarchive Student" : "Archive Student"}" onclick="toggleStudentArchived(${st.id}, ${!st.is_archived})">
          <i class="bi bi-${isStudentsArchiveView ? "arrow-up-square" : "archive"}"></i>
        </button>
        <button type="button" class="btn-icon btn-icon-danger" title="Delete student and cascade schedules" onclick="deleteStudentItem(${st.id})">
          <i class="bi bi-trash3"></i>
        </button>
      </div>
    `;
    container.appendChild(card);
  });
}

async function toggleStudentArchived(studentId, isArchived) {
  try {
    const res = await fetch(`/api/scheduler/students/${studentId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ is_archived: Boolean(isArchived) })
    });
    if (res.ok) {
      fetchStudents();
      fetchSchedulerSummary();
    }
  } catch (err) {
    console.error("Failed to toggle student archive state", err);
  }
}

async function deleteStudentItem(studentId) {
  const st = schedulerStudents.find(s => s.id === studentId);
  const label = st ? st.name : `#${studentId}`;
  if (!confirm(`Delete student "${label}" and all associated scheduled sessions?`)) return;

  try {
    const res = await fetch(`/api/scheduler/students/${studentId}`, { method: "DELETE" });
    if (res.ok) {
      if (activeReportStudentId === studentId) {
        activeReportStudentId = null;
        const emptyEl = document.getElementById("emailComposerEmpty");
        const panelEl = document.getElementById("emailComposerPanel");
        if (emptyEl) emptyEl.classList.remove("d-none");
        if (panelEl) panelEl.classList.add("d-none");
      }
      fetchStudents();
      fetchSchedulerSummary();
    }
  } catch (err) {
    console.error("Failed to delete student", err);
  }
}

function getConfiguredDefaultReportComment() {
  const tokens = Array.isArray(tokenReadinessState.tokens) ? tokenReadinessState.tokens : [];
  const row = tokens.find(t => t.token_key === "REPORT_DEFAULT_COMMENT");
  if (row && row.token_value && row.token_value.trim()) {
    return row.token_value.trim();
  }
  return "Scribes are attached...";
}

function resetCommentToDefault() {
  const commentInput = document.getElementById("reportCommentInput");
  if (!commentInput) return;
  commentInput.value = getConfiguredDefaultReportComment();
  refreshEmailReportPreview(false, false);
  setFeedback("sendReportStatus", "Restored comment input to the Default Message.", "info");
}

async function saveCurrentCommentAsDefault() {
  const commentInput = document.getElementById("reportCommentInput");
  if (!commentInput) return;
  const newDefault = (commentInput.value || "").trim() || "Scribes are attached...";
  setFeedback("sendReportStatus", "Saving new Default Report Message in SQLite...", "info");
  try {
    const res = await fetch("/api/scheduler/tokens", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        token_key: "REPORT_DEFAULT_COMMENT",
        token_value: newDefault,
        service_name: "smtp",
        is_secret: false
      })
    });
    const data = await res.json();
    if (!res.ok || data.error) {
      setFeedback("sendReportStatus", data.error || "Failed to save Default Message.", "error");
    } else {
      if (data.readiness) {
        tokenReadinessState = data.readiness;
      }
      updateTokenReadinessUI();
      commentInput.value = newDefault;
      refreshEmailReportPreview(false, false);
      setFeedback("sendReportStatus", `Saved "${newDefault}" as the Default Report Message in SQLite.`, "success");
    }
  } catch (err) {
    setFeedback("sendReportStatus", "Network error while saving Default Message.", "error");
  }
}

async function selectStudentForReport(studentId) {
  activeReportStudentId = studentId;
  renderStudentsList(schedulerStudents);

  const emptyEl = document.getElementById("emailComposerEmpty");
  const panelEl = document.getElementById("emailComposerPanel");
  if (emptyEl) emptyEl.classList.add("d-none");
  if (panelEl) panelEl.classList.remove("d-none");

  // Always reset comment box to the configured Default Message when selecting a student
  // so one-off typed comments are never persisted across sessions or students.
  const commentInput = document.getElementById("reportCommentInput");
  if (commentInput) {
    commentInput.value = getConfiguredDefaultReportComment();
  }

  setFeedback("sendReportStatus", "", "info");
  await refreshEmailReportPreview(true, true);
}

async function refreshEmailReportPreview(resetSubject = false, promptIfMissing = false) {
  if (!activeReportStudentId) return;
  const subjInput = document.getElementById("reportSubjectInput");
  const commentInput = document.getElementById("reportCommentInput");
  const previewBox = document.getElementById("reportHtmlPreviewBox");
  const recipientsBadge = document.getElementById("reportRecipientsBadge");

  try {
    const res = await fetch("/api/scheduler/report-preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        student_id: activeReportStudentId,
        subject: (!resetSubject && subjInput) ? subjInput.value : "",
        comment: commentInput ? commentInput.value : ""
      })
    });
    const data = await res.json();
    if (!res.ok || data.error) {
      setFeedback("sendReportStatus", data.error || "Failed to generate report preview.", "error");
      return;
    }

    if (data.readiness) {
      tokenReadinessState = data.readiness;
      updateTokenReadinessUI();
    }

    const report = data.report;
    if (resetSubject && report.default_comment) {
      const commentEl = document.getElementById("reportCommentInput");
      if (commentEl) {
        commentEl.value = report.default_comment;
      }
    }
    if (recipientsBadge) {
      recipientsBadge.textContent = Array.isArray(report.recipients) && report.recipients.length > 0
        ? report.recipients.join(", ")
        : "No recipient emails on record";
    }
    if (subjInput && (resetSubject || !subjInput.value)) {
      subjInput.value = report.subject || "";
    }
    if (previewBox) {
      previewBox.innerHTML = report.body_html || "";
    }

    // Just like Zoom setup, if existing Gmail setup is not yet persisted in SQLite, prompt naturally
    if (promptIfMissing && data.prompt_setup) {
      const missingStr = Array.isArray(data.missing_tokens) ? data.missing_tokens.join(", ") : "SMTP_USERNAME, SMTP_PASSWORD";
      openTokenPromptModal(
        "smtp",
        `Gmail SMTP setup (${missingStr}) is not yet persisted in SQLite. Configure your Gmail credentials and signature below (trivial SMTP settings are pre-filled with defaults)`,
        () => refreshEmailReportPreview(false, false)
      );
    }
  } catch (err) {
    setFeedback("sendReportStatus", "Network error while generating preview.", "error");
  }
}

async function sendStudentEmailReport() {
  if (!activeReportStudentId) {
    alert("Please select a student first.");
    return;
  }

  if (!tokenReadinessState.smtp_ready) {
    const missingList = tokenReadinessState.missing_smtp_keys.join(", ") || "SMTP_USERNAME, SMTP_PASSWORD";
    openTokenPromptModal(
      "smtp",
      `Gmail SMTP credentials (${missingList}) are not yet configured in SQLite`,
      () => sendStudentEmailReport()
    );
    return;
  }

  const st = schedulerStudents.find(s => s.id === activeReportStudentId);
  const subjInput = document.getElementById("reportSubjectInput");
  const commentInput = document.getElementById("reportCommentInput");
  const filesInput = document.getElementById("reportAttachmentsInput");
  const btn = document.getElementById("sendReportBtn");
  const attCount = (filesInput && filesInput.files) ? filesInput.files.length : 0;

  if (!tokenReadinessState.email_noninteractive) {
    const recips = st && Array.isArray(st.emails) ? st.emails.join(", ") : "";
    const confirmMsg = `Send HTML Progress Report via Gmail SMTP?\n\nTo: ${recips}\nSubject: ${subjInput ? subjInput.value : ""}\nAttachments: ${attCount}`;
    if (!confirm(confirmMsg)) return;
  }

  const formData = new FormData();
  formData.append("student_id", String(activeReportStudentId));
  formData.append("subject", subjInput ? subjInput.value : "");
  formData.append("comment", commentInput ? commentInput.value : "");
  if (filesInput && filesInput.files && filesInput.files.length > 0) {
    Array.from(filesInput.files).forEach(f => formData.append("attachments", f));
  }

  if (btn) btn.disabled = true;
  setFeedback("sendReportStatus", "Sending HTML progress report via Gmail SMTP...", "info");

  try {
    const res = await fetch("/api/scheduler/send-report", {
      method: "POST",
      body: formData
    });
    const data = await res.json();
    if (res.status === 428 || data.prompt_setup) {
      setFeedback("sendReportStatus", data.error || "Gmail SMTP credentials are required.", "error");
      openTokenPromptModal("smtp", data.error, () => sendStudentEmailReport());
      return;
    }
    if (!res.ok || data.error) {
      setFeedback("sendReportStatus", data.error || "Failed to send email report.", "error");
    } else {
      setFeedback("sendReportStatus", data.message, "success");
      if (filesInput) filesInput.value = "";
      if (commentInput) commentInput.value = getConfiguredDefaultReportComment();
      refreshEmailReportPreview(false, false);
    }
  } catch (err) {
    setFeedback("sendReportStatus", "Request failed while sending email report.", "error");
  } finally {
    if (btn) btn.disabled = false;
  }
}

// [DOM initialization]
//
// Binds page-specific form submissions, interactive timeline events, merge studio listeners, and polling.
document.addEventListener("DOMContentLoaded", () => {
  const addForm = document.getElementById("addForm");
  if (addForm) {
    addForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const btn = document.getElementById("addBtn");
      const originalHtml = btn.innerHTML;
      btn.disabled = true;
      btn.innerHTML = "<span class=\"spinner-border spinner-border-sm me-1\"></span>Adding...";
      try {
        await fetch("/api/queue", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            url: document.getElementById("url").value,
            format_choice: document.getElementById("format").value
          })
        });
        document.getElementById("url").value = "";
        fetchQueue();
      } finally {
        btn.disabled = false;
        btn.innerHTML = originalHtml;
      }
    });
  }

  const targetInput = document.getElementById("targetFilenameInput");
  if (targetInput) {
    targetInput.addEventListener("input", () => {
      updateTargetNamingPreview();
      scheduleDatabaseStateSync();
    });
  }

  const mergeTargetInput = document.getElementById("mergeTargetFilenameInput");
  if (mergeTargetInput) {
    restoreMergeStudioState();
    mergeTargetInput.addEventListener("input", () => {
      updateMergeNamingPreview();
      saveMergeStudioState();
    });
  }

  const mergeStageFlag = document.getElementById("mergeStageOutputFlag");
  if (mergeStageFlag) {
    mergeStageFlag.addEventListener("change", saveMergeStudioState);
  }

  ["studioVideoPlayer", "studioAudioPlayer"].forEach(playerId => {
    const player = document.getElementById(playerId);
    if (!player) return;
    player.addEventListener("timeupdate", () => {
      if (!isDraggingPlayhead && draggingMarkerId === null) {
        updatePlayheadUI(player.currentTime || 0);
      }
    });
    player.addEventListener("loadedmetadata", () => {
      if (Number.isFinite(player.duration) && player.duration > 0) {
        chosenMediaDuration = player.duration;
      }
      updatePlayheadUI(player.currentTime || 0);
      updateTimelineScaleTicks();
      renderPartitionTimelineAndRows();
    });
    player.addEventListener("play", () => updatePlayPauseButton(false));
    player.addEventListener("pause", () => updatePlayPauseButton(true));
    player.addEventListener("ended", () => updatePlayPauseButton(true));
  });

  const viewport = document.getElementById("mediaPlayerViewport");
  if (viewport) {
    viewport.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      markCurrentPlaybackTime();
    });
    viewport.addEventListener("click", () => {
      toggleMediaPlayback();
    });
  }

  const timelineTrack = document.getElementById("timelineTrack");
  if (timelineTrack) {
    timelineTrack.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      const clickedSeconds = clientXToTimelineSeconds(e.clientX);
      addPartitionPointAtTime(clickedSeconds);
    });

    timelineTrack.addEventListener("mousedown", (e) => {
      if (e.button !== 0) return;
      isDraggingPlayhead = true;
      const targetSec = clientXToTimelineSeconds(e.clientX);
      seekPlayerToTime(targetSec);
    });
  }

  window.addEventListener("mousemove", (e) => {
    if (draggingMarkerId !== null) {
      const pt = partitionPoints.find(p => p.id === draggingMarkerId);
      if (!pt) return;
      const duration = getEffectiveDuration();
      const rawSec = clientXToTimelineSeconds(e.clientX);
      const maxAllowed = duration > 0 ? Math.max(0.5, duration - 0.2) : rawSec;
      pt.time = Math.max(0.2, Math.min(maxAllowed, Math.round(rawSec)));
      seekPlayerToTime(pt.time);
      renderPartitionTimelineAndRows();
    } else if (isDraggingPlayhead) {
      const targetSec = clientXToTimelineSeconds(e.clientX);
      seekPlayerToTime(targetSec);
    }
  });

  window.addEventListener("mouseup", () => {
    if (draggingMarkerId !== null) {
      draggingMarkerId = null;
      scheduleDatabaseStateSync();
      renderPartitionTimelineAndRows();
    }
    if (isDraggingPlayhead) {
      isDraggingPlayhead = false;
    }
  });

  const dropzone = document.getElementById("stageDropzone");
  const fileInput = document.getElementById("stageFileInput");
  if (dropzone && fileInput) {
    dropzone.addEventListener("click", () => fileInput.click());
    fileInput.addEventListener("change", () => {
      if (fileInput.files.length > 0) {
        stageUploadedFiles(fileInput.files);
        fileInput.value = "";
      }
    });

    dropzone.addEventListener("dragover", (e) => {
      e.preventDefault();
      dropzone.classList.add("drag-over");
    });
    dropzone.addEventListener("dragleave", () => {
      dropzone.classList.remove("drag-over");
    });
    dropzone.addEventListener("drop", (e) => {
      e.preventDefault();
      dropzone.classList.remove("drag-over");
      if (e.dataTransfer && e.dataTransfer.files.length > 0) {
        stageUploadedFiles(e.dataTransfer.files);
      }
    });
  }

  fetchQueue();
  fetchLocalFiles();
  initLocalTimezoneDefaults();
  fetchSchedulerSummary();

  if (document.getElementById("schedulesTableBody")) {
    fetchSchedules();
    fetchPersistedTokens();
  }
  if (document.getElementById("studentsListContainer")) {
    fetchStudents();
    fetchPersistedTokens();
  }

  ["schedDateInput", "schedTimeInput", "schedTimezoneSelect", "schedDurationInput"].forEach(inputId => {
    const el = document.getElementById(inputId);
    if (el) {
      el.addEventListener("input", updateScheduleLocalPreview);
      el.addEventListener("change", updateScheduleLocalPreview);
    }
  });

  const schedStudentSelect = document.getElementById("schedStudentSelect");
  if (schedStudentSelect) {
    schedStudentSelect.addEventListener("change", () => {
      const st = schedulerStudents.find(s => String(s.id) === String(schedStudentSelect.value));
      const tzSel = document.getElementById("schedTimezoneSelect");
      if (st && st.timezone && tzSel) {
        const hasOpt = Array.from(tzSel.options).some(o => o.value === st.timezone);
        if (!hasOpt) {
          const opt = document.createElement("option");
          opt.value = st.timezone;
          opt.textContent = st.timezone;
          tzSel.appendChild(opt);
        }
        tzSel.value = st.timezone;
        updateScheduleLocalPreview();
      }
    });
  }

  const createScheduleForm = document.getElementById("createScheduleForm");
  if (createScheduleForm) {
    createScheduleForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const studentId = parseInt(document.getElementById("schedStudentSelect").value || "0", 10);
      const dateVal = document.getElementById("schedDateInput").value;
      const timeVal = document.getElementById("schedTimeInput").value;
      const tzVal = document.getElementById("schedTimezoneSelect").value || detectedLocalTimezone;
      const durationMin = parseInt(document.getElementById("schedDurationInput").value || "60", 10);
      const noteVal = document.getElementById("schedNoteInput").value || "";
      const isPaid = Boolean(document.getElementById("schedPaidCheck").checked);
      const isDone = Boolean(document.getElementById("schedDoneCheck").checked);

      if (!studentId) {
        setFeedback("scheduleFormStatus", "Please select a registered student first.", "error");
        return;
      }

      const btn = document.getElementById("createScheduleBtn");
      if (btn) btn.disabled = true;
      setFeedback("scheduleFormStatus", "Adding localized session to schedule...", "info");

      try {
        const res = await fetch("/api/scheduler/sessions", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            student_id: studentId,
            start_time_local: `${dateVal}T${timeVal}`,
            timezone: tzVal,
            duration_min: durationMin,
            note: noteVal,
            is_paid: isPaid,
            is_done: isDone
          })
        });
        const data = await res.json();
        if (!res.ok || data.error) {
          setFeedback("scheduleFormStatus", data.error || "Could not create session.", "error");
        } else {
          document.getElementById("schedNoteInput").value = "";
          document.getElementById("schedPaidCheck").checked = false;
          document.getElementById("schedDoneCheck").checked = false;
          setFeedback("scheduleFormStatus", `Added ${data.schedule.topic_code} (${data.schedule.display_local}).`, "success");
          fetchSchedules();
        }
      } catch (err) {
        setFeedback("scheduleFormStatus", "Network error while creating session.", "error");
      } finally {
        if (btn) btn.disabled = false;
      }
    });
  }

  const createStudentForm = document.getElementById("createStudentForm");
  if (createStudentForm) {
    createStudentForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const nameVal = (document.getElementById("studentNameInput").value || "").trim();
      const userVal = (document.getElementById("studentUsernameInput").value || "").trim();
      const emailsList = collectStudentEmailInputs();
      const tzVal = document.getElementById("studentTimezoneSelect").value || detectedLocalTimezone;
      const autoSessionCheck = document.getElementById("studentAutoSessionCheck");
      const autoCreateSession = autoSessionCheck ? Boolean(autoSessionCheck.checked) : false;

      const btn = document.getElementById("createStudentBtn");
      if (btn) btn.disabled = true;
      setFeedback("studentFormStatus", "Registering student in SQLite...", "info");

      try {
        const res = await fetch("/api/scheduler/students", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            name: nameVal,
            username: userVal,
            emails: emailsList,
            timezone: tzVal,
            auto_create_initial_session: autoCreateSession
          })
        });
        const data = await res.json();
        if (!res.ok || data.error) {
          setFeedback("studentFormStatus", data.error || "Could not register student.", "error");
        } else {
          document.getElementById("studentNameInput").value = "";
          document.getElementById("studentUsernameInput").value = "";
          resetStudentEmailInputRows();
          setFeedback("studentFormStatus", `Registered ${data.student.name} (${data.student.student_uid}).`, "success");
          fetchStudents();
          fetchSchedulerSummary();
        }
      } catch (err) {
        setFeedback("studentFormStatus", "Network error while registering student.", "error");
      } finally {
        if (btn) btn.disabled = false;
      }
    });
  }

  const reportCommentInput = document.getElementById("reportCommentInput");
  if (reportCommentInput) {
    reportCommentInput.addEventListener("input", () => {
      refreshEmailReportPreview(false);
    });
  }

  setInterval(() => {
    fetchQueue();
    if (draggingMarkerId === null && !isDraggingPlayhead && !stateSyncTimer && draggingMergeIndex === null) {
      fetchLocalFiles();
    }
  }, 3000);
});
