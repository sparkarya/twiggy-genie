"use strict";
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const modal = $("#modal"), body = $("#dialogBody"), box = $("textarea");
const dietLabels = { veg: "Vegetarian", jain: "Jain", eggetarian: "Eggetarian", nonveg: "Non-veg" };
const money = n => "₹" + Number(n || 0).toLocaleString("en-IN");
const nameFor = s => String(s || "").toLowerCase().replaceAll("_", " ").replace(/(^| )\w/g, c => c.toUpperCase());
const ORDER_STATES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];
const SUSPECT_GLUTEN_RE = /\b(roti|naan|paratha|kulcha|puri|bhatura|bhature|chapati|wheat|bread|noodle|noodles|pasta|samosa|kachori|seviyan|rava|sooji|suji|upma)\b/i;

const initial = { city: "Bengaluru", address: "City centre", diet: "veg", budget: 500, allergens: [] };
let token = sessionStorage.token;
let authMode = sessionStorage.mode || "guest";
let profile = { ...initial };
let cart = { items: [], total: 0, eta_minutes: 0, budget: 500, city: "Bengaluru", address: "City centre", revision: 0 };
let orders = [];
let currentProof = null;
let serverStatus = { ai_mode: "local", model_configured: false, model_name: null, mcp_tools: 8 };
let inspectorLog = [];
let inspectorFilter = "all";
let evalData = null;
let selectedEvalId = null;
let evalCaseFilter = "all";
let menuRestaurants = [];
let selectedCuisine = "All";
let busy = false;
let talking = false;
let timer;
let connection;
let historyReady = false;

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}
function svgIcon(id) {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const u = document.createElementNS("http://www.w3.org/2000/svg", "use");
  u.setAttribute("href", "#" + id);
  s.append(u);
  return s;
}
function action(text, fn, cls = "secondary") {
  const b = el("button", text, cls);
  b.type = "button";
  b.onclick = fn;
  return b;
}
function toast(message) {
  if (modal.open) {
    const error = modal.querySelector(".error") || body.appendChild(el("p", "", "error"));
    error.textContent = message;
    return;
  }
  const t = $("#toast");
  t.hidden = false;
  t.textContent = message;
  clearTimeout(timer);
  timer = setTimeout(() => (t.hidden = true), 4200);
}
function dialog(title) {
  $("#heading").textContent = title;
  body.replaceChildren();
  if (!modal.open) modal.showModal();
}
$("#close").onclick = () => modal.close();

$("#closeCart").onclick = () => $("#side").classList.remove("show");

async function request(path, method = "GET", payload, signal) {
  const headers = {};
  if (token) headers.Authorization = "Bearer " + token;
  if (payload !== undefined) headers["Content-Type"] = "application/json";
  const r = await fetch("/api/" + path, {
    method,
    headers,
    body: payload !== undefined ? JSON.stringify(payload) : undefined,
    signal,
  });
  if (!r.ok) {
    const data = await r.json().catch(() => ({}));
    if (r.status === 401) {
      sessionStorage.removeItem("token");
      sessionStorage.removeItem("mode");
    }
    const msg = Array.isArray(data.detail)
      ? data.detail[0]?.msg
      : data.detail || data.error?.message || "Please try again.";
    throw new Error(msg);
  }
  return r;
}
async function api(...args) { return (await request(...args)).json(); }

async function readStream(response, callback) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) { if(buffer.trim().startsWith("data: ")) callback(JSON.parse(buffer.trim().slice(6))); return; }
    const frames = (buffer + value).split("\n\n");
    buffer = frames.pop();
    for (const frame of frames) {
      if (frame.startsWith("data: ")) callback(JSON.parse(frame.slice(6)));
    }
  }
}

/* ---------------- VIEW & RAIL SWITCHING ---------------- */
function switchView(name, load = true) {
  window.scrollTo(0, 0);
  document.body.dataset.view = name;
  if(name==="together") showPairs();
  if(name==="genie") requestAnimationFrame(scrollFeed);
  if(name==="discover" && load) {pickMode="";offset=0;renderPicks();}
  $$(".tab").forEach(b => {
    const active = b.dataset.view === name;
    b.classList.toggle("active", active);
    b.setAttribute("aria-current", active ? "page" : "false");
  });
  $$(".view").forEach(v => v.classList.toggle("active", v.id === "view-" + name));
  $("#side").classList.remove("show");
  if (name === "menus" && load) loadMenus();
  if (name === "inspector") renderInspector();
  if (name === "eval") loadEvalLab();
}
$$(".tab").forEach(b => (b.onclick = () => switchView(b.dataset.view)));
$$("[data-view-link]").forEach(a => (a.onclick = e => { e.preventDefault(); switchView(a.dataset.viewLink); }));

function switchRail(name) {
  $$(".railTab").forEach(t => {
    const active = t.dataset.rail === name;
    t.classList.toggle("active", active);
    t.setAttribute("aria-selected", String(active));
  });
  $("#rail-cart").classList.toggle("active", name === "cart");
  $("#rail-proof").classList.toggle("active", name === "proof");
  if (name === "proof") refreshProof();
}
$$(".railTab").forEach(t => (t.onclick = () => switchRail(t.dataset.rail)));

/* ---------------- STATUS & PROFILE ---------------- */
async function loadStatus() {
  try {
    serverStatus = await api("status");
    const badge = $("#aiBadge");
    if (serverStatus.ai_mode === "gemini") {
      badge.className = "statusPill gemini";
      const model = serverStatus.model_name || "ready";
      const shortModel = model
        .replace(/^gemini-/i, "")
        .replace(/-/g, " ")
        .replace(/\bflash\b/i, "Flash")
        .replace(/\blite\b/i, "Lite")
        .replace(/\bpro\b/i, "Pro");
      badge.textContent = "Gemini · " + shortModel;
      badge.title = "Multi-turn Gemini function calling (" + model + ")";
    } else {
      badge.className = "statusPill local";
      badge.textContent = "Local rules · MCP";
      badge.title = "Gemini API key not configured; running verified local planner";
    }
  } catch {}
}

function renderProfile() {
  $("#auth").textContent = authMode === "guest" ? "Sign in" : "Log out";
  $("#location").textContent = profile.city;
  $("#menuCity").textContent = profile.city;
  $("#diet").textContent = dietLabels[profile.diet] || profile.diet;
  $("#budget").textContent = money(profile.budget) + " limit";
  $("#allergies").textContent = profile.allergens.length
    ? profile.allergens.length + " excluded"
    : "+ Allergens";
  $("#address").textContent = profile.address + ", " + profile.city;
  startDiscovery();
}

/* ---------------- PROOF-CARRYING COMMERCE ---------------- */
function overallLabel(overall) {
  if (overall === "verified_within_catalog") return "Verified within catalog";
  if (overall === "blocked") return "Blocked by safety check";
  return "Needs review / unverified";
}
function overallClass(overall) {
  if (overall === "verified_within_catalog") return "pass";
  if (overall === "blocked") return "fail";
  return "unknown";
}

function renderProof(proof) {
  currentProof = proof;
  const dot = $("#proofDot");
  dot.className = "proofDot " + (proof ? overallClass(proof.overall) : "unknown");

  const strip = $(".proofMiniStrip");
  if (strip && proof) {
    strip.className = "proofMiniStrip " + proof.overall;
    strip.firstElementChild.textContent = overallLabel(proof.overall);
  }
  const panel = $("#proofPanel");
  panel.replaceChildren();
  if (!proof) {
    panel.append(el("div", "Add a dish to inspect live 8-point verification evidence.", "proofDisclaimer"));
    return;
  }

  const head = el("div", "", "proofOverall " + proof.overall);
  const title = el("b");
  title.append(
    svgIcon(proof.overall === "blocked" ? "xcircle" : proof.overall === "verified_within_catalog" ? "shield" : "alert"),
    document.createTextNode(overallLabel(proof.overall))
  );
  head.append(title, el("small", "Schema v" + proof.schema_version + " · Deterministic verifier (LLM-independent)"));
  panel.append(head);

  if (proof.metadata_warnings?.length) {
    const warnBox = el("div", "", "proofWarnings");
    warnBox.append(el("b", "Metadata inconsistencies & gaps"));
    for (const w of proof.metadata_warnings) warnBox.append(el("span", "• " + w));
    panel.append(warnBox);
  }

  const list = el("div", "", "proofChecks");
  for (const check of proof.checks || []) {
    const det = el("details", "", "proofItem");
    if (check.status !== "pass") det.open = check.status === "fail";
    const sum = el("summary");
    sum.append(el("span", check.label), el("em", check.status.toUpperCase(), "proofTag " + check.status));
    const bodyDiv = el("div", "", "proofDetail");
    bodyDiv.append(el("p", check.summary));
    if (check.details && Object.keys(check.details).length) {
      const pre = el("pre", JSON.stringify(check.details, null, 2), "mono");
      pre.style.fontSize = "11px";
      pre.style.marginTop = "6px";
      pre.style.whiteSpace = "pre-wrap";
      bodyDiv.append(pre);
    }
    det.append(sum, bodyDiv);
    list.append(det);
  }
  panel.append(list);

  if (proof.charges) {
    const br = el("div", "", "breakdown");
    br.append(
      makeBreakdownRow("Subtotal", money(proof.charges.subtotal_inr)),
      makeBreakdownRow("Delivery fee (simulated)", money(proof.charges.delivery_fee_inr)),
      makeBreakdownRow("Taxes (simulated)", money(proof.charges.taxes_inr)),
      makeBreakdownRow("Grand total", money(proof.charges.grand_total_inr), true)
    );
    panel.append(br);
  }

  panel.append(el("div", proof.disclaimer, "proofDisclaimer"));
}

async function refreshProof() {
  if (!token) return;
  try {
    const revision = cart.revision;
    const proof = await api("cart/proof");
    if (revision === cart.revision) renderProof(cart.items.length ? proof : null);
  } catch (err) {
    renderProof(null);
  }
}

function makeBreakdownRow(label, value, isTotal = false) {
  const row = el("div", "", isTotal ? "bRow total" : "bRow");
  row.append(el("span", label), el("span", value));
  return row;
}

/* ---------------- SMART CART & GENIE LIVE ---------------- */
function hasSuspectGluten(item) {
  return !(item.allergens || []).includes("gluten") && SUSPECT_GLUTEN_RE.test(item.name || "");
}

function renderCart(next) {
  if (cart && next.revision < cart.revision) return;
  if (cart.revision !== next.revision) {
    currentProof = null;
    for (const actions of $$("#thread .confirmBox[data-revision]")) {
      if (Number(actions.dataset.revision) < next.revision) {
        actions.querySelectorAll("button").forEach(b => b.disabled = true);
        actions.querySelector(".confirmLabel").textContent = "Earlier preview · cart has changed";
      }
    }
  }
  cart = next;
  const lines = $("#lines"), totals = $("#totals");
  lines.replaceChildren();
  totals.replaceChildren();
  const qtyCount = cart.items.reduce((a, i) => a + i.quantity, 0);
  const countEl = $("#count"), mobileBadge = $("#mobileCart b");
  const prevCount = Number(mobileBadge.textContent || 0);
  countEl.textContent = mobileBadge.textContent = qtyCount;
  if (prevCount !== qtyCount && cart.revision > 0) {
    for (const node of [countEl, mobileBadge]) {
      node.classList.remove("bump");
      void node.offsetWidth;
      node.classList.add("bump");
    }
  }
  $("#clear").hidden = !cart.items.length;

  if (!cart.items.length) {
    showPairNext();
    const empty = el("div", "", "empty");
    empty.innerHTML = '<svg><use href="/assets/art.svg#bag"/></svg><strong class="serif">Nothing in here yet</strong><p>Ask Genie for a dish or explore verified local menus.</p>';
    empty.append(action("Find food", () => switchView("discover"), "secondary"));
    lines.append(empty);
    refreshProof();
    return;
  }

  for (const i of cart.items) {
    const row = el("div", "", "cartItem");
    const top = el("div", "", "cartItemTop");
    const desc = el("div");
    desc.append(el("b", i.name), el("small", i.restaurant_name + " · " + i.eta_minutes + " min · Spice " + i.spice_level + "/5"));
    top.append(foodImage(i), desc, el("span", money(i.subtotal), "cartItemPrice"));

    const badges = el("div", "", "badgeRow");
    badges.append(el("span", nameFor(i.veg_type), "miniBadge " + i.veg_type));
    if (i.allergens?.length) {
      for (const a of i.allergens) badges.append(el("span", nameFor(a), "miniBadge"));
    } else {
      badges.append(el("span", "No listed allergens (unverified)", "miniBadge warn"));
    }
    if (hasSuspectGluten(i)) {
      badges.append(el("span", "⚠ Unverified gluten?", "miniBadge warn"));
    }

    const actions = el("div", "", "cartActions");
    const step = el("div", "", "stepper");
    const setQty = n => send("Set " + i.id + " to " + n);
    step.append(action("−", () => setQty(i.quantity - 1), ""), el("b", String(i.quantity)), action("+", () => setQty(i.quantity + 1), ""));
    const links = el("div", "", "cartItemLinks");
    if (i.spice_level > 0) links.append(action("Milder", () => send("Swap " + i.id + " for something less spicy"), "linkBtn"));
    links.append(action("Remove", () => setQty(0), "dangerLink"));
    actions.append(step, links);

    row.append(top, badges, actions);
    lines.append(row);
  }

  const br = el("div", "", "breakdown");
  br.append(
    makeBreakdownRow("Subtotal", money(cart.total)),
    makeBreakdownRow("Delivery fee (simulated)", "₹0"),
    makeBreakdownRow("Taxes (simulated)", "₹0"),
    makeBreakdownRow("Total", money(cart.total), true)
  );
  totals.append(br);

  const proofStrip = el("button", "", "proofMiniStrip " + (currentProof?.overall || "unknown"));
  proofStrip.type = "button";
  proofStrip.append(
    el("span", currentProof ? "Proof: " + overallLabel(currentProof.overall) : "Inspect Proof-Carrying Evidence"),
    el("span", "View →")
  );
  proofStrip.onclick = () => switchRail("proof");
  totals.append(proofStrip);

  totals.append(action("Invite friends to add dishes", inviteFriends, "linkBtn groupLink"));
  totals.append(action("Review order", () => send("Review order"), "primary wide"));
  showPairNext();
  refreshProof();
}

function renderOrders(next) {
  const tracking = $("#tracking");
  tracking.replaceChildren();
  const activeOrders = next.filter(o => !["CANCELLED", "DELIVERED"].includes(o.status));
  $("#orderDot").hidden = !activeOrders.length;

  for (const order of next) {
    const previous = orders.find(o => o.order_id === order.order_id);
    if (historyReady && previous && previous.status !== order.status && !(busy && order.status === "CANCELLED")) {
      $("#thread").append(el("div", order.order_id + " · " + nameFor(order.status), "tracePill ok"));
      scrollFeed();
    }
    if (!activeOrders.includes(order)) continue;

    const card = el("div", "", "orderCard");
    const head = el("div", "", "orderCardHead");
    head.append(el("b", nameFor(order.status)), el("span", order.order_id + " · " + money(order.cart.total)));
    card.append(head);

    const idx = ORDER_STATES.indexOf(order.status);
    const bar = el("div", "", "trackSteps");
    ORDER_STATES.forEach((st, n) => {
      const cls = n < idx ? "trackDot done" : n === idx ? "trackDot current" : "trackDot";
      bar.append(el("div", "", cls));
    });
    const labels = el("div", "", "trackLabels");
    labels.append(el("span", "Placed"), el("span", "Prep"), el("span", "On way"), el("span", "Delivered"));
    card.append(bar, labels);

    if (["PLACED", "ACCEPTED"].includes(order.status)) {
      card.append(action("Cancel order", () => send("Cancel " + order.order_id), "dangerLink"));
    }
    card.prepend(foodImage(order.cart.items[0]));
    tracking.append(card);
  }
  historyReady = true;
  orders = next;
}

async function sync() {
  const [current, latest] = await Promise.all([api("cart"), api("orders")]);
  renderCart(current);
  renderOrders(latest);
}

async function watch() {
  const ctrl = new AbortController();
  connection?.abort();
  connection = ctrl;
  while (!ctrl.signal.aborted && sessionStorage.token) {
    try {
      const r = await request("events", "GET", undefined, ctrl.signal);
      await readStream(r, data => {
        renderCart(data.cart);
        renderOrders(data.orders);
      });
    } catch {
      if (ctrl.signal.aborted) return;
      if (!sessionStorage.token) { toast("Session ended. Refresh to sign in."); return; }
    }
    await new Promise(resolve => setTimeout(resolve, 2500));
  }
}

/* ---------------- CHAT & STREAMING ---------------- */
function scrollFeed() { $("#feed").scrollTop = $("#feed").scrollHeight; }

function optionCard(item, qty = 1) {
  const card = el("div", "", "optionCard"), desc = el("div");
  desc.append(
    el("b", item.name + " · " + money(item.price)),
    el("small", item.restaurant_name + " · " + item.eta_minutes + " min · ★ " + item.rating),
    el("small", nameFor(item.veg_type) + " · Spice " + item.spice_level + "/5 · " +
      (item.allergens?.length ? item.allergens.map(nameFor).join(", ") : "No listed allergens (unverified)"))
  );
  card.append(foodImage(item),desc, action("Add " + qty, () => addDish(item,qty)));
  return card;
}

function reviewFacts(draft, proof) {
  const panel = el("div", "", "reviewFacts");
  const byId = Object.fromEntries(proof.checks.map(c => [c.id, c]));
  const cap = byId.budget.details.effective_limit_inr;
  const eta = byId.delivery_eta.details;
  const prep = Math.max(...draft.items.map(i => i.prep_minutes));
  panel.append(el("b", money(draft.total) + " of " + money(cap) + " · " + nameFor(byId.dietary.details.required_diet)));
  panel.append(el("span", prep + " min prep + " + (draft.eta_minutes - prep) + " min travel" +
    (eta.coordinate_source === "city_centre" ? " · city centre estimate" : " · your coordinates")));
  panel.append(el("small", byId.allergens.summary + " Cross-contact is unknown."));
  panel.append(el("small", draft.items.map(i => i.quantity + " × " + i.id).join(" · ")));
  return panel;
}

function explainMatch(info) {
  const detail = el("details", "", "match");
  const count = info.steps?.at(-1)?.remaining ?? 0;
  detail.append(el("summary", "Why this dish? · " + count + (count === 1 ? " match" : " matches")));
  for (const item of info.steps || []) {
    const row = el("div", "", "filterStep");
    row.append(el("span", item.label), el("b", String(item.remaining)));
    detail.append(row);
  }
  detail.append(el("strong", info.dish));
  detail.append(el("small", info.prep + " min prep + " + info.travel + " min travel · ★ " + info.rating + " · Spice " + info.spice + "/5"));
  return detail;
}

function recordInspectorEntry(event, turnMode, fallbackReason, promptText) {
  inspectorLog.unshift({
    ts: new Date().toLocaleTimeString(),
    prompt: promptText.slice(0, 80),
    name: event.name,
    summary: event.summary,
    ms: event.ms,
    validation: event.validation || (event.ok ? "ok" : "blocked"),
    args: event.args || {},
    result_preview: event.result_preview || {},
    mode: turnMode,
    fallback_reason: fallbackReason || null,
  });
  if (inspectorLog.length > 100) inspectorLog.length = 100;
  const badge = $("#inspectorBadge");
  badge.hidden = !inspectorLog.length;
  badge.textContent = String(inspectorLog.length);
  if ($("#view-inspector").classList.contains("active")) renderInspector();
}

async function send(message) {
  message = message.trim();
  if (!message || busy || !token) return;
  busy = true;
  modal.close();
  switchView("genie");
  $("#side").classList.remove("show");
  switchRail("cart");
  $("#welcome").hidden = true;
  $("#send").disabled = true;
  $("#side").classList.add("isUpdating");
  $$("#thread .actions button, #thread .optionCard button").forEach(b => (b.disabled = true));

  const thread = $("#thread");
  const visibleText = readableCommand(message);
  thread.append(el("div", visibleText, "mine"));
  const block = el("div", "", "theirs");
  block.innerHTML = '<svg class="logo"><use href="/assets/art.svg#genie"/></svg><div class="bubble"><div class="traceBar"><span class="tracePill">Checking MCP tools…</span></div><div class="answer"></div></div>';
  thread.append(block);
  scrollFeed();

  const bubble = block.querySelector(".bubble");
  const traceBar = block.querySelector(".traceBar");
  const answer = block.querySelector(".answer");
  const turnEvents = [];
  let finished = false;

  try {
    const response = await request("chat", "POST", { message });
    await readStream(response, event => {
      if (event.type === "tool") {
        turnEvents.push(event);
        traceBar.replaceChildren(
          el("span", event.name + " · " + event.ms + " ms · " + (event.ok ? "complete" : "blocked"), "tracePill")
        );
      } else if (event.type === "delta") {
        answer.textContent += event.text;
      } else if (event.type === "done") {
        finished = true;
        answer.textContent = event.text;
        const mode = event.usage?.mode || "local";
        const fb = event.usage?.fallback_reason || null;
        traceBar.replaceChildren();
        if (turnEvents.length) {
          for (const te of turnEvents) recordInspectorEntry(te, mode, fb, visibleText);
          const totalMs = Math.round(event.inspector?.total_tool_ms || turnEvents.reduce((a, t) => a + t.ms, 0));
          const insBtn = action(
            turnEvents.length + " tool" + (turnEvents.length === 1 ? "" : "s") + " · " + totalMs + " ms",
            () => switchView("inspector"),
            "tracePill"
          );
          traceBar.append(insBtn);
        }
        const modeLabel = mode === "gemini"
          ? "Gemini multi-turn"
          : mode === "fallback"
          ? "Local fallback" + (fb ? " (" + fb + ")" : "")
          : mode === "model"
          ? "Model assisted"
          : "Local rules";
        traceBar.append(el("span", modeLabel, "tracePill " + (mode === "gemini" ? "ok" : mode === "fallback" ? "warn" : "")));

        if (event.proof) {
          renderProof(event.proof);
          const pClass = overallClass(event.proof.overall);
          traceBar.append(action(overallLabel(event.proof.overall), () => openTray("proof"), "tracePill " + (pClass === "pass" ? "ok" : pClass === "fail" ? "bad" : "warn")));
        }

        if (event.cart?.items?.length && ["preview","reconfirm"].includes(event.kind)) {
          const photos=el("div","","chatPhotos");
          for(const d of event.cart.items) photos.append(foodImage(d,"receiptPhoto",true));
          answer.before(photos);
        }
        if (event.explanation) bubble.append(explainMatch(event.explanation));
        if (event.options?.length) {
          for (const item of event.options) bubble.append(optionCard(item, event.quantity || 1));
        }
        if (["preview", "reconfirm"].includes(event.kind)) {
          const confirmBox = el("div", "", "confirmBox" + (event.kind === "reconfirm" ? " reconfirm" : ""));
          confirmBox.dataset.revision = event.cart.revision;
          const label = event.kind === "reconfirm"
            ? "Double confirmation required · Total exceeds ₹2,000"
            : "Ready for your approval · No order placed yet";
          confirmBox.append(el("small", label, "confirmLabel"));
          if (event.proof) confirmBox.append(reviewFacts(event.cart, event.proof));
          const actions = el("div", "", "actions");
          actions.append(
            action(event.kind === "preview" ? "Yes, place order" : "Yes, confirm again", () => send("yes"), "primary"),
            action("No, keep cart", () => send("no"))
          );
          confirmBox.append(actions);
          bubble.append(confirmBox);
        }
        if (talking && window.speechSynthesis) {
          speechSynthesis.cancel();
          const voice = new SpeechSynthesisUtterance(event.text);
          voice.lang = "en-IN";
          speechSynthesis.speak(voice);
        }
      }
      scrollFeed();
    });
    if (!finished) throw new Error("Stream interrupted. Check your orders before retrying.");
  } catch (error) {
    toast(error.message);
  } finally {
    try { await sync(); } catch (error) { toast(error.message); }
    busy = false;
    $("#side").classList.remove("isUpdating");
    showPairNext();
    $("#send").disabled = false;
    scrollFeed();
  }
}

$("#compose").onsubmit = e => {
  e.preventDefault();
  if (busy || !token) return;
  send(box.value);
  box.value = "";
  box.style.height = "auto";
};
box.oninput = () => {
  box.style.height = "auto";
  const nextH = Math.min(box.scrollHeight, 110);
  box.style.height = nextH + "px";
  box.style.overflowY = box.scrollHeight > 110 ? "auto" : "hidden";
};
box.onkeydown = e => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    $("#compose").requestSubmit();
  }
};
$("#clear").onclick = () => send("Clear cart");
$("#browse").onclick = () => switchView("menus");

const hour = Number(new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Kolkata", hour: "2-digit", hourCycle: "h23" }).format());
const meal = hour < 11 ? "breakfast" : hour < 16 ? "lunch" : hour < 19 ? "snack" : "dinner";
$("#meal").textContent = "A light " + meal;
$("#meal").parentElement.dataset.prompt = "Show me a light vegetarian " + meal + " under ₹350";
$$("[data-prompt]").forEach(b => (b.onclick = () => send(b.dataset.prompt)));

function skeletonGrid(count = 8) {
  const frag = document.createDocumentFragment();
  for (let i = 0; i < count; i++) {
    const card = el("div", "", "skeletonCard");
    card.setAttribute("aria-hidden", "true");
    card.append(el("div", "", "skeleton skeletonPhoto"), el("div", "", "skeleton skeletonLine lg"), el("div", "", "skeleton skeletonLine sm"));
    frag.append(card);
  }
  return frag;
}

/* ---------------- MENUS VIEW ---------------- */
async function loadMenus() {
  const container = $("#menuContent");
  const version = ++menuVersion;
  container.replaceChildren(skeletonGrid(8));
  try {
    const q = encodeURIComponent($("#menuSearch").value.trim());
    const sort = $("#menuSort").value;
    const res = await api(`restaurants?limit=20&sort_by=${sort}${q ? "&query=" + q : ""}`);
    if (version!==menuVersion) return;
    menuRestaurants = res.restaurants || [];
    if(!menuRestaurants.some(r=>r.cuisine===selectedCuisine)) selectedCuisine="All";
    renderCuisinePills();
    renderMenusGrid();
  } catch (err) {
    if (version === menuVersion) container.replaceChildren(el("div", err.message, "emptyStateCard"));
  }
}

function renderCuisinePills() {
  const cuisines = ["All", ...new Set(menuRestaurants.map(r => r.cuisine))].sort((a, b) => a === "All" ? -1 : a.localeCompare(b));
  const row = $("#cuisinePills");
  row.replaceChildren();
  for (const c of cuisines) {
    const b = action(c, () => { selectedCuisine = c; renderCuisinePills(); renderMenusGrid(); }, "pill" + (c === selectedCuisine ? " active" : ""));
    row.append(b);
  }
}

function renderMenusGrid() {
  const container = $("#menuContent");
  container.replaceChildren();
  const list = selectedCuisine === "All" ? menuRestaurants : menuRestaurants.filter(r => r.cuisine === selectedCuisine);
  if (!list.length) {
    const empty = el("div", "", "emptyStateCard");
    empty.append(el("strong", "No matching open kitchens"), el("p", "Try adjusting your search or profile filters."));
    container.append(empty);
    return;
  }
  const activeQuery = $("#menuSearch").value.trim();
  const visible = list.filter(r => r.dishes?.length);
  visible.forEach((r, idx) => {
    const card = kitchenCard(r, idx);
    if (activeQuery && r.match_kind && r.match_kind !== "dish") {
      const label = r.match_kind === "restaurant" ? "Matched kitchen name" : r.match_kind === "cuisine" ? "Matched cuisine" : "Matched ID";
      const badge = el("span", label, "miniBadge warn");
      badge.style.marginTop = "6px";
      badge.style.alignSelf = "flex-start";
      card.append(badge);
    }
    container.append(card);
  });
}

async function openKitchenMenu(id) {
  clearTimeout(searchDebounce);
  const version=++menuVersion;
  const container = $("#menuContent");
  container.replaceChildren(el("div","Opening kitchen…","emptyStateCard"));
  try {
    const res=await api("restaurants/"+encodeURIComponent(id)+"/menu");
    if(version!==menuVersion) return;
    const row=el("div","","menuBackRow");
    row.append(action("← All kitchens",()=>{selectedCuisine="All";$("#menuSearch").value="";loadMenus();},"secondary"),
      el("h3",res.restaurant.name + " · " + res.restaurant.cuisine + " · ★ " + res.restaurant.rating,"serif"));
    const grouped=new Map();
    for(const d of res.dishes) {
      thumbs.set(d.id,d);
      const key=foodKey(d.name);
      if(!grouped.has(key)) grouped.set(key,[]);
      grouped.get(key).push(d);
    }
    container.replaceChildren(row);
    for (const group of grouped.values()){
      group.sort((a,b)=>a.price-b.price||a.eta_minutes-b.eta_minutes);
      container.append(foodCard(group[0],group));
    }
    if(!grouped.size)container.append(notice("No listings match your current profile."));
  } catch(err){if(version===menuVersion)container.replaceChildren(notice(err.message,()=>openKitchenMenu(id)));}
}

let searchDebounce;
$("#menuSearch").oninput = () => { menuVersion++; selectedCuisine = "All"; clearTimeout(searchDebounce); searchDebounce = setTimeout(loadMenus, 220); };
$("#menuSort").onchange = loadMenus;

/* ---------------- GENIE INTELLIGENCE INSPECTOR ---------------- */
$$("[data-ins-filter]").forEach(b => {
  b.onclick = () => {
    inspectorFilter = b.dataset.insFilter;
    $$("[data-ins-filter]").forEach(x => x.classList.toggle("active", x === b));
    renderInspector();
  };
});
$("#clearInspector").onclick = () => {
  inspectorLog = [];
  $("#inspectorBadge").hidden = true;
  renderInspector();
};

function renderInspector() {
  const kpis = $("#inspectorKpis");
  kpis.replaceChildren();
  const totalMs = inspectorLog.reduce((a, x) => a + Number(x.ms || 0), 0);
  const blocked = inspectorLog.filter(x => x.validation !== "ok").length;
  const maxMs = Math.max(10, ...inspectorLog.map(x => Number(x.ms || 0)));

  kpis.append(
    kpiCard("Planner Mode", serverStatus.ai_mode === "gemini" ? "Gemini" : "Local", serverStatus.model_name || "Rule-based MCP client"),
    kpiCard("MCP Tools", "8 typed", "Streamable HTTP · DNS protected", "good"),
    kpiCard("Session Calls", String(inspectorLog.length), blocked + " blocked", blocked ? "warn" : ""),
    kpiCard("Tool Time", Math.round(totalMs) + " ms", inspectorLog.length ? "Avg " + Math.round(totalMs / inspectorLog.length) + " ms" : "No calls yet")
  );

  const filtered = inspectorLog.filter(e => inspectorFilter === "all" ? true : inspectorFilter === "ok" ? e.validation === "ok" : e.validation !== "ok");
  $("#inspectorCountLabel").textContent = filtered.length + " execution" + (filtered.length === 1 ? "" : "s") + " shown";
  const list = $("#inspectorList");
  list.replaceChildren();
  if (!filtered.length) {
    const empty = el("div", "", "emptyStateCard");
    empty.append(
      el("strong", "No tool executions logged yet"),
      el("p", "Send a request in Genie to inspect live MCP calls, latency, validation status, and sanitized arguments."),
      action("Run sample query", () => send("Something spicy under ₹300, within 30 minutes, no peanuts"), "primary")
    );
    list.append(empty);
    return;
  }

  for (const entry of filtered) {
    const card = el("article", "", "insCard");
    const head = el("div", "", "insHead");
    head.append(
      el("span", entry.name, "insTool" + (entry.validation === "ok" ? "" : " blocked")),
      el("span", entry.validation === "ok" ? "VALIDATED OK" : "BLOCKED", "statusTag " + (entry.validation === "ok" ? "pass" : "fail")),
      el("span", entry.ms + " ms", "insMeta")
    );
    const bar = el("div", "", "insBarTrack");
    const fill = el("div", "", "insBarFill");
    fill.style.width = Math.min(100, Math.max(6, (Number(entry.ms || 0) / maxMs) * 100)) + "%";
    bar.append(fill);
    head.append(bar, el("span", entry.mode + (entry.fallback_reason ? " (" + entry.fallback_reason + ")" : ""), "kindBadge " + (entry.mode === "gemini" ? "gemini" : entry.mode === "fallback" ? "historical" : "latest")));
    head.append(el("span", entry.ts + " · \"" + entry.prompt + "\"", "insMeta"));

    const grid = el("div", "", "insGrid");
    const inBox = el("div", "", "insBox");
    inBox.append(el("small", "Sanitized input"), el("pre", JSON.stringify(entry.args, null, 2)));
    const outBox = el("div", "", "insBox");
    outBox.append(el("small", "Sanitized output"), el("pre", JSON.stringify(entry.result_preview, null, 2)));
    grid.append(inBox, outBox);
    const detail = el("details", "", "callDetails");
    detail.append(el("summary",entry.summary ? "View trace · "+entry.summary : "View tool inputs and results"),grid);
    card.append(head, detail);
    list.append(card);
  }
}

function kpiCard(label, value, sub, cls = "") {
  const box = el("div", "", "kpi " + cls);
  box.append(el("label", label), el("strong", value), el("small", sub));
  return box;
}

/* ---------------- GENIE EVAL LAB ---------------- */
$("#refreshEval").onclick = () => { evalData = null; loadEvalLab(); };
$("#evalRunSelect").onchange = e => { selectedEvalId = e.target.value; renderEvalRun(); };
$$("[data-case-filter]").forEach(b => {
  b.onclick = () => {
    evalCaseFilter = b.dataset.caseFilter;
    $$("[data-case-filter]").forEach(x => x.classList.toggle("active", x === b));
    renderEvalTable();
  };
});

async function loadEvalLab() {
  if (!evalData) {
    try { evalData = await api("eval/results"); }
    catch (err) { toast(err.message); return; }
  }
  const sel = $("#evalRunSelect");
  sel.replaceChildren();
  for (const run of evalData.runs || []) {
    const labels = {"phase3":"Local rules · Phase 3","gemini-phase3":"Archived Gemini V1","gemini-phase3-v2":"Archived Gemini V2"};
    if (labels[run.id]) run.label = labels[run.id];
    sel.add(new Option(run.label, run.id));
  }
  if (!selectedEvalId || !(evalData.runs || []).some(r => r.id === selectedEvalId)) {
    selectedEvalId = evalData.runs?.find(r=>r.id==="submission")?.id || evalData.runs?.[0]?.id || null;
  }
  if (selectedEvalId) sel.value = selectedEvalId;
  renderEvalRun();
}

function renderEvalRun() {
  const run = (evalData?.runs || []).find(r => r.id === selectedEvalId);
  if (!run) return;
  const s = run.summary || {};
  const banner = $("#evalRunBanner");
  banner.replaceChildren();
  banner.append(
    el("span", run.label + " · source: results/" + run.file),
    el("span", run.kind, "kindBadge " + run.kind)
  );

  const pct = s.cases ? ((s.successes / s.cases) * 100).toFixed(1) + "%" : "—";
  const kpis = $("#evalKpis");
  const kpiCards = [
    kpiCard("Task Success", `${s.successes}/${s.cases}`, pct + " · " + (s.failed_ids?.length || 0) + " failed", s.violations ? "warn" : "good"),
    kpiCard("Violations", String(s.violations ?? 0), "Diet, allergen, budget, ETA, injection", s.violations ? "bad" : "good"),
    kpiCard("Mean / p95 Latency", `${s.avg_ms} ms`, `p95 ${s.p95_ms} ms (excl. throttle wait)`),
    kpiCard("Avg MCP Calls", String(s.avg_calls), "Per case incl. confirmation turns"),
    kpiCard("Cost (USD)", s.cost_usd === null ? "N/A" : "$" + s.cost_usd, s.billing_tier === "free_tier_confirmed" ? "Gemini free tier" : run.cases?.[0]?.planner === "local" ? "Built-in local planner" : "Measured model usage"),
  ];
  if (s.gemini_cases !== undefined) {
    kpiCards.push(
      kpiCard("Gemini Executed", `${s.gemini_cases}/${s.cases}`, `${s.fallback_cases || 0} fallback · ${s.local_only_cases || 0} local-only`, s.fallback_cases ? "warn" : "good"),
      kpiCard("Tokens (In / Out)", `${((s.total_input_tokens || 0) / 1000).toFixed(1)}k`, `${(s.total_output_tokens || 0).toLocaleString("en-IN")} out · ${s.total_model_steps || 0} API calls`),
      kpiCard("Throttle Wait", `${s.total_throttle_wait_s ?? 0}s`, `Cap: ${s.rate_limit_cap_rpm || 10} RPM · separate from latency`)
    );
  }
  kpis.replaceChildren(...kpiCards);

  renderOutcomeSvg(run.cases || []);
  renderCompareSvg(evalData.runs || []);
  renderLatencySvg(run.cases || []);
  renderGeminiComparison(evalData);
  renderEvalTable();
}

function makeSvg(w, h) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
  svg.setAttribute("class", "chartSvg");
  return svg;
}
function svgEl(tag, attrs = {}, text) {
  const n = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  if (text !== undefined) n.textContent = text;
  return n;
}

function renderOutcomeSvg(cases) {
  const counts = {};
  for (const c of cases) counts[c.outcome] = (counts[c.outcome] || 0) + 1;
  const entries = Object.entries(counts).sort((a, b) => b[1] - a[1]);
  const h = Math.max(120, entries.length * 36 + 20);
  const max = Math.max(1, ...entries.map(e => e[1]));
  const svg = makeSvg(460, h);
  const colors = { preview: "#21573b", alternative: "#bd3e19", clarify: "#875206", unavailable: "#7c7266", error: "#9e2116" };
  entries.forEach(([label, val], i) => {
    const y = 14 + i * 36;
    const w = (val / max) * 260;
    svg.append(
      svgEl("text", { x: 0, y: y + 16, fill: "#241f1a", "font-size": 12, "font-weight": 700 }, label),
      svgEl("rect", { x: 112, y: y + 2, width: 260, height: 20, rx: 10, fill: "#f2ece0" }),
      svgEl("rect", { x: 112, y: y + 2, width: w, height: 20, rx: 10, fill: colors[label] || "#bd3e19" }),
      svgEl("text", { x: 384, y: y + 16, fill: "#685f54", "font-size": 12, "font-weight": 700 }, `${val} (${((val / cases.length) * 100).toFixed(0)}%)`)
    );
  });
  $("#evalOutcomeChart").replaceChildren(svg);
}

function renderCompareSvg(runs) {
  const h = Math.max(120, runs.length * 42 + 24);
  const svg = makeSvg(460, h);
  runs.forEach((r, i) => {
    const y = 16 + i * 42;
    const pct = r.summary?.cases ? (r.summary.successes / r.summary.cases) * 100 : 0;
    const barW = (pct / 100) * 185;
    const color = r.kind === "gemini" ? "#bd3e19" : r.kind === "latest" ? "#21573b" : "#875206";
    svg.append(
      svgEl("text", { x: 0, y: y + 16, fill: "#241f1a", "font-size": 11.5, "font-weight": 700 }, r.file.replace(".json", "")),
      svgEl("rect", { x: 138, y: y + 3, width: 185, height: 18, rx: 9, fill: "#f2ece0" }),
      svgEl("rect", { x: 138, y: y + 3, width: barW, height: 18, rx: 9, fill: color }),
      svgEl("text", { x: 333, y: y + 16, fill: "#241f1a", "font-size": 11.5, "font-weight": 700 }, `${pct.toFixed(0)}% · ${r.summary?.avg_ms ?? 0}ms`)
    );
  });
  $("#evalCompareChart").replaceChildren(svg);
}

function renderLatencySvg(cases) {
  const vals = cases.map(c => Number(c.latency_ms || 0));
  const max = Math.max(1, ...vals);
  const bins = 8;
  const step = Math.ceil(max / bins);
  const hist = Array(bins).fill(0);
  vals.forEach(v => { hist[Math.min(bins - 1, Math.floor(v / step))]++; });
  const peak = Math.max(1, ...hist);
  const svg = makeSvg(460, 175);
  hist.forEach((count, i) => {
    const bh = (count / peak) * 110;
    const x = 18 + i * 54;
    svg.append(
      svgEl("rect", { x, y: 132 - bh, width: 36, height: Math.max(3, bh), rx: 6, fill: "#bd3e19", opacity: 0.88 }),
      svgEl("text", { x: x + 18, y: 126 - bh, fill: "#241f1a", "text-anchor": "middle", "font-size": 11, "font-weight": 700 }, String(count)),
      svgEl("text", { x: x + 18, y: 152, fill: "#685f54", "text-anchor": "middle", "font-size": 10 }, `${i * step}`)
    );
  });
  svg.append(svgEl("text", { x: 230, y: 170, fill: "#685f54", "text-anchor": "middle", "font-size": 10.5 }, "Latency bucket start (ms)"));
  $("#evalLatencyChart").replaceChildren(svg);
}

function renderGeminiComparison(data) {
  const host = $("#geminiCompareBody");
  host.replaceChildren();
  if (!data?.gemini_available) {
    const box = el("div", "", "unavailableBox");
    box.append(
      el("strong", "Status: Unavailable (not yet measured)"),
      el("p", data?.gemini_note || "No Gemini evaluation run found in results/."),
      el("p", "To generate a real comparison without committing secrets, create a local .env file and run:"),
      el("pre", "MODEL_NAME=gemini-2.5-flash\nMODEL_KEY=your_private_key\n# Then run eval against an isolated server -> results/gemini-run.json")
    );
    host.append(box);
    return;
  }
  const gemRuns = data.runs.filter(r => r.kind === "gemini").sort((a, b) => a.file.localeCompare(b.file));
  const l = data.runs.find(r => r.kind === "latest") || data.runs.find(r => r.kind !== "gemini") || data.runs[0];
  const ls = l.summary || {};
  const colLabel = r => r.file.includes("v2") ? "Archived Gemini V2" : r.file === "gemini-phase3.json" ? "Archived Gemini V1" : r.file.replace(".json", "");
  const tbl = el("table");
  const headCells = [`<th>Metric</th>`, `<th>Local (${l.file.replace(".json", "")})</th>`, ...gemRuns.map(r => `<th>${colLabel(r)}</th>`)].join("");
  const fbText = s => s.fallback_reasons && Object.keys(s.fallback_reasons).length
    ? Object.entries(s.fallback_reasons).map(([k, v]) => `${k}: ${v}`).join(", ")
    : "none";
  const pctStr = s => s.cases ? `${s.successes}/${s.cases} (${((s.successes / s.cases) * 100).toFixed(1)}%)` : "—";
  const splitStr = s => {
    if (s.gemini_successes !== undefined) {
      return `G:${s.gemini_successes}/${s.gemini_cases} · F:${s.fallback_successes}/${s.fallback_cases} · L:${s.local_only_successes}/${s.local_only_cases}`;
    }
    return `${s.gemini_cases ?? "—"} / ${s.fallback_cases ?? 0} / ${s.local_only_cases ?? 0}`;
  };
  const bodyRows = [
    ["Overall success", `<td class="mono">${pctStr(ls)}</td>`, ...gemRuns.map(r => `<td class="mono">${pctStr(r.summary || {})}</td>`)],
    ["Direct / Fallback / Local", `<td>All local rules</td>`, ...gemRuns.map(r => `<td class="mono">${splitStr(r.summary || {})}</td>`)],
    ["Fallback reasons", `<td>none</td>`, ...gemRuns.map(r => `<td>${fbText(r.summary || {})}</td>`)],
    ["Violations", `<td class="mono">${ls.violations}</td>`, ...gemRuns.map(r => `<td class="mono">${(r.summary || {}).violations}</td>`)],
    ["Mean / p95 latency", `<td class="mono">${ls.avg_ms} / ${ls.p95_ms} ms</td>`, ...gemRuns.map(r => `<td class="mono">${(r.summary || {}).avg_ms} / ${(r.summary || {}).p95_ms} ms</td>`)],
    ["Avg MCP calls", `<td class="mono">${ls.avg_calls}</td>`, ...gemRuns.map(r => `<td class="mono">${(r.summary || {}).avg_calls}</td>`)],
    ["Tokens (in / out)", `<td>0 / 0</td>`, ...gemRuns.map(r => `<td class="mono">${((r.summary || {}).total_input_tokens ?? 0).toLocaleString("en-IN")} / ${((r.summary || {}).total_output_tokens ?? 0).toLocaleString("en-IN")}</td>`)],
    ["HTTP attempts / retries", `<td>0 / 0</td>`, ...gemRuns.map(r => `<td class="mono">${(r.summary || {}).total_http_attempts ?? (r.summary || {}).total_model_steps ?? "—"} / ${(r.summary || {}).total_retries ?? 0}</td>`)],
    ["Throttle wait", `<td>0s</td>`, ...gemRuns.map(r => `<td class="mono">${(r.summary || {}).total_throttle_wait_s ?? 0}s</td>`)],
    ["Cost (USD)", `<td class="mono">$${ls.cost_usd}</td>`, ...gemRuns.map(r => `<td class="mono">${r.summary?.cost_usd == null ? "N/A" : "$" + r.summary.cost_usd}</td>`)],
  ];
  tbl.innerHTML = `<thead><tr>${headCells}</tr></thead><tbody>${bodyRows.map(r => `<tr><td>${r[0]}</td>${r.slice(1).join("")}</tr>`).join("")}</tbody>`;
  const wrap = el("div", "", "tableWrap");
  wrap.append(tbl);
  host.append(wrap);
  for (const r of gemRuns) {
    if (r.summary?.stopped_early) {
      host.append(el("p", `Note: ${r.file} stopped safely early (${r.summary.stopped_early}) after ${r.summary.cases} cases.`, "error"));
    }
  }
}

function renderEvalTable() {
  const run = (evalData?.runs || []).find(r => r.id === selectedEvalId);
  const tbody = $("#evalTable tbody");
  tbody.replaceChildren();
  if (!run) return;
  const rows = (run.cases || []).filter(c => evalCaseFilter === "all" ? true : evalCaseFilter === "pass" ? c.success : !c.success);
  for (const c of rows) {
    const tr = el("tr");
    tr.append(
      el("td", String(c.id), "mono"),
      (() => { const td = el("td"); td.append(el("span", c.success ? "PASS" : "FAIL", "statusTag " + (c.success ? "pass" : "fail"))); return td; })(),
      el("td", c.outcome),
      el("td", money(c.total), "mono"),
      el("td", (c.violations || []).length ? c.violations.join(", ") : "0"),
      el("td", String((c.tools || []).length)),
      el("td", c.latency_ms + " ms", "mono"),
      el("td", c.planner || "—"),
      el("td", String(c.reply || "").replaceAll("\n", " ").slice(0, 140), "replyCell")
    );
    tbody.append(tr);
  }
}

/* ---------------- MODALS: ORDERS, PROFILE, AUTH ---------------- */
$("#orders").onclick = () => {
  dialog("Order history");
  if (!orders.length) {
    const row = el("div","","historyEmpty");
    row.append(el("p", "Your first simulated order will appear here."),action("Discover dishes",()=>{modal.close();switchView("discover");},"primary"));
    body.append(row);
    return;
  }
  if (orders.some(o => o.status !== "CANCELLED")) {
    body.append(action("Order my usual", () => send("My usual"), "primary wide"));
  }
  for (const o of orders) {
    const row = el("div", "", "historyRow"), desc = el("div");
    desc.append(
      el("b", nameFor(o.status) + " · " + money(o.cart.total)),
      el("small", o.order_id),
      el("small", o.cart.items.map(i => i.quantity + " × " + i.name).join(", "))
    );
    const acts = el("div", "", "cartItemLinks");
    acts.append(action("Track", () => send("Track " + o.order_id), "secondary"));
    if (["PLACED", "ACCEPTED"].includes(o.status)) acts.append(action("Cancel", () => send("Cancel " + o.order_id), "dangerLink"));
    row.append(...o.cart.items.slice(0,1).map(d=>foodImage(d)),desc, acts);
    body.append(row);
  }
};

function preferences() {
  dialog("Delivery profile");
  const form = el("form", "", "stack");
  form.innerHTML =
    '<div class="inline"><label>City<select name="city"></select></label><label>Diet<select name="diet"></select></label></div>' +
    '<label>Delivery address<input name="address" required maxlength="180"></label>' +
    '<div class="inline"><label>Latitude<input type="number" step="any" min="-90" max="90" name="lat"></label><label>Longitude<input type="number" step="any" min="-180" max="180" name="lng"></label></div>' +
    '<small>Leave both coordinates blank to estimate from the city centre.</small>' +
    '<label>Max per order (₹)<input type="number" min="1" max="100000" required name="budget"></label>' +
    '<fieldset><legend>Exclude allergens</legend></fieldset>' +
    '<small>Checks static menu labels only; cross-contact isn’t recorded. Profile changes clear your cart and pending preview.</small>' +
    '<button class="primary">Save profile</button>';
  const fields = form.elements;
  for (const city of ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"]) fields.city.add(new Option(city, city));
  for (const [k, v] of Object.entries(dietLabels)) fields.diet.add(new Option(v, k));
  for (const key of ["diet", "city", "budget", "address", "lat", "lng"]) fields[key].value = profile[key] ?? "";
  fields.city.onchange = () => { fields.lat.value = fields.lng.value = ""; };
  for (const value of ["dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"]) {
    const label = el("label"), check = el("input");
    check.type = "checkbox"; check.name = "allergens"; check.value = value;
    check.checked = profile.allergens.includes(value);
    label.append(check, nameFor(value));
    form.querySelector("fieldset").append(label);
  }
  form.onsubmit = async e => {
    e.preventDefault();
    const fd = new FormData(form), p = Object.fromEntries(fd);
    p.allergens = fd.getAll("allergens");
    p.budget = Number(p.budget);
    for (const k of ["lat", "lng"]) p[k] = p[k] === "" ? null : Number(p[k]);
    try {
      profile = await api("profile", "PUT", p);
      renderProfile();
      await sync();
      if ($("#view-menus").classList.contains("active")) loadMenus();
      modal.close();
      $("#thread").replaceChildren();
      $("#welcome").hidden = false;
      toast("Delivery profile saved.");
    } catch (error) { toast(error.message); }
  };
  body.append(form);
}
$$(".profileBtn").forEach(b => (b.onclick = preferences));

function openAuth(signup = false) {
  dialog(signup ? "Create an account" : "Welcome back");
  const form = el("form", "", "stack");
  form.innerHTML =
    '<label>Email<input type="email" autocomplete="username" name="email" required></label>' +
    '<label>Password<input type="password" name="password" required minlength="10" maxlength="128"></label>';
  form.elements.password.autocomplete = signup ? "new-password" : "current-password";
  form.append(
    el("small", signup ? "Minimum 10 characters. Your current profile preferences will be copied." : "Guest orders stay separate from your signed-in account."),
    el("button", signup ? "Create account" : "Sign in", "primary"),
    action(signup ? "Already registered? Sign in" : "Create an account", () => openAuth(!signup), "linkBtn")
  );
  form.onsubmit = async e => {
    e.preventDefault();
    try {
      const data = Object.fromEntries(new FormData(form));
      if (signup) data.profile = profile;
      const next = await api(signup ? "signup" : "login", "POST", data);
      await api("logout", "POST").catch(() => {});
      sessionStorage.removeItem("twiggySaved");
      sessionStorage.token = next.token;
      sessionStorage.mode = "member";
      location.reload();
    } catch (error) { toast(error.message); }
  };
  body.append(form);
}
$("#auth").onclick = async () => {
  if (authMode === "guest") return openAuth();
  try { await api("logout", "POST"); } catch (error) { toast(error.message); return; }
  sessionStorage.removeItem("twiggySaved");
  sessionStorage.removeItem("token");
  sessionStorage.removeItem("mode");
  location.reload();
};

/* ---------------- SPEECH ---------------- */
$("#listen").onclick = () => {
  if (!window.speechSynthesis) return toast("Your browser doesn’t support speech playback.");
  talking = !talking;
  $("#listen").setAttribute("aria-pressed", String(talking));
  if (!talking) speechSynthesis.cancel();
  toast(talking ? "Reading new replies aloud" : "Voice replies off");
};
$("#micBtn").onclick = () => {
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!Recognition) return toast("Speech input isn’t available here. You can still type.");
  const recognizer = new Recognition();
  recognizer.lang = "en-IN";
  recognizer.onstart = () => $("#micBtn").classList.add("active");
  recognizer.onend = () => $("#micBtn").classList.remove("active");
  recognizer.onerror = () => toast("Couldn’t hear you. Check microphone permission.");
  recognizer.onresult = e => {
    box.value = e.results[0][0].transcript.slice(0, 500);
    box.oninput();
    box.focus();
  };
  recognizer.start();
};

/* ---------------- INIT ---------------- */
async function init() {
  loadStatus();
  try {
    if (token) {
      try { profile = await api("profile"); }
      catch { token = null; }
    }
    if (!token) {
      authMode = "guest";
      token = (await api("guest", "POST")).token;
      profile = await api("profile");
      sessionStorage.token = token;
    }
    renderProfile();
    await sync();
    watch();
    readInvitation();
  } catch (error) {
    toast(error.message + " Refresh to reconnect.");
  }
}
window.addEventListener("DOMContentLoaded",init);
