(() => {
  "use strict";

  const state = {
    drafts: [], unresolved: [], slip: [], submission: null, busy: false,
    canonicalLegs: null, bookmakers: [], portabilityResult: null,
    activeSessions: [], securityEvents: [], integrations: [], bookmakerDirectory: []
  };
  let reviewSaveQueue = Promise.resolve();
  const $ = (id) => document.getElementById(id);
  const notice = $("notice");
  const draftsList = $("drafts-list");
  const slipList = $("slip-list");
  const resolutionResult = $("resolution-result");
  let authConfig = { authentication_required: false, registration_enabled: false };
  let signedInUser = null;

  function node(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined && text !== null) element.textContent = String(text);
    return element;
  }

  function setNotice(message, kind = "") {
    notice.hidden = !message;
    notice.className = "notice" + (kind ? " " + kind : "");
    notice.textContent = message || "";
  }

  function workflowMode() {
    return document.querySelector('input[name="mode"]:checked')?.value || "my_selections";
  }

  function selectedFile() {
    return $("slip-image").files?.[0] || null;
  }

  function csrfCookie() {
    const match = document.cookie.match(/(?:^|; )fi_csrf=([^;]*)/);
    return match ? decodeURIComponent(match[1]) : "";
  }

  function authHeaders(headers = {}) {
    const csrf = csrfCookie();
    return csrf ? { ...headers, "X-CSRF-Token": csrf } : headers;
  }

  function setAuthGate(visible) {
    $("auth-gate").hidden = !visible;
    document.body.classList.toggle("auth-required", !!authConfig.authentication_required);
    document.body.classList.toggle("authenticated", !!signedInUser);
    $("auth-session-bar").hidden = !signedInUser;
    $("submission-history-section").hidden = !signedInUser;
    if (!signedInUser) {
      $("account-data-panel").hidden = true;
      $("auth-manage-account-data").setAttribute("aria-expanded", "false");
      $("account-deletion-panel").hidden = true;
      $("show-account-deletion").setAttribute("aria-expanded", "false");
      $("account-delete-password").value = "";
      $("account-delete-confirmation").value = "";
      $("account-export-status").textContent = "";
      $("account-delete-status").textContent = "";
      state.activeSessions = [];
      state.securityEvents = [];
      $("session-management-panel").hidden = true;
      $("auth-manage-sessions").setAttribute("aria-expanded", "false");
      $("session-list").replaceChildren();
      $("session-management-status").textContent = "";
      $("security-activity-panel").hidden = true;
      $("auth-security-activity").setAttribute("aria-expanded", "false");
      $("security-activity-list").replaceChildren();
      $("security-activity-status").textContent = "";
      $("history-list").replaceChildren();
      $("history-detail").hidden = true;
    } else {
      $("auth-user-label").textContent = "Signed in as " + signedInUser.email;
    }
    document.dispatchEvent(new CustomEvent("fi-auth-state", {
      detail: {
        signedIn: !!signedInUser,
        authenticationRequired: !!authConfig.authentication_required
      }
    }));
  }

  function showAuthError(message) {
    $("auth-error").hidden = !message;
    $("auth-error").textContent = message || "";
  }

  async function requestJSON(path, payload) {
    const response = await fetch(path, {
      method: "POST",
      credentials: "same-origin",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(payload)
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      if (response.status === 401 && authConfig.authentication_required) {
        signedInUser = null;
        setAuthGate(true);
      }
      const detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail || body);
      throw new Error(detail || ("Request failed (" + response.status + ")"));
    }
    return body;
  }

  async function submitImage(file, mode) {
    const query = new URLSearchParams({ mode });
    const response = await fetch("/api/v1/bet-slips/submissions/image?" + query.toString(), {
      method: "POST",
      credentials: "same-origin",
      headers: authHeaders({ "Content-Type": file.type }),
      body: file
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail || body);
      throw new Error(detail || ("Image intake failed (" + response.status + ")"));
    }
    return body;
  }

  function setBusy(busy) {
    state.busy = busy;
    $("intake-button").disabled = busy;
    $("intake-button").textContent = busy ? "Processing…" : "Read and prepare selections";
    $("confirm-button").disabled = busy || state.slip.length === 0 || !state.slip.every(leg => leg.user_confirmed);
  }

  async function intake() {
    if (state.busy) return;
    const mode = workflowMode();
    const text = $("source-text").value.trim();
    const file = selectedFile();
    if (file && file.size > 8 * 1024 * 1024) {
      setNotice("Choose an image no larger than 8 MB.", "error");
      return;
    }
    if (file && !["image/png", "image/jpeg", "image/webp"].includes(file.type)) {
      setNotice("Use a PNG, JPEG or WebP image.", "error");
      return;
    }
    if (!text && !file) {
      setNotice("Paste your selections or choose a slip image first.", "error");
      return;
    }
    setBusy(true);
    setNotice("Reading the source material…");
    state.drafts = [];
    state.unresolved = [];
    state.slip = [];
    clearPortability();
    state.submission = null;
    resolutionResult.hidden = true;
    renderDrafts();
    renderSlip();
    try {
      const envelope = file
        ? await submitImage(file, mode)
        : await requestJSON("/api/v1/bet-slips/submissions/text", { text, mode });
      state.submission = envelope;
      await refreshSubmissionHistory();
      const extracted = envelope?.source_evidence?.extracted_text || "";
      if (mode === "ai_predictions") {
        const recon = envelope?.reconstruction || {};
        const result = $("drafts-empty");
        draftsList.replaceChildren();
        result.hidden = true;
        const card = node("article", "draft-card");
        card.append(node("h3", "", "AI prediction intake received"));
        card.append(node("p", "subtext", "The source was fingerprinted and its text was extracted. Automated visual fixture recognition, evidence-backed prediction models and generated picks are not deployed yet."));
        if (extracted) {
          const pre = node("pre", "resolution-result");
          pre.textContent = extracted;
          card.append(pre);
        }
        card.append(node("p", "subtext", "No prediction or selection has been generated. This is source intake only."));
        draftsList.append(card);
        setNotice("Source intake complete. AI prediction analysis is not available yet.", "success");
        return;
      }
      const parsed = await requestJSON("/api/v1/bet-slips/submissions/selection-drafts", {
        extracted_text: extracted || text,
        submission_id: envelope.submission_id,
        mode
      });
      state.drafts = parsed.drafts || [];
      state.unresolved = parsed.unresolved_lines || [];
      renderDrafts();
      await persistReviewProgress();
      const modeNote = mode === "improve_selections"
        ? "Original selections prepared. AI alternatives and strength assessments are not being generated yet."
        : "Selections prepared. Every fixture and market still needs to be matched and confirmed.";
      setNotice(parsed.draft_count + " structured selection(s) found. " + modeNote, "success");
    } catch (error) {
      setNotice(error.message || "The submission could not be processed.", "error");
    } finally {
      setBusy(false);
      $("confirm-button").disabled = state.slip.length === 0 || !state.slip.every(leg => leg.user_confirmed);
    }
  }

  function correctionEditor(values, onSave, onCancel) {
    const form = node("div", "correction-form");
    const fields = {};
    const definitions = [
      ["event", "Event / fixture", values.event || ""],
      ["market", "Market", values.market || ""],
      ["selection", "Selection", values.selection || ""],
      ["odds", "Decimal odds", values.odds || ""],
      ["period", "Period (optional)", values.period || ""]
    ];
    definitions.forEach(([key, label, value]) => {
      const wrapper = node("label", "correction-field");
      wrapper.append(node("span", "", label));
      const input = node("input");
      input.type = "text";
      input.value = String(value);
      input.maxLength = key === "odds" ? 24 : 300;
      input.autocomplete = "off";
      input.setAttribute("aria-label", label);
      wrapper.append(input);
      fields[key] = input;
      form.append(wrapper);
    });
    const actions = node("div", "correction-actions");
    const save = node("button", "small-button", "Save correction");
    save.type = "button";
    save.addEventListener("click", async () => {
      const values = Object.fromEntries(
        Object.entries(fields).map(([key, input]) => [key, input.value.trim()])
      );
      const odds = Number(values.odds);
      if (!values.event || !values.market || !values.selection) {
        setNotice("Enter the event, market and selection explicitly. Football Intel will not guess missing fields.", "error");
        return;
      }
      if (!values.odds || !Number.isFinite(odds) || odds <= 1 || odds > 100000) {
        setNotice("Enter valid decimal odds greater than 1 and no higher than 100000.", "error");
        return;
      }
      await onSave({
        event: values.event,
        market: values.market,
        selection: values.selection,
        odds,
        period: values.period || null
      });
    });
    const cancel = node("button", "remove-button", "Cancel");
    cancel.type = "button";
    cancel.addEventListener("click", onCancel);
    actions.append(save, cancel);
    form.append(actions);
    return form;
  }

  async function persistCorrectionNotice(successMessage) {
    const saved = await persistReviewProgress();
    if (!signedInUser || saved) {
      setNotice(successMessage, "success");
    } else {
      setNotice("The correction is applied in this session, but it could not be saved to submission history.", "error");
    }
  }

  function renderDrafts() {
    draftsList.replaceChildren();
    $("drafts-empty").hidden = state.drafts.length > 0 || (state.unresolved || []).length > 0;
    state.drafts.forEach((draft, index) => {
      const card = node("article", "draft-card");
      const title = node("h3", "", draft.event_description);
      card.append(title);
      const meta = node("div", "draft-meta");
      meta.append(node("span", "meta-chip", draft.market_description));
      meta.append(node("span", "meta-chip", draft.selection_description));
      meta.append(node("span", "meta-chip", "User odds: " + draft.odds_decimal));
      if (draft.manual_correction) meta.append(node("span", "meta-chip", "Manually corrected"));
      card.append(meta);
      if (draft.period_description) card.append(node("p", "subtext", "Period: " + draft.period_description));

      const actions = node("div", "draft-actions");
      const edit = node("button", "small-button", draft.editing ? "Editing…" : "Correct details");
      edit.type = "button";
      edit.disabled = !!draft.editing;
      edit.addEventListener("click", () => {
        draft.editing = true;
        renderDrafts();
      });
      actions.append(edit);
      const find = node("button", "small-button", draft.searching ? "Searching…" : "Find fixture and markets");
      find.type = "button";
      find.disabled = !!draft.searching || !!draft.editing;
      find.addEventListener("click", () => searchFixtures(index));
      actions.append(find);
      card.append(actions);

      if (draft.editing) {
        card.append(correctionEditor({
          event: draft.event_description,
          market: draft.market_description,
          selection: draft.selection_description,
          odds: draft.odds_decimal,
          period: draft.period_description
        }, async corrected => {
          const previousSlipCount = state.slip.length;
          state.slip = state.slip.filter(leg =>
            leg.draft_id ? leg.draft_id !== draft.draft_id : leg.draft_index !== index
          );
          const removedSlipCount = previousSlipCount - state.slip.length;
          draft.event_description = corrected.event;
          draft.market_description = corrected.market;
          draft.selection_description = corrected.selection;
          draft.odds_decimal = corrected.odds;
          draft.period_description = corrected.period;
          draft.manual_correction = true;
          clearPortability();
          draft.status = "user_corrected_pending_research";
          draft.editing = false;
          draft.searching = false;
          // A corrected event/market must be searched again; do not keep stale candidates.
          delete draft.searchResult;
          delete draft.searchError;
          renderDrafts();
          renderSlip();
          const message = removedSlipCount
            ? "Draft corrected and " + removedSlipCount + " previously added slip leg(s) removed. Search again and review the revised selection."
            : "Draft corrected. Search again to match the revised event and market evidence.";
          await persistCorrectionNotice(message);
        }, () => {
          draft.editing = false;
          renderDrafts();
        }));
      }

      if (draft.searchResult) {
        const candidates = node("div", "candidate-list");
        if (!draft.searchResult.candidates?.length) {
          candidates.append(node("p", "subtext", "No matching event with stored market snapshots was found. This search does not invent missing fixtures."));
        } else {
          draft.searchResult.candidates.forEach(candidate => candidates.append(renderCandidate(candidate, index)));
        }
        card.append(candidates);
      }
      draftsList.append(card);
    });
    (state.unresolved || []).forEach((line, index) => {
      const card = node("article", "draft-card");
      card.append(node("h3", "", "Needs correction · line " + line.source_line_number));
      card.append(node("p", "subtext", line.raw_text));
      card.append(node("p", "subtext", line.reason));
      if (line.editing) {
        const columns = String(line.raw_text || "").split("|").map(part => part.trim());
        const explicitColumns = columns.length === 4 || columns.length === 5;
        card.append(correctionEditor({
          event: explicitColumns ? columns[0] : "",
          market: explicitColumns ? columns[1] : "",
          selection: explicitColumns ? columns[2] : "",
          odds: explicitColumns ? columns[3] : "",
          period: explicitColumns ? (columns[4] || "") : ""
        }, async corrected => {
          const manualDraft = {
            draft_id: "manual-" + line.source_line_number + "-" + Date.now(),
            source_line_number: line.source_line_number,
            raw_text: line.raw_text,
            event_description: corrected.event,
            market_description: corrected.market,
            selection_description: corrected.selection,
            odds_decimal: corrected.odds,
            period_description: corrected.period,
            status: "user_corrected_pending_research",
            unresolved_fields: [],
            canonical_event_id: null,
            canonical_market_id: null,
            selection_key: null,
            manual_correction: true
          };
          clearPortability();
          state.drafts.push(manualDraft);
          state.drafts.sort((a, b) => (a.source_line_number || 0) - (b.source_line_number || 0));
          state.slip.forEach(leg => {
            const draftIndex = state.drafts.findIndex(item => item.draft_id === leg.draft_id);
            if (draftIndex >= 0) leg.draft_index = draftIndex;
          });
          state.unresolved.splice(index, 1);
          renderDrafts();
          renderSlip();
          await persistCorrectionNotice("Unresolved line structured by you. It is still unverified; search for the exact fixture and markets.");
        }, () => {
          line.editing = false;
          renderDrafts();
        }));
      } else {
        const correct = node("button", "small-button", "Structure this line");
        correct.type = "button";
        correct.addEventListener("click", () => {
          line.editing = true;
          renderDrafts();
        });
        card.append(correct);
      }
      draftsList.append(card);
    });
  }

  async function searchFixtures(index) {
    const draft = state.drafts[index];
    if (!draft || draft.searching) return;
    draft.searching = true;
    renderDrafts();
    try {
      draft.searchResult = await requestJSON("/api/v1/bet-slips/fixtures/search", {
        event_description: draft.event_description,
        sport: $("sport").value || null,
        limit: 8,
        minimum_score: 0.35,
        max_snapshot_age_seconds: 900
      });
    } catch (error) {
      draft.searchError = error.message;
    } finally {
      draft.searching = false;
      renderDrafts();
      await persistReviewProgress();
      if (draft.searchError) setNotice(draft.searchError, "error");
    }
  }

  function renderCandidate(candidate, draftIndex) {
    const card = node("article", "candidate-card");
    const top = node("div", "candidate-top");
    const event = candidate.event || {};
    const name = node("h4", "", event.name || (event.home || "Unknown") + " vs " + (event.away || "Unknown"));
    top.append(name);
    top.append(node("span", "score", Math.round((candidate.match_score || 0) * 100) + "% match"));
    card.append(top);
    const evidence = candidate.market_evidence || {};
    card.append(node("p", "subtext", [event.competition, event.start_time, event.provider, "Snapshot: " + (evidence.freshness || "unknown")].filter(Boolean).join(" · ")));
    const markets = node("div", "market-list");
    (evidence.markets || []).forEach(market => {
      const marketCard = node("div", "market-card");
      const marketTitle = node("div", "market-title");
      const marketLabel = [market.name, market.period, market.line !== null && market.line !== undefined ? "line " + market.line : null].filter(Boolean).join(" · ");
      marketTitle.append(node("h5", "", marketLabel || "Unlabelled market"));
      marketTitle.append(node("span", "subtext", market.source_book_name || market.source_book_id || "Unknown bookmaker"));
      marketCard.append(marketTitle);
      const selectionRows = node("div", "selection-list");
      (market.selections || []).forEach(selection => {
        const row = node("div", "selection-row");
        const detail = node("div");
        detail.append(node("strong", "", selection.name || "Unnamed selection"));
        detail.append(node("small", "", "Native selection ID: " + (selection.source_selection_id || "unavailable")));
        row.append(detail);
        const actionArea = node("div");
        actionArea.append(node("span", "odds", selection.odds_decimal ?? "—"));
        const add = node("button", "small-button", "Review + add");
        add.type = "button";
        const validIds = event.provider && event.source_event_id && market.source_market_id && market.source_book_id && selection.source_selection_id;
        add.disabled = !validIds;
        add.title = validIds ? "Recheck the latest stored snapshot before adding" : "Provider-native event, market, bookmaker and selection IDs are required";
        add.addEventListener("click", () => addSelection(candidate, market, selection, draftIndex));
        actionArea.append(add);
        row.append(actionArea);
        selectionRows.append(row);
      });
      marketCard.append(selectionRows);
      markets.append(marketCard);
    });
    if (!markets.childElementCount) markets.append(node("p", "subtext", "No market observations were stored for this candidate."));
    card.append(markets);
    return card;
  }

  async function addSelection(candidate, market, selection, draftIndex) {
    const event = candidate.event;
    const identity = [event.provider, event.source_event_id, market.source_book_id, market.source_market_id, selection.source_selection_id].join("|");
    if (state.slip.some(leg => leg.identity === identity)) {
      setNotice("That exact selection is already in the slip.", "error");
      return;
    }
    setNotice("Rechecking the latest stored market snapshot…");
    try {
      const preview = await requestJSON("/api/v1/bet-slips/fixtures/review-selection", {
        provider_id: event.provider,
        source_event_id: event.source_event_id,
        source_market_id: market.source_market_id,
        source_selection_id: selection.source_selection_id,
        source_book_id: market.source_book_id,
        max_snapshot_age_seconds: 900
      });
      if (preview.status !== "selection_review_ready") {
        setNotice("This selection cannot be added: " + (preview.status || "review blocked") + ". Refresh the provider data or choose another market.", "error");
        return;
      }
      clearPortability();
      state.slip.push({
        identity,
        draft_id: state.drafts[draftIndex]?.draft_id || null,
        provider_id: event.provider,
        source_event_id: event.source_event_id,
        source_book_id: market.source_book_id,
        source_market_id: market.source_market_id,
        source_selection_id: selection.source_selection_id,
        event_name: event.name,
        market_name: market.name,
        selection_name: selection.name,
        odds_decimal: preview.selection.odds_decimal,
        bookmaker_name: preview.selection.source_book_name,
        captured_at: preview.selection.snapshot_captured_at,
        user_confirmed: false,
        draft_index: draftIndex
      });
      renderSlip();
      await persistReviewProgress();
      setNotice("Selection added after a latest-snapshot recheck. Confirm it below when the event, market, bookmaker and price are correct.", "success");
    } catch (error) {
      setNotice(error.message || "Could not review this selection.", "error");
    }
  }

  function renderSlip() {
    slipList.replaceChildren();
    $("slip-empty").hidden = state.slip.length > 0;
    $("slip-count").textContent = state.slip.length + (state.slip.length === 1 ? " selection" : " selections");
    state.slip.forEach((leg, index) => {
      const card = node("article", "slip-leg");
      const main = node("div", "slip-leg-main");
      main.append(node("h3", "", leg.event_name || (leg.provider_id + " · " + leg.source_event_id)));
      main.append(node("p", "", [leg.bookmaker_name || leg.source_book_id, leg.market_name, leg.selection_name, "Odds " + (leg.odds_decimal ?? "unknown")].join(" · ")));
      main.append(node("p", "subtext", "Observed: " + (leg.captured_at || "timestamp unavailable") + " · " + leg.provider_id));
      card.append(main);
      const controls = node("div", "slip-leg-controls");
      const label = node("label", "confirm-check");
      const checkbox = node("input");
      checkbox.type = "checkbox";
      checkbox.checked = leg.user_confirmed;
      checkbox.addEventListener("change", () => {
        leg.user_confirmed = checkbox.checked;
        clearPortability();
        $("confirm-button").disabled = state.slip.length === 0 || !state.slip.every(item => item.user_confirmed);
        persistReviewProgress();
      });
      label.append(checkbox, document.createTextNode("I confirm"));
      controls.append(label);
      const remove = node("button", "remove-button", "Remove");
      remove.type = "button";
      remove.addEventListener("click", () => {
        state.slip.splice(index, 1);
        clearPortability();
        renderSlip();
        persistReviewProgress();
      });
      controls.append(remove);
      card.append(controls);
      slipList.append(card);
    });
    $("confirm-button").disabled = state.busy || state.slip.length === 0 || !state.slip.every(leg => leg.user_confirmed);
  }

  async function confirmSlip() {
    if (state.busy || !state.slip.length || !state.slip.every(leg => leg.user_confirmed)) return;
    clearPortability();
    setBusy(true);
    setNotice("Rechecking every leg and verified mapping before resolving the complete slip…");
    resolutionResult.hidden = true;
    try {
      const result = await requestJSON("/api/v1/bet-slips/fixtures/confirm-selections", {
        max_snapshot_age_seconds: 900,
        selections: state.slip.map(leg => ({
          provider_id: leg.provider_id,
          source_event_id: leg.source_event_id,
          source_book_id: leg.source_book_id,
          source_market_id: leg.source_market_id,
          source_selection_id: leg.source_selection_id,
          user_confirmed: leg.user_confirmed
        }))
      });
      resolutionResult.hidden = false;
      resolutionResult.replaceChildren();
      resolutionResult.append(node("h3", "", "Slip resolution: " + result.status));
      resolutionResult.append(node("p", "", result.next_step || "Review the returned status."));
      const pre = node("pre");
      pre.textContent = JSON.stringify(result, null, 2);
      resolutionResult.append(pre);
      if (result.status === "ready_for_destination_offer_check" && Array.isArray(result.canonical_legs)) {
        state.canonicalLegs = result.canonical_legs;
        setNotice("All legs resolved through verified mappings. Choose the original and destination bookmakers to compare verified stored offers.", "success");
        await preparePortabilityReview();
      } else {
        clearPortability();
        setNotice("The complete slip is not ready. Review the blocked leg or mapping result below; partial canonical slips are not returned.", "error");
      }
    } catch (error) {
      setNotice(error.message || "Could not confirm the complete slip.", "error");
    } finally {
      setBusy(false);
      renderSlip();
    }
  }


  function clearPortability() {
    state.canonicalLegs = null;
    state.portabilityResult = null;
    const section = $("portability-section");
    if (section) section.hidden = true;
    const results = $("portability-result");
    if (results) results.replaceChildren();
    const stake = $("portability-stake");
    if (stake) stake.value = "";
    const status = $("portability-status");
    if (status) {
      status.textContent = "";
      status.className = "portability-status";
    }
    updatePortabilityButton();
  }

  function onPortabilityOperatorChange() {
    if (state.portabilityResult) {
      state.portabilityResult = null;
      $("portability-result").replaceChildren();
      setPortabilityStatus("Bookmaker choice changed. Run the comparison again to refresh destination offers.");
    }
    updatePortabilityButton();
  }

  function setPortabilityStatus(message, kind = "") {
    const status = $("portability-status");
    status.textContent = message || "";
    status.className = "portability-status" + (kind ? " " + kind : "");
  }

  function normaliseBookmakerName(value) {
    return String(value || "").toLocaleLowerCase().replace(/[^a-z0-9]+/g, "");
  }

  function updatePortabilityButton() {
    const button = $("portability-check-button");
    if (!button) return;
    const source = $("portability-source-bookmaker")?.value || "";
    const destination = $("portability-destination-bookmaker")?.value || "";
    button.disabled = !Array.isArray(state.canonicalLegs) ||
      state.canonicalLegs.length === 0 ||
      !source || !destination || source === destination || !!state.portabilityBusy;
  }

  function populateBookmakerSelect(select, profiles, placeholder) {
    select.replaceChildren();
    const first = node("option", "", placeholder);
    first.value = "";
    select.append(first);
    profiles.forEach(profile => {
      const option = node("option", "", profile.display_name + " · " + (profile.integration_status || "unknown") + " / " + (profile.verification_status || "unverified"));
      option.value = profile.operator_id;
      select.append(option);
    });
  }

  async function loadBookmakerOptions() {
    const response = await fetch("/api/v1/bookmakers", {
      method: "GET",
      credentials: "same-origin",
      headers: authHeaders()
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail || body);
      throw new Error(detail || ("Bookmaker directory request failed (" + response.status + ")"));
    }
    state.bookmakers = Array.isArray(body.bookmakers) ? body.bookmakers : [];
    const sourceSelect = $("portability-source-bookmaker");
    const destinationSelect = $("portability-destination-bookmaker");
    populateBookmakerSelect(sourceSelect, state.bookmakers, "Choose the original bookmaker");
    populateBookmakerSelect(destinationSelect, state.bookmakers, "Choose a destination bookmaker");

    const observedNames = [...new Set(state.slip.map(leg => normaliseBookmakerName(leg.bookmaker_name)).filter(Boolean))];
    if (observedNames.length === 1) {
      const matching = state.bookmakers.filter(profile => {
        const names = [profile.display_name, ...(profile.aliases || [])].map(normaliseBookmakerName);
        return names.includes(observedNames[0]);
      });
      if (matching.length === 1) sourceSelect.value = matching[0].operator_id;
    }
    updatePortabilityButton();
    return state.bookmakers;
  }

  async function preparePortabilityReview() {
    const section = $("portability-section");
    state.portabilityResult = null;
    section.hidden = false;
    $("portability-result").replaceChildren();
    setPortabilityStatus("Load the bookmaker directory, then choose the original and destination operators.");
    try {
      const profiles = await loadBookmakerOptions();
      if (!profiles.length) {
        setPortabilityStatus("The bookmaker directory has no entries yet. Add reviewed operators before comparing offers.", "error");
      } else {
        setPortabilityStatus(
          "Directory loaded. Destination matches still require verified identity links, verified mappings and comparable settlement rules."
        );
      }
    } catch (error) {
      setPortabilityStatus(error.message || "Could not load the bookmaker directory.", "error");
    }
  }

  function humaniseStatus(value) {
    return String(value || "unknown").replace(/_/g, " ");
  }

  function renderPortabilityResult(result) {
    const container = $("portability-result");
    container.replaceChildren();

    const summary = node("div", "portability-summary");
    summary.append(node("h3", "", "Destination offer review · " + humaniseStatus(result.status)));
    summary.append(node("p", "", result.mapped_leg_count + " of " + result.source_leg_count +
      " leg(s) mapped · " + (result.unmapped_or_blocked_leg_count || 0) + " unavailable or requiring review."));
    if (result.destination_combined_decimal_odds !== null && result.destination_combined_decimal_odds !== undefined) {
      summary.append(node("p", "", "Combined destination odds (stored observation): " +
        Number(result.destination_combined_decimal_odds).toFixed(3)));
    }
    if (result.potential_return !== null && result.potential_return !== undefined) {
      summary.append(node("p", "", "Illustrative potential return on the entered stake: " +
        Number(result.potential_return).toFixed(2) + ". This is not an accepted bookmaker quote."));
    }
    if (result.stored_observation_counts) {
      const counts = result.stored_observation_counts;
      summary.append(node("p", "", "Stored observations considered: " +
        (counts.snapshots_considered ?? 0) + " snapshots; " +
        (counts.offers_built ?? 0) + " verified destination offer(s)."));
    }
    summary.append(node("p", "", result.verification_note ||
      "Only stored observations that pass the backend verification rules are included."));
    summary.append(node("p", "", "No booking code is generated and no bet is placed."));
    container.append(summary);

    (result.legs || []).forEach((leg, index) => {
      const card = node("article", "portability-leg");
      const source = leg.source_leg || {};
      const slipLeg = state.slip[index] || {};
      card.append(node("h4", "", "Leg " + (leg.leg_number || index + 1) + " · " + humaniseStatus(leg.status)));
      card.append(node("p", "", [slipLeg.event_name, slipLeg.market_name, slipLeg.selection_name].filter(Boolean).join(" · ") ||
        [source.canonical_event_id, source.canonical_market_id, source.selection_key].filter(Boolean).join(" · ")));
      const offer = leg.destination_offer;
      if (offer) {
        card.append(node("p", "", "Destination market ID: " + (offer.destination_market_id || "unavailable")));
        card.append(node("p", "", "Destination selection ID: " + (offer.destination_selection_id || "unavailable")));
        card.append(node("p", "", "Observed decimal price: " +
          (offer.odds_decimal !== null && offer.odds_decimal !== undefined ? offer.odds_decimal : "unavailable")));
        card.append(node("p", "", "Snapshot captured: " + (offer.captured_at || "timestamp unavailable")));
        if (offer.verification) {
          const badges = node("div", "portability-verification");
          Object.entries(offer.verification).forEach(([key, value]) => {
            badges.append(node("span", "meta-chip", humaniseStatus(key) + ": " + humaniseStatus(value)));
          });
          card.append(badges);
        }
        if (offer.evidence?.settlement_comparison?.reason) {
          card.append(node("p", "subtext", "Settlement review: " + humaniseStatus(offer.evidence.settlement_comparison.reason)));
        }
      } else {
        card.append(node("p", "", "No exact verified destination event, market and selection offer was found in the stored observations."));
      }
      if (Array.isArray(leg.blockers) && leg.blockers.length) {
        const blockers = node("ul", "portability-blockers");
        leg.blockers.forEach(blocker => blockers.append(node("li", "", humaniseStatus(blocker))));
        card.append(blockers);
      }
      container.append(card);
    });
  }

  async function checkDestinationOffers() {
    if (!Array.isArray(state.canonicalLegs) || !state.canonicalLegs.length) {
      setPortabilityStatus("Confirm the complete source slip first.", "error");
      return;
    }
    const sourceBookmaker = $("portability-source-bookmaker").value;
    const destinationBookmaker = $("portability-destination-bookmaker").value;
    if (!sourceBookmaker || !destinationBookmaker) {
      setPortabilityStatus("Choose both the original and destination bookmakers.", "error");
      return;
    }
    if (sourceBookmaker === destinationBookmaker) {
      setPortabilityStatus("Choose a different destination bookmaker.", "error");
      return;
    }

    const stakeText = $("portability-stake").value.trim();
    let stake;
    if (stakeText) {
      stake = Number(stakeText);
      if (!Number.isFinite(stake) || stake <= 0) {
        setPortabilityStatus("Enter a positive stake or leave the field blank.", "error");
        return;
      }
    }

    const button = $("portability-check-button");
    state.portabilityBusy = true;
    $("portability-source-bookmaker").disabled = true;
    $("portability-destination-bookmaker").disabled = true;
    $("portability-stake").disabled = true;
    updatePortabilityButton();
    button.textContent = "Checking stored offers…";
    setPortabilityStatus("Searching verified destination observations and checking settlement comparability.");
    try {
      const payload = {
        source_bookmaker_id: sourceBookmaker,
        destination_bookmaker_id: destinationBookmaker,
        source_legs: state.canonicalLegs,
        max_age_seconds: 900,
        snapshot_limit: 5000
      };
      if (stake !== undefined) payload.stake = stake;
      const result = await requestJSON("/api/v1/bet-slips/portability-check-stored", payload);
      state.portabilityResult = result;
      renderPortabilityResult(result);
      if (result.status === "mapped_pending_booking") {
        setPortabilityStatus("Every leg has a verified stored destination match. Recheck the bookmaker directly before acting; no booking code is available.", "success");
      } else {
        setPortabilityStatus("Review completed. " + humaniseStatus(result.status) +
          " · " + (result.mapped_leg_count || 0) + " mapped leg(s). Check each blocker below.", "error");
      }
    } catch (error) {
      setPortabilityStatus(error.message || "The destination-offer check failed.", "error");
    } finally {
      state.portabilityBusy = false;
      $("portability-source-bookmaker").disabled = false;
      $("portability-destination-bookmaker").disabled = false;
      $("portability-stake").disabled = false;
      button.textContent = "Check destination offers";
      updatePortabilityButton();
    }
  }

  async function requestHistory(method, path) {
    const response = await fetch(path, {
      method,
      credentials: "same-origin",
      headers: authHeaders()
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      if (response.status === 401) {
        signedInUser = null;
        setAuthGate(!!authConfig.authentication_required);
      }
      const detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail || body);
      throw new Error(detail || ("History request failed (" + response.status + ")"));
    }
    return body;
  }

  async function persistReviewProgress() {
    if (!signedInUser || !state.submission?.submission_id) return false;
    const submissionId = state.submission.submission_id;
    const payload = {
      workflow_mode: state.submission.workflow_mode,
      draft_count: state.drafts.length,
      drafts: state.drafts.map(draft => ({ ...draft, searching: false })),
      unresolved_lines: state.unresolved || [],
      slip: state.slip,
    };
    reviewSaveQueue = reviewSaveQueue.catch(() => {}).then(() =>
      requestJSON(
        "/api/v1/bet-slips/submissions/history/" + encodeURIComponent(submissionId) + "/review-state",
        payload
      )
    );
    try {
      await reviewSaveQueue;
      return true;
    } catch (error) {
      setNotice("Your latest review changes could not be saved: " + (error.message || "storage error"), "error");
      return false;
    }
  }

  function renderSubmissionHistory(submissions) {
    const list = $("history-list");
    list.replaceChildren();
    $("history-empty").hidden = submissions.length > 0;
    $("delete-all-history-button").hidden = submissions.length === 0;
    submissions.forEach(item => {
      const card = node("article", "history-card");
      const title = item.workflow_mode === "ai_predictions"
        ? "AI prediction intake"
        : item.workflow_mode === "improve_selections"
          ? "Selection improvement intake"
          : "My selections";
      card.append(node("h3", "", title));
      card.append(node("p", "subtext",
        item.source_type.toUpperCase() + " source · " + item.selection_count +
        " parsed selection(s) · " + new Date(item.created_at).toLocaleString()
      ));
      card.append(node("p", "subtext", "Expires " + new Date(item.expires_at).toLocaleString()));
      const actions = node("div", "history-actions");
      const resume = node("button", "small-button", "Resume review");
      resume.type = "button";
      resume.addEventListener("click", () => resumeSubmission(item.submission_id));
      const view = node("button", "small-button", "View details");
      view.type = "button";
      view.addEventListener("click", () => viewSubmission(item.submission_id));
      const remove = node("button", "remove-button", "Delete");
      remove.type = "button";
      remove.addEventListener("click", () => deleteSubmission(item.submission_id));
      actions.append(resume, view, remove);
      card.append(actions);
      list.append(card);
    });
  }

  async function refreshSubmissionHistory() {
    if (!signedInUser) {
      $("submission-history-section").hidden = true;
      return;
    }
    try {
      const body = await requestHistory("GET", "/api/v1/bet-slips/submissions/history?limit=30");
      $("history-retention-note").textContent =
        "Records expire after " + body.retention_days +
        " days. Up to " + body.max_saved_per_account +
        " submissions are kept per account. Original image files are never stored.";
      renderSubmissionHistory(body.submissions || []);
    } catch (error) {
      $("history-retention-note").textContent = error.message || "Could not load saved submissions.";
      renderSubmissionHistory([]);
    }
  }

  async function resumeSubmission(submissionId) {
    try {
      const body = await requestHistory(
        "GET",
        "/api/v1/bet-slips/submissions/history/" + encodeURIComponent(submissionId)
      );
      const record = body.submission;
      clearPortability();
      const payload = record.payload || {};
      const source = payload.source_evidence || {};
      const saved = record.review_state || {};
      const mode = record.workflow_mode;

      state.submission = {
        submission_id: record.submission_id,
        workflow_mode: mode,
        source_evidence: source
      };
      state.drafts = Array.isArray(saved.drafts)
        ? saved.drafts.map(draft => ({ ...draft, searching: false }))
        : [];
      state.unresolved = Array.isArray(saved.unresolved_lines) ? saved.unresolved_lines : [];
      // Saved confirmations are historical. Require the user to confirm every leg again.
      state.slip = Array.isArray(saved.slip)
        ? saved.slip.map(leg => ({
            ...leg,
            draft_id: leg.draft_id || state.drafts[leg.draft_index]?.draft_id || null,
            user_confirmed: false
          }))
        : [];
      $("source-text").value = source.extracted_text || "";
      const modeInput = document.querySelector('input[name="mode"][value="' + mode + '"]');
      if (modeInput) modeInput.checked = true;

      if (mode !== "ai_predictions" && state.drafts.length === 0 && source.extracted_text) {
        const parsed = await requestJSON("/api/v1/bet-slips/submissions/selection-drafts", {
          extracted_text: source.extracted_text,
          submission_id: record.submission_id,
          mode
        });
        state.drafts = parsed.drafts || [];
        state.unresolved = parsed.unresolved_lines || [];
      }

      renderDrafts();
      if (mode === "ai_predictions") {
        $("drafts-empty").hidden = true;
        const card = node("article", "draft-card");
        card.append(node("h3", "", "AI prediction intake"));
        card.append(node("p", "subtext", "This saved record contains source material only. Evidence-backed AI predictions are not deployed yet."));
        draftsList.append(card);
      }
      renderSlip();
      resolutionResult.hidden = true;
      $("history-detail").hidden = true;
      const savedProgress = await persistReviewProgress();
      setNotice(
        savedProgress
          ? "Saved review restored. Please recheck the latest fixture data and confirm every slip leg again before continuing."
          : "Saved review restored in this session, but the latest review state could not be saved. Check your connection before continuing.",
        savedProgress ? "success" : "error"
      );
    } catch (error) {
      setNotice(error.message || "Could not resume this saved review.", "error");
    }
  }

  async function viewSubmission(submissionId) {
    const panel = $("history-detail");
    panel.replaceChildren();
    panel.hidden = false;
    panel.append(node("h3", "", "Saved submission"));
    try {
      const body = await requestHistory(
        "GET",
        "/api/v1/bet-slips/submissions/history/" + encodeURIComponent(submissionId)
      );
      const record = body.submission;
      const payload = record.payload || {};
      const source = payload.source_evidence || {};
      panel.append(node("p", "subtext",
        record.workflow_mode + " · " + record.source_type + " · submitted " +
        new Date(record.created_at).toLocaleString()
      ));
      panel.append(node("h3", "", "Extracted text"));
      const extracted = node("pre", "history-extracted-text", source.extracted_text || "No text was extracted.");
      panel.append(extracted);
      panel.append(node("h3", "", "Saved review state"));
      const review = node("pre", "history-extracted-text",
        JSON.stringify(record.review_state || {}, null, 2)
      );
      panel.append(review);
      panel.append(node("p", "subtext", "Source fingerprint: " + (source.sha256 || "unavailable")));
      const close = node("button", "small-button", "Close details");
      close.type = "button";
      close.addEventListener("click", () => { panel.hidden = true; panel.replaceChildren(); });
      panel.append(close);
    } catch (error) {
      panel.append(node("p", "subtext", error.message || "Could not load this submission."));
    }
  }

  async function deleteSubmission(submissionId) {
    if (!window.confirm("Delete this saved submission permanently?")) return;
    try {
      await requestHistory(
        "DELETE",
        "/api/v1/bet-slips/submissions/history/" + encodeURIComponent(submissionId)
      );
      $("history-detail").hidden = true;
      await refreshSubmissionHistory();
      setNotice("Saved submission deleted.", "success");
    } catch (error) {
      setNotice(error.message || "Could not delete this submission.", "error");
    }
  }

  async function deleteAllSubmissions() {
    if (!window.confirm("Permanently delete all saved submissions in this account?")) return;
    try {
      const body = await requestHistory("DELETE", "/api/v1/bet-slips/submissions/history");
      $("history-detail").hidden = true;
      await refreshSubmissionHistory();
      setNotice(body.deleted_count + " saved submission(s) deleted.", "success");
    } catch (error) {
      setNotice(error.message || "Could not delete saved submissions.", "error");
    }
  }

  async function getJSON(path) {
    const response = await fetch(path, {
      method: "GET",
      credentials: "same-origin",
      headers: authHeaders()
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail || body);
      throw new Error(detail || ("Request failed (" + response.status + ")"));
    }
    return body;
  }

  const INTEGRATION_STATUS_LABELS = {
    not_configured: "Not configured",
    key_configured_not_verified: "Key configured · access not verified",
    last_scan_partial: "Latest scan incomplete",
    scan_recorded_no_success: "Scan recorded · no successful collection",
    scan_recorded_entitlement_and_rights_unverified: "Successful scan recorded · entitlement and data rights still need review"
  };

  function integrationCard(integration) {
    const card = node("article", "provider-connection-card");
    const top = node("div", "provider-card-top");
    const info = node("div", "");
    info.append(node("h3", "", integration.display_name || integration.provider_id));
    info.append(node("p", "subtext",
      (integration.region === "ng" ? "Nigeria · NG" : "Region: " + (integration.region || "not established")) +
      " · Package: " + (integration.package || "unknown")
    ));
    const status = node(
      "span",
      "connection-state " + (integration.successful_scan_recorded ? "connection-state-observed" : "connection-state-pending"),
      INTEGRATION_STATUS_LABELS[integration.status] || "Status not established"
    );
    top.append(info, status);
    card.append(top);

    const scan = integration.last_scan;
    const detail = node("div", "provider-card-detail");
    if (!integration.credential_configured) {
      detail.append(node("p", "", "No server-side API key is configured."));
    } else {
      detail.append(node("p", "", "A server-side API key is present. The app has not exposed or tested the key."));
    }
    if (integration.local_scan_health?.health_status) {
      detail.append(node("p", "", "Recorded scan health: " +
        integration.local_scan_health.health_status.replaceAll("_", " ") +
        " · based on local scan history, not a live provider probe"
      ));
    }
    if (scan) {
      detail.append(node("p", "", "Last local scan: " +
        (scan.completed_at ? formatSessionDate(scan.completed_at) : "not completed") +
        " · " + (scan.status || "unknown")
      ));
      detail.append(node("p", "", "Discovered: " +
        (scan.books_discovered || 0) + " bookmakers · " +
        (scan.sports_discovered || 0) + " sports · " +
        (scan.events_scanned || 0) + "/" + (scan.events_discovered || 0) +
        " events scanned · " + (scan.markets_received || 0) + " markets"
      ));
      if (scan.failure_count || scan.coverage_warning_count) {
        detail.append(node("p", "provider-warning",
          (scan.failure_count || 0) + " failure(s) · " +
          (scan.coverage_warning_count || 0) + " coverage warning(s)"
        ));
      }
    } else {
      detail.append(node("p", "", "No provider scan is recorded in this Football Intel database yet."));
    }
    detail.append(node("p", "subtext", integration.next_step || ""));
    card.append(detail);

    const rights = node("p", "provider-rights-note",
      "Provider entitlement: " + (integration.provider_entitlement || "not verified") +
      " · Commercial data rights: " + (integration.commercial_data_rights || "not verified") +
      " · Full market coverage: " + (integration.complete_market_coverage || "not established")
    );
    card.append(rights);
    return card;
  }

  function renderProviderConnections() {
    const grid = $("provider-connection-grid");
    grid.replaceChildren();
    if (!state.integrations.length) {
      grid.append(node("p", "helper", "No provider connection records were returned."));
      return;
    }
    state.integrations.forEach(item => grid.append(integrationCard(item)));
  }

  const DIRECTORY_STATUS_LABELS = {
    not_connected: "Not connected",
    access_review: "Access review",
    authorised: "Authorised",
    connected: "Connected · ingestion not necessarily verified",
    ingestion_verified: "Ingestion verified",
    temporarily_unavailable: "Temporarily unavailable",
    disabled: "Disabled"
  };

  function renderBookmakerDirectory() {
    const list = $("bookmaker-directory-list");
    const query = $("bookmaker-directory-search").value.trim().toLocaleLowerCase();
    list.replaceChildren();
    const items = state.bookmakerDirectory.filter(item => {
      const searchable = [
        item.display_name, item.operator_id, ...(item.aliases || []),
        ...(item.supported_regions || [])
      ].join(" ").toLocaleLowerCase();
      return !query || searchable.includes(query);
    });
    if (!items.length) {
      list.append(node("p", "helper", "No bookmaker entries match this search."));
      return;
    }
    items.forEach(item => {
      const card = node("article", "bookmaker-directory-card");
      const name = node("div", "bookmaker-directory-name");
      name.append(node("strong", "", item.display_name || item.operator_id));
      name.append(node("small", "", item.operator_id));
      const badges = node("div", "bookmaker-directory-badges");
      badges.append(node("span", "directory-chip", DIRECTORY_STATUS_LABELS[item.integration_status] || "Status unknown"));
      badges.append(node("span", "directory-chip", "Evidence: " + (item.verification_status || "not verified").replaceAll("_", " ")));
      const regions = Array.isArray(item.supported_regions) && item.supported_regions.length
        ? item.supported_regions.join(", ")
        : "Regional availability not established";
      const meta = node("p", "subtext", regions +
        " · Terms: " + (item.terms_review_status || "not reviewed").replaceAll("_", " ")
      );
      card.append(name, badges, meta);
      list.append(card);
    });
    $("bookmaker-directory-summary").textContent =
      items.length + " of " + state.bookmakerDirectory.length +
      " directory entries shown. Directory presence does not prove a live integration or licence.";
  }

  async function loadConnections() {
    const status = $("connections-status");
    const button = $("refresh-connections-button");
    if (!status || !button) return;
    button.disabled = true;
    status.textContent = "Reading local configuration and stored scan history…";
    try {
      const [integrations, directory] = await Promise.all([
        getJSON("/api/v1/integrations/status"),
        getJSON("/api/v1/bookmakers")
      ]);
      state.integrations = Array.isArray(integrations.integrations) ? integrations.integrations : [];
      state.bookmakerDirectory = Array.isArray(directory.bookmakers) ? directory.bookmakers : [];
      renderProviderConnections();
      renderBookmakerDirectory();
      status.textContent =
        state.integrations.filter(item => item.credential_configured).length +
        " provider key(s) configured · " +
        state.integrations.filter(item => item.successful_scan_recorded).length +
        " provider(s) with a successful scan recorded · " +
        state.bookmakerDirectory.length + " bookmaker candidates. No external provider checks were made.";
    } catch (error) {
      status.textContent = error.message || "Could not read provider connection status.";
      $("provider-connection-grid").replaceChildren(
        node("p", "helper", "Provider status is temporarily unavailable.")
      );
      $("bookmaker-directory-list").replaceChildren();
    } finally {
      button.disabled = false;
    }
  }

  function formatSessionDate(value) {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? "Unknown" : date.toLocaleString();
  }

  function renderActiveSessions() {
    const list = $("session-list");
    list.replaceChildren();
    if (!state.activeSessions.length) {
      list.append(node("p", "helper", "No active sessions were returned for this account."));
      return;
    }
    state.activeSessions.forEach(session => {
      const card = node("article", "session-card");
      const details = node("div", "session-details");
      const heading = node("div", "session-heading");
      heading.append(node("strong", "", session.is_current ? "This device" : "Other active session"));
      if (session.is_current) heading.append(node("span", "meta-chip", "Current session"));
      details.append(heading);
      details.append(node("p", "", "Signed in: " + formatSessionDate(session.created_at)));
      details.append(node("p", "", "Expires: " + formatSessionDate(session.expires_at)));
      card.append(details);
      if (!session.is_current) {
        const revoke = node("button", "remove-button", "Revoke session");
        revoke.type = "button";
        revoke.addEventListener("click", async () => {
          revoke.disabled = true;
          try {
            await requestJSON("/api/v1/auth/sessions/" + encodeURIComponent(session.session_id) + "/revoke", {});
            await loadActiveSessions();
            if (!$("security-activity-panel").hidden) await loadSecurityEvents();
            setNotice("The selected session has been revoked.", "success");
          } catch (error) {
            revoke.disabled = false;
            $("session-management-status").textContent = error.message || "Could not revoke that session.";
          }
        });
        card.append(revoke);
      }
      list.append(card);
    });
  }

  async function loadActiveSessions() {
    if (!signedInUser) return;
    $("session-management-status").textContent = "Loading active sessions…";
    try {
      const body = await getJSON("/api/v1/auth/sessions");
      state.activeSessions = Array.isArray(body.sessions) ? body.sessions : [];
      $("session-management-status").textContent =
        state.activeSessions.length + " active session(s). The current session cannot be revoked here; use Sign out to end it.";
      renderActiveSessions();
    } catch (error) {
      $("session-management-status").textContent = error.message || "Could not load active sessions.";
    }
  }


  const SECURITY_EVENT_LABELS = {
    account_registered: "Account created",
    login_succeeded: "Successful sign-in",
    login_failed: "Failed sign-in attempt",
    login_rate_limited: "Sign-in rate limit reached",
    session_created: "New session created",
    session_revoked: "Session revoked",
    signed_out: "Signed out",
    csrf_validation_failed: "Security check failed"
  };

  function renderSecurityEvents() {
    const list = $("security-activity-list");
    list.replaceChildren();
    if (!state.securityEvents.length) {
      list.append(node("p", "helper", "No recent account security events were found."));
      return;
    }
    state.securityEvents.forEach(event => {
      const card = node("article", "security-event-card");
      const details = node("div", "session-details");
      details.append(node("strong", "", SECURITY_EVENT_LABELS[event.event_type] || "Account security event"));
      details.append(node("p", "", formatSessionDate(event.occurred_at)));
      card.append(details);
      list.append(card);
    });
  }

  async function loadSecurityEvents() {
    if (!signedInUser) return;
    $("security-activity-status").textContent = "Loading recent security activity…";
    try {
      const body = await getJSON("/api/v1/auth/security-events?limit=50");
      state.securityEvents = Array.isArray(body.events) ? body.events : [];
      $("security-activity-status").textContent =
        state.securityEvents.length + " recent event(s). History is retained for up to " +
        (body.retention_days || 180) + " days.";
      renderSecurityEvents();
    } catch (error) {
      $("security-activity-status").textContent = error.message || "Could not load security activity.";
      $("security-activity-list").replaceChildren();
    }
  }

  async function refreshAccount() {
    try {
      const configResponse = await fetch("/api/v1/auth/config", { credentials: "same-origin" });
      authConfig = await configResponse.json();
      // Optional sign-in in development enables account-scoped tools such as
      // the AI Research Council without forcing authentication for the rest
      // of the local workspace.
      const response = await fetch("/api/v1/auth/me", { credentials: "same-origin" });
      if (response.ok) {
        const body = await response.json();
        signedInUser = body.user;
        setAuthGate(false);
        await refreshSubmissionHistory();
        await loadActiveSessions();
        await loadSecurityEvents();
      } else {
        signedInUser = null;
        setAuthGate(!!authConfig.authentication_required);
      }
      $("auth-register").hidden = !authConfig.registration_enabled;
      $("auth-display-name").parentElement.querySelector("label")?.toggleAttribute("hidden", !authConfig.registration_enabled);
      $("auth-display-name").hidden = !authConfig.registration_enabled;
      $("auth-hint").textContent = authConfig.registration_enabled
        ? "New passwords must contain at least 12 characters."
        : "Self-registration is disabled. Use an account provisioned by the service administrator.";
    } catch (_error) {
      // Local development remains usable without the optional account endpoint.
      signedInUser = null;
      setAuthGate(!!authConfig.authentication_required);
    }
  }

  async function submitAuth(action) {
    showAuthError("");
    const email = $("auth-email").value.trim();
    const password = $("auth-password").value;
    const displayName = $("auth-display-name").value.trim();
    try {
      const body = await requestJSON("/api/v1/auth/" + action, {
        email,
        password,
        display_name: displayName
      });
      signedInUser = body.user;
      setAuthGate(false);
      await refreshSubmissionHistory();
      await loadActiveSessions();
      await loadSecurityEvents();
      $("auth-password").value = "";
      setNotice(action === "register" ? "Account created. Your private workspace is ready." : "Signed in successfully.", "success");
    } catch (error) {
      showAuthError(error.message || "Authentication failed.");
    }
  }

  $("auth-form").addEventListener("submit", event => {
    event.preventDefault();
    submitAuth("login");
  });
  $("auth-register").addEventListener("click", () => submitAuth("register"));
  $("auth-manage-sessions").addEventListener("click", async () => {
    const panel = $("session-management-panel");
    panel.hidden = !panel.hidden;
    $("auth-manage-sessions").setAttribute("aria-expanded", String(!panel.hidden));
    if (!panel.hidden) await loadActiveSessions();
  });
  $("auth-security-activity").addEventListener("click", async () => {
    const panel = $("security-activity-panel");
    panel.hidden = !panel.hidden;
    $("auth-security-activity").setAttribute("aria-expanded", String(!panel.hidden));
    if (!panel.hidden) await loadSecurityEvents();
  });
  $("auth-logout").addEventListener("click", async () => {
    try {
      await requestJSON("/api/v1/auth/logout", {});
      signedInUser = null;
      setAuthGate(!!authConfig.authentication_required);
      setNotice("You have signed out.", "success");
    } catch (error) {
      setNotice(error.message || "Sign out failed.", "error");
    }
  });

  $("auth-manage-account-data").addEventListener("click", () => {
    const panel = $("account-data-panel");
    panel.hidden = !panel.hidden;
    $("auth-manage-account-data").setAttribute("aria-expanded", String(!panel.hidden));
    if (!panel.hidden) panel.scrollIntoView({ behavior: "smooth", block: "start" });
  });

  $("account-export-data").addEventListener("click", async () => {
    const button = $("account-export-data");
    const status = $("account-export-status");
    button.disabled = true;
    status.textContent = "Preparing your private data export…";
    try {
      const response = await fetch("/api/v1/auth/data-export", {
        method: "GET",
        credentials: "same-origin",
        headers: { "Accept": "application/json" }
      });
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        if (response.status === 401) {
          signedInUser = null;
          setAuthGate(!!authConfig.authentication_required);
        }
        throw new Error(typeof body.detail === "string" ? body.detail : "Account export failed (" + response.status + ").");
      }
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = "football-intel-account-export.json";
      document.body.append(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      status.textContent = "Your account export was prepared and downloaded. The export was not retained on the server.";
    } catch (error) {
      status.textContent = error.message || "Could not prepare the account export.";
    } finally {
      button.disabled = false;
    }
  });

  $("show-account-deletion").addEventListener("click", () => {
    const panel = $("account-deletion-panel");
    panel.hidden = !panel.hidden;
    $("show-account-deletion").setAttribute("aria-expanded", String(!panel.hidden));
    if (!panel.hidden) $("account-delete-password").focus();
  });

  $("account-delete-submit").addEventListener("click", async () => {
    const button = $("account-delete-submit");
    const password = $("account-delete-password").value;
    const confirmation = $("account-delete-confirmation").value.trim();
    const status = $("account-delete-status");
    if (!password) {
      status.textContent = "Re-enter your current password.";
      $("account-delete-password").focus();
      return;
    }
    if (confirmation !== "DELETE MY ACCOUNT") {
      status.textContent = "Type DELETE MY ACCOUNT exactly to confirm.";
      $("account-delete-confirmation").focus();
      return;
    }
    const approved = window.confirm(
      "Permanently delete this Football Intel account and its private records? This cannot be undone."
    );
    if (!approved) return;

    button.disabled = true;
    status.textContent = "Re-authenticating and deleting account-owned records…";
    try {
      const csrfMatch = document.cookie.match(/(?:^|; )fi_csrf=([^;]*)/);
      const csrf = csrfMatch ? decodeURIComponent(csrfMatch[1]) : "";
      const response = await fetch("/api/v1/auth/account", {
        method: "DELETE",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          ...(csrf ? { "X-CSRF-Token": csrf } : {})
        },
        body: JSON.stringify({ password, confirmation })
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(typeof body.detail === "string" ? body.detail : "Account deletion failed (" + response.status + ").");
      }
      $("account-delete-password").value = "";
      $("account-delete-confirmation").value = "";
      $("account-data-panel").hidden = true;
      signedInUser = null;
      setAuthGate(!!authConfig.authentication_required);
      setNotice("Your account and known private account-owned records have been permanently deleted.", "success");
    } catch (error) {
      status.textContent = error.message || "Account deletion failed.";
    } finally {
      button.disabled = false;
    }
  });

  $("refresh-connections-button").addEventListener("click", loadConnections);
  $("bookmaker-directory-search").addEventListener("input", renderBookmakerDirectory);
  $("intake-button").addEventListener("click", intake);
  $("confirm-button").addEventListener("click", confirmSlip);
  $("delete-all-history-button").addEventListener("click", deleteAllSubmissions);
  $("portability-check-button").addEventListener("click", checkDestinationOffers);
  $("portability-source-bookmaker").addEventListener("change", onPortabilityOperatorChange);
  $("portability-destination-bookmaker").addEventListener("change", onPortabilityOperatorChange);
  $("slip-image").addEventListener("change", () => {
    $("file-name").textContent = selectedFile()?.name || "No image selected";
  });
  document.querySelectorAll('input[name="mode"]').forEach(input => {
    input.addEventListener("change", () => {
      const mode = workflowMode();
      if (mode === "ai_predictions") {
        setNotice("AI prediction intake can capture source text, but visual fixture recognition and validated prediction models are not yet deployed.", "");
      } else if (mode === "improve_selections") {
        setNotice("Your original selections can be prepared for review. AI-generated alternatives and strength scoring are still under development.", "");
      } else {
        setNotice("", "");
      }
    });
  });
  renderDrafts();
  renderSlip();
  loadConnections();
  refreshAccount();
})();


// Installable app shell: cache only public static assets, never private API responses.
(() => {
  "use strict";
  if (!("serviceWorker" in navigator)) return;
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/static/sw.js", { scope: "/" }).catch(() => {
      // The online application remains fully usable when offline support is unavailable.
    });
  });
})();
