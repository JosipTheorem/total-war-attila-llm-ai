/* ATTILA LLM AI — WebView Frontend Controller */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);

  let S = null; // Latest launcher state from Python
  let CFG = null; // Static config from Python
  let pendingPushedState = null;

  // Local UI state
  let promptSelectedFile = null;
  let promptLoadedText = "";
  let promptKindText = "";
  let promptProtected = false;
  let lastPromptDirtySent = null;
  let lastFeedSig = "";
  let lastChatSig = "";
  let lastChatSentSeq = 0;
  let pendingChatDraft = "";
  let lastCourtsSig = "";
  let lastPillsSig = "";
  let lastRosterSig = "";
  let lastPromptsSig = "";
  let lastHumanDlSig = "";
  let lastModelCatalogSig = "";
  let imperialBefore = "auto";
  let acIndex = -1;
  let acMatches = [];

  // Edit-faction modal transient state
  let efState = null;

  // Memory modal transient state
  let memOverview = null;
  let lastSimpleSig = "";
  let rivalChoices = { items: [], max: 0 };
  let rivalPicks = new Set();
  let rivalsWaitFor = null; // "check" or "scan" while "I choose…" waits for the worker

  // Dialog resolver
  let activeDialogResolve = null;
  let activeDialogMode = "alert";

  function api() {
    if (!window.pywebview || !window.pywebview.api) {
      throw new Error("pywebview API not ready");
    }
    return window.pywebview.api;
  }

  function setSelectOptions(selectEl, items, currentValue) {
    // items: [{value, label}] or [string]
    const normalized = items.map((it) =>
      typeof it === "string" ? { value: it, label: it } : it
    );
    const sig = normalized.map((i) => `${i.value}\u0000${i.label}`).join("\u0001");
    if (selectEl.dataset.optSig !== sig) {
      selectEl.innerHTML = "";
      for (const it of normalized) {
        const opt = document.createElement("option");
        opt.value = it.value;
        opt.textContent = it.label;
        selectEl.appendChild(opt);
      }
      selectEl.dataset.optSig = sig;
    }
    if (currentValue !== undefined && selectEl.value !== String(currentValue)) {
      const exists = normalized.some((i) => i.value === String(currentValue));
      if (!exists && currentValue !== "") {
        const extra = document.createElement("option");
        extra.value = String(currentValue);
        extra.textContent = String(currentValue);
        selectEl.appendChild(extra);
        selectEl.dataset.optSig = "";
      }
      selectEl.value = String(currentValue);
    }
  }

  function setInputIfIdle(el, value) {
    if (document.activeElement !== el && el.value !== value) {
      el.value = value;
    }
  }

  function isScrolledNearBottom(el) {
    return el.scrollHeight - el.scrollTop - el.clientHeight <= 40;
  }

  // ==================== MODAL HELPERS ====================

  function openModal(id) {
    const el = $(id);
    if (el) el.classList.remove("hidden");
  }

  async function flushSettingsTextInputs() {
    if (!S || !S.settings) return;
    const patch = {};
    for (const k of ["game_root", "save_dir", "campaign_folder", "player"]) {
      const el = $(`set-${k}`);
      if (el && el.value !== (S.settings[k] || "")) {
        patch[k] = el.value;
      }
    }
    const modelInp = $("set-model-input");
    if (modelInp && !modelInp.classList.contains("hidden")) {
      const cur = S.settings.model === CFG.cli_default ? "" : (S.settings.model || "");
      if (modelInp.value !== cur) {
        patch.model = modelInp.value;
      }
    }
    if (Object.keys(patch).length > 0) {
      const res = await api().update_settings(patch);
      if (res && res.ok && res.state) applyState(res.state);
    }
  }

  function closeModal(id) {
    const el = $(id);
    if (!el || el.classList.contains("hidden")) return;
    el.classList.add("hidden");
    if (id === "modal-settings" && S) {
      flushSettingsTextInputs()
        .then(() => api().get_state())
        .then((st) => applyState(st))
        .catch(() => {});
    }
  }

  function showDialog({ title, message, mode = "info", initialValue = "", okText = "OK", cancelText = "Cancel", danger = false }) {
    if (activeDialogResolve) {
      // Resolve any superseded dialog cleanly as cancelled so promises never leak.
      const prevResolve = activeDialogResolve;
      const prevMode = activeDialogMode;
      activeDialogResolve = null;
      prevResolve(prevMode === "prompt" ? null : false);
    }
    return new Promise((resolve) => {
      activeDialogResolve = resolve;
      activeDialogMode = mode;
      $("dlg-title").textContent = title || "Notice";
      $("dlg-message").textContent = message || "";
      const input = $("dlg-input");
      const cancelBtn = $("dlg-cancel");
      const okBtn = $("dlg-ok");

      okBtn.textContent = okText;
      okBtn.className = danger ? "btn btn-danger" : "btn btn-primary";
      cancelBtn.textContent = cancelText;
      cancelBtn.classList.toggle("hidden", mode === "info");

      if (mode === "prompt") {
        input.classList.remove("hidden");
        input.value = initialValue || "";
      } else {
        input.classList.add("hidden");
        input.value = "";
      }

      openModal("modal-dialog");
      setTimeout(() => {
        if (mode === "prompt") {
          input.focus();
          input.select();
        } else {
          okBtn.focus();
        }
      }, 20);
    });
  }

  function finishDialog(accepted) {
    if (!activeDialogResolve) return;
    const resolve = activeDialogResolve;
    const mode = activeDialogMode;
    activeDialogResolve = null;
    closeModal("modal-dialog");
    if (mode === "prompt") {
      resolve(accepted ? $("dlg-input").value : null);
    } else if (mode === "confirm") {
      resolve(Boolean(accepted));
    } else {
      resolve(true);
    }
  }

  // Called from Python when user clicks window X with unsaved changes / recovery
  window.__promptCloseConfirm = async function (payload) {
    const ok = await showDialog({
      title: payload.title || "Confirm Exit",
      message: payload.message || "Close ATTILA LLM AI?",
      mode: "confirm",
      okText: "Close anyway",
      cancelText: "Stay",
      danger: true,
    });
    if (ok) {
      await api().confirm_close();
    }
  };

  // ==================== TOOLTIPS ====================

  const tooltipEl = $("floating-tooltip");
  let tooltipTimer = null;

  function showTooltip(target, text) {
    if (!text) return;
    tooltipEl.textContent = text;
    tooltipEl.classList.remove("hidden");
    const rect = target.getBoundingClientRect();
    const tw = tooltipEl.offsetWidth;
    const th = tooltipEl.offsetHeight;
    let left = rect.left + 12;
    let top = rect.bottom + 8;
    if (left + tw > window.innerWidth - 12) {
      left = Math.max(12, window.innerWidth - tw - 12);
    }
    if (top + th > window.innerHeight - 12) {
      top = Math.max(12, rect.top - th - 8);
    }
    tooltipEl.style.left = `${left}px`;
    tooltipEl.style.top = `${top}px`;
  }

  function hideTooltip() {
    clearTimeout(tooltipTimer);
    tooltipTimer = null;
    tooltipEl.classList.add("hidden");
  }

  document.addEventListener("mouseover", (e) => {
    const mark = e.target.closest(".info-mark");
    if (!mark) return;
    const helpKey = mark.dataset.help;
    const text = mark.dataset.tip || (CFG && CFG.setting_help && CFG.setting_help[helpKey]) || "";
    if (!text) return;
    clearTimeout(tooltipTimer);
    tooltipTimer = setTimeout(() => showTooltip(mark, text), 260);
  });

  document.addEventListener("mouseout", (e) => {
    if (e.target.closest(".info-mark")) {
      hideTooltip();
    }
  });

  document.addEventListener("mousedown", () => hideTooltip());

  // ==================== STATE APPLICATION ====================

  window.__applyLauncherState = function (state) {
    if (!CFG) {
      pendingPushedState = state;
      return;
    }
    applyState(state);
  };

  function applyState(state) {
    if (!state || !CFG) return;
    if (S && typeof state.version === "number" && typeof S.version === "number" && state.version < S.version) {
      return;
    }
    S = state;

    // Clear chat composer only after worker confirms chat_sent
    if (typeof state.chat_sent_seq === "number" && state.chat_sent_seq > lastChatSentSeq) {
      lastChatSentSeq = state.chat_sent_seq;
      const chatInp = $("input-chat-msg");
      if (chatInp && pendingChatDraft && chatInp.value.trim() === pendingChatDraft) {
        chatInp.value = "";
      }
      pendingChatDraft = "";
    }

    renderMode(state);

    // 1. Header & Phase
    const hdrBadge = $("header-phase-badge");
    hdrBadge.textContent = state.phase_label;
    hdrBadge.className = `badge badge-${state.phase_tone}`;

    const notice = $("header-notice");
    notice.textContent = state.status || "";
    notice.title = state.status || "";
    notice.className = `notice-text tone-${state.status_tone || "muted"}`;

    // Active controls in header (hidden on Play tab, shown on other tabs) and in Play card
    const showHdrControls = state.show_controls && state.active_tab !== "play";
    $("header-controls").classList.toggle("hidden", !showHdrControls);
    $("play-controls").classList.toggle("hidden", !state.show_controls);

    for (const prefix of ["hdr", "play", "simple"]) {
      const pauseBtn = $(`${prefix}-pause`);
      const stopBtn = $(`${prefix}-stop`);
      const recBtn = $(`${prefix}-recover`);
      pauseBtn.textContent = state.pause_label;
      pauseBtn.disabled = !state.action_states.pause;
      stopBtn.disabled = !state.action_states.stop;
      recBtn.disabled = !state.action_states.recover;
      recBtn.classList.toggle("hidden", !state.show_recover);
    }

    // Chat unread tab badge
    const chatBadge = $("chat-tab-badge");
    if (state.total_unread > 0) {
      chatBadge.textContent = String(state.total_unread);
      chatBadge.classList.remove("hidden");
    } else {
      chatBadge.classList.add("hidden");
    }

    // 2. Play Tab — Profile & Save
    const selProf = $("sel-profile");
    setSelectOptions(
      selProf,
      state.profiles.map((p) => ({ value: p.id, label: p.label })),
      state.profile_name
    );
    selProf.disabled = state.phase !== "idle";
    const saveProfBtn = $("btn-save-profile");
    saveProfBtn.textContent = state.profile_dirty ? "Save *" : "Save";
    saveProfBtn.classList.toggle("btn-dirty", Boolean(state.profile_dirty));

    setSelectOptions(
      $("sel-save"),
      [{ value: "", label: "— Select save —" }, ...state.saves.map((sv) => ({ value: sv, label: sv }))],
      state.settings.save_name || ""
    );

    $("profile-hint").textContent = state.profile_hint || "";

    // Readiness & env badges
    const attilaBadge = $("badge-attila");
    attilaBadge.textContent = state.attila_running ? "Attila: Running" : "Attila: Closed";
    attilaBadge.className = `badge badge-${state.attila_running ? "good" : "neutral"}`;

    $("badge-mods").textContent = `Active mods: ${state.active_mods_summary}`;

    const readyBadge = $("badge-ready");
    readyBadge.textContent = state.readiness;
    readyBadge.className = `badge badge-${state.readiness_tone}`;

    const fixBtn = $("btn-fix-bridge");
    fixBtn.classList.toggle("hidden", !state.show_fix_bridge);
    fixBtn.disabled = !state.action_states.setup_idle;

    const vanillaBtn = $("btn-enable-vanilla");
    vanillaBtn.classList.toggle("hidden", !state.show_enable_vanilla);

    const mismatch = $("mismatch-warning");
    if (state.mismatch_warning) {
      mismatch.textContent = state.mismatch_warning;
      mismatch.classList.remove("hidden");
    } else {
      mismatch.classList.add("hidden");
    }

    // Primary launch vs attach styling
    const startBtn = $("btn-start");
    const attachBtn = $("btn-attach");
    startBtn.disabled = !state.action_states.start;
    attachBtn.disabled = !state.action_states.attach;
    startBtn.className = state.attila_running ? "btn btn-attach" : "btn btn-launch";
    attachBtn.className = state.attila_running ? "btn btn-launch" : "btn btn-attach";

    $("btn-scan-game").disabled = !state.action_states.setup_idle;

    // 3. Roster Table
    renderRoster(state);
    const auto = state.auto_rivals;
    document.body.classList.toggle("auto-rivals", auto > 0);
    $("chk-auto-rivals").checked = auto > 0;
    $("chk-auto-rivals").disabled = $("sel-auto-rivals").disabled = state.show_controls;
    $("sel-auto-rivals").classList.toggle("hidden", !auto);
    if (auto) {
      const counts = [...new Set([...state.auto_rival_counts, auto])].sort((a, b) => a - b);
      setSelectOptions($("sel-auto-rivals"), counts.map((n) => ({ value: String(n), label: String(n) })), String(auto));
    }
    $("auto-rivals-hint").textContent = auto
      ? (state.show_controls && state.courts.length
        ? `Now playing: ${state.courts.filter((c) => !c.dead).map((c) => c.name).join(", ")}. When one is destroyed, the next biggest takes its place.`
        : "They are chosen when your campaign opens. When one is destroyed, the next biggest takes its place.")
      : "The AI plays only the factions in this list. Double-click one to change its personality or AI model.";
    $("chk-include-lore").checked = Boolean(state.settings.include_faction_lore);
    $("choice-status").textContent = state.choice_status || "";

    const remInvBtn = $("btn-remove-invalid");
    if (state.invalid_roster_count > 0 && state.action_states.setup_idle) {
      remInvBtn.textContent = `Remove Invalid (${state.invalid_roster_count})`;
      remInvBtn.classList.remove("hidden");
    } else {
      remInvBtn.classList.add("hidden");
    }

    // 4. Prompts Tab
    renderPromptList(state);
    $("btn-prompt-assign").textContent = state.assign_prompt_label || "Assign to Faction";
    updatePromptButtonsState();

    // 5. Campaign Feed Tab
    $("feed-turn-display").textContent = state.turn_display;
    const feedBadge = $("feed-phase-badge");
    feedBadge.textContent = state.phase_label;
    feedBadge.className = `badge badge-${state.phase_tone}`;
    $("chk-show-technical").checked = Boolean(state.show_technical);
    renderFeedPills(state);
    renderFeed(state);

    // 6. Diplomacy Chat Tab
    renderCourts(state);
    renderChat(state);
    $("chk-chat-sound").checked = Boolean(state.chat_sound_enabled);

    // 7. Settings Modal (keep synced if open)
    if (!$("modal-settings").classList.contains("hidden")) {
      syncSettingsModal(state);
    }

    // 7b. System Doctor Modal (keep synced if open)
    if (!$("modal-doctor").classList.contains("hidden")) {
      renderDoctor(state);
    }

    // 8. Edit Faction live model refresh
    if (!$("modal-edit-faction").classList.contains("hidden")) {
      $("ef-model-status").textContent = state.model_status || "";
      const catalogSig = JSON.stringify({ m: state.models_by_agent, l: state.ai_levels });
      if (catalogSig !== lastModelCatalogSig) {
        lastModelCatalogSig = catalogSig;
        const curLvl = $("ef-level").value;
        setSelectOptions($("ef-level"), ["Profile default", ...state.ai_levels.map((x) => x.label), "Custom model…"], curLvl);
        syncEfCustomModelDropdowns(undefined, undefined);
      }
    }
  }

  // ==================== SIMPLE MODE ====================

  function choiceButton({ name, detail, selected, dim, onClick }) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `choice-btn${selected ? " selected" : ""}${dim ? " dim" : ""}`;
    btn.setAttribute("aria-pressed", String(Boolean(selected)));
    const title = document.createElement("span");
    title.className = "choice-name";
    title.textContent = name;
    btn.appendChild(title);
    if (detail) {
      const sub = document.createElement("span");
      sub.className = "choice-detail";
      sub.textContent = detail;
      btn.appendChild(sub);
    }
    btn.addEventListener("click", onClick);
    return btn;
  }

  async function chooseSimple(patch) {
    const res = await api().set_simple_options(patch);
    if (res.ok && res.state) applyState(res.state);
  }

  function renderMode(state) {
    const simple = state.ui_mode === "simple";
    document.body.classList.toggle("mode-simple", simple);
    for (const mode of ["simple", "advanced"]) {
      const btn = $(mode === "simple" ? "mode-simple" : "mode-advanced");
      btn.classList.toggle("selected", state.ui_mode === mode);
      btn.setAttribute("aria-pressed", String(state.ui_mode === mode));
      btn.disabled = state.show_controls;
    }
    $("btn-refresh-all").disabled = Boolean(state.refreshing) || state.show_controls;
    $("refresh-all-label").textContent = state.refreshing ? "Checking…" : "Refresh";
    if (simple) renderSimple(state);
    else rivalsWaitFor = null;
    if (rivalsWaitFor && state.phase === "idle") {
      const scanned = rivalsWaitFor === "scan";
      rivalsWaitFor = null;
      openRivalsModal(scanned);
    }
  }

  function renderSimple(state) {
    const s = state.simple;
    $("simple-setup").classList.toggle("hidden", state.show_controls);
    $("simple-running").classList.toggle("hidden", !state.show_controls);
    if (state.show_controls) {
      $("simple-running-title").textContent =
        state.phase === "starting" ? "Connecting to your campaign…" : state.ai_pause ? "Attila plays your rivals for now" : state.phase_label;
      $("simple-running-text").textContent =
        state.phase === "starting"
          ? "Keep Attila open. This can take a minute while the campaign loads."
          : state.ai_pause
          ? state.ai_pause
          : `Go back to Attila and play. Press ${state.overlay_hotkey_label} in the game to write to your rivals.`;
      const pills = $("simple-rivals");
      pills.replaceChildren(
        ...s.rivals.map((name) => {
          const pill = document.createElement("span");
          pill.className = "badge badge-good";
          pill.textContent = name;
          return pill;
        })
      );
      $("simple-go-chat").classList.toggle("hidden", !s.rivals.length);
      $("simple-go-feed").classList.toggle("hidden", !s.rivals.length);
      return;
    }

    const sig = JSON.stringify([s, state.saves]);
    if (sig === lastSimpleSig) return;
    lastSimpleSig = sig;
    $("simple-rows").replaceChildren(
      ...s.rows.map((row) => {
        const li = document.createElement("li");
        li.className = `simple-row tone-${row.tone}`;
        li.textContent = row.text;
        return li;
      })
    );
    $("simple-ai").replaceChildren(
      ...s.ai.map((ai) =>
        choiceButton({
          name: ai.name,
          detail: ai.ready ? ai.detail : s.refreshing ? "Checking…" : "Not found",
          selected: ai.selected,
          dim: !ai.ready,
          onClick: () => chooseSimple({ ai: ai.id }),
        })
      )
    );
    const isCustomCount = s.count !== null && s.count !== undefined && !s.counts.includes(s.count);
    $("simple-count").replaceChildren(
      ...s.counts.map((n) =>
        choiceButton({
          name: String(n),
          detail: "biggest nearby",
          selected: s.count === n,
          onClick: () => chooseSimple({ count: n }),
        })
      ),
      choiceButton({
        name: isCustomCount ? String(s.count) : "Custom…",
        detail: isCustomCount ? "custom nearby" : "any number",
        selected: isCustomCount,
        onClick: async () => {
          const maxN = s.max_count || 20;
          const raw = await showDialog({
            title: "How many nearby rivals?",
            message: `Enter how many of the biggest factions around you the AI should play (1–${maxN}).`,
            mode: "prompt",
            initialValue: String(s.count || 4),
            okText: "Apply",
          });
          if (raw === null) return;
          const parsed = Number.parseInt(String(raw).trim(), 10);
          if (!Number.isInteger(parsed) || parsed < 1 || parsed > maxN || String(parsed) !== String(raw).trim()) {
            await showDialog({
              title: "Invalid number",
              message: `Please enter a whole number between 1 and ${maxN}.`,
              mode: "info",
            });
            return;
          }
          await chooseSimple({ count: parsed });
        },
      }),
      choiceButton({
        name: "I choose…",
        detail: s.picked.length ? `${s.picked.length} chosen` : "pick factions",
        selected: s.picked.length > 0,
        onClick: () => openRivalsModal(),
      })
    );
    $("simple-count-hint").textContent = s.picked.length
      ? `The AI plays: ${s.picked.join(", ")}`
      : "When one is destroyed, the next biggest takes its place. More rivals make turns longer.";
    $("simple-ai-note").textContent = s.ai_note;
    $("simple-style").replaceChildren(
      ...s.styles.map((st) =>
        choiceButton({
          name: st.name,
          detail: st.detail,
          selected: s.style === st.id,
          onClick: () => chooseSimple({ style: st.id }),
        })
      )
    );
    $("simple-save-box").classList.toggle("hidden", !s.show_save);
    setSelectOptions($("simple-save"), state.saves.map((sv) => ({ value: sv, label: sv.replace(/\.save$/i, "") })), state.settings.save_name || "");
    const primary = $("simple-primary");
    primary.textContent = s.primary.label;
    primary.disabled = !s.primary.action;
    $("simple-hint").textContent = s.primary.hint;
    $("simple-warning").textContent = s.warning;
    $("simple-warning").classList.toggle("hidden", !s.warning);
  }

  async function runSimplePrimary() {
    const action = S && S.simple && S.simple.primary.action;
    if (!action) return;
    const res =
      action === "find_game" ? await api().browse_folder("game_root")
      : action === "install" ? await api().setup_action("install")
      : await api().simple_start();
    if (res.state) applyState(res.state);
    else if (!res.ok) await showDialog({ title: "Attila", message: res.error, mode: "info" });
  }

  async function openRivalsModal(afterScan = false) {
    const res = await api().get_rival_choices();
    if (!res.ok && res.checking) {
      rivalsWaitFor = "check";
      return;
    }
    if (!res.ok && res.needs_scan && !afterScan) {
      const scan = await api().setup_action("scan");
      rivalsWaitFor = "scan";
      if (scan.state) applyState(scan.state);
      return;
    }
    if (!res.ok) {
      await showDialog({ title: "Choose rivals", message: res.error, mode: "info" });
      return;
    }
    rivalChoices = res;
    rivalPicks = new Set(res.items.filter((i) => i.picked).map((i) => i.key));
    $("rivals-filter").value = "";
    renderRivalsList();
    openModal("modal-rivals");
  }

  function renderRivalsList() {
    const query = $("rivals-filter").value.trim().toLowerCase();
    $("rivals-subtitle").textContent =
      `Nearest first. ${rivalPicks.size} chosen, up to ${rivalChoices.max}. ${rivalChoices.note || ""}`.trim();
    $("rivals-apply").disabled = rivalPicks.size === 0;
    $("rivals-list").replaceChildren(
      ...rivalChoices.items
        .filter((i) => !query || i.name.toLowerCase().includes(query))
        .map((item) => {
          const label = document.createElement("label");
          label.className = "checkbox-label rivals-item";
          const box = document.createElement("input");
          box.type = "checkbox";
          box.checked = rivalPicks.has(item.key);
          box.disabled = !box.checked && rivalPicks.size >= rivalChoices.max;
          box.addEventListener("change", () => {
            if (box.checked) rivalPicks.add(item.key);
            else rivalPicks.delete(item.key);
            renderRivalsList();
          });
          const text = document.createElement("span");
          text.textContent = item.name;
          label.append(box, text);
          return label;
        })
    );
  }

  async function changeMode(mode) {
    if (!S || S.ui_mode === mode) return;
    if (S.profile_dirty) {
      const ok = await showDialog({
        title: "Unsaved profile changes",
        message: `Discard unsaved changes to '${S.profile_display}'?`,
        mode: "confirm",
        okText: "Discard",
        danger: true,
      });
      if (!ok) return;
    }
    const res = await api().set_ui_mode(mode);
    if (!res.ok) {
      await showDialog({ title: "Launcher mode", message: res.error, mode: "info" });
      return;
    }
    applyState(res.state);
    if (mode === "simple" && document.querySelector(".tab-btn.active").dataset.tab === "prompts") switchTab("play");
  }

  function renderRoster(state) {
    const sig = JSON.stringify({ r: state.roster, sel: state.selected_faction });
    if (sig === lastRosterSig) return;
    lastRosterSig = sig;

    const tbody = $("roster-body");
    tbody.innerHTML = "";
    if (!state.roster.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 4;
      td.className = "empty-table-cell";
      td.textContent = "No AI factions selected yet. Search below or click Scan Running Game.";
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }

    for (const row of state.roster) {
      const tr = document.createElement("tr");
      tr.dataset.key = row.key;
      if (row.key === state.selected_faction) tr.classList.add("selected");

      const tdFac = document.createElement("td");
      tdFac.textContent = row.label;

      const tdPrompt = document.createElement("td");
      tdPrompt.textContent = row.prompt;

      const tdLevel = document.createElement("td");
      tdLevel.textContent = row.level;
      tdLevel.className = "cell-muted";

      const tdMatch = document.createElement("td");
      tdMatch.textContent = row.match_label;
      tdMatch.className =
        row.match_tag === "ok"
          ? "cell-status-ok"
          : row.match_tag === "invalid"
          ? "cell-status-invalid"
          : "cell-status-neutral";

      tr.append(tdFac, tdPrompt, tdLevel, tdMatch);
      tr.addEventListener("click", () => {
        api().set_selected_faction(row.key).catch(() => {});
        if (S) {
          S.selected_faction = row.key;
          lastRosterSig = "";
          renderRoster(S);
        }
      });
      tr.addEventListener("dblclick", () => openEditFactionModal(row.key));
      tbody.appendChild(tr);
    }
  }

  // ==================== FACTION AUTOCOMPLETE ====================

  function renderAutocomplete(query) {
    const list = $("faction-dropdown");
    if (!S || !S.faction_choices) {
      list.classList.add("hidden");
      return;
    }
    const q = (query || "").trim().toLowerCase();
    const matches = S.faction_choices.filter(
      (c) => !q || c.label.toLowerCase().includes(q) || c.key.toLowerCase().includes(q)
    );
    acMatches = matches.slice(0, 60);
    acIndex = -1;
    if (!acMatches.length) {
      list.classList.add("hidden");
      return;
    }
    list.innerHTML = "";
    acMatches.forEach((item, idx) => {
      const div = document.createElement("div");
      div.className = "autocomplete-item";
      div.textContent = item.label;
      div.addEventListener("mousedown", (e) => {
        e.preventDefault();
        $("input-add-faction").value = item.label;
        list.classList.add("hidden");
      });
      list.appendChild(div);
    });
    list.classList.remove("hidden");
  }

  function highlightAutocomplete() {
    const items = $("faction-dropdown").querySelectorAll(".autocomplete-item");
    items.forEach((el, i) => {
      el.classList.toggle("active", i === acIndex);
      if (i === acIndex) el.scrollIntoView({ block: "nearest" });
    });
  }

  // ==================== PROMPTS TAB ====================

  function isPromptDirty() {
    if (!promptSelectedFile) return false;
    const current = $("prompt-textarea").value.replace(/\r\n/g, "\n");
    return current.trimEnd() !== promptLoadedText.trimEnd();
  }

  function updatePromptMetaAndDirty() {
    const badge = $("prompt-dirty-badge");
    const meta = $("prompt-editor-meta");
    if (!promptSelectedFile) {
      badge.classList.add("hidden");
      meta.textContent = "";
      updatePromptButtonsState();
      return;
    }
    const text = $("prompt-textarea").value;
    const words = text.trim() ? text.trim().split(/\s+/).length : 0;
    const chars = text.length;
    meta.textContent = `${promptSelectedFile}  ·  ${promptKindText}  ·  ${words} words · ${chars} chars`;
    const dirty = isPromptDirty();
    badge.classList.toggle("hidden", !dirty);
    if (dirty !== lastPromptDirtySent) {
      lastPromptDirtySent = dirty;
      api().set_prompt_dirty(dirty).catch(() => {});
    }
    updatePromptButtonsState();
  }

  function updatePromptButtonsState() {
    const delBtn = $("btn-prompt-del");
    const canDelete = Boolean(promptSelectedFile && !promptProtected && S && S.phase === "idle");
    delBtn.disabled = !canDelete;
    $("btn-prompt-save").disabled = !promptSelectedFile;
    $("btn-prompt-revert").disabled = !promptSelectedFile;
    $("btn-prompt-assign").disabled = !promptSelectedFile;
  }

  async function confirmDiscardPrompt() {
    if (!isPromptDirty()) return true;
    return await showDialog({
      title: "Unsaved prompt changes",
      message: `Discard unsaved changes to '${promptSelectedFile}'?`,
      mode: "confirm",
      okText: "Discard",
      cancelText: "Keep editing",
      danger: true,
    });
  }

  async function loadPromptIntoEditor(filename) {
    const res = await api().read_prompt(filename);
    if (!res.ok) return;
    promptSelectedFile = res.filename;
    promptLoadedText = res.content;
    promptKindText = res.kind;
    promptProtected = Boolean(res.protected);
    $("prompt-editor-title").textContent = res.title;
    $("prompt-textarea").value = res.content;
    updatePromptMetaAndDirty();
    if (S) {
      lastPromptsSig = "";
      renderPromptList(S);
    }
  }

  function renderPromptList(state) {
    const q = ($("input-prompt-filter").value || "").trim().toLowerCase();
    const sig = JSON.stringify({ p: state.prompts, q, sel: promptSelectedFile });
    if (sig === lastPromptsSig) return;
    lastPromptsSig = sig;

    const tbody = $("prompt-list-body");
    tbody.innerHTML = "";
    const filtered = state.prompts.filter(
      (item) =>
        !q ||
        item.filename.toLowerCase().includes(q) ||
        item.friendly.toLowerCase().includes(q)
    );

    if (!filtered.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 2;
      td.className = "empty-table-cell";
      td.textContent = "No matching prompts";
      tr.appendChild(td);
      tbody.appendChild(tr);
      if (!promptSelectedFile) {
        $("prompt-editor-title").textContent = "No matching prompts";
        $("prompt-editor-meta").textContent = "";
        $("prompt-textarea").value = "";
        updatePromptMetaAndDirty();
      }
      return;
    }

    for (const item of filtered) {
      const tr = document.createElement("tr");
      if (item.filename === promptSelectedFile) tr.classList.add("selected");
      const tdName = document.createElement("td");
      tdName.textContent = item.label;
      const tdKind = document.createElement("td");
      tdKind.textContent = item.kind;
      tdKind.className = "cell-muted";
      tr.append(tdName, tdKind);
      tr.addEventListener("click", async () => {
        if (item.filename === promptSelectedFile) return;
        if (!(await confirmDiscardPrompt())) return;
        await loadPromptIntoEditor(item.filename);
      });
      tbody.appendChild(tr);
    }

    // Auto-select first prompt on initial load
    if (!promptSelectedFile && filtered.length > 0) {
      loadPromptIntoEditor(filtered[0].filename).catch(() => {});
    }
  }

  async function saveCurrentPrompt() {
    if (!promptSelectedFile) return false;
    const content = $("prompt-textarea").value;
    const res = await api().save_prompt(promptSelectedFile, content);
    if (!res.ok) {
      await showDialog({ title: "Save prompt", message: res.error || "Failed to save prompt.", mode: "info" });
      return false;
    }
    promptLoadedText = res.content;
    updatePromptMetaAndDirty();
    if (res.state) applyState(res.state);
    return true;
  }

  async function createNewPromptFlow(initialName = "", initialText = null) {
    if (!(await confirmDiscardPrompt())) return null;
    const name = await showDialog({
      title: "New Prompt",
      message: "Enter a filename (e.g. england_aggressive or lotr_gondor):",
      mode: "prompt",
      initialValue: initialName,
      okText: "Create",
    });
    if (!name || !name.trim()) return null;
    let res = await api().create_prompt(name.trim(), initialText, false);
    if (!res.ok && res.needs_overwrite) {
      const ow = await showDialog({
        title: "Overwrite prompt?",
        message: res.message,
        mode: "confirm",
        okText: "Overwrite",
        danger: true,
      });
      if (!ow) return null;
      res = await api().create_prompt(name.trim(), initialText, true);
    }
    if (!res.ok) {
      await showDialog({ title: "New prompt", message: res.error || "Could not create prompt.", mode: "info" });
      return null;
    }
    $("input-prompt-filter").value = "";
    if (res.state) applyState(res.state);
    await loadPromptIntoEditor(res.filename);
    return res.filename;
  }

  // ==================== FEED & CHAT RENDERING ====================

  function renderFeedPills(state) {
    const sig = JSON.stringify(state.courts.map((c) => [c.key, c.label, c.tone]));
    if (sig === lastPillsSig) return;
    lastPillsSig = sig;

    const wrap = $("feed-court-pills");
    wrap.innerHTML = "";
    if (!state.courts.length) {
      const sp = document.createElement("span");
      sp.className = "subtle-hint";
      sp.textContent = "No courts selected";
      wrap.appendChild(sp);
      return;
    }
    for (const c of state.courts) {
      const pill = document.createElement("span");
      pill.className = `badge badge-${c.tone}`;
      pill.textContent = c.label;
      wrap.appendChild(pill);
    }
  }

  function renderFeed(state) {
    const sig = JSON.stringify({
      tech: state.show_technical,
      len: state.feed_events.length,
      last: state.feed_events.length ? state.feed_events[state.feed_events.length - 1].id : 0,
    });
    if (sig === lastFeedSig) return;
    lastFeedSig = sig;

    const box = $("feed-list");
    const stick = isScrolledNearBottom(box);
    box.innerHTML = "";

    let rendered = 0;
    for (const ev of state.feed_events) {
      const hasMain = Boolean(ev.title);
      const hasTech = Boolean(state.show_technical && ev.technical);
      if (!hasMain && !hasTech) continue;
      rendered++;

      const card = document.createElement("div");
      card.className = "feed-entry" + (ev.is_error ? " is-error" : "");
      if (hasMain) {
        const t = document.createElement("div");
        t.className = "feed-entry-title";
        t.textContent = ev.title;
        card.appendChild(t);
        if (ev.body) {
          const b = document.createElement("div");
          b.className = "feed-entry-body";
          b.textContent = ev.body;
          card.appendChild(b);
        }
      }
      if (hasTech) {
        const tech = document.createElement("div");
        tech.className = "feed-entry-tech";
        tech.textContent = ev.technical;
        card.appendChild(tech);
      }
      box.appendChild(card);
    }

    if (rendered === 0) {
      const empty = document.createElement("div");
      empty.className = "feed-empty";
      empty.textContent = "Turn activity will appear when you launch or attach to a campaign.";
      box.appendChild(empty);
    }
    if (stick) {
      box.scrollTop = box.scrollHeight;
    }
  }

  function renderCourts(state) {
    const sig = JSON.stringify({
      c: state.courts.map((c) => [c.key, c.label, c.unread, c.dead]),
      sel: state.selected_court,
    });
    if (sig === lastCourtsSig) return;
    lastCourtsSig = sig;

    const list = $("chat-court-list");
    list.innerHTML = "";
    if (!state.courts.length) {
      const empty = document.createElement("div");
      empty.className = "feed-empty";
      empty.textContent = "No AI courts selected.";
      list.appendChild(empty);
      return;
    }

    for (const c of state.courts) {
      const item = document.createElement("div");
      item.className = "court-item";
      if (c.key === state.selected_court) item.classList.add("selected");
      if (c.dead) item.classList.add("dead");

      const lbl = document.createElement("span");
      lbl.textContent = c.label;
      item.appendChild(lbl);

      if (c.unread > 0) {
        const pill = document.createElement("span");
        pill.className = "court-unread-pill";
        pill.textContent = String(c.unread);
        item.appendChild(pill);
      }
      item.addEventListener("click", async () => {
        const res = await api().select_court(c.key);
        if (res.ok && res.state) applyState(res.state);
      });
      list.appendChild(item);
    }
  }

  function renderChat(state) {
    $("chat-court-title").textContent = state.court_title;
    const hintEl = $("chat-hint");
    hintEl.textContent = state.chat_hint;
    hintEl.className = state.chat_awaiting ? "chat-hint-bar awaiting" : "chat-hint-bar";

    const canSend = Boolean(state.can_send_chat);
    $("input-chat-msg").disabled = !canSend;
    $("btn-send-chat").disabled = !canSend;

    const sig = JSON.stringify({ key: state.selected_court, msgs: state.chat_messages });
    if (sig === lastChatSig) return;
    lastChatSig = sig;

    const box = $("chat-messages");
    const stick = isScrolledNearBottom(box);
    box.innerHTML = "";

    if (!state.chat_messages || !state.chat_messages.length) {
      const empty = document.createElement("div");
      empty.className = "feed-empty";
      empty.textContent = "Messages with this court will appear here.";
      box.appendChild(empty);
      return;
    }

    for (const msg of state.chat_messages) {
      const fromCourt = msg.sender === state.selected_court;
      const bubble = document.createElement("div");
      bubble.className = `chat-bubble ${fromCourt ? "from-ai" : "from-player"}`;

      const hdr = document.createElement("div");
      hdr.className = "chat-bubble-header";
      const who = fromCourt ? "AI Court" : "You";
      const when = msg.turn !== undefined && msg.turn !== null ? `  ·  Turn ${msg.turn}` : "";
      hdr.textContent = `${who}${when}`;

      const body = document.createElement("div");
      body.className = "chat-bubble-body";
      body.textContent = msg.text || "";

      bubble.append(hdr, body);
      box.appendChild(bubble);
    }

    if (stick) {
      box.scrollTop = box.scrollHeight;
    }
  }

  // ==================== SETTINGS MODAL ====================

  function syncModelDropdowns(
    agent,
    modelVal,
    thinkingVal,
    selModelEl,
    inpModelEl,
    selThinkEl,
    extraThinking,
    { allowInheritModel = false, clampThinking = false } = {}
  ) {
    const models = (S && S.models_by_agent && S.models_by_agent[agent]) || [];
    const names = models.map((m) => m.model);
    let effectiveModel = modelVal;
    if (names.length > 0) {
      selModelEl.classList.remove("hidden");
      inpModelEl.classList.add("hidden");
      let choices;
      if (allowInheritModel) {
        choices = [
          { value: "", label: CFG.inherit },
          ...(agent === "ollama" ? [] : [{ value: CFG.cli_default, label: CFG.cli_default }]),
          ...names.map((n) => ({ value: n, label: n })),
        ];
        effectiveModel = modelVal === undefined || modelVal === null ? "" : String(modelVal);
      } else {
        choices = agent === "ollama" ? names : [CFG.cli_default, ...names];
        effectiveModel =
          !modelVal || modelVal === CFG.cli_default
            ? agent === "ollama"
              ? names[0] || ""
              : CFG.cli_default
            : modelVal;
      }
      setSelectOptions(selModelEl, choices, effectiveModel);
    } else {
      selModelEl.classList.add("hidden");
      inpModelEl.classList.remove("hidden");
      setInputIfIdle(inpModelEl, modelVal === CFG.cli_default ? "" : modelVal || "");
    }

    const activeModel = !effectiveModel || effectiveModel === CFG.cli_default ? null : effectiveModel;
    const matched = models.find((m) => m.model === activeModel);
    const efforts = matched ? matched.efforts : [];
    const thinkChoices = [...extraThinking, ...efforts.filter((e) => !extraThinking.includes(e))];
    let nextThink = thinkingVal || extraThinking[0];
    if (clampThinking) {
      if (efforts.length === 1) {
        nextThink = efforts[0];
      } else if (activeModel && efforts.length > 0 && !thinkChoices.includes(nextThink)) {
        nextThink = extraThinking[0] || efforts[0];
      }
    }
    setSelectOptions(selThinkEl, thinkChoices, nextThink);
  }

  function syncSettingsModal(state) {
    const st = state.settings;
    setInputIfIdle($("set-game_root"), st.game_root || "");
    setInputIfIdle($("set-save_dir"), st.save_dir || "");
    setInputIfIdle($("set-campaign_folder"), st.campaign_folder || "");
    setInputIfIdle($("set-player"), st.player || "");

    const humanSig = JSON.stringify(state.human_choices || []);
    if (humanSig !== lastHumanDlSig) {
      lastHumanDlSig = humanSig;
      const dl = $("human-factions-datalist");
      dl.innerHTML = "";
      for (const h of state.human_choices || []) {
        const opt = document.createElement("option");
        opt.value = h;
        dl.appendChild(opt);
      }
    }

    setSelectOptions(
      $("set-quick_pick"),
      ["Custom", ...state.ai_levels.map((x) => x.label)],
      st.quick_pick || "Custom"
    );
    setSelectOptions($("set-agent"), CFG.agents, st.agent || CFG.agents[0]);
    syncModelDropdowns(
      st.agent || CFG.agents[0],
      st.model || "",
      st.thinking || CFG.cli_default,
      $("set-model-select"),
      $("set-model-input"),
      $("set-thinking"),
      [CFG.cli_default]
    );
    setSelectOptions($("set-ollama_num_ctx"), CFG.ollama_context_choices, st.ollama_num_ctx);
    setSelectOptions(
      $("set-prompt"),
      state.prompt_options.map((p) => ({ value: p.filename, label: p.label })),
      st.prompt || ""
    );

    $("settings-model-status").textContent = state.model_status || "";
    $("btn-refresh-models").disabled = Boolean(state.models_refreshing);

    setSelectOptions($("set-imperial_mode"), CFG.imperial_modes, st.imperial_mode || "auto");
    imperialBefore = st.imperial_mode || "auto";
    setSelectOptions($("set-construction"), CFG.construction_modes, st.construction || "llm");
    $("set-auto_battle").value = st.auto_battle || "Off";
    $("set-auto_diplomacy").value = st.auto_diplomacy || "Off";
    $("set-strategic_plan_interval").value = st.strategic_plan_interval || "Off";
    $("set-strategic_thinking").value = st.strategic_thinking || "Match faction";
    $("set-max_steps").value = st.max_steps || "3";
    $("set-plan_ahead").value = st.plan_ahead || "early";
    $("set-front_agent_mode").value = st.front_agent_mode || "same";
    setSelectOptions($("set-overlay_hotkey"), CFG.overlay_hotkeys, st.overlay_hotkey || "F9");

    const boolKeys = [
      "backup", "interactive", "allow_vanilla", "lock_native_diplomacy",
      "include_faction_lore", "directed_movement",
      "fast_policy_diplomacy", "strategic_plan_async", "borderless_attila",
      "debug_order_reasons", "debug_keep_bridge_results",
    ];
    for (const k of boolKeys) {
      const el = $(`set-${k}`);
      if (el) el.checked = Boolean(st[k]);
    }

    // Preflight tools
    for (const id of ["btn-preflight-check", "btn-preflight-install", "btn-preflight-uninstall"]) {
      $(id).disabled = !state.action_states.setup_idle;
    }
    $("settings-preflight-detail").textContent = state.settings_detail || "";

    const cl = $("settings-checklist");
    cl.innerHTML = "";
    if (state.checks_current && (state.checks.length || state.check_error)) {
      for (const chk of state.checks) {
        const row = document.createElement("div");
        row.className = "check-row";
        const mark = document.createElement("span");
        mark.className = chk.ok ? "check-ok" : "check-fail";
        mark.textContent = `${chk.ok ? "✓" : "✕"} ${chk.label}`;
        const det = document.createElement("span");
        det.className = "check-detail";
        det.textContent = chk.detail || "";
        row.append(mark, det);
        cl.appendChild(row);
      }
      if (state.check_error) {
        const row = document.createElement("div");
        row.className = "check-fail";
        row.textContent = state.check_error;
        cl.appendChild(row);
      }
    } else {
      const row = document.createElement("div");
      row.className = "check-detail";
      row.textContent = "Run Check Preflight to review each requirement.";
      cl.appendChild(row);
    }

    setInputIfIdle($("input-settings-profile-id"), state.profile_name || "");
    const delBtn = $("btn-settings-delete-profile");
    delBtn.textContent = `Delete '${state.profile_name}'`;
    delBtn.disabled = !state.can_delete_profile;
  }

  // ==================== SYSTEM DOCTOR MODAL ====================

  async function copyTextToClipboard(text) {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch (_) {
      // Fallback below for restricted WebView2 contexts
    }
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand("copy");
      document.body.removeChild(ta);
      return ok;
    } catch (_) {
      return false;
    }
  }

  function formatDoctorText(report) {
    const icons = { ok: "✓", warn: "!", error: "✕" };
    const lines = ["ATTILA LLM AI doctor", report.headline || "", "", "AI Providers:"];
    for (const item of report.ai_checks || []) {
      const ic = icons[item.status] || "?";
      lines.push(`  ${ic} ${item.name}: ${item.summary}${item.detail ? ` (${item.detail})` : ""}`);
      if (item.status !== "ok") {
        if (item.diagnosis) lines.push(`      Cause: ${item.diagnosis}`);
        if (item.fix) lines.push(`      Fix:   ${item.fix}`);
        if (item.command) lines.push(`      Run:   ${item.command}`);
      }
    }
    if ((report.game_checks || []).length) {
      lines.push("", "Game & Bridge:");
      for (const item of report.game_checks) {
        const ic = icons[item.status] || "?";
        lines.push(`  ${ic} ${item.name}: ${item.summary}`);
        if (item.status !== "ok") {
          if (item.diagnosis) lines.push(`      Cause: ${item.diagnosis}`);
          if (item.fix) lines.push(`      Fix:   ${item.fix}`);
          if (item.command) lines.push(`      Run:   ${item.command}`);
        }
      }
    }
    return lines.join("\n");
  }

  function buildDoctorCard(item, state) {
    const icons = { ok: "✓", warn: "!", error: "✕" };
    const card = document.createElement("div");
    card.className = `doctor-card status-${item.status}`;

    const head = document.createElement("div");
    head.className = "doctor-card-head";

    const titleWrap = document.createElement("div");
    titleWrap.className = "doctor-card-title-wrap";
    const icon = document.createElement("span");
    icon.className = `doctor-icon status-${item.status}`;
    icon.textContent = icons[item.status] || "?";
    const nameBlock = document.createElement("div");
    const nameEl = document.createElement("div");
    nameEl.className = "doctor-name";
    nameEl.textContent = item.name;
    nameBlock.appendChild(nameEl);
    if (item.subtitle) {
      const subEl = document.createElement("div");
      subEl.className = "doctor-sub";
      subEl.textContent = item.subtitle;
      nameBlock.appendChild(subEl);
    }
    titleWrap.append(icon, nameBlock);

    const pill = document.createElement("span");
    const pillTone = item.status === "ok" ? "badge-good" : item.status === "warn" ? "badge-warning" : "badge-error";
    pill.className = `badge ${pillTone}`;
    pill.textContent = item.summary;
    head.append(titleWrap, pill);
    card.appendChild(head);

    if (item.detail && item.status === "ok") {
      const det = document.createElement("div");
      det.className = "doctor-detail";
      det.textContent = item.detail;
      card.appendChild(det);
    }

    if (item.status !== "ok") {
      if (item.diagnosis) {
        const diag = document.createElement("div");
        diag.className = "doctor-diag";
        const lbl = document.createElement("strong");
        lbl.textContent = "Cause: ";
        diag.append(lbl, document.createTextNode(item.diagnosis));
        card.appendChild(diag);
      }
      if (item.fix) {
        const fix = document.createElement("div");
        fix.className = "doctor-fix";
        const lbl = document.createElement("strong");
        lbl.textContent = "How to fix: ";
        fix.append(lbl, document.createTextNode(item.fix));
        card.appendChild(fix);
      }
      if (item.command) {
        const box = document.createElement("div");
        box.className = "doctor-cmd-box";
        const code = document.createElement("code");
        code.className = "doctor-cmd-code";
        code.textContent = item.command;
        const copyBtn = document.createElement("button");
        copyBtn.type = "button";
        copyBtn.className = "btn btn-secondary btn-sm doctor-copy-btn";
        copyBtn.textContent = "Copy";
        copyBtn.addEventListener("click", async () => {
          const ok = await copyTextToClipboard(item.command);
          copyBtn.textContent = ok ? "Copied ✓" : "Failed";
          setTimeout(() => { copyBtn.textContent = "Copy"; }, 1400);
        });
        box.append(code, copyBtn);
        card.appendChild(box);
      }
      if (item.action || item.url) {
        const actions = document.createElement("div");
        actions.className = "doctor-actions";
        if (item.action === "install_bridge") {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "btn btn-primary btn-sm";
          btn.textContent = item.action_label || "Fix / Install Bridge";
          btn.disabled = !state.action_states.setup_idle;
          btn.addEventListener("click", () => confirmBridgeAndRun("install"));
          actions.appendChild(btn);
        } else if (item.action === "enable_vanilla") {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "btn btn-secondary btn-sm";
          btn.textContent = item.action_label || "Allow Vanilla / Empty Mods";
          btn.disabled = !state.action_states.setup_idle;
          btn.addEventListener("click", async () => {
            const res = await api().enable_vanilla_quick();
            if (res.ok && res.state) applyState(res.state);
          });
          actions.appendChild(btn);
        }
        if (item.url) {
          const urlHint = document.createElement("span");
          urlHint.className = "doctor-url-hint";
          urlHint.textContent = `Download: ${item.url}`;
          actions.appendChild(urlHint);
        }
        card.appendChild(actions);
      }
    }
    return card;
  }

  function renderDoctor(state) {
    const running = Boolean(state.doctor_running);
    const report = state.doctor_report;
    const banner = $("doctor-banner");
    const rerunBtn = $("btn-doctor-rerun");
    const copyBtn = $("btn-doctor-copy");
    rerunBtn.disabled = running;
    rerunBtn.textContent = running ? "Checking…" : "↻ Re-run Doctor";
    copyBtn.disabled = !report;

    if (running && !report) {
      banner.className = "doctor-banner tone-neutral";
      banner.textContent = "Checking all AI apps, logins, and game setup…";
      $("doctor-ai-list").innerHTML = "";
      $("doctor-game-list").innerHTML = "";
      return;
    }
    if (!report) {
      banner.className = "doctor-banner tone-neutral";
      banner.textContent = "Click Re-run Doctor to inspect your AI apps and game bridge.";
      return;
    }

    const tone = report.headline_tone || "neutral";
    banner.className = `doctor-banner tone-${tone}`;
    banner.textContent = running ? `${report.headline} (re-checking…)` : report.headline;

    const aiList = $("doctor-ai-list");
    aiList.replaceChildren(...(report.ai_checks || []).map((item) => buildDoctorCard(item, state)));

    const gameList = $("doctor-game-list");
    const gameChecks = report.game_checks || [];
    if (gameChecks.length) {
      gameList.replaceChildren(...gameChecks.map((item) => buildDoctorCard(item, state)));
    } else {
      const note = document.createElement("div");
      note.className = "doctor-detail";
      note.textContent = "Game preflight checks have not run yet — click Refresh in the top bar to check Attila and the bridge.";
      gameList.replaceChildren(note);
    }
  }

  async function openDoctorModal(runFresh) {
    openModal("modal-doctor");
    if (S) renderDoctor(S);
    if (runFresh || !S || !S.doctor_report) {
      await api().run_doctor(true);
    }
  }

  // ==================== EDIT FACTION MODAL ====================

  async function openEditFactionModal(key) {
    const target = key || (S && S.selected_faction);
    if (!target) {
      await showDialog({ title: "Edit Faction", message: "Select a faction in the roster first.", mode: "info" });
      return;
    }
    const res = await api().get_faction_edit_data(target);
    if (!res.ok) {
      await showDialog({ title: "Edit Faction", message: res.error || "Could not load faction.", mode: "info" });
      return;
    }
    efState = res;
    $("ef-title").textContent = `${res.name} (${res.key})`;

    const levelChoices = ["Profile default", ...S.ai_levels.map((x) => x.label), "Custom model…"];
    setSelectOptions($("ef-level"), levelChoices, res.level);
    setSelectOptions(
      $("ef-prompt"),
      res.prompt_options.map((p) => ({ value: p.filename, label: p.label })),
      res.prompt || ""
    );
    $("ef-preview").textContent = res.preview || "";

    setSelectOptions($("ef-provider"), [CFG.inherit, ...CFG.agents], res.provider || CFG.inherit);
    $("ef-use-global").checked = Boolean(res.use_global);
    $("ef-model-status").textContent = S.model_status || "";

    syncEfCustomBox();
    syncEfCustomModelDropdowns(res.model, res.thinking);
    openModal("modal-edit-faction");
  }

  function syncEfCustomBox() {
    const isCustom = $("ef-level").value === "Custom model…";
    $("ef-custom-box").classList.toggle("hidden", !isCustom);
  }

  function syncEfCustomModelDropdowns(modelOverride, thinkingOverride, { clampThinking = false } = {}) {
    const rawProv = $("ef-provider").value;
    const effectiveAgent = CFG.agents.includes(rawProv) ? rawProv : (S.settings.agent || CFG.agents[0]);
    const curModel = modelOverride !== undefined
      ? modelOverride
      : ($("ef-model-select").classList.contains("hidden") ? $("ef-model-input").value : $("ef-model-select").value);
    const curThink = thinkingOverride !== undefined ? thinkingOverride : $("ef-thinking").value;
    syncModelDropdowns(
      effectiveAgent,
      curModel,
      curThink,
      $("ef-model-select"),
      $("ef-model-input"),
      $("ef-thinking"),
      [CFG.inherit, CFG.cli_default],
      { allowInheritModel: true, clampThinking }
    );
  }

  // ==================== AI MEMORY MODAL ====================

  async function openMemoryModal() {
    const res = await api().get_memory_overview();
    if (!res.ok) {
      return;
    }
    memOverview = res;
    renderMemoryModal(res.selected_key);
    openModal("modal-memory");
  }

  function renderMemoryModal(selectedKey) {
    if (!memOverview) return;
    $("mem-title").textContent = `Saved AI Memory · ${memOverview.profile_display}`;
    setSelectOptions(
      $("mem-faction-select"),
      memOverview.items.map((it) => ({ value: it.key, label: it.label })),
      selectedKey || (memOverview.items[0] && memOverview.items[0].key) || ""
    );
    const active = memOverview.items.find((it) => it.key === $("mem-faction-select").value) || memOverview.items[0];
    $("mem-content").textContent = active ? active.text : "";
    $("btn-mem-reset-one").disabled = !memOverview.can_reset;
    $("btn-mem-reset-all").disabled = !memOverview.can_reset;
    $("mem-active-note").classList.toggle("hidden", Boolean(memOverview.can_reset));
  }

  // ==================== MEMORY LIMITS MODAL ====================

  async function openMemoryLimitsModal() {
    const res = await api().get_memory_limits();
    if (!res.ok) return;
    const wrap = $("mem-limits-rows");
    wrap.innerHTML = "";
    for (const item of res.items) {
      const row = document.createElement("div");
      row.className = "limit-row";

      const lbl = document.createElement("label");
      lbl.className = "field-label";
      lbl.textContent = item.label + " ";
      const info = document.createElement("span");
      info.className = "info-mark";
      info.textContent = "ⓘ";
      info.dataset.tip = item.tip;
      lbl.appendChild(info);

      const inp = document.createElement("input");
      inp.type = "number";
      inp.className = "input mem-limit-input";
      inp.min = String(item.low);
      inp.max = String(item.high);
      inp.value = String(item.value);
      inp.dataset.key = item.key;
      inp.dataset.default = String(item.default);

      const def = document.createElement("span");
      def.className = "subtle-hint";
      def.style.marginTop = "0";
      def.textContent = `default ${item.default}`;

      row.append(lbl, inp, def);
      wrap.appendChild(row);
    }
    openModal("modal-mem-limits");
  }

  // ==================== BRIDGE & PROFILE CONFIRM FLOWS ====================

  async function confirmBridgeAndRun(action) {
    const info = await api().get_bridge_confirm_info(action);
    if (!info.ok) {
      await showDialog({ title: "Bridge", message: info.error || "Profile error.", mode: "info" });
      return;
    }
    const ok = await showDialog({
      title: info.title,
      message: info.message,
      mode: "confirm",
      okText: action === "install" ? "Install" : "Uninstall",
      danger: action === "uninstall",
    });
    if (!ok) return;
    const res = await api().setup_action(action);
    if (res.ok && res.state) {
      applyState(res.state);
    } else if (!res.ok) {
      await showDialog({ title: "Bridge", message: res.error || "Could not start bridge action.", mode: "info" });
    }
  }

  async function saveProfileWithConfirm(targetName, saveAs) {
    let res = await api().save_profile(targetName, saveAs, false);
    if (!res.ok && res.needs_overwrite) {
      const ow = await showDialog({
        title: "Overwrite profile?",
        message: res.message,
        mode: "confirm",
        okText: "Overwrite",
        danger: true,
      });
      if (!ow) return;
      res = await api().save_profile(targetName, saveAs, true);
    }
    if (!res.ok) {
      await showDialog({ title: "Save profile", message: res.error || "Could not save profile.", mode: "info" });
    } else if (res.state) {
      applyState(res.state);
    }
  }

  function switchTab(tabName) {
    document.querySelectorAll(".tab-btn").forEach((b) => {
      const active = b.dataset.tab === tabName;
      b.classList.toggle("active", active);
      b.setAttribute("aria-selected", String(active));
    });
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("active", p.id === `tab-${tabName}`);
    });
    api().set_active_tab(tabName).then((res) => {
      if (res.ok && res.state) applyState(res.state);
    }).catch(() => {});
  }

  // ==================== EVENT BINDINGS ====================

  function bindEvents() {
    // Tabs
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    // Modal close buttons & backdrop clicks
    document.querySelectorAll("[data-close-modal]").forEach((btn) => {
      btn.addEventListener("click", () => closeModal(btn.dataset.closeModal));
    });
    $("dlg-ok").addEventListener("click", () => finishDialog(true));
    $("dlg-cancel").addEventListener("click", () => finishDialog(false));
    $("dlg-x").addEventListener("click", () => finishDialog(false));
    $("dlg-input").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        finishDialog(true);
      }
    });

    // Global Escape closes topmost modal
    document.addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return;
      if (!$("modal-dialog").classList.contains("hidden")) {
        finishDialog(false);
        return;
      }
      const modals = [
        "modal-rivals",
        "modal-lore",
        "modal-mem-limits",
        "modal-edit-faction",
        "modal-pick-n",
        "modal-memory",
        "modal-settings",
      ];
      for (const id of modals) {
        if (!$(id).classList.contains("hidden")) {
          closeModal(id);
          return;
        }
      }
    });

    // Header actions
    $("btn-open-settings").addEventListener("click", () => {
      if (S) syncSettingsModal(S);
      openModal("modal-settings");
    });

    $("btn-open-doctor").addEventListener("click", () => openDoctorModal(true));
    $("btn-doctor-rerun").addEventListener("click", async () => {
      await api().run_doctor(true);
    });
    $("btn-doctor-copy").addEventListener("click", async () => {
      if (!S || !S.doctor_report) return;
      const ok = await copyTextToClipboard(formatDoctorText(S.doctor_report));
      const btn = $("btn-doctor-copy");
      btn.textContent = ok ? "Copied ✓" : "Copy failed";
      setTimeout(() => { btn.textContent = "Copy Report"; }, 1600);
    });

    $("btn-refresh-all").addEventListener("click", async () => {
      const res = await api().refresh_all();
      if (res.ok && res.state) applyState(res.state);
    });
    $("mode-simple").addEventListener("click", () => changeMode("simple"));
    $("mode-advanced").addEventListener("click", () => changeMode("advanced"));
    $("simple-primary").addEventListener("click", runSimplePrimary);
    $("simple-save").addEventListener("change", (e) => chooseSimple({ save_name: e.target.value }));
    $("simple-go-chat").addEventListener("click", () => switchTab("chat"));
    $("simple-go-feed").addEventListener("click", () => switchTab("live"));
    $("rivals-filter").addEventListener("input", renderRivalsList);
    $("rivals-apply").addEventListener("click", async () => {
      await chooseSimple({ picked: [...rivalPicks] });
      closeModal("modal-rivals");
    });

    for (const prefix of ["hdr", "play", "simple"]) {
      $(`${prefix}-pause`).addEventListener("click", () => api().control_action("pause"));
      $(`${prefix}-stop`).addEventListener("click", () => api().control_action("stop"));
      $(`${prefix}-recover`).addEventListener("click", () => api().control_action("recover"));
    }

    // Play Tab — Step 1
    $("sel-profile").addEventListener("change", async (e) => {
      const target = e.target.value;
      if (!S || target === S.profile_name) return;
      if (S.profile_dirty) {
        const ok = await showDialog({
          title: "Unsaved profile changes",
          message: `Discard unsaved changes to '${S.profile_display}'?`,
          mode: "confirm",
          okText: "Discard",
          danger: true,
        });
        if (!ok) {
          e.target.value = S.profile_name;
          return;
        }
      }
      const res = await api().load_profile(target);
      if (res.ok && res.state) applyState(res.state);
      else e.target.value = S.profile_name;
    });

    $("btn-save-profile").addEventListener("click", () => {
      if (S) saveProfileWithConfirm(S.profile_name, false);
    });

    $("btn-save-profile-as").addEventListener("click", async () => {
      if (!S) return;
      const newId = await showDialog({
        title: "Save Profile As",
        message: "Profile ID (lowercase letters, numbers, hyphens, underscores):",
        mode: "prompt",
        initialValue: `${S.profile_name}-custom`,
        okText: "Save",
      });
      if (newId && newId.trim()) {
        await saveProfileWithConfirm(newId.trim(), true);
      }
    });

    $("sel-save").addEventListener("change", async (e) => {
      const res = await api().update_settings({ save_name: e.target.value });
      if (res.ok && res.state) applyState(res.state);
    });

    $("btn-refresh-saves").addEventListener("click", async () => {
      const res = await api().refresh_saves_and_check();
      if (res.ok && res.state) applyState(res.state);
    });

    $("btn-fix-bridge").addEventListener("click", () => confirmBridgeAndRun("install"));

    $("btn-enable-vanilla").addEventListener("click", async () => {
      const res = await api().enable_vanilla_quick();
      if (res.ok && res.state) applyState(res.state);
    });

    // Play Tab — Step 2 (Roster & Factions)
    const addInp = $("input-add-faction");
    addInp.addEventListener("focus", () => renderAutocomplete(addInp.value));
    addInp.addEventListener("input", () => renderAutocomplete(addInp.value));
    addInp.addEventListener("blur", () => setTimeout(() => $("faction-dropdown").classList.add("hidden"), 120));
    addInp.addEventListener("keydown", async (e) => {
      const dd = $("faction-dropdown");
      if (!dd.classList.contains("hidden") && acMatches.length) {
        if (e.key === "ArrowDown") {
          e.preventDefault();
          acIndex = Math.min(acMatches.length - 1, acIndex + 1);
          highlightAutocomplete();
          return;
        }
        if (e.key === "ArrowUp") {
          e.preventDefault();
          acIndex = Math.max(0, acIndex - 1);
          highlightAutocomplete();
          return;
        }
        if (e.key === "Enter" && acIndex >= 0 && acMatches[acIndex]) {
          e.preventDefault();
          addInp.value = acMatches[acIndex].label;
          dd.classList.add("hidden");
          return;
        }
      }
      if (e.key === "Enter") {
        e.preventDefault();
        dd.classList.add("hidden");
        const res = await api().add_faction(addInp.value);
        if (res.ok) {
          addInp.value = "";
          if (res.state) applyState(res.state);
        }
      }
    });

    async function setAutoRivals(count) {
      const res = await api().set_auto_rivals(count);
      if (res.ok && res.state) applyState(res.state);
    }
    $("chk-auto-rivals").addEventListener("change", (e) => setAutoRivals(e.target.checked ? S.auto_rivals_default : 0));
    $("sel-auto-rivals").addEventListener("change", (e) => setAutoRivals(Number(e.target.value)));

    $("btn-add-faction").addEventListener("click", async () => {
      $("faction-dropdown").classList.add("hidden");
      const res = await api().add_faction(addInp.value);
      if (res.ok) {
        addInp.value = "";
        if (res.state) applyState(res.state);
      }
    });

    $("btn-pick-n-factions").addEventListener("click", async () => {
      const ctx = await api().get_random_factions_context();
      if (!ctx.ok) {
        await showDialog({ title: "No campaign snapshot yet", message: ctx.error, mode: "info" });
        return;
      }
      $("pick-n-subtitle").textContent = `Choose how many AI factions to activate (${ctx.player_note} or anywhere in the world).`;
      $("pick-n-count").max = String(ctx.max_count);
      $("pick-n-count").value = String(ctx.default_count);
      setSelectOptions($("pick-n-mode"), ctx.modes, ctx.modes[0].value);
      $("pick-n-random-prompts").checked = true;
      $("pick-n-replace").checked = true;
      openModal("modal-pick-n");
    });

    $("btn-pick-n-apply").addEventListener("click", async () => {
      const res = await api().apply_random_factions(
        $("pick-n-count").value,
        $("pick-n-mode").value,
        $("pick-n-random-prompts").checked,
        $("pick-n-replace").checked
      );
      if (!res.ok) {
        await showDialog({ title: "Pick N Factions", message: res.error, mode: "info" });
        return;
      }
      closeModal("modal-pick-n");
      if (res.state) applyState(res.state);
    });

    $("btn-scan-game").addEventListener("click", async () => {
      const res = await api().setup_action("scan");
      if (res.ok && res.state) applyState(res.state);
    });

    $("btn-edit-faction").addEventListener("click", () => openEditFactionModal());
    $("btn-remove-faction").addEventListener("click", async () => {
      const res = await api().remove_faction(S && S.selected_faction);
      if (res.ok && res.state) applyState(res.state);
    });
    $("btn-move-up").addEventListener("click", async () => {
      const res = await api().move_faction(S && S.selected_faction, -1);
      if (res.ok && res.state) applyState(res.state);
    });
    $("btn-move-down").addEventListener("click", async () => {
      const res = await api().move_faction(S && S.selected_faction, 1);
      if (res.ok && res.state) applyState(res.state);
    });
    $("btn-randomize-prompts").addEventListener("click", async () => {
      const res = await api().randomize_roster_prompts(false);
      if (res.ok && res.state) applyState(res.state);
    });
    $("chk-include-lore").addEventListener("change", async (e) => {
      const res = await api().update_settings({ include_faction_lore: e.target.checked });
      if (res.ok && res.state) applyState(res.state);
    });
    $("btn-remove-invalid").addEventListener("click", async () => {
      const res = await api().remove_invalid_factions();
      if (res.ok && res.state) applyState(res.state);
    });
    $("btn-open-memory").addEventListener("click", openMemoryModal);

    // Play Tab — Step 3 (Start / Attach)
    $("btn-start").addEventListener("click", async () => {
      const res = await api().setup_action("start");
      if (res.ok) {
        if (res.state) applyState(res.state);
        if (res.switch_tab) switchTab(res.switch_tab);
      }
    });
    $("btn-attach").addEventListener("click", async () => {
      const res = await api().setup_action("attach");
      if (res.ok) {
        if (res.state) applyState(res.state);
        if (res.switch_tab) switchTab(res.switch_tab);
      }
    });

    // Prompts Tab
    $("input-prompt-filter").addEventListener("input", () => {
      if (S) {
        lastPromptsSig = "";
        renderPromptList(S);
      }
    });
    $("prompt-textarea").addEventListener("input", updatePromptMetaAndDirty);
    $("prompt-textarea").addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        saveCurrentPrompt();
      }
    });
    $("btn-prompt-save").addEventListener("click", saveCurrentPrompt);
    $("btn-prompt-revert").addEventListener("click", () => {
      if (promptSelectedFile) loadPromptIntoEditor(promptSelectedFile);
    });
    $("btn-prompt-new").addEventListener("click", () => createNewPromptFlow("", null));
    $("btn-prompt-dup").addEventListener("click", () => {
      if (!promptSelectedFile) {
        createNewPromptFlow("", null);
        return;
      }
      const stem = promptSelectedFile.replace(/\.txt$/i, "");
      createNewPromptFlow(`${stem}_custom`, $("prompt-textarea").value);
    });
    $("btn-prompt-del").addEventListener("click", async () => {
      if (!promptSelectedFile) return;
      const info = await api().get_prompt_delete_info(promptSelectedFile);
      if (!info.ok) {
        await showDialog({ title: "Delete prompt", message: info.error, mode: "info" });
        return;
      }
      const ok = await showDialog({
        title: "Delete prompt",
        message: info.message,
        mode: "confirm",
        okText: "Delete",
        danger: true,
      });
      if (!ok) return;
      const res = await api().delete_prompt(promptSelectedFile);
      if (!res.ok) {
        await showDialog({ title: "Delete prompt", message: res.error, mode: "info" });
        return;
      }
      promptSelectedFile = null;
      promptLoadedText = "";
      if (res.state) applyState(res.state);
    });
    $("btn-prompt-assign").addEventListener("click", async () => {
      if (!promptSelectedFile) return;
      if (isPromptDirty()) {
        const saved = await saveCurrentPrompt();
        if (!saved) return;
      }
      const res = await api().assign_prompt_to_faction(promptSelectedFile, S && S.selected_faction);
      if (!res.ok) {
        await showDialog({ title: "Select a faction", message: res.error, mode: "info" });
      } else if (res.state) {
        applyState(res.state);
      }
    });

    // Feed Tab
    $("chk-show-technical").addEventListener("change", async (e) => {
      const res = await api().set_show_technical(e.target.checked);
      if (res.ok && res.state) applyState(res.state);
    });
    $("btn-clear-feed").addEventListener("click", async () => {
      const res = await api().clear_feed();
      if (res.ok && res.state) applyState(res.state);
    });

    // Chat Tab
    $("chk-chat-sound").addEventListener("change", (e) => {
      api().set_chat_sound(e.target.checked);
    });
    $("btn-borderless").addEventListener("click", () => api().apply_borderless());
    $("btn-toggle-overlay").addEventListener("click", () => api().toggle_overlay());

    const sendChat = async () => {
      if (pendingChatDraft) return;
      const inp = $("input-chat-msg");
      const text = inp.value.trim();
      if (!text) return;
      pendingChatDraft = text;
      const res = await api().send_chat(text);
      if (res.ok) {
        if (res.state) applyState(res.state);
      } else {
        pendingChatDraft = "";
      }
    };
    $("btn-send-chat").addEventListener("click", sendChat);
    $("input-chat-msg").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        sendChat();
      }
    });

    // Settings Modal Controls
    document.querySelectorAll("[data-browse]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const res = await api().browse_folder(btn.dataset.browse);
        if (res.ok && res.state) {
          applyState(res.state);
          syncSettingsModal(res.state);
        }
      });
    });

    for (const k of ["game_root", "save_dir", "campaign_folder", "player"]) {
      $(`set-${k}`).addEventListener("change", async (e) => {
        const res = await api().update_settings({ [k]: e.target.value });
        if (res.ok && res.state) applyState(res.state);
      });
    }

    $("set-quick_pick").addEventListener("change", async (e) => {
      if (e.target.value === "Custom") return;
      const res = await api().update_settings({ _quick_pick: e.target.value });
      if (res.ok && res.state) applyState(res.state);
    });

    $("set-agent").addEventListener("change", async (e) => {
      const res = await api().update_settings({ agent: e.target.value });
      if (res.ok && res.state) applyState(res.state);
    });

    $("set-model-select").addEventListener("change", async (e) => {
      const res = await api().update_settings({ model: e.target.value });
      if (res.ok && res.state) applyState(res.state);
    });

    $("set-model-input").addEventListener("change", async (e) => {
      const res = await api().update_settings({ model: e.target.value });
      if (res.ok && res.state) applyState(res.state);
    });

    for (const k of [
      "thinking", "ollama_num_ctx", "prompt",
      "auto_battle", "auto_diplomacy", "construction",
      "strategic_plan_interval", "strategic_thinking", "max_steps", "plan_ahead", "front_agent_mode", "overlay_hotkey",
    ]) {
      $(`set-${k}`).addEventListener("change", async (e) => {
        const res = await api().update_settings({ [k]: e.target.value });
        if (res.ok && res.state) applyState(res.state);
      });
    }

    $("set-imperial_mode").addEventListener("change", async (e) => {
      const picked = e.target.value;
      if (picked === "council" && imperialBefore !== "council") {
        const ok = await showDialog({
          title: "Council mode uses many tokens",
          message: CFG.council_warning,
          mode: "confirm",
          okText: "Use council anyway",
          cancelText: "Keep previous",
          danger: true,
        });
        if (!ok) {
          e.target.value = imperialBefore || "auto";
          return;
        }
      }
      imperialBefore = picked;
      const res = await api().update_settings({ imperial_mode: picked });
      if (res.ok && res.state) applyState(res.state);
    });

    for (const k of [
      "backup", "interactive", "allow_vanilla", "lock_native_diplomacy",
      "include_faction_lore", "directed_movement",
      "fast_policy_diplomacy", "strategic_plan_async", "borderless_attila",
      "debug_order_reasons", "debug_keep_bridge_results",
    ]) {
      $(`set-${k}`).addEventListener("change", async (e) => {
        const res = await api().update_settings({ [k]: e.target.checked });
        if (res.ok && res.state) applyState(res.state);
      });
    }

    $("btn-refresh-models").addEventListener("click", () => api().refresh_models());
    $("btn-why-missing").addEventListener("click", () => {
      closeModal("modal-settings");
      openDoctorModal(true);
    });

    $("btn-open-memory-limits").addEventListener("click", openMemoryLimitsModal);
    $("btn-mem-limits-reset").addEventListener("click", () => {
      document.querySelectorAll(".mem-limit-input").forEach((inp) => {
        inp.value = inp.dataset.default;
      });
    });
    $("btn-mem-limits-apply").addEventListener("click", async () => {
      const vals = {};
      document.querySelectorAll(".mem-limit-input").forEach((inp) => {
        vals[inp.dataset.key] = inp.value;
      });
      const res = await api().apply_memory_limits(vals);
      if (!res.ok) {
        await showDialog({ title: "Memory & chat limits", message: res.error, mode: "info" });
        return;
      }
      closeModal("modal-mem-limits");
      if (res.state) applyState(res.state);
    });

    $("btn-preflight-check").addEventListener("click", async () => {
      await flushSettingsTextInputs();
      const res = await api().setup_action("check");
      if (res.ok && res.state) applyState(res.state);
    });
    $("btn-preflight-install").addEventListener("click", async () => {
      await flushSettingsTextInputs();
      await confirmBridgeAndRun("install");
    });
    $("btn-preflight-uninstall").addEventListener("click", async () => {
      await flushSettingsTextInputs();
      await confirmBridgeAndRun("uninstall");
    });

    $("btn-settings-save-profile").addEventListener("click", async () => {
      await flushSettingsTextInputs();
      const pid = $("input-settings-profile-id").value.trim();
      await saveProfileWithConfirm(pid, false);
    });

    $("btn-settings-delete-profile").addEventListener("click", async () => {
      if (!S) return;
      const pid = S.profile_name;
      const ok = await showDialog({
        title: "Delete profile",
        message: `Delete saved profile '${pid}'?`,
        mode: "confirm",
        okText: "Delete",
        danger: true,
      });
      if (!ok) return;
      const res = await api().delete_profile(pid);
      if (!res.ok) {
        await showDialog({ title: "Delete profile", message: res.error, mode: "info" });
        return;
      }
      if (res.state) applyState(res.state);
      $("modal-settings").classList.add("hidden");
    });

    // Edit Faction Modal Events
    $("ef-level").addEventListener("change", syncEfCustomBox);
    $("ef-prompt").addEventListener("change", async (e) => {
      if (!efState) return;
      const res = await api().preview_faction_prompt(efState.key, e.target.value);
      if (res.ok) {
        efState.effective_prompt = res.filename;
        $("ef-preview").textContent = res.preview;
      }
    });
    $("ef-provider").addEventListener("change", () => {
      const prov = $("ef-provider").value;
      if (prov === "ollama" && S && S.models_by_agent && S.models_by_agent.ollama && S.models_by_agent.ollama.length) {
        const first = S.models_by_agent.ollama[0];
        const think = (first.efforts || []).includes("none") ? "none" : CFG.cli_default;
        syncEfCustomModelDropdowns(first.model, think, { clampThinking: true });
      } else {
        // Clear any stale model/thinking from the previous provider
        syncEfCustomModelDropdowns("", CFG.inherit, { clampThinking: true });
      }
    });
    $("ef-model-select").addEventListener("change", () => {
      syncEfCustomModelDropdowns($("ef-model-select").value, undefined, { clampThinking: true });
    });

    $("btn-ef-edit-prompts").addEventListener("click", async () => {
      if (!efState) return;
      const fn = efState.effective_prompt;
      if (fn !== promptSelectedFile && !(await confirmDiscardPrompt())) return;
      closeModal("modal-edit-faction");
      $("input-prompt-filter").value = "";
      switchTab("prompts");
      await loadPromptIntoEditor(fn);
      $("prompt-textarea").focus();
    });

    $("btn-ef-dup-custom").addEventListener("click", async () => {
      if (!efState) return;
      if (!(await confirmDiscardPrompt())) return;
      const short = efState.key.split("_fact_").pop();
      const name = await showDialog({
        title: "New Prompt",
        message: "Enter a filename (e.g. england_aggressive or lotr_gondor):",
        mode: "prompt",
        initialValue: `custom_${short}`,
        okText: "Create",
      });
      if (!name || !name.trim()) return;
      let res = await api().duplicate_prompt_for_faction(efState.key, efState.effective_prompt, name.trim(), false);
      if (!res.ok && res.needs_overwrite) {
        const ow = await showDialog({
          title: "Overwrite prompt?",
          message: res.message,
          mode: "confirm",
          okText: "Overwrite",
          danger: true,
        });
        if (!ow) return;
        res = await api().duplicate_prompt_for_faction(efState.key, efState.effective_prompt, name.trim(), true);
      }
      if (!res.ok) {
        await showDialog({ title: "Duplicate prompt", message: res.error, mode: "info" });
        return;
      }
      closeModal("modal-edit-faction");
      if (res.state) applyState(res.state);
      $("input-prompt-filter").value = "";
      switchTab("prompts");
      await loadPromptIntoEditor(res.filename);
    });

    $("btn-ef-view-lore").addEventListener("click", async () => {
      if (!efState) return;
      const res = await api().get_faction_lore(efState.key);
      if (!res.ok) {
        await showDialog({ title: `In-game lore · ${efState.name}`, message: res.error, mode: "info" });
        return;
      }
      $("lore-title").textContent = res.title;
      $("lore-status-note").textContent = res.status_note;
      $("lore-content").textContent = res.description;
      openModal("modal-lore");
    });

    $("btn-ef-apply").addEventListener("click", async () => {
      if (!efState) return;
      const modelVal = $("ef-model-select").classList.contains("hidden")
        ? $("ef-model-input").value
        : $("ef-model-select").value;
      const res = await api().apply_faction_edit(efState.key, {
        level: $("ef-level").value,
        prompt: $("ef-prompt").value,
        provider: $("ef-provider").value,
        model: modelVal,
        thinking: $("ef-thinking").value,
        use_global: $("ef-use-global").checked,
      });
      if (!res.ok) {
        await showDialog({ title: "Faction settings", message: res.error, mode: "info" });
        return;
      }
      closeModal("modal-edit-faction");
      if (res.state) applyState(res.state);
    });

    // AI Memory Modal Events
    $("mem-faction-select").addEventListener("change", () => {
      renderMemoryModal($("mem-faction-select").value);
    });
    $("btn-mem-reset-one").addEventListener("click", async () => {
      const fkey = $("mem-faction-select").value;
      if (!fkey) return;
      const item = memOverview.items.find((i) => i.key === fkey);
      const ok = await showDialog({
        title: "Reset faction memory",
        message: `Clear saved memory for ${item ? item.label : fkey}?`,
        mode: "confirm",
        okText: "Clear",
        danger: true,
      });
      if (!ok) return;
      const res = await api().reset_faction_memory(fkey);
      if (res.ok) {
        memOverview = res;
        renderMemoryModal(fkey);
      }
    });
    $("btn-mem-reset-all").addEventListener("click", async () => {
      const fkey = $("mem-faction-select").value;
      const ok = await showDialog({
        title: "Reset all AI memory",
        message: `Clear saved AI memory for ALL factions in profile '${S.profile_display}'?\nDo this before starting a fresh campaign on the same profile.`,
        mode: "confirm",
        okText: "Reset All",
        danger: true,
      });
      if (!ok) return;
      const res = await api().reset_faction_memory(null);
      if (res.ok) {
        memOverview = res;
        renderMemoryModal(fkey);
      }
    });
  }

  // ==================== BOOTSTRAP ====================

  async function boot() {
    bindEvents();
    try {
      CFG = await api().get_static_config();
      const state = await api().get_state();
      applyState(state);
      if (pendingPushedState) {
        const queued = pendingPushedState;
        pendingPushedState = null;
        applyState(queued);
      }
    } catch (err) {
      $("header-notice").textContent = `Initialization error: ${err}`;
    }
  }

  if (window.pywebview && window.pywebview.api) {
    boot();
  } else {
    window.addEventListener("pywebviewready", boot, { once: true });
  }
})();
