"use strict";
// All server text is inserted with textContent (never innerHTML): restaurant data is untrusted.
const $ = (s, el = document) => el.querySelector(s);
const ALLERGENS = ["dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"];
const STEPS = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];
let token = null, me = null, signingUp = false, busy = false, events = null;
try { token = localStorage.getItem("tg_token"); } catch {}

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter(c => c !== null && c !== undefined));
  return node;
}
const rupees = n => "₹" + n;

async function api(path, options = {}) {
  const headers = { "Content-Type": "application/json", ...(token ? { Authorization: "Bearer " + token } : {}) };
  const res = await fetch("/api" + path, { ...options, headers });
  if (res.status === 204) return null;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (res.status === 401 && me) signOut();
    throw new Error(typeof data.detail === "string" ? data.detail : "Please check the form and try again.");
  }
  return data;
}

// ---------- auth and profile ----------
async function fillProfileFields(container, values) {
  container.replaceChildren($("#profile-fields").content.cloneNode(true));
  const cities = await api("/cities");
  $("[name=city]", container).append(...cities.map(c => el("option", { value: c, textContent: c })));
  $("[data-allergens]", container).append(...ALLERGENS.map(a =>
    el("label", {}, el("input", { type: "checkbox", name: "allergen", value: a }), " " + a.replace("_", " "))));
  if (values) {
    for (const key of ["name", "city", "address", "diet", "budget", "lat", "lng"]) $(`[name=${key}]`, container).value = values[key];
    container.querySelectorAll("[name=allergen]").forEach(box => box.checked = values.allergens.includes(box.value));
  }
  $("[name=city]", container).onchange = () => { $("[name=lat]", container).value = ""; $("[name=lng]", container).value = ""; };
  $("[data-locate]", container).onclick = () => navigator.geolocation?.getCurrentPosition(p => {
    $("[name=lat]", container).value = p.coords.latitude;
    $("[name=lng]", container).value = p.coords.longitude;
    $("[data-locate]", container).textContent = "Location saved ✓";
  });
}

function readProfile(form) {
  const f = new FormData(form);
  return {
    name: f.get("name"), city: f.get("city"), address: f.get("address"), diet: f.get("diet"), budget: Number(f.get("budget")),
    allergens: f.getAll("allergen"), lat: f.get("lat") ? Number(f.get("lat")) : null, lng: f.get("lng") ? Number(f.get("lng")) : null,
  };
}

$("#auth-toggle").onclick = async () => {
  signingUp = !signingUp;
  $("#auth-title").textContent = signingUp ? "Create account" : "Log in";
  $("#auth-toggle").textContent = signingUp ? "Have an account? Log in" : "New here? Create an account";
  $("#signup-fields").hidden = !signingUp;
  if (signingUp) await fillProfileFields($("#signup-fields"));
  else $("#signup-fields").replaceChildren();
};

$("#auth-form").onsubmit = async e => {
  e.preventDefault();
  const f = new FormData(e.target);
  const body = { email: f.get("email"), password: f.get("password"), ...(signingUp ? readProfile(e.target) : {}) };
  try {
    const res = await api(signingUp ? "/auth/signup" : "/auth/login", { method: "POST", body: JSON.stringify(body) });
    token = res.token;
    try { localStorage.setItem("tg_token", token); } catch {}
    start();
  } catch (err) { $("#auth-error").textContent = err.message; }
};

function signOut() {
  token = me = null;
  events?.abort();
  try { localStorage.removeItem("tg_token"); } catch {}
  location.reload();
}
$("#logout").onclick = async () => { try { await api("/auth/logout", { method: "POST" }); } finally { signOut(); } };
$("#reset").onclick = async () => { await api("/chat", { method: "DELETE" }); $("#log").replaceChildren(); refreshCart(); };

document.querySelectorAll("[data-open]").forEach(b => b.onclick = async () => {
  if (b.dataset.open === "profile") await fillProfileFields($("#profile-form > div"), me);
  else { $("#mcp-url").textContent = location.origin + "/mcp"; $("#mcp-token").textContent = token; }
  $("#" + b.dataset.open).showModal();
});
document.querySelectorAll("[data-close]").forEach(b => b.onclick = () => b.closest("dialog").close());
$("#profile-form").onsubmit = async e => {
  e.preventDefault();
  try {
    me = await api("/me", { method: "PUT", body: JSON.stringify(readProfile(e.target)) });
    $("#profile").close();
    refreshCart();
  } catch (err) { $("#profile .error").textContent = err.message; }
};

// ---------- cart and orders ----------
function renderCart(cart) {
  const box = $("#cart");
  if (!cart.items.length) return box.replaceChildren(el("p", { className: "muted", textContent: "Your cart is empty." }));
  const rows = cart.items.map(i => {
    const change = q => async () => renderCart(await api("/cart/items/" + i.dish_id, { method: "PATCH", body: JSON.stringify({ quantity: q }) }));
    return el("div", {},
      el("div", { className: "row" }, el("span", { textContent: i.name }), el("strong", { textContent: rupees(i.line_total) })),
      el("div", { className: "row" },
        el("span", { className: "muted", textContent: i.allergens.length ? "Allergens: " + i.allergens.join(", ") : "No listed allergens" }),
        el("span", {}, el("button", { textContent: "−", ariaLabel: "One less", onclick: change(i.quantity - 1) }), ` ${i.quantity} `,
          el("button", { textContent: "+", ariaLabel: "One more", onclick: change(Math.min(50, i.quantity + 1)) }))));
  });
  box.replaceChildren(el("p", { className: "muted", textContent: cart.restaurant_name }), ...rows,
    el("div", { className: "row" }, el("strong", { textContent: "Total" }), el("strong", { textContent: rupees(cart.total) })),
    el("p", { className: "muted", textContent: `About ${cart.eta_minutes} min` }));
}
const refreshCart = async () => renderCart(await api("/cart"));

async function refreshOrders() {
  const orders = await api("/orders");
  $("#orders").replaceChildren(...(orders.length ? orders.map(o => el("div", { className: "order" },
    el("div", { textContent: `${o.restaurant_name} · ${rupees(o.total)}` }),
    el("div", { className: "muted", textContent: `${o.order_id} · ${o.status.replaceAll("_", " ").toLowerCase()}` }),
    o.status === "CANCELLED" ? null : el("progress", { max: 5, value: STEPS.indexOf(o.status) + 1 }),
    o.can_cancel ? el("button", { textContent: "Cancel", onclick: async () => {
      try { await api(`/orders/${o.order_id}/cancel`, { method: "POST" }); } catch (err) { say("genie", err.message); }
      refreshOrders();
    } }) : null)) : [el("p", { className: "muted", textContent: "No orders yet." })]));
}

// Server-sent events over fetch, so the bearer token stays in a header.
async function readEvents(res, onEvent) {
  const reader = res.body.getReader(), decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    buffer += decoder.decode(value, { stream: true });
    const parts = buffer.split("\n\n");
    buffer = parts.pop();
    for (const part of parts) if (part.startsWith("data: ")) onEvent(JSON.parse(part.slice(6)));
  }
}

async function watchOrders() {
  events = new AbortController();
  while (token) {
    try {
      const res = await fetch("/api/events", { headers: { Authorization: "Bearer " + token }, signal: events.signal });
      if (!res.ok) return;
      await readEvents(res, o => {
        say("genie", `🛵 Order ${o.order_id} is now ${o.status.replaceAll("_", " ").toLowerCase()}.`);
        refreshOrders();
      });
    } catch { if (events.signal.aborted) return; }
    await new Promise(r => setTimeout(r, 2000));
  }
}

// ---------- chat ----------
function scroll() { $("#log").scrollTop = $("#log").scrollHeight; }
function say(who, text) {
  const node = el("div", { className: "msg " + who, textContent: text });
  $("#log").append(node);
  scroll();
  return node;
}

function previewCard(p) {
  return el("div", { className: "preview" },
    el("strong", { textContent: "Order preview · " + p.cart.restaurant_name }),
    ...p.cart.items.map(i => el("div", { className: "row" }, el("span", { textContent: `${i.quantity} × ${i.name}` }), el("span", { textContent: rupees(i.line_total) }))),
    el("div", { className: "row" }, el("strong", { textContent: "Total" }), el("strong", { textContent: rupees(p.cart.total) })),
    el("div", { className: "muted", textContent: `About ${p.cart.eta_minutes} min to ${p.delivery_address}` }),
    el("div", { className: "actions" },
      el("button", { className: "primary", textContent: "Yes, place it", onclick: () => send("yes") }),
      el("button", { textContent: "No", onclick: () => send("no") })));
}

async function send(message) {
  message = message.trim();
  if (!message || busy) return;
  busy = true;
  document.querySelectorAll(".preview .actions").forEach(a => a.remove());
  say("me", message);
  const summary = el("summary", { textContent: "Working…" });
  const trace = el("details", { className: "trace", open: true }, summary);
  $("#log").append(trace);
  let bubble = null, reply = "", steps = 0;
  try {
    const res = await fetch("/api/chat", { method: "POST", body: JSON.stringify({ message }),
      headers: { "Content-Type": "application/json", Authorization: "Bearer " + token } });
    if (!res.ok) throw new Error(res.status === 429 ? "Slow down a little and try again." : "Could not reach Genie.");
    await readEvents(res, e => {
      if (e.type === "tool_call") {
        steps++;
        trace.append(el("div", { textContent: `→ ${e.name}(${JSON.stringify(e.args)})` }));
      } else if (e.type === "tool_result") {
        trace.append(el("div", { className: e.ok ? "" : "bad", textContent: `  ${e.ok ? "✓" : "✗"} ${e.summary}` }));
      } else if (e.type === "text") {
        // The preview card already shows the preview text.
        reply += e.delta;
        bubble ||= say("genie", "");
        bubble.textContent = reply.split("\n\nOrder preview from")[0].trim();
        if (!bubble.textContent) { bubble.remove(); bubble = null; }
      } else if (e.type === "preview") $("#log").append(previewCard(e.preview));
      else if (e.type === "cart") renderCart(e.cart);
      else if (e.type === "order") refreshOrders();
      else if (e.type === "notice" || e.type === "error") say("genie", e.message);
      else if (e.type === "done") summary.textContent = `${steps} tool call${steps === 1 ? "" : "s"} · ${(e.metrics.latency_ms / 1000).toFixed(1)} s · ${e.metrics.mode}`;
      scroll();
    });
    speak(reply);
  } catch (err) { say("genie", err.message); }
  if (!steps) trace.remove(); else trace.open = false;
  busy = false;
  refreshCart();
}
$("#composer").onsubmit = e => { e.preventDefault(); const t = $("#text"); const v = t.value; if (!busy) t.value = ""; send(v); };

// ---------- voice ----------
function speak(text) {
  if (!$("#speak").checked || !window.speechSynthesis || !text) return;
  speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(text.replaceAll("•", "").replaceAll("₹", "rupees "));
  u.lang = "en-IN";
  speechSynthesis.speak(u);
}
const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
if (!Recognition) $("#mic").hidden = true;
else $("#mic").onclick = () => {
  const r = new Recognition();
  r.lang = "en-IN";
  r.onresult = e => { $("#speak").checked = true; send(e.results[0][0].transcript); };
  r.onend = () => $("#mic").classList.remove("on");
  $("#mic").classList.add("on");
  r.start();
};

async function start() {
  if (!token) return;
  try { me = await api("/me"); } catch { token = null; return; }
  $("#auth").hidden = true; $("#app").hidden = false; $("#nav").hidden = false;
  $("#who").textContent = `${me.name || me.email} · ${me.city}`;
  const ideas = await api("/suggestions");
  $("#ideas").replaceChildren(...ideas.map(t => el("button", { textContent: t, onclick: () => send(t) })));
  refreshCart(); refreshOrders(); watchOrders();
}
start();
