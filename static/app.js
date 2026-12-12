/* AI Science Lab frontend. All model calls and secrets stay on the FastAPI server. */
const MAX_IMAGE_BYTES = 5 * 1024 * 1024;
const STORAGE_KEY = "ai-science-lab-current-exploration";
const HISTORY_KEY = "ai-science-lab-recent-explorations";

const $ = (id) => document.getElementById(id);
const ui = {
  startView: $("startView"), chatView: $("chatView"),
  recentSection: $("recentSection"), recentList: $("recentList"),
  serviceStatus: $("serviceStatus"), serviceStatusText: $("serviceStatusText"),
  offlineNotice: $("offlineNotice"), installButton: $("installButton"),
  cameraInput: $("cameraInput"), galleryInput: $("galleryInput"),
  takePhotoButton: $("takePhotoButton"), choosePhotoButton: $("choosePhotoButton"),
  dropZone: $("dropZone"), uploadPrompt: $("uploadPrompt"), imagePreview: $("imagePreview"),
  imageMessage: $("imageMessage"), removeImageButton: $("removeImageButton"),
  objectInput: $("objectInput"), learningLevel: $("learningLevel"),
  analyzeButton: $("analyzeButton"), inputMessage: $("inputMessage"),
  cameraPanel: $("cameraPanel"), cameraVideo: $("cameraVideo"), cameraCanvas: $("cameraCanvas"),
  cameraMessage: $("cameraMessage"), closeCameraButton: $("closeCameraButton"),
  capturePhotoButton: $("capturePhotoButton"), cameraFallbackButton: $("cameraFallbackButton"),
  investigationTitle: $("investigationTitle"), investigationMeta: $("investigationMeta"),
  newInvestigationButton: $("newInvestigationButton"), deleteInvestigationButton: $("deleteInvestigationButton"),
  messageList: $("messageList"), chatForm: $("chatForm"), chatInput: $("chatInput"),
  sendButton: $("sendButton"), typingIndicator: $("typingIndicator"), savedStatus: $("savedStatus"), toast: $("toast"),
};

let selectedImage = null;
let selectedImageUrl = null;
let cameraStream = null;
let currentExplorationId = localStorage.getItem(STORAGE_KEY);
let isSending = false;
let installPromptEvent = null;
let toastTimer = null;

function showToast(message) {
  ui.toast.textContent = message;
  ui.toast.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => ui.toast.classList.remove("show"), 3600);
}

function setServiceState({ online = navigator.onLine, api = false, database = false } = {}) {
  ui.offlineNotice.hidden = online;
  ui.serviceStatus.classList.toggle("status-ready", online && api && database);
  ui.serviceStatus.classList.toggle("status-warning", !online || !api || !database);
  if (!online) ui.serviceStatusText.textContent = "Offline";
  else if (!api) ui.serviceStatusText.textContent = "AI setup needed";
  else if (!database) ui.serviceStatusText.textContent = "Database setup needed";
  else ui.serviceStatusText.textContent = "AI key configured";
}

async function checkHealth() {
  if (!navigator.onLine) return setServiceState({ online: false });
  try {
    const response = await fetch("/api/health", { cache: "no-store" });
    const data = await response.json();
    setServiceState({ online: response.ok, api: Boolean(data.ai_configured), database: Boolean(data.database_ready) });
  } catch (error) {
    console.warn("Service health check failed:", error);
    setServiceState({ online: false });
  }
}

function setBusy(busy) {
  isSending = busy;
  ui.analyzeButton.disabled = busy;
  ui.analyzeButton.innerHTML = busy
    ? '<span class="button-spinner" aria-hidden="true"></span> Exploring…'
    : 'Start exploring <span aria-hidden="true">→</span>';
  ui.sendButton.disabled = busy;
  ui.chatInput.disabled = busy;
  ui.typingIndicator.hidden = !busy;
  if (busy) ui.savedStatus.textContent = "Waiting for the AI…";
}

function setSelectedImage(file) {
  if (!file) return;
  const supported = ["image/jpeg", "image/png", "image/webp"].includes(file.type)
    || /\.(jpe?g|png|webp)$/i.test(file.name || "");
  if (!supported) {
    ui.inputMessage.textContent = "Please choose a JPG, PNG or WEBP image.";
    return;
  }
  if (file.size > MAX_IMAGE_BYTES) {
    ui.inputMessage.textContent = "That image is larger than 5 MB. Please choose a smaller image.";
    return;
  }
  clearSelectedImage(false);
  selectedImage = file;
  selectedImageUrl = URL.createObjectURL(file);
  ui.imagePreview.src = selectedImageUrl;
  ui.imagePreview.hidden = false;
  ui.uploadPrompt.hidden = true;
  ui.removeImageButton.hidden = false;
  ui.imageMessage.textContent = `${file.name || "Photo selected"} · ${(file.size / 1024 / 1024).toFixed(2)} MB`;
  ui.inputMessage.textContent = "Photo ready. Add a question or description, or start exploring now.";
}

function clearSelectedImage(clearMessage = true) {
  selectedImage = null;
  if (selectedImageUrl) URL.revokeObjectURL(selectedImageUrl);
  selectedImageUrl = null;
  ui.cameraInput.value = "";
  ui.galleryInput.value = "";
  ui.imagePreview.removeAttribute("src");
  ui.imagePreview.hidden = true;
  ui.uploadPrompt.hidden = false;
  ui.removeImageButton.hidden = true;
  ui.imageMessage.textContent = "A clear photo of one everyday object works best.";
  if (clearMessage) ui.inputMessage.textContent = "";
}

async function openCamera() {
  if (!navigator.mediaDevices?.getUserMedia) {
    ui.cameraInput.click();
    return;
  }
  try {
    cameraStream = await navigator.mediaDevices.getUserMedia({
      audio: false,
      video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 960 } },
    });
    ui.cameraPanel.hidden = false;
    ui.cameraVideo.srcObject = cameraStream;
    await ui.cameraVideo.play();
    ui.closeCameraButton.focus();
  } catch (error) {
    console.warn("Camera could not be opened:", error);
    stopCamera();
    showToast("Camera access was unavailable. Choose a photo using your device instead.");
    ui.cameraInput.click();
  }
}

function stopCamera() {
  if (cameraStream) cameraStream.getTracks().forEach((track) => track.stop());
  cameraStream = null;
  ui.cameraVideo.srcObject = null;
  ui.cameraPanel.hidden = true;
}

function capturePhoto() {
  const video = ui.cameraVideo;
  if (!cameraStream || !video.videoWidth || !video.videoHeight) {
    ui.cameraMessage.textContent = "The camera is still starting. Please try again.";
    return;
  }
  const canvas = ui.cameraCanvas;
  const scale = Math.min(1, 1600 / Math.max(video.videoWidth, video.videoHeight));
  canvas.width = Math.round(video.videoWidth * scale);
  canvas.height = Math.round(video.videoHeight * scale);
  canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
  canvas.toBlob((blob) => {
    if (!blob) return showToast("The photo could not be captured. Please try again.");
    stopCamera();
    setSelectedImage(new File([blob], `science-lab-${Date.now()}.jpg`, { type: "image/jpeg" }));
  }, "image/jpeg", 0.88);
}


function getRecentExplorations() {
  try {
    const items = JSON.parse(localStorage.getItem(HISTORY_KEY) || "[]");
    return Array.isArray(items) ? items.filter((item) => item && typeof item.id === "string") : [];
  } catch {
    return [];
  }
}

function saveRecentExploration(id, title) {
  const items = getRecentExplorations().filter((item) => item.id !== id);
  items.unshift({ id, title: title || "Untitled investigation" });
  localStorage.setItem(HISTORY_KEY, JSON.stringify(items.slice(0, 8)));
  renderRecentExplorations();
}

function renderRecentExplorations() {
  const items = getRecentExplorations();
  ui.recentList.replaceChildren();
  ui.recentSection.hidden = items.length === 0;
  items.forEach((item) => {
    const row = document.createElement("div");
    row.className = "recent-item";
    const open = document.createElement("button");
    open.type = "button";
    open.className = "recent-open";
    open.textContent = item.title;
    open.addEventListener("click", () => loadExploration(item.id));
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "recent-delete";
    remove.textContent = "Delete";
    remove.setAttribute("aria-label", `Delete ${item.title}`);
    remove.addEventListener("click", () => deleteSavedExploration(item.id));
    row.append(open, remove);
    ui.recentList.append(row);
  });
}

async function loadExploration(id) {
  try {
    ui.inputMessage.textContent = "Opening your saved investigation…";
    const response = await fetch(`/api/explorations/${encodeURIComponent(id)}`, { cache: "no-store" });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || "This saved investigation could not be opened.");
    showConversation(data);
  } catch (error) {
    showToast(error.message);
    const items = getRecentExplorations().filter((item) => item.id !== id);
    localStorage.setItem(HISTORY_KEY, JSON.stringify(items));
    renderRecentExplorations();
  }
}

async function deleteSavedExploration(id) {
  const savedItem = getRecentExplorations().find((item) => item.id === id);
  const label = savedItem?.title || "this investigation";
  if (!window.confirm(`Delete ${label} and its saved conversation? This cannot be undone.`)) return false;
  try {
    const response = await fetch(`/api/explorations/${encodeURIComponent(id)}`, { method: "DELETE" });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || "The investigation could not be deleted.");
    const items = getRecentExplorations().filter((item) => item.id !== id);
    localStorage.setItem(HISTORY_KEY, JSON.stringify(items));
    if (currentExplorationId === id) {
      currentExplorationId = null;
      localStorage.removeItem(STORAGE_KEY);
      ui.chatView.hidden = true;
      ui.startView.hidden = false;
    }
    renderRecentExplorations();
    showToast("Investigation deleted.");
    return true;
  } catch (error) {
    showToast(error.message);
    return false;
  }
}

function makeMessageElement(message) {
  if (message.kind === "analysis" && message.payload) {
    const card = document.createElement("article");
    card.className = "analysis-result-card";
    const header = document.createElement("div");
    header.className = "analysis-card-header";
    const label = document.createElement("span");
    label.className = "analysis-label";
    label.textContent = "AI OBJECT ANALYSIS";
    const heading = document.createElement("h2");
    heading.textContent = message.payload.object_name || "Your object";
    header.append(label, heading);
    card.append(header);

    if (message.payload.visible_observations) {
      card.append(createAnalysisSection("What I can observe", message.payload.visible_observations));
    }
    if (message.payload.uncertainty_note) {
      card.append(createAnalysisSection("A note about uncertainty", message.payload.uncertainty_note, "uncertainty-block"));
    }
    if (message.payload.status === "ready" && Array.isArray(message.payload.concepts)) {
      const conceptsSection = document.createElement("section");
      conceptsSection.className = "analysis-section concepts-section";
      const title = document.createElement("h3");
      title.textContent = "Physics connections to explore";
      conceptsSection.append(title);
      const grid = document.createElement("div");
      grid.className = "concept-grid";
      message.payload.concepts.forEach((concept, index) => {
        const item = document.createElement("article");
        item.className = "concept-card";
        const number = document.createElement("span");
        number.className = "concept-number";
        number.textContent = `0${index + 1}`;
        const name = document.createElement("h4");
        name.textContent = concept.name;
        const explanation = document.createElement("p");
        explanation.textContent = concept.explanation;
        const connection = document.createElement("p");
        connection.className = "concept-connection";
        connection.textContent = concept.connection;
        item.append(number, name, explanation, connection);
        grid.append(item);
      });
      conceptsSection.append(grid);
      card.append(conceptsSection);
    } else if (message.payload.status !== "ready") {
      card.append(createAnalysisSection("What would help", message.payload.opening_question || "Try adding a little more detail or a clearer photo."));
    }
    if (message.payload.status === "ready" && message.payload.opening_question) {
      card.append(createAnalysisSection("Let's begin", message.payload.opening_question, "opening-question"));
    }
    return card;
  }

  const row = document.createElement("div");
  row.className = `message-row ${message.role === "user" ? "user-message-row" : "assistant-message-row"}`;
  const avatar = document.createElement("div");
  avatar.className = `message-avatar ${message.role === "user" ? "user-avatar" : "ai-avatar"}`;
  avatar.textContent = message.role === "user" ? "Y" : "✳";
  const bubble = document.createElement("div");
  bubble.className = `message-bubble ${message.role === "user" ? "user-bubble" : "assistant-bubble"}`;
  bubble.textContent = message.content;
  row.append(avatar, bubble);
  return row;
}

function createAnalysisSection(titleText, bodyText, extraClass = "") {
  const section = document.createElement("section");
  section.className = `analysis-section ${extraClass}`.trim();
  const heading = document.createElement("h3");
  heading.textContent = titleText;
  const paragraph = document.createElement("p");
  paragraph.textContent = bodyText;
  section.append(heading, paragraph);
  return section;
}

function renderMessages(messages, scroll = true) {
  ui.messageList.replaceChildren();
  messages.forEach((message) => ui.messageList.append(makeMessageElement(message)));
  if (scroll) ui.messageList.scrollTop = ui.messageList.scrollHeight;
}

function showConversation(data) {
  currentExplorationId = data.exploration_id;
  localStorage.setItem(STORAGE_KEY, currentExplorationId);
  saveRecentExploration(currentExplorationId, data.title || "Your investigation");
  ui.investigationTitle.textContent = data.title || "Your investigation";
  ui.investigationMeta.textContent = "Ask questions, test ideas and follow the Physics wherever your curiosity leads.";
  ui.messageList.replaceChildren();
  renderMessages(data.messages || []);
  ui.startView.hidden = true;
  ui.chatView.hidden = false;
  ui.chatInput.disabled = false;
  ui.savedStatus.textContent = "Saved to your session";
  window.scrollTo({ top: 0, behavior: "smooth" });
  ui.chatInput.focus({ preventScroll: true });
}

async function startExploration() {
  const description = ui.objectInput.value.trim();
  if (!selectedImage && !description) {
    ui.inputMessage.textContent = "Choose a photo or add a short description before starting.";
    ui.objectInput.focus();
    return;
  }
  if (!navigator.onLine) {
    ui.inputMessage.textContent = "An internet connection is needed for AI analysis.";
    return;
  }
  const formData = new FormData();
  if (selectedImage) formData.append("image", selectedImage, selectedImage.name || "object-photo.jpg");
  formData.append("object_hint", description);
  formData.append("learning_level", ui.learningLevel.value);
  ui.inputMessage.textContent = "";
  setBusy(true);
  ui.analyzeButton.disabled = true;
  try {
    const response = await fetch("/api/explorations", { method: "POST", body: formData });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || `The server returned an error (${response.status}).`);
    showConversation(data);
    clearSelectedImage();
    ui.objectInput.value = "";
  } catch (error) {
    console.error("Could not start the exploration:", error);
    ui.inputMessage.textContent = error.message || "The investigation could not be started. Please try again.";
  } finally {
    setBusy(false);
    await checkHealth();
  }
}

async function restoreExploration() {
  if (!currentExplorationId) return;
  try {
    const response = await fetch(`/api/explorations/${encodeURIComponent(currentExplorationId)}`, { cache: "no-store" });
    if (!response.ok) throw new Error("Saved exploration was not found.");
    const data = await response.json();
    showConversation(data);
  } catch (error) {
    console.warn("Could not restore the previous exploration:", error);
    localStorage.removeItem(STORAGE_KEY);
    currentExplorationId = null;
  }
}

async function sendMessage(text = ui.chatInput.value.trim()) {
  const messageText = text.trim();
  if (!messageText || !currentExplorationId || isSending) return;
  if (!navigator.onLine) return showToast("Reconnect to continue your AI conversation.");
  ui.chatInput.value = "";
  const pending = { role: "user", kind: "chat", content: messageText };
  ui.messageList.append(makeMessageElement(pending));
  ui.messageList.scrollTop = ui.messageList.scrollHeight;
  setBusy(true);
  try {
    const response = await fetch(`/api/explorations/${encodeURIComponent(currentExplorationId)}/messages`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: messageText }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || `The server returned an error (${response.status}).`);
    ui.messageList.append(makeMessageElement(data.assistant_message));
    ui.messageList.scrollTop = ui.messageList.scrollHeight;
    ui.savedStatus.textContent = "Saved to your session";
  } catch (error) {
    console.error("Chat message failed:", error);
    ui.messageList.append(makeMessageElement({ role: "assistant", kind: "chat", content: `I couldn't send that message: ${error.message}` }));
    ui.messageList.scrollTop = ui.messageList.scrollHeight;
    ui.chatInput.value = messageText;
  } finally {
    setBusy(false);
    ui.chatInput.disabled = false;
    ui.chatInput.focus();
    await checkHealth();
  }
}

function beginNewExploration() {
  currentExplorationId = null;
  localStorage.removeItem(STORAGE_KEY);
  ui.messageList.replaceChildren();
  ui.chatView.hidden = true;
  ui.startView.hidden = false;
  ui.inputMessage.textContent = "";
  ui.objectInput.value = "";
  clearSelectedImage();
  window.scrollTo({ top: 0, behavior: "smooth" });
}

async function deleteCurrentExploration() {
  if (!currentExplorationId) return beginNewExploration();
  const deleted = await deleteSavedExploration(currentExplorationId);
  if (deleted) beginNewExploration();
}

// Upload, camera and drag-and-drop controls.
ui.takePhotoButton.addEventListener("click", openCamera);
ui.choosePhotoButton.addEventListener("click", () => ui.galleryInput.click());
ui.cameraInput.addEventListener("change", (event) => setSelectedImage(event.target.files?.[0]));
ui.galleryInput.addEventListener("change", (event) => setSelectedImage(event.target.files?.[0]));
ui.removeImageButton.addEventListener("click", () => clearSelectedImage());
ui.closeCameraButton.addEventListener("click", stopCamera);
ui.capturePhotoButton.addEventListener("click", capturePhoto);
ui.cameraFallbackButton.addEventListener("click", () => { stopCamera(); ui.cameraInput.click(); });
ui.cameraPanel.addEventListener("click", (event) => { if (event.target === ui.cameraPanel) stopCamera(); });
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !ui.cameraPanel.hidden) stopCamera();
  if (event.key === "Enter" && event.target === ui.chatInput && !event.shiftKey) {
    event.preventDefault();
    sendMessage();
  }
});
window.addEventListener("pagehide", stopCamera);
ui.dropZone.addEventListener("click", () => ui.galleryInput.click());
ui.dropZone.addEventListener("keydown", (event) => {
  if (event.key === "Enter" || event.key === " ") { event.preventDefault(); ui.galleryInput.click(); }
});
ui.dropZone.addEventListener("dragover", (event) => { event.preventDefault(); ui.dropZone.classList.add("drag-over"); });
ui.dropZone.addEventListener("dragleave", () => ui.dropZone.classList.remove("drag-over"));
ui.dropZone.addEventListener("drop", (event) => {
  event.preventDefault();
  ui.dropZone.classList.remove("drag-over");
  setSelectedImage(event.dataTransfer.files?.[0]);
});

ui.analyzeButton.addEventListener("click", startExploration);
ui.chatForm.addEventListener("submit", (event) => { event.preventDefault(); sendMessage(); });
ui.newInvestigationButton.addEventListener("click", beginNewExploration);
ui.deleteInvestigationButton.addEventListener("click", deleteCurrentExploration);
document.querySelectorAll(".suggestion-button").forEach((button) => {
  button.addEventListener("click", () => sendMessage(button.dataset.prompt || ""));
});

// PWA installation.
window.addEventListener("beforeinstallprompt", (event) => {
  event.preventDefault();
  installPromptEvent = event;
  ui.installButton.hidden = false;
});
ui.installButton.addEventListener("click", async () => {
  if (!installPromptEvent) return showToast("Use your browser menu and choose 'Install app' or 'Add to Home Screen'.");
  installPromptEvent.prompt();
  await installPromptEvent.userChoice;
  installPromptEvent = null;
  ui.installButton.hidden = true;
});
window.addEventListener("appinstalled", () => { ui.installButton.hidden = true; showToast("AI Science Lab has been installed."); });
window.addEventListener("online", checkHealth);
window.addEventListener("offline", () => setServiceState({ online: false }));

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("./sw.js").catch((error) => console.warn("Service worker registration failed:", error));
  });
}

(async function initialise() {
  renderRecentExplorations();
  await checkHealth();
  await restoreExploration();
})();
