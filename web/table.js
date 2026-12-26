"use strict";
// Only catalogue data returned by the authenticated server is used for discovery.
// A visual groups variants. Every write still uses the exact SKU and normal chat flow.
const foodBase = name => String(name || "").replace(/\s*\((regular|large|combo|special)\)\s*$/i, "").trim();
const foodKey = name => foodBase(name).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
const thumbs = new Map();
let pickMode = "", offset = 0, discovery = [], requestEpoch = 0, menusForCity = null;
let pairIntent = null;
let menuVersion = 0;
const saved = new Set();
try { for (const id of JSON.parse(sessionStorage.twiggySaved || "[]")) if (/^D\d{4}$/.test(id)) saved.add(id); } catch {}
$$("[data-i]").forEach(i => i.replaceWith(svgIcon(i.dataset.i)));
function foodImage(d, cls = "thumb", eager = false) {
  const pic = el("img", undefined, cls);
  pic.alt = foodBase(d.name);
  pic.loading = eager ? "eager" : "lazy";
  pic.decoding = "async";
  pic.onerror = () => { pic.onerror = null; pic.src = "/assets/bowl.svg"; pic.classList.add("missingPhoto"); pic.alt = "Photo unavailable"; };
  pic.src = "/assets/food/" + foodKey(d.name) + ".webp";
  return pic;
}
function veg(d) {
  const dot = el("span", "", "dietDot " + d.veg_type);
  dot.title = nameFor(d.veg_type);
  dot.setAttribute("aria-label", dot.title);
  dot.setAttribute("role", "img");
  return dot;
}
function iconAction(icon, label, fn, cls = "round") {
  const button = action("", fn, cls);
  button.setAttribute("aria-label", label);
  button.title = label;
  button.append(svgIcon(icon));
  return button;
}
function notice(text, retry) {
  const n = el("div", "", "emptyStateCard");
  n.append(el("strong", text));
  if (retry) n.append(action("Try again", retry, "secondary"));
  return n;
}
function facts(d) {
  return (d.allergens?.length ? "Contains " + d.allergens.map(nameFor).join(", ") : "No allergens listed · unverified") +
    (hasSuspectGluten(d) ? " · Gluten uncertain" : "");
}
function likeButton(d) {
  const btn = iconAction("heart", "Save " + d.name, e => {
    e.stopPropagation();
    if (saved.has(d.id)) saved.delete(d.id); else saved.add(d.id);
    try { sessionStorage.twiggySaved = JSON.stringify([...saved]); } catch {}
    updateHearts();
    if (pickMode === "saved") renderPicks();
  }, "saveBtn round");
  btn.dataset.like = d.id;
  btn.setAttribute("aria-pressed", String(saved.has(d.id)));
  return btn;
}
function updateHearts() {
  $$("[data-like]").forEach(b => b.setAttribute("aria-pressed", String(saved.has(b.dataset.like))));
  $("#favourites").classList.toggle("marked", !!saved.size);
}
function readableCommand(message) {
  return message.replace(/\bD\d{4}\b/g, id => (cart.items.find(d => d.id === id) || thumbs.get(id))?.name || id);
}
function addDish(d, qty = 1) {
  if (busy) return toast("Please wait for the current request.");
  if (!token) return toast("Connecting to Twiggy…");
  thumbs.set(d.id, d);
  return send("Add " + qty + " " + d.id);
}
// The item selector keeps catalogue duplicates distinct using IDs, ETA and price.
function dishInfo(d, variants = [d], qty = 1) {
  dialog(foodBase(d.name));
  const photo = foodImage(d, "fullPhoto", true);
  const line = el("div", "", "fullTitle");
  line.append(veg(d), el("b", d.restaurant_name), el("span", "★ " + d.rating, "ratingBadge"));
  body.append(photo, line);
  if (variants.length > 1) {
    const choose = el("label", "Choose a listing");
    const select = el("select");
    variants.forEach(v => select.add(new Option(
      (v.name.slice(foodBase(v.name).length).replace(/[()]/g,"").trim() || "Standard") + " · " + money(v.price) + " · " + v.eta_minutes + " min · " + v.id,
      v.id, false, v.id === d.id)));
    select.onchange = () => { dishInfo(variants.find(v => v.id === select.value), variants, qty); body.querySelector("select")?.focus(); };
    choose.append(select); body.append(choose);
  } else body.append(el("small", d.name + " · " + d.id, "subtle"));
  const list = el("div", "", "facts");
  const ride = d.eta_minutes - d.prep_minutes;
  list.append(makeBreakdownRow("Arrival estimate", d.prep_minutes + " min prep + " + ride + " min travel"),
              makeBreakdownRow("Spice level", d.spice_level + " / 5"),
              makeBreakdownRow("Price per serving", money(d.price)),
              makeBreakdownRow("Menu labels", facts(d)));
  const note = el("small", "Illustrative AI image. Ingredients follow the menu labels. Kitchen cross-contact is unknown.", "subtle");
  const add = action("Add " + qty + " to cart · " + money(qty*d.price), () => addDish(d, qty), "primary wide");
  body.append(list, note, add);
}
function foodCard(d, variants = [d]) {
  thumbs.set(d.id, d);
  const card = el("article", "", "foodCard");
  const open = () => dishInfo(d,variants);
  const media = action("",open,"media");
  media.setAttribute("aria-label", "View " + d.name + " at " + d.restaurant_name);
  const time = el("span", "", "deliveryChip");
  time.append(svgIcon("clock"),document.createTextNode(d.eta_minutes + " min"));
  media.append(foodImage(d, "photo"), time);
  const name = el("div", "", "titleLine");
  const title = action(foodBase(d.name), open, "dishTitle");
  const rating = el("span", "", "stars");
  rating.append(el("b","★"),document.createTextNode(" " + d.rating.toFixed(1)));
  name.append(veg(d), title, rating);
  const variant = d.name.slice(foodBase(d.name).length).replace(/[()]/g,"").trim();
  const sub = el("p", d.restaurant_name + (variant ? " · " + variant : ""), "kitchenName");
  const baseLine = el("div", "", "baseLine");
  const hasVariants = variants.length > 1;
  const price = el("b", (hasVariants ? "From " : "") + money(d.price));
  const add = action(hasVariants ? variants.length+" options" : "Add", hasVariants ? open : () => addDish(d), "addOne");
  add.append(svgIcon(hasVariants ? "next" : "plus"));
  add.setAttribute("aria-label", (hasVariants ? "Choose a listing for " : "Add ") + d.name);
  baseLine.append(price,add);
  card.append(media,likeButton(d),name,sub);
  if (hasVariants) card.append(el("small","Allergen labels vary by listing. View options.", "tagNote"));
  else card.append(el("small",facts(d),"tagNote"));
  card.append(baseLine);
  return card;
}
function kitchenCard(r, index) {
  const card = action("", () => { switchView("menus", false); openKitchenMenu(r.id); }, "kitchenCard");
  const unique = [...new Map(r.dishes.map(d=>[foodKey(d.name),d])).values()];
  const choice = unique[index % unique.length];
  const top = el("span", "", "media");
  top.append(foodImage(choice, "photo"),el("span","★ "+r.rating.toFixed(1),"deliveryChip"));
  const caption = el("div", "", "titleLine");
  caption.append(el("b", r.name), svgIcon("arrow"));
  card.append(top, caption,el("span",r.cuisine+" · From "+money(r.min_price)+" · "+r.eta_minutes+"+ min","kitchenName"), el("span",unique.slice(0,3).map(d=>foodBase(d.name)).join(" · "), "tagNote"));
  return card;
}
function startDiscovery() {
  const current = ++requestEpoch;
  $$(".pairNext").forEach(n=>n.remove());
  pickMode = ""; offset = 0; menuVersion++; pairSeq++;
  menusForCity = null;
  discovery = []; pairIntent = null; thumbs.clear();
  $("#share").max = profile.budget; $("#share").value = Math.min(500,profile.budget);
  $("#menuSearch").value = ""; selectedCuisine="All";
  $("#taste span").textContent = dietLabels[profile.diet]+" · "+money(profile.budget)+" max";
  $("#pairProfile").textContent = dietLabels[profile.diet]+" · "+profile.city+" · Edit";
  $("#cuisinePills").replaceChildren(); $("#menuContent").replaceChildren();
  $("#spot").replaceChildren(); $("#nearby").replaceChildren(); $("#pairGrid").replaceChildren();
  $("#picks").replaceChildren(...[1,2,3,4].map(()=>el("div","","loadingPhoto")));
  api("restaurants?limit=20").then(res => {
    if (current !== requestEpoch) return;
    discovery = res.restaurants.filter(r=>r.dishes?.length);
    const dishes = discovery.flatMap(r=>r.dishes);
    for (const d of dishes) thumbs.set(d.id,d);
    const dish = dishes.find(d=>foodBase(d.name)==="Paneer Butter Masala");
    if (dish) {
      const label = action("",()=>dishInfo(dish),"heroDish");
      const caption = el("span");
      caption.append(el("b", foodBase(dish.name)),el("small",money(dish.price)+"  ·  "+dish.eta_minutes+" min"));
      label.append(veg(dish),caption,svgIcon("arrow"));
      $("#spot").append(label);
    } else $("#spot").append(el("span","Paneer butter masala · Illustration","coverNote"));
    renderPicks();
    $("#nearby").replaceChildren(...discovery.slice(0,4).map(kitchenCard));
    if (!discovery.length) $("#nearby").append(notice("No open kitchen matches this profile."));
    if ($("#view-together").classList.contains("active")) showPairs();
  }).catch(err=>{ if(current===requestEpoch) $("#picks").replaceChildren(notice(err.message,startDiscovery)); });
}
async function allMenus() {
  if (!discovery.length) return [];
  if (!menusForCity) {
    const epoch=requestEpoch;
    // Four workers keep the lazy in-city fetch light on SQLite.
    const menus = new Array(discovery.length), rows = discovery.slice();
    let idx=0;
    const worker = async () => {
      while (idx<rows.length && epoch===requestEpoch) {
        const k=idx++, r=rows[k];
        const result=await api("restaurants/"+encodeURIComponent(r.id)+"/menu");
        menus[k]=result.dishes.map(d=>({...d,restaurant_name:r.name,restaurant_id:r.id,cuisine:r.cuisine}));
      }
    };
    menusForCity = Promise.all([worker(),worker(),worker(),worker()]).then(()=>{
      if(epoch!==requestEpoch)return [];
      for(const d of menus.flat()) thumbs.set(d.id,d);
      return menus;
    }).catch(e=>{ if(epoch===requestEpoch)menusForCity=null; throw e; });
  }
  return menusForCity;
}
// Rank only returned catalogue rows, using the local meal period in India.
function mealPeriod() {
  const hour = Number(new Intl.DateTimeFormat("en-GB", {
    timeZone:"Asia/Kolkata", hour:"2-digit", hourCycle:"h23"
  }).format(new Date()));
  return hour < 11 ? "Breakfast" : hour < 16 ? "Lunch" : hour < 19 ? "Snack" : "Dinner";
}
function mealScore(d, period) {
  const light = /idli|upma|salad|dosa|sprouts|millet/i.test(d.name);
  const preference = period === "Breakfast" ? light :
    period === "Snack" ? ["Street Food","Desserts","Healthy"].includes(d.cuisine) :
    !["Street Food","Desserts"].includes(d.cuisine);
  return (preference ? 0 : 1) + (5 - d.rating) * 0.45 + d.eta_minutes / 120;
}
function renderPicks() {
  const list = [...thumbs.values()].filter(d => {
    if (pickMode==="saved") return saved.has(d.id);
    if (pickMode==="spicy") return d.spice_level>=3;
    if (pickMode==="fast") return d.eta_minutes<30;
    if (pickMode==="sweet") return d.cuisine==="Desserts";
    return true;
  });
  const period = mealPeriod();
  list.sort((a,b)=>mealScore(a,period)-mealScore(b,period) || a.price-b.price);
  const seen=new Set(), unique=list.filter(d=>{
    if (pickMode==="saved") return true;
    const key=foodKey(d.name);
    if(seen.has(key)) return false;
    seen.add(key);return true;
  });
  let shown=[];
  if (offset>=unique.length)offset=0;
  for(let i=0;i<Math.min(4,unique.length);i++) shown.push(unique[(offset+i)%unique.length]);
  $("#picks").replaceChildren(...shown.map(d=>foodCard(d)));
  if(!shown.length) {
    const m=notice(pickMode==="saved"?"No saved dishes match this profile yet.":"No dishes match these filters.");
    m.append(action("See all picks",()=>changePicks(""),"secondary"));
    $("#picks").append(m);
  }
  $("#pickTitle").innerHTML = ({saved:"Saved <em>dishes</em>",fast:"Under <em>30 minutes</em>",spicy:"Spicy <em>picks</em>",sweet:"Sweet <em>picks</em>"})[pickMode] || period+" <em>picks</em>";
  $$(".quickFilter").forEach(b=>b.setAttribute("aria-pressed",String(pickMode===b.dataset.id)));
  $("#previous").disabled=$("#nextDishes").disabled=unique.length<=4;
  $("#nextDishes").onclick=()=>{offset=(offset+4)%unique.length;renderPicks();};
  $("#previous").onclick=()=>{offset=(offset-4+unique.length)%unique.length;renderPicks();};
  updateHearts();
}
async function changePicks(mode) {
  if (!$("#view-discover").classList.contains("active")) switchView("discover");
  pickMode=pickMode===mode?"":mode;offset=0;
  const epoch=requestEpoch;
  renderPicks();
  if (pickMode) {
    try { await allMenus(); if(epoch===requestEpoch)renderPicks(); }
    catch(e){ toast(e.message); }
  }
  if (matchMedia("(max-width:760px)").matches || mode==="saved") $("#pickTitle").scrollIntoView({block:"start"});
}
$$(".quickFilter").forEach(b=>b.onclick=()=>changePicks(b.dataset.id));
$("#favourites").onclick=$("#mobileSaved").onclick=()=>changePicks("saved");
$("#ask").onsubmit=e=>{e.preventDefault();const q=$("#question");if(q.value.trim() && !busy && token){send(q.value);q.value="";}};
function openTray(name) {
  switchView("genie");
  switchRail(name);
  if(matchMedia("(max-width:880px)").matches) $("#side").classList.add("show");
}
$("#mobileCart").onclick=()=>{
  if($("#side").classList.contains("show"))$("#side").classList.remove("show");
  else openTray("cart");
};
function pop(state) {
  $("#toolMenu").hidden=!state;
  $("#more").setAttribute("aria-expanded",String(state));
}
$("#mobileOrders").onclick=()=>$("#orders").click();
$("#more").onclick=()=>pop($("#toolMenu").hidden);
document.addEventListener("click",e=>{if (!e.target.closest("#more")) pop(false);});
document.addEventListener("keydown",e=>{if(e.key==="Escape"){pop(false);$("#side").classList.remove("show");}});
$("#heroMic").onclick = () => dictate($("#question"), $("#heroMic"));
function dictate(input, btn) {
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!Recognition) return toast("Voice input is unavailable. You can type instead.");
  const mic = new Recognition();
  mic.lang="en-IN";
  mic.onstart=()=>btn.classList.add("active");
  mic.onend=()=>btn.classList.remove("active");
  mic.onerror=()=>toast("Couldn’t hear you. Check microphone permission.");
  mic.onresult=e=>{input.value=e.results[0][0].transcript.slice(0,500); input.focus();};
  mic.start();
}


// Two tastes, one matching kitchen. Read-only until a diner explicitly adds an item.
// Enumerate allowed same-restaurant pairs then choose the best listing per combination.
const preferencesForTwo = {
  "Anything": () => true,
  "Spicy": d=>d.spice_level>=3,
  "Mild": d=>d.spice_level<=2 && d.cuisine!=="Desserts",
  "Paneer": d=>/paneer/i.test(d.name),
  "Dessert": d=>d.cuisine==="Desserts",
  "Street food":d=>d.cuisine==="Street Food",
  "Rice or biryani":d=>/rice|biryani|khichdi/i.test(d.name),
  "Dosa or idli":d=>/dosa|idli/i.test(d.name),
  "Noodles":d=>/noodles/i.test(d.name),
  "Vegetarian":d=>d.veg_type==="veg",
  "Jain":d=>d.veg_type==="veg" && d.jain_friendly
};
for(const field of [$("#first"),$("#second")]){
  for (const title of Object.keys(preferencesForTwo)) field.add(new Option(title,title));
  field.onchange=showPairs;
}
$("#first").value="Spicy";
$("#second").value="Mild";
$("#pairSort").onchange=showPairs;
$("#share").oninput=showPairs;
$("#shuffle").onclick=async()=>{
  try {
    const menus=await allMenus();
    const possibilities=[];
    const cap=Math.min(+$("#share").value,profile.budget);
    for(const dishes of menus)for(const a of dishes) {
      const b=dishes.find(b=>a.price+b.price<=cap && foodKey(a.name)!==foodKey(b.name));
      if(b) possibilities.push([a,b]);
    }
    const pair=possibilities[Math.floor(Math.random()*possibilities.length)];
    if(!pair)return toast("No pair fits this budget and profile yet.");
    for(let j=0;j<2;j++) {
      const keys=Object.keys(preferencesForTwo).filter(k=>k!=="Anything" && preferencesForTwo[k](pair[j]));
      $(j?"#second":"#first").value=keys[Math.floor(Math.random()*keys.length)] || "Anything";
    }
    showPairs();
  } catch(e){toast(e.message);}
};
function getPairChoices(menus,first,second,cap,sort) {
  const matches=[];
  for (const items of menus) {
    for (const a of items.filter(preferencesForTwo[first])) {
      for (const b of items.filter(preferencesForTwo[second])) {
        if (foodKey(a.name)===foodKey(b.name) || a.restaurant_id!==b.restaurant_id || a.price+b.price>cap) continue;
        matches.push({a,b,total:a.price+b.price,eta:Math.max(a.eta_minutes,b.eta_minutes),rating:(a.rating+b.rating)/2});
      }
    }
  }
  matches.sort((x,y)=>(sort==="rate"?y.rating-x.rating:sort==="low"?x.total-y.total:x.eta-y.eta)
           || x.total-y.total || x.eta-y.eta || y.rating-x.rating);
  const seen=new Set();
  return matches.filter(({a,b})=>{
    const key=[foodKey(a.name),foodKey(b.name)].sort().join(":");
    if(seen.has(key))return false;
    seen.add(key);return true;
  });
}
let pairSeq=0;
async function showPairs(){
  const seq=++pairSeq;
  const count=$("#pairCount"),grid=$("#pairGrid");
  const first=$("#first").value,second=$("#second").value;
  const cap=+$("#share").value;
  grid.replaceChildren();
  if(cap<1 || cap>profile.budget || !Number.isInteger(cap)){
    count.textContent="Choose a total between ₹1 and "+money(profile.budget)+" for both dishes.";return;
  }
  count.textContent="Checking both tastes against local menus…";
  try{
    const menus=await allMenus();
    if(seq!==pairSeq)return;
    const pairs=getPairChoices(menus,first,second,cap,$("#pairSort").value);
    count.textContent=pairs.length+" "+(pairs.length===1?"pairing":"pairings")+" in "+profile.city+" within "+money(cap)+" · One serving per person";
    if(!pairs.length) {
      const empty=notice("No shared kitchen fits both choices.");
      const closest=getPairChoices(menus,first,second,profile.budget,"low")[0];
      if(closest) empty.append(action("Try "+money(closest.total)+" for both",()=>{$("#share").value=closest.total;showPairs();},"secondary"));
      empty.append(action("Open both tastes to anything",()=>{$("#first").value=$("#second").value="Anything";showPairs();},"secondary"));
      grid.append(empty);
    }
    if(pairs.length) grid.append(comparePairing(pairs,cap));
    for (const {a,b,total,eta} of pairs.slice(0,12)){
      const card=el("article","","pairCard");
      const photos=el("div","","pairPhotos");
      photos.append(foodImage(a,"pairPhoto"),foodImage(b,"pairPhoto"),el("b","+"));
      const capRow=el("div","","titleLine");
      capRow.append(el("strong",a.restaurant_name),el("span",eta+" min","ratingBadge"));
      const lines=el("div","","pairNames");
      for(const item of [a,b]){
        const line=el("div");
        line.append(veg(item),el("span",item.name),el("b",money(item.price)));
        lines.append(line);
      }
      const btn=action("Review pair · "+money(total),()=>pairDetails(a,b,cap),"primary wide");
      card.append(photos,capRow,lines,btn);
      grid.append(card);
    }
    if(pairs.length>12)count.textContent+=" · Showing top 12";
  }catch(e){count.textContent=e.message;grid.append(notice("Could not load menus.",showPairs));}
}
// Compare against the same constrained search. No cross-kitchen price mixing.
function comparePairing(pairs,cap){
  const [lead] = pairs;
  const quick = pairs.reduce((x,y)=>x.eta<y.eta || (x.eta===y.eta && x.total<=y.total)?x:y);
  const low = pairs.reduce((x,y)=>x.total<y.total || (x.total===y.total && x.eta<=y.eta)?x:y);
  const bar = el("aside","","pairSummary");
  const explanation=el("div");
  const title = {fast:"Quickest option",low:"Lowest total",rate:"Highest average dish rating"}[$("#pairSort").value];
  const renderFacts = pair => money(pair.total)+" · "+pair.eta+" min · ★ "+pair.rating.toFixed(1);
  explanation.append(el("small",title+" · "+renderFacts(lead)),el("b",foodBase(lead.a.name)+" + "+foodBase(lead.b.name)));
  const text=el("p");
  const alt=lead.total>low.total?low:lead.eta>quick.eta?quick:null;
  if(alt) {
    const delta=lead.total-alt.total, time=lead.eta-alt.eta;
    const cost=delta===0?"the same price":money(Math.abs(delta))+(delta>0?" less":" more");
    const speed=time===0?"the same ETA":Math.abs(time)+" min "+(time>0?"faster":"slower");
    text.textContent=foodBase(alt.a.name)+" + "+foodBase(alt.b.name)+" comes to "+cost+" with "+speed+".";
  } else text.textContent="This combination has both the lowest total and the shortest ETA among these matches.";
  explanation.append(text);
  bar.append(explanation);
  if(alt)bar.append(action("Compare · "+money(alt.total),()=>{
    dialog("Compare your options");
    for(const [label,choice] of [["Top pick",lead],["Alternative",alt]]) {
      const section=el("section","","compareSection"), photos=el("div","","pairPhotos");
      photos.append(foodImage(choice.a,"pairPhoto"),foodImage(choice.b,"pairPhoto"),el("b","+"));
      section.append(el("small",label+" · "+choice.a.restaurant_name),photos,el("b",choice.a.name+" + "+choice.b.name),
        el("p",renderFacts(choice)),action("Review this pair",()=>pairDetails(choice.a,choice.b,cap),"secondary wide"));
      body.append(section);
    }
    body.append(el("small","One serving each. ETA uses the slower dish. Ratings are the mean of both menu ratings. Review both allergen labels before adding.","subtle"));
  },"secondary"));
  return bar;
}
function pairDetails(a,b,cap){
  dialog("Table for two");
  const eta=Math.max(a.eta_minutes,b.eta_minutes);
  body.append(el("p",a.restaurant_name+" · "+eta+" min","pairIntro"));
  for(const item of [a,b]){
    const row=el("div","","pairRow"), info=el("div");
    info.append(el("b",item.name+" · "+money(item.price)),el("small","Spice "+item.spice_level+"/5 · "+facts(item)),el("small",item.prep_minutes+" min prep · Item "+item.id));
    row.append(foodImage(item),info);body.append(row);
  }
  body.append(el("div","Together · "+money(a.price+b.price)+" ("+money(cap-a.price-b.price)+" left)","pairCost"),
    el("small","Both meals use one delivery profile. Menu allergens are label-based. Cross-contact is unverified. Add the first dish, then choose whether to add the other before checkout.","subtle"));
  if(cart.items.length) body.append(action("Review your current cart first",()=>{modal.close();openTray("cart");},"secondary wide"));
  else body.append(action("Add first dish · "+money(a.price),()=>{pairIntent={a,b};addDish(a);},"primary wide"));
}
function showPairNext(){
  $$(".pairNext").forEach(n=>n.remove());
  if(!pairIntent)return;
  const {a,b}=pairIntent;
  if(!cart.items.length && busy) return;
  if(cart.items.length!==1 || cart.items[0].id!==a.id || cart.items[0].quantity!==1){
    pairIntent=null;return;
  }
  const follow=el("div","","pairNext");
  const confirm=$$("#thread .actions .primary").at(-1);
  if(confirm && !confirm.disabled) confirm.textContent="Yes, order only the first dish";
  const row=el("div","","pairRow");
  const text=el("div");
  text.append(el("small","TABLE FOR TWO · SECOND DISH"),el("b",b.name+" · "+money(b.price)),el("small",facts(b)));
  row.append(foodImage(b),text);
  follow.append(row,action("Add second dish · "+money(b.price),()=>{pairIntent=null;follow.remove();addDish(b);},"secondary"),
    action("Keep just one",()=>{pairIntent=null;follow.remove();if(confirm)confirm.textContent="Yes, place order";},"linkBtn"));
  if (confirm && !confirm.disabled) confirm.parentElement.before(follow);
  else $("#thread").append(follow);
}

