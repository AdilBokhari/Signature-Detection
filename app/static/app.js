"use strict";
const $ = (id) => document.getElementById(id);
let mode = "login",
  token = sessionStorage.getItem("signature-token"),
  selectedFile = null;
let sourceUrl = null,
  resultUrl = null,
  busy = false,
  authBusy = false,
  maxBytes = 20 * 1024 * 1024;
function message(id, text = "") {
  $(id).textContent = text;
  $(id).hidden = !text;
}
function route(path) {
  if (location.pathname !== path) history.replaceState(null, "", path);
}
function clearResult() {
  if (resultUrl) URL.revokeObjectURL(resultUrl);
  resultUrl = null;
  $("result-image").removeAttribute("src");
  $("download").removeAttribute("href");
  $("result-content").hidden = true;
  $("empty-result").hidden = false;
  $("result-badge").textContent = "Awaiting document";
}
function clearDocument() {
  if (sourceUrl) URL.revokeObjectURL(sourceUrl);
  sourceUrl = null;
  selectedFile = null;
  $("file-input").value = "";
  $("source-image").removeAttribute("src");
  $("source-preview").hidden = true;
  $("dropzone").hidden = false;
  $("execute").disabled = true;
  clearResult();
  message("job-error");
  message("job-status");
}
function showAuth(nextMode = "login") {
  mode = nextMode;
  $("boot-message").hidden = true;
  $("auth-view").hidden = false;
  $("workspace-view").hidden = true;
  $("logout").hidden = true;
  const signup = mode === "signup";
  $("login-tab").setAttribute("aria-selected", String(!signup));
  $("signup-tab").setAttribute("aria-selected", String(signup));
  $("auth-title").textContent = signup
    ? "Make it your workspace."
    : "Welcome back.";
  $("auth-copy").textContent = signup
    ? "Create an account to review and save your predictions."
    : "Log in to start your next document review.";
  $("password").autocomplete = signup ? "new-password" : "current-password";
  $("password").minLength = signup ? 8 : 1;
  $("password-help").hidden = !signup;
  $("auth-submit").innerHTML =
    `${signup ? "Create account" : "Log in"} <span aria-hidden="true">↗</span>`;
  message("auth-error");
  route(signup ? "/signup" : "/login");
}
function forgetSession() {
  token = null;
  sessionStorage.removeItem("signature-token");
  $("user-email").textContent = "";
  $("password").value = "";
  clearDocument();
  showAuth();
}
async function api(path, options = {}) {
  const headers = new Headers(options.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  let response;
  try {
    response = await fetch(path, { ...options, headers, cache: "no-store" });
  } catch {
    throw new Error(
      "Cannot reach the server. Check your connection and try again.",
    );
  }
  if (!response.ok) {
    let detail;
    try {
      detail = (await response.json()).detail;
    } catch {
      /* proxy errors may not be JSON */
    }
    let text =
      typeof detail === "string"
        ? detail
        : Array.isArray(detail)
          ? detail.map((x) => `${x.loc?.at(-1) || "Input"}: ${x.msg}`).join(" ")
          : detail?.message;
    if (response.status === 401 && token) {
      forgetSession();
      text = "Your session has expired. Please log in again.";
      message("auth-error", text);
    }
    throw new Error(
      text || `The request failed (${response.status}). Please try again.`,
    );
  }
  return response;
}
async function showWorkspace() {
  const user = await (await api("/users/me")).json();
  $("user-email").textContent = user.email;
  document.querySelector(".avatar").textContent = user.email[0].toUpperCase();
  $("boot-message").hidden = true;
  $("auth-view").hidden = true;
  $("workspace-view").hidden = false;
  $("logout").hidden = false;
  route("/workspace");
}
$("login-tab").addEventListener("click", () => {
  if (!authBusy) showAuth("login");
});
$("signup-tab").addEventListener("click", () => {
  if (!authBusy) showAuth("signup");
});
$("show-password").addEventListener("click", () => {
  const reveal = $("password").type === "password";
  $("password").type = reveal ? "text" : "password";
  $("show-password").textContent = reveal ? "Hide" : "Show";
  $("show-password").setAttribute(
    "aria-label",
    reveal ? "Hide password" : "Show password",
  );
  $("show-password").setAttribute("aria-pressed", String(reveal));
});
$("auth-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (authBusy) return;
  authBusy = true;
  $("auth-submit").disabled = true;
  message("auth-error");
  const credentials = {
    email: $("email").value.trim(),
    password: $("password").value,
  };
  const json = (body) => ({
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  let registered = false;
  try {
    if (mode === "signup") {
      await api("/users", json(credentials));
      registered = true;
    }
    const session = await (await api("/auth/login", json(credentials))).json();
    token = session.access_token;
    sessionStorage.setItem("signature-token", token);
    $("password").value = "";
    await showWorkspace();
  } catch (error) {
    if (registered) showAuth("login");
    message(
      "auth-error",
      registered
        ? `Account created. Please log in. ${error.message}`
        : error.message,
    );
  } finally {
    authBusy = false;
    $("auth-submit").disabled = false;
  }
});
$("logout").addEventListener("click", async () => {
  if (busy) return;
  $("logout").disabled = true;
  try {
    await api("/auth/logout", { method: "POST" });
    forgetSession();
  } catch (error) {
    message("job-error", error.message);
  } finally {
    $("logout").disabled = false;
  }
});
function chooseFile(file) {
  if (!file || busy) return;
  message("job-error");
  message("job-status");
  const supported =
    /\.(jpe?g|png|webp|bmp|tiff?)$/i.test(file.name) ||
    /^image\/(jpeg|png|webp|bmp|tiff)$/.test(file.type);
  if (!supported) {
    message(
      "job-error",
      "Choose a JPEG, PNG, WEBP, BMP or single-page TIFF image.",
    );
    return;
  }
  if (!file.size || file.size > maxBytes) {
    message(
      "job-error",
      `Choose a non-empty image up to ${maxBytes / 1024 / 1024} MiB.`,
    );
    return;
  }
  if (sourceUrl) URL.revokeObjectURL(sourceUrl);
  clearResult();
  selectedFile = file;
  sourceUrl = URL.createObjectURL(file);
  $("source-unavailable").hidden = true;
  $("source-image").hidden = false;
  $("source-image").src = sourceUrl;
  $("dropzone").hidden = true;
  $("source-preview").hidden = false;
  $("file-name").textContent = file.name;
  $("file-size").textContent = `${(file.size / 1024 / 1024).toFixed(2)} MiB`;
  $("execute").disabled = false;
  $("result-badge").textContent = "Ready to execute";
}
$("source-image").addEventListener("error", () => {
  $("source-image").hidden = true;
  $("source-unavailable").hidden = false;
});
$("dropzone").addEventListener("click", () => $("file-input").click());
$("change-file").addEventListener("click", () => {
  $("file-input").value = "";
  $("file-input").click();
});
$("file-input").addEventListener("change", () =>
  chooseFile($("file-input").files[0]),
);
for (const eventName of ["dragenter", "dragover"])
  $("dropzone").addEventListener(eventName, (event) => {
    event.preventDefault();
    if (!busy) $("dropzone").classList.add("dragging");
  });
for (const eventName of ["dragleave", "drop"])
  $("dropzone").addEventListener(eventName, (event) => {
    event.preventDefault();
    $("dropzone").classList.remove("dragging");
  });
$("dropzone").addEventListener("drop", (event) => {
  if (event.dataTransfer.files.length !== 1) {
    message("job-error", "Please upload one document image at a time.");
    return;
  }
  chooseFile(event.dataTransfer.files[0]);
});
async function waitForJob(job) {
  const deadline = Date.now() + 5 * 60 * 1000;
  while (job.status === "pending" || job.status === "running") {
    if (Date.now() > deadline)
      throw new Error(`Job ${job.id} is still processing. Check GET /jobs/${job.id} in Swagger before submitting again.`);
    message("job-status", "Your document is queued or processing. Please keep this page open.");
    await new Promise((resolve) => setTimeout(resolve, 1000));
    job = await (await api(`/jobs/${job.id}`)).json();
  }
  if (job.status === "failed")
    throw new Error(job.error || "Prediction failed. Please try again.");
  return job;
}
$("execute").addEventListener("click", async () => {
  if (busy || !selectedFile) return;
  busy = true;
  $("execute").disabled = true;
  $("change-file").disabled = true;
  $("logout").disabled = true;
  document.querySelector(".result-panel").setAttribute("aria-busy", "true");
  clearResult();
  $("result-badge").textContent = "Processing…";
  message("job-error");
  message(
    "job-status",
    "Uploading your document and locating signatures. Please keep this page open.",
  );
  let completed = false;
  try {
    const body = new FormData();
    body.append("file", selectedFile);
    const job = await waitForJob(
      await (await api("/jobs", { method: "POST", body })).json(),
    );
    if (!job.result)
      throw new Error("The job did not return a result. Please try again.");
    const link = await (await api(`/jobs/${job.id}/result-link`)).json();
    let imageUrl = link.url;
    if (imageUrl.startsWith("/")) {
      resultUrl = URL.createObjectURL(await (await api(imageUrl)).blob());
      imageUrl = resultUrl;
    }
    $("result-image").src = imageUrl;
    $("download").href = imageUrl;
    $("detection-count").textContent = job.result.detection_count;
    $("inference-time").textContent =
      `${Math.round(job.result.inference_ms)} ms`;
    $("image-dimensions").textContent =
      `${job.result.width} × ${job.result.height}`;
    $("result-note").textContent = job.result.detection_count
      ? "Review the highlighted regions before using a prediction."
      : "No signatures detected at the model's current confidence threshold.";
    $("empty-result").hidden = true;
    $("result-content").hidden = false;
    $("result-badge").textContent = "Detection complete";
    message(
      "job-status",
      "Complete. Your document and prediction are saved to your account.",
    );
    completed = true;
  } catch (error) {
    message("job-status");
    message("job-error", error.message);
  } finally {
    busy = false;
    $("execute").disabled = !selectedFile;
    $("change-file").disabled = false;
    $("logout").disabled = false;
    document.querySelector(".result-panel").setAttribute("aria-busy", "false");
    if (!completed) $("result-badge").textContent = "Try again";
  }
});
$("result-image").addEventListener("error", () =>
  message(
    "job-error",
    "The result image could not be loaded. Its temporary link may have expired. Execute again to create a fresh result.",
  ),
);
async function boot() {
  try {
    const config = await (await api("/ui/config")).json();
    maxBytes = config.max_upload_bytes;
    $("upload-help").textContent =
      `JPEG, PNG, WEBP, BMP or single-page TIFF · up to ${maxBytes / 1024 / 1024} MiB`;
    if (!config.accounts_enabled) {
      showAuth();
      message(
        "auth-error",
        "Accounts require PostgreSQL and image storage. Start the application with the .env settings described in docs/frontend.md.",
      );
      $("auth-submit").disabled = true;
      return;
    }
    if (token) {
      try {
        await showWorkspace();
        return;
      } catch (error) {
        if (token) {
          showAuth();
          message("auth-error", error.message);
          return;
        }
      }
    }
    showAuth(location.pathname === "/signup" ? "signup" : "login");
  } catch (error) {
    showAuth();
    message("auth-error", error.message);
  }
}
boot();
