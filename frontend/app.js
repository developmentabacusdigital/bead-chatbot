/* ============================================================
   BEAD ELECTRONICS - Product Assistant frontend (v3)
   Stateless backend: client holds conversation state
   ============================================================ */

const API_BASE = typeof window.BEAD_API_BASE === "string" ? window.BEAD_API_BASE : "";

const state = {
    sessionId: null,
    currentState: null,      // full backend state from last response
    isSending: false,
};

const els = {
    messages: document.getElementById("messages"),
    input: document.getElementById("input"),
    sendBtn: document.getElementById("send-btn"),
    constraints: document.getElementById("constraints"),
    actions: document.getElementById("actions"),
    resetBtn: document.getElementById("reset-btn"),
    statusDot: document.getElementById("status-dot"),
    statusText: document.getElementById("status-text"),
};

function el(tag, props = {}, children = []) {
    const node = document.createElement(tag);
    Object.entries(props).forEach(([k, v]) => {
        if (k === "class") node.className = v;
        else if (k === "html") node.innerHTML = v;
        else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
        else node.setAttribute(k, v);
    });
    children.forEach((c) => {
        if (typeof c === "string") node.appendChild(document.createTextNode(c));
        else if (c) node.appendChild(c);
    });
    return node;
}

function escapeHtml(str) {
    return String(str)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;")
        .replace(/`/g, "&#96;");
}

function textValue(value, fallback = "Not listed") {
    if (value === null || value === undefined) return fallback;
    if (typeof value === "string") {
        const trimmed = value.trim();
        return trimmed || fallback;
    }
    if (typeof value === "number" || typeof value === "boolean") return String(value);
    return fallback;
}

function safeUrl(value) {
    const text = textValue(value, "");
    return /^https?:\/\//i.test(text) ? text : "";
}

function arrayValue(value) {
    return Array.isArray(value) ? value : [];
}

function cleanAnswerText(value) {
    return textValue(value, "")
        .replace(/\n\s*(?:sources?|references?)\s*:[\s\S]*$/i, "")
        .replace(/\s*\[Source\s+\d+(?:\s*,\s*Source\s+\d+)*\]\s*/gi, " ")
        .replace(/[ \t]{2,}/g, " ")
        .trim();
}

function safeMailtoUrl(value) {
    const text = textValue(value, "");
    return /^mailto:[^\s?]+(?:\?[\w\-.~%/?#@:+&=]*)?$/i.test(text) ? text : "";
}

async function checkHealth() {
    try {
        const r = await fetch(API_BASE + "/api/health");
        if (r.ok) {
            els.statusDot.classList.remove("offline");
            els.statusDot.classList.add("online");
            els.statusText.textContent = "Connected";
        } else { throw new Error(); }
    } catch (e) {
        els.statusDot.classList.remove("online");
        els.statusDot.classList.add("offline");
        els.statusText.textContent = "Backend offline - start uvicorn";
    }
}

function renderProductGrid(products) {
    const grid = el("div", { class: "product-grid" });
    arrayValue(products).forEach((p) => {
        if (!p || typeof p !== "object") return;
        const url = safeUrl(p.source_url);
        const item = textValue(p.item_number, "Item not listed");
        const card = url
            ? el("a", {
                class: "product-card" + (p.incomplete ? " incomplete" : ""),
                href: url, target: "_blank", rel: "noopener",
                title: textValue(p.source_title, "View " + item + " in the Bead catalog"),
            })
            : el("div", { class: "product-card" + (p.incomplete ? " incomplete" : "") });

        const spec = (label, value, missing) =>
            "<div class=\"product-spec\"><span class=\"product-spec-label\">" + escapeHtml(label)
            + "</span><span class=\"product-spec-value" + (missing ? " missing" : "") + "\">"
            + escapeHtml(textValue(value)) + "</span></div>";

        const missing = Array.isArray(p.missing_fields) ? p.missing_fields : [];
        let html = "<div class=\"product-part\">" + escapeHtml(item) + "</div>";
        html += spec("Type", p.pin_type, missing.includes("pin_type"));
        html += spec("Material", p.material, missing.includes("material"));
        html += spec("Length", p.length_in, missing.includes("length_in"));
        html += spec("Diameter", p.diameter_in, missing.includes("diameter_in"));
        if (textValue(p.feature_type, "") !== "") html += spec("Feature", p.feature_type, false);
        if (textValue(p.end_type, "") !== "") html += spec("End type", p.end_type, false);
        if (textValue(p.square_in, "") !== "") html += spec("Square", p.square_in, false);
        [
            ["Staking end", p.staking_end_type],
            ["Contact end", p.contact_end_type],
            ["Feature width", p.feature_width_in],
            ["Feature dia", p.feature_diameter_in],
            ["Staking dia", p.staking_diameter_in],
            ["Contact dia", p.contact_diameter_in],
            ["Staking hole", p.staking_hole_diameter_in],
            ["Contact hole", p.contact_hole_diameter_in],
        ].forEach(([label, value]) => {
            if (textValue(value, "") !== "") html += spec(label, value, false);
        });
        if (p.incomplete) html += "<div class=\"product-data-note\">Limited catalog data - confirm with Bead</div>";
        html += url ? "<div class=\"product-link-hint\">View in catalog &rarr;</div>" : "";
        card.innerHTML = html;
        grid.appendChild(card);
    });
    return grid;
}

function renderComparisonTable(action) {
    const a = action && action.a ? action.a : {};
    const b = action && action.b ? action.b : {};
    const wrap = el("div", { class: "comparison-wrap" });
    const table = el("table", { class: "comparison-table" });

    const thead = el("thead");
    const headerRow = el("tr");
    headerRow.appendChild(el("th", {}, ["Field"]));
    headerRow.appendChild(el("th", { class: "col-a" }, [textValue(a.item_number, "A")]));
    headerRow.appendChild(el("th", { class: "col-b" }, [textValue(b.item_number, "B")]));
    thead.appendChild(headerRow);
    table.appendChild(thead);

    const tbody = el("tbody");
    arrayValue(action && action.rows).forEach((r) => {
        if (!r || r.field === "item_number") return;
        const unknown = r.unknown === true;
        const tr = el("tr", { class: unknown ? "unknown" : (r.same ? "same" : "diff") });
        tr.appendChild(el("td", { class: "field-label" }, [textValue(r.label, textValue(r.field, "Field"))]));
        tr.appendChild(el("td", { class: "value-a" }, [textValue(r.a)]));
        tr.appendChild(el("td", { class: "value-b" }, [textValue(r.b)]));
        tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    wrap.appendChild(table);

    const legend = el("div", { class: "comparison-legend" });
    legend.innerHTML =
        "<span class=\"legend-item\"><span class=\"legend-dot same\"></span>Match</span>" +
        "<span class=\"legend-item\"><span class=\"legend-dot diff\"></span>Difference</span>" +
        "<span class=\"legend-item\"><span class=\"legend-dot unknown\"></span>Not listed</span>";
    wrap.appendChild(legend);

    return wrap;
}

function renderSources(evidence, citations) {
    const seen = new Set();
    const sources = el("div", { class: "sources" });
    sources.appendChild(el("div", { class: "sources-title" }, ["Sources"]));
    let index = 0;
    arrayValue(evidence).forEach((e) => {
        if (!e || typeof e !== "object") return;
        const url = safeUrl(e.source_url);
        if (!url || seen.has(url)) return;
        seen.add(url);
        index += 1;
        sources.appendChild(el("a", {
            class: "source-link", href: url, target: "_blank", rel: "noopener",
        }, ["Source " + index + ": " + textValue(e.source_title, url)]));
    });
    if (!index && textValue(citations, "") !== "") {
        sources.appendChild(el("div", { class: "source-link" }, [textValue(citations)]));
    }
    if (!index && textValue(citations, "") === "") {
        sources.appendChild(el("div", { class: "source-link" }, ["No source links were supplied."]));
    }
    return sources;
}

function renderSuggestions(suggestions, onPick) {
    const wrap = el("div", { class: "msg-suggestions" });
    suggestions.forEach((s) => {
        wrap.appendChild(el("button", {
            class: "msg-suggestion",
            onclick: () => onPick(s),
        }, [s]));
    });
    return wrap;
}

function isValidEmail(email) {
    return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(String(email || "").trim());
}

async function copyTextSafe(text, btn, statusEl, onCopied) {
    try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
            await navigator.clipboard.writeText(text);
        } else {
            const ta = document.createElement("textarea");
            ta.value = text;
            ta.setAttribute("readonly", "");
            ta.style.position = "fixed";
            ta.style.opacity = "0";
            document.body.appendChild(ta);
            ta.select();
            const ok = document.execCommand("copy");
            document.body.removeChild(ta);
            if (!ok) throw new Error("Clipboard unavailable");
        }
        btn.textContent = "Copied";
        if (typeof onCopied === "function") onCopied();
        if (statusEl) {
            statusEl.textContent = "RFI summary copied to clipboard.";
            statusEl.className = "rfi-status success";
        }
        setTimeout(() => { btn.textContent = "Copy"; }, 1500);
    } catch (err) {
        if (statusEl) {
            statusEl.textContent = "Could not copy automatically. Please select and copy the summary text above.";
            statusEl.className = "rfi-status error";
        }
    }
}

function rfiSectionsText(sections) {
    const blocks = [];
    arrayValue(sections).forEach((section) => {
        if (!section || typeof section !== "object") return;
        const title = textValue(section.title, "");
        const items = arrayValue(section.items)
            .map((item) => textValue(item && typeof item === "object" ? item.text : item, ""))
            .filter((item) => item !== "");
        if (!title || !items.length) return;
        const newline = String.fromCharCode(10);
        blocks.push([title + ":"].concat(items.map((item) => "  - " + item)).join(newline));
    });
    return blocks.join(String.fromCharCode(10, 10));
}

function fallbackRfiSections(stateObj) {
    const ap = (stateObj && stateObj.active_problem) || {};
    const sections = [];
    const add = (title, items) => {
        const texts = arrayValue(items)
            .filter((value) => typeof value === "string" && value.trim() !== "")
            .map((value) => value.trim());
        if (texts.length) {
            sections.push({ title, items: texts.map((text) => ({ text, source: "user_stated" })) });
        }
    };
    const fieldText = (key, label) => {
        const c = ap[key];
        if (!c || c.value === null || c.value === undefined || typeof c.value === "object") return null;
        return label + ": " + textValue(c.value);
    };
    add("Product", [
        fieldText("product_family", "Product type"),
        fieldText("item_number", "Item number"),
        fieldText("pin_type", "Pin type"),
        fieldText("material", "Material"),
        fieldText("end_type", "End type"),
        fieldText("volume", "Estimated volume"),
    ]);
    add("Application", [
        fieldText("application", "Application"),
        fieldText("mounting", "Mounting"),
    ]);
    add("Dimensional requirements", [
        fieldText("diameter_in_min", "Diameter") || "Diameter: Awaiting specification",
        fieldText("length_in_min", "Length") || "Length: Awaiting specification",
        fieldText("square_in_min", "Square"),
        fieldText("position_count", "Connector positions"),
    ]);
    add("Additional requirements", arrayValue(ap.freeform_notes));
    return sections;
}

function renderRfiBlock(stateObj, sections) {
    const ap = stateObj && stateObj.active_problem;
    if (!ap) return el("div");

    const newline = String.fromCharCode(10);
    const summaryText = rfiSectionsText(sections)
        || rfiSectionsText(fallbackRfiSections(stateObj))
        || "General Bead Electronics product enquiry";
    const bodyText = "RFI from Bead Product Assistant" + newline + newline
        + summaryText
        + newline + newline
        + "(Generated by the Bead Product Assistant)";

    const wrap = el("div", { class: "rfi-block" });
    let rfiPhase = "prepared";
    const titleEl = el("div", { class: "rfi-title" }, ["RFI Summary (Prepared - Not Yet Submitted)"]);
    const setPhase = (phase, status, statusClass) => {
        rfiPhase = phase;
        const labels = {
            prepared: "RFI Summary (Prepared - Not Yet Submitted)",
            copied: "RFI Summary (Copied - Not Yet Submitted)",
            preparing: "RFI Summary (Preparing...)",
            handoff: "RFI Summary (Prepared for Email Handoff)",
            submitted: "RFI Summary (Submitted)",
            failed: "RFI Summary (Submission Failed - Draft Available)",
        };
        titleEl.textContent = labels[phase] || labels.prepared;
        titleEl.className = "rfi-title " + phase;
        if (submitBtn) {
            submitBtn.textContent = phase === "submitted" ? "Submitted" : "Prepare RFI";
            submitBtn.disabled = phase === "submitted" || phase === "preparing";
        }
        if (statusEl) {
            statusEl.textContent = status || "";
            statusEl.className = "rfi-status " + (statusClass || "");
        }
    };
    wrap.appendChild(titleEl);
    const pre = el("pre", { class: "rfi-pre" }, [summaryText]);
    wrap.appendChild(pre);

    const statusEl = el("div", { class: "rfi-status" });

    // Contact form for /api/rfi handoff
    const form = el("form", { class: "rfi-form" });
    const nameInput = el("input", { class: "rfi-input", type: "text", placeholder: "Your name *", required: "required", maxlength: "120" });
    const emailInput = el("input", { class: "rfi-input", type: "email", placeholder: "Work email *", required: "required", maxlength: "254" });
    const companyInput = el("input", { class: "rfi-input", type: "text", placeholder: "Company (optional)", maxlength: "150" });
    const submitBtn = el("button", { class: "rfi-primary", type: "submit" }, ["Prepare RFI"]);

    form.appendChild(nameInput);
    form.appendChild(emailInput);
    form.appendChild(companyInput);

    const actions = el("div", { class: "rfi-actions" });
    actions.appendChild(submitBtn);

    const mailto = "mailto:info@beadelectronics.com"
        + "?subject=" + encodeURIComponent("RFI from Bead Product Assistant")
        + "&body=" + encodeURIComponent(bodyText);

    const emailBtn = el("a", {
        class: "rfi-secondary",
        href: mailto,
        title: "Open your email client with this RFI pre-filled"
    }, ["Open in Email Client"]);
    actions.appendChild(emailBtn);

    const copyBtn = el("button", {
        class: "rfi-secondary",
        type: "button",
        onclick: () => copyTextSafe(bodyText, copyBtn, statusEl,
            () => setPhase("copied", "RFI summary copied.", "success")),
    }, ["Copy"]);
    actions.appendChild(copyBtn);

    form.appendChild(actions);
    form.addEventListener("submit", async (evt) => {
        evt.preventDefault();
        const name = nameInput.value.trim();
        const email = emailInput.value.trim();
        const company = companyInput.value.trim();
        if (!name) {
            setPhase("failed", "Please enter your name.", "error");
            return;
        }
        if (!isValidEmail(email)) {
            setPhase("failed", "Please enter a valid email address.", "error");
            return;
        }
        if (rfiPhase === "submitted") return;
        submitBtn.disabled = true;
        setPhase("preparing", "Preparing RFI...", "");
        try {
            const resp = await fetch(API_BASE + "/api/rfi", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    contact_name: name,
                    contact_email: email,
                    company: company || null,
                    summary: summaryText,
                    session_id: state.sessionId,
                    requirements: state.currentState ? state.currentState.active_problem : null,
                }),
            });
            const data = await resp.json().catch(() => ({}));
            if (!resp.ok) {
                setPhase("failed", "The server could not prepare the RFI. Use the email handoff or copy instead.", "error");
                return;
            }
            const mailtoUrl = safeMailtoUrl(data.mailto_url);
            if (mailtoUrl) {
                emailBtn.setAttribute("href", mailtoUrl);
            }
            const reference = textValue(data.reference_id, "");
            const message = textValue(data.message, data.submitted ? "RFI submitted." : "RFI prepared for manual email handoff.");
            setPhase(
                data.submitted ? "submitted" : "handoff",
                message + (reference ? " Reference: " + reference : ""),
                data.submitted ? "success" : "info",
            );
        } catch (err) {
            setPhase("failed", "Could not prepare RFI via server. Use 'Open in Email Client' or 'Copy' instead.", "error");
        }
    });

    wrap.appendChild(form);
    wrap.appendChild(statusEl);
    return wrap;
}

function addMessage(role, content, options = {}) {
    const wrapper = el("div", { class: "message " + role + (options.error ? " error" : "") });
    const avatar = el("div", { class: "message-avatar" }, [role === "user" ? "You" : "B"]);
    const bubble = el("div", { class: "message-content" + (options.error ? " error" : "") });

    const answerText = cleanAnswerText(content);
    if (answerText) {
        const safe = escapeHtml(answerText).replace(/\n/g, "<br>");
        bubble.innerHTML = safe;
    }

    if (arrayValue(options.actions).length) {
        arrayValue(options.actions).forEach((action) => {
            if (action.type === "comparison") {
                bubble.appendChild(renderComparisonTable(action));
            }
            if (action.type === "rfi_prefill" && options.state) {
                bubble.appendChild(renderRfiBlock(options.state, options.rfi_sections));
            }
        });
    }

    if (options.products && options.products.length) {
        bubble.appendChild(renderProductGrid(options.products));
    }

    if (options.degraded) {
        bubble.appendChild(el("div", { class: "answer-status" }, [
            options.llm_error
                ? "AI synthesis unavailable - open the linked Bead source for exact wording."
                : "Retrieval-only mode - open the linked Bead source for exact wording."
        ]));
    }

    if (arrayValue(options.warnings).length) {
        const warnings = el("div", { class: "answer-status warning" });
        arrayValue(options.warnings).forEach((w) => warnings.appendChild(el("div", {}, [textValue(w)])));
        bubble.appendChild(warnings);
    }

    if (arrayValue(options.evidence).length || textValue(options.citations, "") !== "") {
        bubble.appendChild(renderSources(options.evidence, options.citations));
    }

    if (options.suggestions && options.suggestions.length) {
        bubble.appendChild(renderSuggestions(options.suggestions, sendMessage));
    }

    wrapper.appendChild(avatar);
    wrapper.appendChild(bubble);
    els.messages.appendChild(wrapper);
    els.messages.scrollTop = els.messages.scrollHeight;
    return wrapper;
}

function addTyping() {
    const wrapper = el("div", { class: "message assistant", id: "typing-indicator" });
    wrapper.appendChild(el("div", { class: "message-avatar" }, ["B"]));
    const t = el("div", { class: "typing" });
    t.appendChild(el("div", { class: "typing-dot" }));
    t.appendChild(el("div", { class: "typing-dot" }));
    t.appendChild(el("div", { class: "typing-dot" }));
    wrapper.appendChild(t);
    els.messages.appendChild(wrapper);
    els.messages.scrollTop = els.messages.scrollHeight;
}

function removeTyping() {
    const t = document.getElementById("typing-indicator");
    if (t) t.remove();
}

const FIELD_LABELS = {
    product_family: "Product Family",
    application: "Application",
    mounting: "Mounting",
    pin_type: "Pin Type",
    material: "Material",
    end_type: "End Type",
    length_in_min: "Length (min)",
    length_in_max: "Length (max)",
    square_in_min: "Square (min)",
    square_in_max: "Square (max)",
    diameter_in_min: "Diameter (min)",
    diameter_in_max: "Diameter (max)",
    item_number: "Item Number",
    position_count: "Positions (RFI note)",
    volume: "Volume",
};

function renderConstraints(stateObj, sections) {
    const ap = (stateObj && stateObj.active_problem) || {};
    const entries = [];
    Object.entries(FIELD_LABELS).forEach(([field, label]) => {
        const c = ap[field];
        if (!c || c.value === null || c.value === undefined) return;
        entries.push({ field, label, value: c.value, source: c.source || "user_stated" });
    });

    const notes = arrayValue(ap.freeform_notes)
        .map((n) => textValue(n, ""))
        .filter((n) => n !== "");

    els.constraints.innerHTML = "";
    const grouped = arrayValue(sections).filter((section) =>
        section && typeof section === "object" && arrayValue(section.items).length
    );
    if (grouped.length) {
        grouped.forEach((section) => {
            els.constraints.appendChild(
                el("div", { class: "constraint-section" }, [textValue(section.title, "")])
            );
            arrayValue(section.items).forEach((item) => {
                const text = textValue(item && typeof item === "object" ? item.text : item, "");
                if (!text) return;
                const source = item && typeof item === "object"
                    ? textValue(item.source, "user_stated") : "user_stated";
                const inferred = source !== "user_stated" && source !== "missing" && source !== "standard";
                const node = el("div", {
                    class: "constraint-item section-item" + (inferred ? " inferred" : "")
                });
                node.appendChild(el("div", { class: "constraint-value" }, [text]));
                if (inferred) {
                    node.appendChild(el("div", { class: "constraint-source" }, ["inferred"]));
                }
                els.constraints.appendChild(node);
            });
        });
        return;
    }
    if (!entries.length && !notes.length) {
        els.constraints.appendChild(
            el("div", { class: "empty-hint" }, ["No requirements captured yet. Start typing to begin."])
        );
        return;
    }
    entries.forEach((e) => {
        const inferred = e.source !== "user_stated";
        const item = el("div", { class: "constraint-item " + (inferred ? "inferred" : "") });
        item.appendChild(el("div", { class: "constraint-label" }, [e.label]));
        item.appendChild(el("div", { class: "constraint-value" }, [textValue(e.value)]));
        if (inferred) {
            item.appendChild(el("div", { class: "constraint-source" }, ["inferred"]));
        }
        els.constraints.appendChild(item);
    });
    notes.forEach((note) => {
        const item = el("div", { class: "constraint-item note" });
        item.appendChild(el("div", { class: "constraint-label" }, ["Requirement Note"]));
        item.appendChild(el("div", { class: "constraint-value" }, [note]));
        els.constraints.appendChild(item);
    });
}

async function sendMessage(text) {
    if (state.isSending || !text.trim()) return;

    const welcome = els.messages.querySelector(".welcome");
    if (welcome) welcome.remove();

    addMessage("user", text);
    els.input.value = "";
    els.input.style.height = "auto";
    state.isSending = true;
    els.sendBtn.disabled = true;

    addTyping();

    try {
        const body = { message: text };
        if (state.sessionId) body.session_id = state.sessionId;
        if (state.currentState) body.state = state.currentState;

        const r = await fetch(API_BASE + "/api/chat", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
        });

        const payload = await r.json().catch(() => ({}));
        if (!r.ok) {
            const detail = textValue(payload.detail, "");
            throw new Error(detail || ("HTTP " + r.status));
        }
        const data = payload;

        removeTyping();
        state.sessionId = data.session_id;
        state.currentState = data.state;  // store for next turn

        addMessage("assistant", textValue(data.reply, "No answer was generated."), {
            products: arrayValue(data.products),
            evidence: arrayValue(data.evidence),
            actions: arrayValue(data.actions),
            suggestions: arrayValue(data.suggestions),
            warnings: arrayValue(data.warnings),
            state: data.state,
            rfi_sections: arrayValue(data.rfi_sections),
            degraded: data.degraded === true,
            citations: textValue(data.citations, ""),
            llm_error: data.llm_error === true,
        });

        renderConstraints(data.state, data.rfi_sections);
    } catch (e) {
        removeTyping();
        addMessage("assistant", "Sorry, I couldn't reach the assistant. Please try again.", {
            error: true,
        });
        console.error(e);
    } finally {
        state.isSending = false;
        els.sendBtn.disabled = false;
        els.input.focus();
    }
}

async function resetConversation() {
    if (state.sessionId) {
        try {
            await fetch(API_BASE + "/api/reset/" + state.sessionId, { method: "POST" });
        } catch (e) { /* ignore */ }
    }
    state.sessionId = null;
    state.currentState = null;
    els.messages.innerHTML = "";
    els.constraints.innerHTML = "";
    renderWelcome();
}

function renderWelcome() {
    els.messages.appendChild(
        el("div", { class: "welcome", html:
            "<div class=\"welcome-icon\">&#9889;</div>" +
            "<h1>Hi, I'm your Bead Product Assistant.</h1>" +
            "<p>Describe what you need in plain language, and I'll help you find the right contact pin or answer technical questions.</p>" +
            "<div class=\"suggestions\">" +
            "<button class=\"suggestion\" data-msg=\"I need a square tandem pin for a medical device, material C51000\">Find a square tandem pin</button>" +
            "<button class=\"suggestion\" data-msg=\"What is the swaging process?\">What is swaging?</button>" +
            "<button class=\"suggestion\" data-msg=\"Compare W018-584AC and W020-431AC\">Compare two products</button>" +
            "<button class=\"suggestion\" data-msg=\"Show me alternatives to W018-584AC\">Show alternatives</button>" +
            "</div>"
        })
    );
    attachSuggestionHandlers();
}

function attachSuggestionHandlers() {
    document.querySelectorAll(".suggestion").forEach((btn) => {
        if (btn._bound) return;
        btn._bound = true;
        btn.addEventListener("click", () => {
            sendMessage(btn.dataset.msg || btn.textContent.trim());
        });
    });
}

function autoResize() {
    els.input.style.height = "auto";
    els.input.style.height = Math.min(els.input.scrollHeight, 120) + "px";
}

els.input.addEventListener("input", autoResize);
els.input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        sendMessage(els.input.value);
    }
});
els.sendBtn.addEventListener("click", () => sendMessage(els.input.value));
els.resetBtn.addEventListener("click", resetConversation);

attachSuggestionHandlers();
checkHealth();
setInterval(checkHealth, 30000);
els.input.focus();

