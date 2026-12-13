"use strict";

const $ = (selector) => document.querySelector(selector);
const producerZone = $("#producer-zone");
const consumerZone = $("#consumer-zone");
const bufferGrid = $("#buffer-grid");
const toast = $("#toast");
let latestState = null;
let toastTimer = null;
let pollTimer = null;
let busy = false;
let visualsFrozen = true;
let requestEpoch = 0;
let lastCapacity = null;

function showToast(message, error = false) {
  toast.textContent = message || "";
  toast.style.color = error ? "var(--red)" : "var(--yellow)";
  clearTimeout(toastTimer);
  if (message) toastTimer = setTimeout(() => { toast.textContent = ""; }, 3200);
}

async function requestJson(url, options = {}) {
  const response = await fetch(url, { headers: { "Content-Type": "application/json" }, ...options });
  const data = await response.json();
  if (!response.ok || data.ok === false) throw new Error(data.error || "Request failed.");
  return data;
}

function freezeVisuals(invalidate = true) {
  if (invalidate) requestEpoch += 1;
  visualsFrozen = true;
  clearTimeout(pollTimer);
  pollTimer = null;
  clearTimeout(toastTimer);
  document.querySelector(".app-shell").classList.add("simulation-frozen");
  for (const animation of document.getAnimations()) animation.cancel();
}

function unfreezeVisuals() {
  if (!visualsFrozen) return;
  visualsFrozen = false;
  requestEpoch += 1;
  document.querySelector(".app-shell").classList.remove("simulation-frozen");
}

function renderProcesses(container, processes) {
  const existing = new Map([...container.children].map((card) => [card.dataset.processId, card]));
  const keep = new Set();
  for (const process of processes) {
    let card = existing.get(process.id);
    if (!card) {
      card = document.createElement("div");
      card.dataset.processId = process.id;
      const id = document.createElement("span");
      id.className = "process-id";
      const status = document.createElement("span");
      status.className = "process-state";
      card.append(id, status);
    }
    keep.add(process.id);
    card.className = `process-card ${process.state.toLowerCase()}`;
    card.title = process.item ? `${process.id}: ${process.state} · item ${process.item}` : `${process.id}: ${process.state}`;
    card.querySelector(".process-id").textContent = process.id;
    card.querySelector(".process-state").textContent = process.state;
    container.append(card);
  }
  for (const [id, card] of existing) if (!keep.has(id)) card.remove();
}

function renderBuffer(state) {
  if (lastCapacity !== state.capacity) {
    bufferGrid.replaceChildren();
    const fragment = document.createDocumentFragment();
    for (let index = 0; index < state.capacity; index += 1) {
      const slot = document.createElement("div");
      slot.className = "buffer-slot";
      slot.dataset.slot = String(index);
      fragment.append(slot);
    }
    bufferGrid.append(fragment);
    lastCapacity = state.capacity;
  }
  const slots = [...bufferGrid.children];
  const items = new Map(state.buffer.map((item, index) => [index, item]));
  slots.forEach((slot, index) => {
    const item = items.get(index);
    const previous = slot.firstElementChild?.dataset.value;
    slot.classList.toggle("filled", Boolean(item));
    slot.setAttribute("aria-label", item ? `Slot ${index + 1}, item ${item.value}` : `Slot ${index + 1}, empty`);
    if (!item) {
      slot.replaceChildren();
    } else if (previous !== String(item.value)) {
      const chip = document.createElement("span");
      chip.className = "buffer-item";
      chip.dataset.value = String(item.value);
      chip.textContent = item.value;
      slot.replaceChildren(chip);
    }
  });
}

function render(state) {
  if (!state) return;
  latestState = state;
  renderProcesses(producerZone, state.producers);
  renderProcesses(consumerZone, state.consumers);
  renderBuffer(state);
  $("#occupancy").textContent = `${state.occupancy} / ${state.capacity}`;
  $("#produced").textContent = state.produced;
  $("#consumed").textContent = state.consumed;
  $("#status-label").textContent = state.status;
  $("#status-dot").className = `status-dot ${state.status}`;
  for (const key of ["producers", "capacity", "consumers"]) {
    const input = document.getElementById(key);
    if (input && document.activeElement !== input) input.value = state.config[key];
  }
  for (const key of ["producer-speed", "consumer-speed"]) {
    const configKey = key.replaceAll("-", "_");
    const input = document.getElementById(key);
    if (document.activeElement !== input) input.value = state.config[configKey];
    $(`#${key}-label`).textContent = `${Number(state.config[configKey]).toFixed(1)}s`;
  }
}

function applyState(state) {
  if (!state) return;
  render(state);
  if (state.status === "running") {
    unfreezeVisuals();
    schedulePoll();
  } else {
    freezeVisuals(false);
  }
}

function schedulePoll(delay = 500) {
  clearTimeout(pollTimer);
  const epoch = requestEpoch;
  pollTimer = setTimeout(async () => {
    if (visualsFrozen || epoch !== requestEpoch) return;
    try {
      const state = await requestJson("/api/state");
      if (epoch !== requestEpoch || visualsFrozen) return;
      if (state.status !== "running") applyState(state);
      else {
        render(state);
        schedulePoll();
      }
    } catch (error) {
      if (!visualsFrozen && epoch === requestEpoch) showToast("Could not connect to the simulation service.", true);
      if (!visualsFrozen && epoch === requestEpoch) schedulePoll(1000);
    }
  }, delay);
}

async function readInitialState() {
  const epoch = requestEpoch;
  try {
    const state = await requestJson("/api/state");
    if (epoch === requestEpoch) applyState(state);
  } catch (error) { showToast(error.message, true); }
}

async function settleStep(epoch, attempts = 0) {
  if (epoch !== requestEpoch || attempts >= 40) return;
  try {
    const state = await requestJson("/api/state");
    if (epoch !== requestEpoch) return;
    if (state.status === "running") {
      pollTimer = setTimeout(() => settleStep(epoch, attempts + 1), 60);
    } else {
      render(state);
      freezeVisuals(false);
    }
  } catch (error) { showToast(error.message, true); }
}

for (const button of document.querySelectorAll("[data-control]")) {
  button.addEventListener("click", async () => {
    if (busy) return;
    const action = button.dataset.control;
    if (["pause", "stop", "reset", "step"].includes(action)) freezeVisuals();
    const epoch = requestEpoch;
    busy = true;
    try {
      const result = await requestJson(`/api/control/${action}`, { method: "POST", body: "{}" });
      if (epoch !== requestEpoch) return;
      if (action === "start") applyState(result.state);
      else if (action === "step") {
        render(result.state);
        freezeVisuals(false);
        const stepEpoch = requestEpoch;
        pollTimer = setTimeout(() => settleStep(stepEpoch), 30);
      } else applyState(result.state);
      if (action === "step") showToast("One process operation advanced.");
    } catch (error) {
      if (epoch === requestEpoch) {
        showToast(error.message, true);
        if (latestState?.status === "running") { unfreezeVisuals(); schedulePoll(); }
      }
    } finally { busy = false; }
  });
}

async function saveConfiguration() {
  if (!latestState || busy) return;
  freezeVisuals();
  const epoch = requestEpoch;
  const config = {
    producers: Number($("#producers").value),
    capacity: Number($("#capacity").value),
    consumers: Number($("#consumers").value),
    producer_speed: Number($("#producer-speed").value),
    consumer_speed: Number($("#consumer-speed").value),
  };
  busy = true;
  try {
    const result = await requestJson("/api/configure", { method: "POST", body: JSON.stringify(config) });
    if (epoch === requestEpoch) { applyState(result.state); showToast("Configuration applied. Simulation is paused."); }
  } catch (error) {
    if (epoch === requestEpoch) { showToast(error.message, true); await readInitialState(); }
  } finally { busy = false; }
}

for (const button of document.querySelectorAll("[data-adjust]")) {
  button.addEventListener("click", async () => {
    if (busy || !latestState) return;
    const key = button.dataset.adjust;
    const limits = { producers: [1, 8], consumers: [1, 8], capacity: [1, 12] };
    const [minimum, maximum] = limits[key];
    const next = Math.max(minimum, Math.min(maximum, latestState.config[key] + Number(button.dataset.delta)));
    if (next === latestState.config[key]) return;
    freezeVisuals();
    const epoch = requestEpoch;
    busy = true;
    try {
      const result = await requestJson("/api/configure", { method: "POST", body: JSON.stringify({ [key]: next }) });
      if (epoch === requestEpoch) { applyState(result.state); showToast("Configuration updated."); }
    } catch (error) {
      if (epoch === requestEpoch) { showToast(error.message, true); await readInitialState(); }
    } finally { busy = false; }
  });
}

for (const id of ["capacity", "producer-speed", "consumer-speed"]) {
  const input = document.getElementById(id);
  input.addEventListener("change", saveConfiguration);
  if (id.endsWith("speed")) input.addEventListener("input", () => {
    $(`#${id}-label`).textContent = `${Number(input.value).toFixed(1)}s`;
  });
}

const history = $("#chat-history");
function addMessage(text, who, pending = false) {
  const row = document.createElement("div");
  row.className = `message ${who === "user" ? "user-message" : "assistant-message"}${pending ? " pending" : ""}`;
  const body = document.createElement("p");
  body.textContent = text;
  row.append(body);
  history.append(row);
  history.scrollTop = history.scrollHeight;
  return row;
}

async function sendMessage(message) {
  const cleaned = message.trim();
  if (!cleaned || busy) return;
  $("#chat-input").value = "";
  document.querySelector(".quick-prompts")?.remove();
  addMessage(cleaned, "user");
  const waiting = addMessage("Thinking…", "assistant", true);
  const sendButton = $("#chat-form button");
  const chatEpoch = requestEpoch;
  sendButton.disabled = true;
  try {
    const result = await requestJson("/api/chat", { method: "POST", body: JSON.stringify({ message: cleaned }) });
    waiting.querySelector("p").textContent = result.reply;
    waiting.classList.remove("pending");
    if (result.state && chatEpoch === requestEpoch) applyState(result.state);
    history.scrollTop = history.scrollHeight;
  } catch (error) {
    waiting.querySelector("p").textContent = `I couldn't reach the assistant: ${error.message}`;
    waiting.classList.remove("pending");
  } finally { sendButton.disabled = false; $("#chat-input").focus(); }
}

$("#chat-form").addEventListener("submit", (event) => {
  event.preventDefault();
  sendMessage($("#chat-input").value);
});
document.querySelectorAll("[data-prompt]").forEach((button) => {
  button.addEventListener("click", () => sendMessage(button.dataset.prompt));
});

readInitialState();
