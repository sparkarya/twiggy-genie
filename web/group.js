"use strict";
// A group invitation never carries the host's bearer token. The server limits it
// to adding one portion per accepted request at the host's current kitchen.
async function inviteFriends() {
  if (busy) return toast("Wait for the current request to finish.");
  dialog("Order with friends");
  body.append(el("p", "Pick your first dish to select the kitchen. Friends can add individual servings within your remaining budget. Only you can check out."));
  if (!cart.items.length) {
    body.append(action("Choose a kitchen", () => { modal.close(); switchView("menus"); }, "primary"));
    return;
  }
  const create = action("Create a 15-minute link", async () => {
    create.disabled = true;
    try {
      const info = await api("group/invite", "POST");
      const field = el("input");
      field.readOnly = true;
      field.setAttribute("aria-label", "Group invitation link");
      field.value = location.origin + "/#join=" + info.invite;
      const copy = action("Copy invite link", async () => {
        try {
          await navigator.clipboard.writeText(field.value);
          copy.textContent = "Link copied";
        } catch { field.select(); copy.textContent = "Select and copy the link above"; }
      }, "primary");
      const expires = new Date(info.expires * 1000).toLocaleTimeString([], {hour:"2-digit",minute:"2-digit"});
      if (body.contains(create)) body.replaceChildren(
        el("strong", info.kitchen), el("p", "Share privately. Anyone with this link can add items until " + expires +
          ". Reviewing or changing your cart closes the link. Your address stays private."), field, copy, stop);
      await sync();
    } catch (err) { create.disabled = false; toast(err.message); }
  }, "primary");
  const stop = action("Close any active link", async () => {
    try { await api("group/invite", "DELETE"); modal.close(); toast("Invitations closed."); }
    catch (err) { toast(err.message); }
  }, "secondary");
  body.append(el("small", "A new invite replaces your previous link and cancels any pending confirmation. Review the final cart again before placing the order.", "subtle"), create, stop);
}

async function joinGroup(invite) {
  dialog("Join a group order");
  const loading = el("p", "Checking both profiles and the shared kitchen…");
  body.append(loading);
  try {
    const data = await api("group/menu", "POST", {invite});
    if (!body.contains(loading)) return;
    loading.textContent = data.kitchen + " · " + dietLabels[profile.diet] + " · One serving per tap";
    body.append(el("small", "Both profiles apply. Check each listing. Missing labels and kitchen cross-contact are unverified. Only the host can place this order.", "subtle"));
    body.append(action("Edit my dietary profile", () => {
      preferences();
      const form = body.querySelector("form");
      const save = form.onsubmit;
      form.onsubmit = async ev => { await save(ev); if (!modal.open) joinGroup(invite); };
    }, "linkBtn"));
    if (!data.dishes.length) body.append(el("p", "No more dishes fit the current budget and profiles."));
    const list = el("div", "", "inviteList");
    for (const dish of data.dishes) {
      const row = el("div", "", "inviteDish"), label = el("div");
      label.append(el("b", dish.name), el("small", dish.id + " · " + facts(dish)));
      const add = action("Add " + money(dish.price), async () => {
        list.querySelectorAll("button").forEach(btn => btn.disabled = true);
        try {
          await api("group/add", "POST", {invite, dish_id:dish.id, revision:data.revision});
          if (body.contains(row)) body.replaceChildren(el("strong", dish.name + " added to the host’s cart."),
            el("p", "The host will review and confirm the order."), action("Add another dish", () => joinGroup(invite)));
        } catch (err) {
          if (body.contains(row)) body.replaceChildren(el("p", err.message), action("Refresh menu", () => joinGroup(invite)));
        }
      }, "secondary");
      row.append(foodImage(dish, "thumb"), label, add);
      list.append(row);
    }
    body.append(list);
  } catch (err) { if (body.contains(loading)) loading.textContent = err.message; }
}

function readInvitation() {
  const match = /^#join=([A-Za-z0-9_-]{32,80})$/.exec(location.hash);
  if (!match || !token) return;
  history.replaceState(null, "", location.pathname);
  joinGroup(match[1]);
}
window.addEventListener("hashchange", readInvitation);
$("#inviteFriends").onclick = inviteFriends;
