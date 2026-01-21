(() => {
  const $ = (id) => document.getElementById(id);

  const toastEl = $("toast");
  function toast(msg, type = "info") {
    toastEl.textContent = msg;
    toastEl.className = `toast show ${type}`;
    window.clearTimeout(toastEl._t);
    toastEl._t = window.setTimeout(() => {
      toastEl.className = "toast";
      toastEl.textContent = "";
    }, 2800);
  }

  async function api(path, opts = {}) {
    const res = await fetch(path, {
      credentials: "include",
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const err = data?.error || `HTTP ${res.status}`;
      throw new Error(err);
    }
    return data;
  }

  const loginPanel = $("loginPanel");
  const appPanel = $("appPanel");
  const loginMessage = $("loginMessage");
  const whoami = $("whoami");

  const logoutBtn = $("logoutBtn");
  const refreshBtn = $("refreshBtn");
  const toggleDisabled = $("toggleDisabled");

  const recordForm = $("recordForm");
  const clearBtn = $("clearBtn");

  const idInput = $("id");
  const aapInput = $("AAP");
  const userInput = $("user");
  const passInput = $("password");
  const descInput = $("description");
  const statusMessage = $("statusMessage");

  const recordsBody = $("recordsBody");
  const listHint = $("listHint");

  // Tabs
  const tabButtons = document.querySelectorAll(".tab-button");
  const tabPanels = {
    create: $("tab-create"),
    list: $("tab-list"),
  };

  function setTab(name) {
    tabButtons.forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
    Object.entries(tabPanels).forEach(([k, el]) => el.classList.toggle("active", k === name));
  }

  tabButtons.forEach((b) => b.addEventListener("click", () => setTab(b.dataset.tab)));

  // Modal Versiones
  const versionsModal = $("versionsModal");
  const versionsTitle = $("versionsTitle");
  const closeVersionsBtn = $("closeVersionsBtn");
  const versionsBody = $("versionsBody");
  const versionsHint = $("versionsHint");

  let currentMe = null;
  let editingId = null;
  let currentVersionsRecordId = null;

  function setMode(mode) {
    document.body.classList.remove("mode-login", "mode-app");
    document.body.classList.add(mode === "app" ? "mode-app" : "mode-login");

    loginPanel.classList.toggle("panel-active", mode !== "app");
    appPanel.classList.toggle("panel-active", mode === "app");
  }

  function setEditingMode(on, recordId = null) {
    editingId = on ? recordId : null;

    if (on) {
      idInput.readOnly = true;
      idInput.classList.add("readonly");
    } else {
      idInput.readOnly = false;
      idInput.classList.remove("readonly");
    }
  }

  function clearForm() {
    recordForm.reset();
    statusMessage.textContent = "";
    setEditingMode(false);
  }

  async function loadMe() {
    const me = await api("/api/me");
    currentMe = me;
    if (me.authenticated) {
      whoami.textContent = `Usuario: ${me.email} | Admin: ${me.is_admin ? "Sí" : "No"} | Editor: ${
        me.is_editor ? "Sí" : "No"
      }`;
      // Mostrar toggle de deshabilitados solo a admin/editor
      toggleDisabled.closest("label").style.display = (me.is_admin || me.is_editor) ? "flex" : "none";
      setMode("app");
      await loadRecords();
    } else {
      setMode("login");
    }
  }

  // Google Sign-In
  function initGoogleButton() {
    const meta = document.querySelector('meta[name="google-client-id"]');
    const clientId = meta?.content || "";
    if (!clientId || !window.google?.accounts?.id) return;

    google.accounts.id.initialize({
      client_id: clientId,
      callback: async (resp) => {
        try {
          await api("/auth/google", { method: "POST", body: JSON.stringify({ credential: resp.credential }) });
          toast("Autenticación exitosa", "success");
          await loadMe();
        } catch (e) {
          toast(e.message, "error");
          loginMessage.textContent = e.message;
          loginMessage.classList.add("error");
        }
      },
    });

    google.accounts.id.renderButton($("google-button"), { theme: "outline", size: "large" });
  }

  // Login form (visual only)
  $("loginForm").addEventListener("submit", (e) => {
    e.preventDefault();
    loginMessage.textContent = "Use el botón de Google para autenticarse.";
    loginMessage.classList.remove("error");
    toast("Use Google Sign-In", "info");
  });

  logoutBtn.addEventListener("click", async () => {
    try {
      await api("/logout", { method: "POST" });
      toast("Sesión cerrada", "success");
      clearForm();
      setMode("login");
    } catch (e) {
      toast(e.message, "error");
    }
  });

  clearBtn.addEventListener("click", async () => {
    try {
      await api("/api/edit/clear", { method: "POST" });
    } catch (_) {}
    clearForm();
    toast("Formulario limpio", "info");
  });

  recordForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    statusMessage.textContent = "";

    const payload = {
      id: idInput.value.trim(),
      AAP: aapInput.value.trim(),
      user: userInput.value.trim(),
      password: passInput.value.trim(),
      description: descInput.value.trim(),
    };

    try {
      const r = await api("/api/records", { method: "POST", body: JSON.stringify(payload) });
      toast(`Guardado OK. Versión actual: ${r.current_version}`, "success");
      statusMessage.textContent = `Guardado OK. Versión actual: ${r.current_version}`;

      clearForm(); // importante: borra todo y quita readonly
      await loadRecords();
      setTab("list");
    } catch (e2) {
      toast(e2.message, "error");
      statusMessage.textContent = e2.message;
      statusMessage.classList.add("error");
    }
  });

  refreshBtn.addEventListener("click", loadRecords);
  toggleDisabled.addEventListener("change", loadRecords);

  async function loadRecords() {
    recordsBody.innerHTML = "";
    listHint.textContent = "Cargando...";
    try {
      const includeDisabled = toggleDisabled.checked ? "1" : "0";
      const r = await api(`/api/records?include_disabled=${includeDisabled}`);
      const rows = r.records || [];
      listHint.textContent = rows.length ? "" : "No hay registros.";
      rows.forEach((rec) => renderRecordRow(rec));
    } catch (e) {
      listHint.textContent = `Error: ${e.message}`;
      toast(e.message, "error");
    }
  }

  function renderRecordRow(rec) {
    const tr = document.createElement("tr");
    if (!rec.enabled) tr.classList.add("row-disabled");

    const estado = rec.enabled
      ? `<span class="badge on">Habilitado</span>`
      : `<span class="badge off">Deshabilitado</span>`;

    tr.innerHTML = `
      <td><strong>${escapeHtml(rec.id)}</strong></td>
      <td>${escapeHtml(rec.AAP || "")}</td>
      <td>${escapeHtml(rec.description || "")}</td>
      <td class="muted">${escapeHtml(rec.created_by || "")}</td>
      <td>${escapeHtml(rec.updated_at_utc || "")}</td>
      <td>${Number(rec.version || 1)}</td>
      <td>${estado}</td>
      <td>
        <div class="actions">
          <button class="secondary-button small" data-act="edit">Editar</button>
          <button class="secondary-button small" data-act="versions">Versiones</button>
          <button class="${rec.enabled ? "danger-button" : "primary-button"} small" data-act="toggle">
            ${rec.enabled ? "Deshabilitar" : "Habilitar"}
          </button>
        </div>
      </td>
    `;

    tr.querySelector('[data-act="edit"]').addEventListener("click", () => onEdit(rec.id));
    tr.querySelector('[data-act="versions"]').addEventListener("click", () => onOpenVersions(rec.id));
    tr.querySelector('[data-act="toggle"]').addEventListener("click", () => onToggle(rec.id, rec.enabled));

    recordsBody.appendChild(tr);
  }

  async function onEdit(id) {
    try {
      const r = await api(`/api/records/${encodeURIComponent(id)}`);
      const rec = r.record;

      idInput.value = rec.id || "";
      aapInput.value = rec.AAP || "";
      userInput.value = rec.user || "";
      passInput.value = rec.password || "";
      descInput.value = rec.description || "";

      setEditingMode(true, rec.id);
      setTab("create");
      toast(`Modo edición: ${rec.id} (v${rec.current_version})`, "info");
    } catch (e) {
      toast(e.message, "error");
    }
  }

  async function onToggle(id, currentlyEnabled) {
    if (!currentMe?.is_admin) {
      toast("Solo admin puede habilitar/deshabilitar", "error");
      return;
    }
    try {
      const path = currentlyEnabled
        ? `/api/records/${encodeURIComponent(id)}/disable`
        : `/api/records/${encodeURIComponent(id)}/enable`;
      await api(path, { method: "POST" });
      toast(currentlyEnabled ? "Registro deshabilitado" : "Registro habilitado", "success");
      await loadRecords();
    } catch (e) {
      toast(e.message, "error");
    }
  }

  function openModal() {
    versionsModal.classList.add("open");
    versionsModal.setAttribute("aria-hidden", "false");
  }
  function closeModal() {
    versionsModal.classList.remove("open");
    versionsModal.setAttribute("aria-hidden", "true");
    versionsBody.innerHTML = "";
    versionsHint.textContent = "";
    currentVersionsRecordId = null;
  }

  closeVersionsBtn.addEventListener("click", closeModal);
  versionsModal.addEventListener("click", (e) => {
    if (e.target?.dataset?.close === "1") closeModal();
  });

  async function onOpenVersions(id) {
    try {
      currentVersionsRecordId = id;
      versionsTitle.textContent = `Versiones: ${id}`;
      versionsHint.textContent = "Cargando...";
      versionsBody.innerHTML = "";
      openModal();

      const r = await api(`/api/records/${encodeURIComponent(id)}/versions`);
      const list = r.versions || [];
      versionsHint.textContent = list.length ? "" : "Sin versiones.";

      list.forEach((v) => {
        const tr = document.createElement("tr");
        tr.innerHTML = `
          <td><strong>${Number(v.version)}</strong></td>
          <td>${escapeHtml(v.AAP || "")}</td>
          <td>${escapeHtml(v.description || "")}</td>
          <td class="muted">${escapeHtml(v.updated_by || "")}</td>
          <td>${escapeHtml(v.updated_at_utc || "")}</td>
          <td>
            ${
              v.is_current
                ? `<span class="badge on">Actual</span>`
                : `<button class="secondary-button small" data-restore="${Number(v.version)}">Restaurar</button>`
            }
          </td>
        `;
        const btn = tr.querySelector("[data-restore]");
        if (btn) {
          btn.addEventListener("click", async () => {
            const ver = Number(btn.getAttribute("data-restore"));
            await onRestoreVersion(id, ver);
          });
        }
        versionsBody.appendChild(tr);
      });
    } catch (e) {
      versionsHint.textContent = e.message;
      toast(e.message, "error");
    }
  }

  async function onRestoreVersion(id, version) {
    try {
      await api(`/api/records/${encodeURIComponent(id)}/restore`, {
        method: "POST",
        body: JSON.stringify({ version }),
      });
      toast(`Restaurado: creó nueva versión desde v${version}`, "success");
      await loadRecords();
      await onOpenVersions(id); // refresca modal
    } catch (e) {
      toast(e.message, "error");
    }
  }

  function escapeHtml(s) {
    return String(s ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#039;");
  }

  // boot
  window.addEventListener("load", async () => {
    initGoogleButton();
    try {
      await loadMe();
    } catch (_) {
      setMode("login");
    }
  });
})();
