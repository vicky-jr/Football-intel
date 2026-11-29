(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const state = {
    signedIn: false,
    providers: [],
    busy: false,
    evidenceCount: 0,
    manualCount: 0,
    lastResult: null
  };

  function node(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined && text !== null) element.textContent = String(text);
    return element;
  }

  function csrfCookie() {
    const match = document.cookie.match(/(?:^|; )fi_csrf=([^;]*)/);
    return match ? decodeURIComponent(match[1]) : "";
  }

  function setStatus(message, kind = "") {
    const status = $("ai-review-status");
    status.textContent = message || "";
    status.className = "helper ai-review-status" + (kind ? " " + kind : "");
  }

  function showGate(message) {
    $("ai-research-auth-gate").hidden = false;
    $("ai-research-workbench").hidden = true;
    $("ai-research-auth-status").textContent = message;
  }

  function renderProviders() {
    const grid = $("ai-provider-grid");
    grid.replaceChildren();
    if (!state.providers.length) {
      grid.append(node("p", "helper", "No provider status records were returned."));
      return;
    }

    state.providers.forEach(provider => {
      const card = node("article", "ai-provider-card");
      const heading = node("div", "ai-provider-card-heading");
      const title = node("div", "");
      title.append(node("strong", "", provider.name || provider.provider_id));
      title.append(node("small", "", provider.kind === "local" ? "Local inference" : "Cloud model"));
      const status = node(
        "span",
        "ai-provider-chip " + (provider.status === "ready" && provider.enabled ? "is-ready" : "is-unavailable"),
        String(provider.status || "unknown").replaceAll("_", " ")
      );
      heading.append(title, status);
      card.append(heading);

      if (provider.model) {
        card.append(node("p", "ai-provider-model", "Model: " + provider.model));
      }
      card.append(node("p", "ai-provider-note", provider.note || "No provider notes supplied."));

      const selection = node("label", "ai-provider-select");
      const checkbox = node("input");
      checkbox.type = "checkbox";
      checkbox.name = "ai-research-provider";
      checkbox.value = provider.provider_id;
      checkbox.dataset.kind = provider.kind || "cloud";
      checkbox.disabled = !provider.enabled;
      checkbox.addEventListener("change", updateConsentHint);
      const caption = node("span", "", provider.enabled ? "Select this reviewer" : "Not available for this server");
      selection.append(checkbox, caption);
      card.append(selection);
      grid.append(card);
    });
    updateConsentHint();
  }

  function updateConsentHint() {
    const selectedCloud = selectedProviders().some(provider => provider.kind === "cloud");
    $("ai-external-consent").disabled = !selectedCloud;
    if (!selectedCloud) $("ai-external-consent").checked = false;
  }

  function selectedProviders() {
    const selectedIds = Array.from(
      document.querySelectorAll('input[name="ai-research-provider"]:checked')
    ).map(input => input.value);
    return state.providers.filter(provider => selectedIds.includes(provider.provider_id));
  }

  async function loadProviders() {
    const status = $("ai-provider-status");
    const button = $("ai-refresh-providers-button");
    button.disabled = true;
    status.textContent = "Reading configured reviewer availability…";
    try {
      const response = await fetch("/api/v1/ai-research/providers", {
        method: "GET",
        credentials: "same-origin",
        headers: { "Accept": "application/json" }
      });
      const body = await response.json().catch(() => ({}));
      if (response.status === 401) {
        state.signedIn = false;
        showGate("Sign in to use the account-scoped AI Research Council.");
        return;
      }
      if (!response.ok) {
        throw new Error(typeof body.detail === "string" ? body.detail : "Provider status could not be loaded.");
      }
      state.providers = Array.isArray(body.providers) ? body.providers : [];
      renderProviders();
      const ready = state.providers.filter(item => item.enabled && item.status === "ready").length;
      status.textContent = ready + " reviewer(s) currently ready · " +
        state.providers.length + " provider routes listed. No model has been contacted.";
      $("ai-research-auth-gate").hidden = true;
      $("ai-research-workbench").hidden = false;
    } catch (error) {
      status.textContent = error.message || "Could not read AI provider status.";
    } finally {
      button.disabled = false;
    }
  }

  function addEvidenceRow(values = {}) {
    if ($("ai-evidence-list").querySelectorAll(".ai-evidence-row").length >= 20) {
      setStatus("The evidence packet is limited to 20 items.", "error");
      return;
    }
    state.evidenceCount += 1;
    const rowNumber = state.evidenceCount;
    const row = node("article", "ai-evidence-row");
    row.dataset.evidenceRow = "true";

    const heading = node("div", "ai-row-heading");
    heading.append(node("strong", "", "Evidence item " + rowNumber));
    const remove = node("button", "ai-remove-button", "Remove");
    remove.type = "button";
    remove.addEventListener("click", () => {
      row.remove();
      renumberRows("ai-evidence-list", ".ai-evidence-row", "Evidence item ");
      setBusy(state.busy);
    });
    heading.append(remove);

    const fields = node("div", "ai-evidence-fields");
    const idLabel = node("label", "ai-input-label");
    idLabel.append(node("span", "", "Evidence ID"));
    const id = node("input", "control");
    id.type = "text";
    id.maxLength = 100;
    id.autocomplete = "off";
    id.value = values.id || "E" + rowNumber;
    id.dataset.evidenceField = "id";
    idLabel.append(id);

    const titleLabel = node("label", "ai-input-label");
    titleLabel.append(node("span", "", "Source / evidence label"));
    const label = node("input", "control");
    label.type = "text";
    label.maxLength = 160;
    label.placeholder = "e.g. Official team news, odds snapshot, model backtest";
    label.value = values.label || "";
    label.dataset.evidenceField = "label";
    titleLabel.append(label);

    fields.append(idLabel, titleLabel);
    const contentLabel = node("label", "ai-input-label ai-evidence-content");
    contentLabel.append(node("span", "", "Exact evidence text"));
    const content = node("textarea", "control");
    content.rows = 4;
    content.maxLength = 4000;
    content.placeholder = "Paste the sourced fact, data observation, market details or calculation context. Include timestamps and URLs in the text when useful.";
    content.value = values.content || "";
    content.dataset.evidenceField = "content";
    contentLabel.append(content);
    row.append(heading, fields, contentLabel);
    $("ai-evidence-list").append(row);
    setBusy(state.busy);
  }

  function addManualReviewRow(values = {}) {
    if ($("ai-manual-reviews-list").querySelectorAll(".ai-manual-review-row").length >= 5) {
      setStatus("The request is limited to five manual reviews.", "error");
      return;
    }
    state.manualCount += 1;
    const rowNumber = state.manualCount;
    const row = node("article", "ai-manual-review-row");
    row.dataset.manualRow = "true";

    const heading = node("div", "ai-row-heading");
    heading.append(node("strong", "", "Pasted review " + rowNumber));
    const remove = node("button", "ai-remove-button", "Remove");
    remove.type = "button";
    remove.addEventListener("click", () => {
      row.remove();
      renumberRows("ai-manual-reviews-list", ".ai-manual-review-row", "Pasted review ");
      setBusy(state.busy);
    });
    heading.append(remove);

    const reviewerLabel = node("label", "ai-input-label");
    reviewerLabel.append(node("span", "", "Reviewer / model label"));
    const reviewer = node("input", "control");
    reviewer.type = "text";
    reviewer.maxLength = 100;
    reviewer.value = values.reviewer || (rowNumber === 1 ? "Claude (manual)" : "");
    reviewer.placeholder = "e.g. Grok (manual), Mistral (manual), analyst";
    reviewer.dataset.manualField = "reviewer";
    reviewerLabel.append(reviewer);

    const responseLabel = node("label", "ai-input-label");
    responseLabel.append(node("span", "", "Independent review text"));
    const response = node("textarea", "control");
    response.rows = 5;
    response.maxLength = 12000;
    response.placeholder = "Paste the complete independent critique here. Identify the source/model yourself; Football Intel does not automatically call consumer web interfaces.";
    response.value = values.response || "";
    response.dataset.manualField = "response";
    responseLabel.append(response);

    row.append(heading, reviewerLabel, responseLabel);
    $("ai-manual-reviews-list").append(row);
    setBusy(state.busy);
  }

  function renumberRows(containerId, selector, prefix) {
    const rows = Array.from($(containerId).querySelectorAll(selector));
    rows.forEach((row, index) => {
      const heading = row.querySelector(".ai-row-heading strong");
      if (heading) heading.textContent = prefix + (index + 1);
    });
  }

  function collectEvidence() {
    const rows = Array.from($("ai-evidence-list").querySelectorAll(".ai-evidence-row"));
    const evidence = rows.map(row => {
      const read = name => row.querySelector('[data-evidence-field="' + name + '"]').value.trim();
      return { id: read("id"), label: read("label"), content: read("content") };
    }).filter(item => item.content);
    const incomplete = evidence.find(item => !item.id);
    if (incomplete) throw new Error("Every non-empty evidence item needs an evidence ID.");
    const ids = evidence.map(item => item.id);
    if (new Set(ids).size !== ids.length) throw new Error("Evidence IDs must be unique within this review.");
    return evidence;
  }

  function collectManualReviews() {
    const rows = Array.from($("ai-manual-reviews-list").querySelectorAll(".ai-manual-review-row"));
    return rows.map(row => {
      const read = name => row.querySelector('[data-manual-field="' + name + '"]').value.trim();
      return { reviewer: read("reviewer"), response: read("response") };
    }).filter(item => item.response);
  }

  function setBusy(busy) {
    state.busy = busy;
    $("ai-run-review-button").disabled = busy;
    $("ai-run-review-button").textContent = busy ? "Running independent reviews…" : "Run independent reviews";
    $("ai-add-evidence-button").disabled = busy ||
      $("ai-evidence-list").querySelectorAll(".ai-evidence-row").length >= 20;
    $("ai-add-manual-review-button").disabled = busy ||
      $("ai-manual-reviews-list").querySelectorAll(".ai-manual-review-row").length >= 5;
    $("ai-refresh-providers-button").disabled = busy;
  }

  async function runReviews() {
    if (state.busy || !state.signedIn) return;
    const question = $("ai-review-question").value.trim();
    if (!question) {
      setStatus("Enter the research question first.", "error");
      $("ai-review-question").focus();
      return;
    }

    let evidence;
    let manualReviews;
    try {
      evidence = collectEvidence();
      manualReviews = collectManualReviews();
    } catch (error) {
      setStatus(error.message || "The evidence packet is invalid.", "error");
      return;
    }

    const providers = selectedProviders();
    if (!providers.length && !manualReviews.length) {
      setStatus("Select at least one ready reviewer or paste at least one manual review.", "error");
      return;
    }
    if (manualReviews.some(item => !item.reviewer)) {
      setStatus("Add a reviewer label for every pasted review.", "error");
      return;
    }

    const externalConsent = $("ai-external-consent").checked;
    const cloudSelected = providers.some(provider => provider.kind === "cloud");
    if (cloudSelected && !externalConsent) {
      setStatus("Explicitly allow external processing before sending evidence to cloud reviewers.", "error");
      $("ai-external-consent").focus();
      return;
    }

    const payload = {
      task: $("ai-review-task").value,
      question,
      evidence,
      manual_reviews: manualReviews,
      providers: providers.map(provider => provider.provider_id),
      allow_external_processing: externalConsent
    };

    setBusy(true);
    setStatus("Submitting this evidence packet to the selected reviewers…");
    $("ai-review-results").replaceChildren();
    try {
      const csrf = csrfCookie();
      const response = await fetch("/api/v1/ai-research/reviews", {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          ...(csrf ? { "X-CSRF-Token": csrf } : {})
        },
        body: JSON.stringify(payload)
      });
      const body = await response.json().catch(() => ({}));
      if (response.status === 401) {
        state.signedIn = false;
        showGate("Your session is missing or expired. Sign in again to use AI research.");
        return;
      }
      if (!response.ok) {
        throw new Error(typeof body.detail === "string" ? body.detail : "The review request failed.");
      }
      state.lastResult = body;
      renderResults(body);
      setStatus(
        body.completed_provider_count + " AI review(s) completed · " +
        body.failed_provider_count + " failed · " +
        body.manual_reviews.length + " manual review(s) supplied. Nothing was saved.",
        "success"
      );
    } catch (error) {
      setStatus(error.message || "The reviewers could not complete this request.", "error");
    } finally {
      setBusy(false);
    }
  }

  function renderSimpleList(container, items, emptyMessage, formatter) {
    container.replaceChildren();
    if (!Array.isArray(items) || !items.length) {
      container.append(node("p", "ai-result-empty", emptyMessage));
      return;
    }
    const list = node("ul", "ai-result-list");
    items.forEach(item => {
      const entry = node("li", "");
      formatter(entry, item);
      list.append(entry);
    });
    container.append(list);
  }

  function renderEvidenceIds(parent, ids) {
    if (!Array.isArray(ids) || !ids.length) return;
    parent.append(node("small", "ai-evidence-refs", "Evidence: " + ids.join(", ")));
  }

  function resultCard(providerResult) {
    const card = node("article", "ai-result-card");
    const heading = node("div", "ai-result-heading");
    const title = node("div", "");
    title.append(node("h4", "", providerResult.provider_id === "manual"
      ? (providerResult.reviewer || "Manual review")
      : providerResult.provider_id || "AI reviewer"));
    if (providerResult.model) title.append(node("small", "", providerResult.model));
    const stateLabel = providerResult.status === "completed" ? "Completed"
      : providerResult.status === "user_supplied" ? "User supplied" : "Failed";
    heading.append(title, node("span", "ai-result-chip " + stateLabel.toLowerCase().replaceAll(" ", "-"), stateLabel));
    card.append(heading);

    if (providerResult.status === "failed") {
      card.append(node("p", "ai-result-warning",
        providerResult.message || providerResult.error || "The reviewer failed."
      ));
      return card;
    }
    if (providerResult.status === "user_supplied") {
      card.append(node("p", "ai-manual-response", providerResult.response || ""));
      return card;
    }
    if (!providerResult.structured || !providerResult.review) {
      card.append(node("pre", "ai-raw-response", providerResult.raw_text || "No structured review was returned."));
      return card;
    }

    const review = providerResult.review;
    card.append(node("p", "ai-result-summary", review.summary || "No summary supplied."));
    card.append(node("span", "ai-abstain-chip " + (review.abstain ? "abstained" : "reviewed"),
      review.abstain ? "Abstained · insufficient evidence" : "Review completed · not a prediction"
    ));

    const sections = [
      {
        title: "Supported points",
        items: review.supported_points,
        empty: "No supported points identified.",
        format(entry, item) {
          entry.append(node("p", "", item.claim || ""));
          renderEvidenceIds(entry, item.evidence_ids);
        }
      },
      {
        title: "Concerns / objections",
        items: review.concerns,
        empty: "No explicit concerns returned.",
        format(entry, item) {
          entry.append(node("strong", "", item.issue || "Concern"));
          entry.append(node("p", "", item.why_it_matters || ""));
          renderEvidenceIds(entry, item.evidence_ids);
        }
      },
      {
        title: "Missing information",
        items: review.missing_information,
        empty: "No missing information was listed.",
        format(entry, item) { entry.textContent = String(item); }
      },
      {
        title: "Calculation checks",
        items: review.calculation_checks,
        empty: "No calculations were checked.",
        format(entry, item) {
          entry.append(node("strong", "", item.calculation || "Calculation"));
          entry.append(node("p", "", item.result || ""));
          if (Array.isArray(item.assumptions) && item.assumptions.length) {
            entry.append(node("small", "ai-evidence-refs", "Assumptions: " + item.assumptions.join("; ")));
          }
        }
      },
      {
        title: "Probability claims",
        items: review.probability_claims,
        empty: "No probability claims were returned.",
        format(entry, item) {
          entry.append(node("p", "", item.claim || ""));
          entry.append(node("small", "ai-evidence-refs",
            (item.supported ? "Supported within supplied evidence: " : "Not supported: ") +
            (item.reason || "No reason supplied.")
          ));
        }
      }
    ];

    sections.forEach(section => {
      const block = node("section", "ai-result-section");
      block.append(node("h5", "", section.title));
      renderSimpleList(block, section.items, section.empty, section.format);
      card.append(block);
    });
    return card;
  }

  function renderResults(body) {
    const output = $("ai-review-results");
    output.replaceChildren();
    const summary = node("div", "ai-review-run-summary");
    summary.append(node("strong", "", "Review run " + (body.run_id || "complete")));
    summary.append(node("p", "", "Completed: " + (body.created_at || "time unavailable")));
    summary.append(node("p", "", "Review results are independent; no consensus probability was calculated."));
    output.append(summary);

    const completed = Array.isArray(body.provider_results) ? body.provider_results : [];
    completed.forEach(item => output.append(resultCard(item)));
    (body.manual_reviews || []).forEach(item => output.append(resultCard(item)));

    if (Array.isArray(body.skipped_providers) && body.skipped_providers.length) {
      const skipped = node("section", "ai-skipped-section");
      skipped.append(node("h4", "", "Reviewers skipped"));
      body.skipped_providers.forEach(item => {
        const line = node("p", "ai-skipped-provider");
        line.append(node("strong", "", item.provider_id + ": " + String(item.status || "skipped").replaceAll("_", " ")));
        line.append(document.createTextNode(" — " + (item.reason || "")));
        skipped.append(line);
      });
      output.append(skipped);
    }

    if (body.aggregation?.message) {
      output.append(node("p", "ai-council-note", body.aggregation.message));
    }
    output.append(node("p", "ai-persistence-note",
      "Persistence: " + (body.persistence || "not stated") +
      " · Cloud processing consent: " + (body.external_processing_consent ? "granted for this request" : "not granted")
    ));
  }

  function onAuthState(event) {
    state.signedIn = !!event.detail?.signedIn;
    if (state.signedIn) {
      $("ai-research-auth-gate").hidden = true;
      $("ai-research-workbench").hidden = false;
      loadProviders();
    } else {
      state.providers = [];
      $("ai-provider-grid").replaceChildren();
      $("ai-review-results").replaceChildren();
      $("ai-research-auth-gate").hidden = false;
      $("ai-research-workbench").hidden = true;
      $("ai-research-auth-status").textContent = event.detail?.authenticationRequired
        ? "Sign in to use your account-scoped AI Research Council."
        : "Sign in to enable account-scoped AI research. In local development, creating a local account is optional and does not force sign-in for the rest of the workspace.";
    }
  }

  $("ai-research-signin-button").addEventListener("click", () => {
    const gate = $("auth-gate");
    gate.hidden = false;
    gate.scrollIntoView({ behavior: "smooth", block: "center" });
    $("auth-email").focus();
  });
  $("ai-refresh-providers-button").addEventListener("click", loadProviders);
  $("ai-add-evidence-button").addEventListener("click", () => addEvidenceRow());
  $("ai-add-manual-review-button").addEventListener("click", () => addManualReviewRow());
  $("ai-run-review-button").addEventListener("click", runReviews);
  $("ai-external-consent").addEventListener("change", () => {
    if ($("ai-external-consent").checked) {
      setStatus("You have authorised the selected cloud reviewers to receive this evidence packet. Nothing is sent until you run the review.", "success");
    }
  });

  document.addEventListener("fi-auth-state", onAuthState);
  addEvidenceRow();
  addManualReviewRow();
  onAuthState({
    detail: {
      signedIn: document.body.classList.contains("authenticated"),
      authenticationRequired: document.body.classList.contains("auth-required")
    }
  });
})();
