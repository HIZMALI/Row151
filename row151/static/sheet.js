"use strict";
const $ = selector => document.querySelector(selector);
const tabs = [...document.querySelectorAll("nav button")];
const sources = {
  local: "Local sample", fresh: "Box · Fresh download", cached: "Box · Cached sample",
  stale: "Box unavailable · Last verified copy", fallback: "Box unavailable · Local sample"
};
const svgNS = "http://www.w3.org/2000/svg";
let current;
let pending = "roster";
let retrySearch = false;

function node(tag, text) {
  const n = document.createElement(tag);
  n.textContent = text;
  return n;
}

function drawing(viewBox, path) {
  const svg = document.createElementNS(svgNS, "svg");
  svg.setAttribute("viewBox", viewBox);
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("preserveAspectRatio", "none");
  const line = document.createElementNS(svgNS, "path");
  line.setAttribute("d", path);
  svg.append(line);
  return svg;
}

function showRoster(data) {
  const added = data.kind === "new_student";
  const count = data.students + Number(added);
  $("#class-label").textContent = "Class roster · " + count + " students";
  const people = $("#people");
  people.replaceChildren();
  // The public sample is pinned to contiguous student IDs starting at one.
  for (let id = 1; id <= count; id++) {
    const svg = document.createElementNS(svgNS, "svg");
    const use = document.createElementNS(svgNS, "use");
    use.setAttribute("href", "#person");
    svg.append(use);
    if (id === data.student) svg.classList.add("changed");
    people.append(svg);
  }
  $("#annotation").hidden = !added;
  $("#annotation").textContent = added ? "Student " + data.student : "";
}

function explain(data) {
  if (data.case === "roster" && data.cells.join() === "0,Missing,1")
    return "One student submitted nothing. One query dropped them. Another counted a submission that never happened.";
  if (data.case === "repeat" && data.cells.join() === "2,1")
    return "Two submissions earned the same score. Counting distinct scores lost one of them.";
  if (data.case === "cutoff" && data.cells.join() === "Listed,Missing")
    return "A score of exactly 60 meets the cutoff. The strict comparison left this student out.";
  return data.outcome;
}

function showResults(data) {
  const changed = !!data.insert;
  const head = $("thead");
  head.replaceChildren();
  if (changed) {
    const row = head.insertRow();
    for (const text of ["Query", "Rows", "Student " + data.student]) {
      const th = node("th", text);
      th.scope = "col";
      row.append(th);
    }
  }
  const body = $("tbody");
  body.replaceChildren();
  data.labels.forEach((label, i) => {
    const row = body.insertRow();
    const th = node("th", label);
    th.prepend(node("b", String.fromCharCode(65+i)));
    th.scope = "row";
    row.append(th);
    const td = row.insertCell();
    td.append(node("strong", (data.after || data.before)[i]));
    if (changed) {
      const cell = row.insertCell();
      cell.className = "value";
      cell.textContent = data.cells[i];
    } else td.append(" rows");
  });
  if (changed) $("#note").textContent = explain(data);
  else if (data.already.length) $("#note").textContent = "The original results already differ.";
  else $("#note").replaceChildren("Identical results", drawing("0 0 50 32", "M2 27Q41 32 43 3M34 10l9-8 5 11"));
}

function render(data) {
  current = data;
  if ($("#details").open && $("#guide-source")) updateGuide();
  const done = data.verified === true;
  $("article").classList.toggle("done", done);
  for (const tab of tabs) tab.setAttribute("aria-pressed", tab.dataset.case === data.case);
  const highlight = {roster:"none", repeat:"repeat", cutoff:"60 or higher"}[data.case];
  const word = node("em", highlight);
  word.append(drawing("0 0 100 12", "M2 7Q46 1 98 5M15 10Q60 6 88 9"));
  $("#goal").replaceChildren(data.goal.slice(0, -highlight.length-1), word, ".");
  showRoster(data);
  showResults(data);
  const challenge = $("#challenge");
  if (done) {
    challenge.replaceChildren(data.outcome);
    if (data.insert) {
      challenge.replaceChildren(drawing("0 0 24 24","m4 12 5 6L21 5"), "Verified in a clean database");
      challenge.append(node("small", data.insert));
    }
  } else if (data.already.length) {
    challenge.textContent = "Check the remaining variants.";
  } else {
    const number = data.queries.length === 3 ? "Three" : "Two";
    challenge.replaceChildren(number + " queries agree on " + data.before[0] + " students. ",
                              node("em", "Can you break the tie?"));
  }
  $("#run span").textContent = done ? "Run again" : "Find the missing test";
  $("#run").classList.toggle("primary", !done);
  $("#reset").hidden = $("#download").hidden = $("#build").hidden = !done;
  $("#download").href = "/api/" + data.case + "/proof.sql";
  $(".work").hidden = $(".actions").hidden = false;
  const date = new Date(data.source.verified_at);
  const time = node("time", date.toLocaleTimeString("en-GB", {hour12:false}));
  time.dateTime = data.source.verified_at;
  time.title = date.toLocaleString("en-GB");
  $("#source").replaceChildren(sources[data.source.status] + " · Verified ", time);
  $("#budget").textContent = done
    ? data.tried + (data.tried === 1 ? " change tested" : " changes tested") + " · Clean SQLite replay passed"
    : "Bounded search · Up to " + data.budgets.trials + " one-row changes";
}

async function load(id, search=false) {
  pending = id;
  retrySearch = search;
  const controls = [...tabs, $("#run"), $("#reset"), $("#retry"), $("#build")];
  const focus = document.activeElement;
  controls.forEach(b => b.disabled = true);
  $("article").setAttribute("aria-busy", "true");
  if (!current) $("#goal").textContent = "Loading the practice data…";
  $("#notice").textContent = "";
  const request = new AbortController();
  const timer = setTimeout(() => request.abort(), 15000);
  $("#retry").hidden = true;
  try {
    const response = await (search ? fetch("/api/search", {
      signal:request.signal, method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({case:id})
    }) : fetch("/api/" + id + "/preview", {signal:request.signal}));
    if (!response.ok) throw new Error(String(response.status));
    render(await response.json());
  } catch (error) {
    if (!current) $("#goal").textContent = "The practice data couldn’t load.";
    $("#notice").textContent = current ? "This check couldn’t finish. Please try again." : "Check your connection and try again.";
    if (error.message === "429") $("#notice").textContent = "Too many checks. Please try again in a minute.";
    $("#retry").hidden = false;
  } finally {
    clearTimeout(timer);
    $("article").setAttribute("aria-busy", "false");
    controls.forEach(b => b.disabled = false);
    if (controls.includes(focus)) {
      const next = focus.hidden ? $("#run") : focus;
      next.focus({preventScroll:true});
    }
  }
}

function dialog(title) {
  $("#title").textContent = title;
  $("#content").replaceChildren();
  $("#details").showModal();
  $("#content").scrollTop = 0;
  return $("#content");
}

$("#show").onclick = () => {
  const box = dialog("SQL queries");
  if (current.insert) box.append(node("h3","Proposed test"), node("pre",current.insert));
  current.queries.forEach((sql, i) => {
    box.append(node("h3",String.fromCharCode(65+i) + " · " + current.labels[i]), node("pre",sql + ";"));
  });
  if (current.case === "roster") box.append(node("p",
    "A LEFT JOIN keeps students with no submissions. COUNT(t.id) skips the resulting NULL. COUNT(*) counts the preserved row. An INNER JOIN drops it."));
};
function updateGuide() {
  const status = current?.source.status;
  const fromBox = "The Sprite reads approved practice data from Box and runs the queries on temporary SQLite copies, leaving the Box file unchanged.";
  $("#guide-source").textContent = !current ? "The assignment uses fictional practice data in temporary SQLite copies." :
    status === "stale" ? "Box is unavailable, so the Sprite uses temporary SQLite copies of the last verified Box sample." :
    status === "fallback" ? "Box is unavailable, so the Sprite runs the local practice data in temporary SQLite copies." :
    status === "local" ? "This local demo runs practice data in temporary SQLite copies. It does not connect to Box." : fromBox;
  const budget = current?.budgets;
  $("#guide-single").textContent = budget ?
    `For one assignment, Row 151 tries up to ${budget.trials} one-row changes within a ${budget.single_ms} ms search budget.` :
    "For one assignment, Row 151 tries adding a student or a submission.";
  $("#guide-set").textContent = (budget ?
    `For a test set, Row 151 checks all ${budget.assignments} assignments after each change. It tries up to ${budget.trials} changes per round and keeps up to ${budget.steps} rows within a ${budget.set_seconds}-second search budget. ` :
    "For a test set, Row 151 checks each change across the assignments. ") +
    "It keeps a row only if it catches a new mistake without hiding an earlier one.";
}
$("#about").onclick = () => {
  dialog("How it works").append($("#guide").content.cloneNode(true));
  updateGuide();
};
$("#close").onclick = () => $("#details").close();
for (const tab of tabs) tab.onclick = () => load(tab.dataset.case);
$("#run").onclick = () => load(current.case, true);
$("#reset").onclick = () => load(current.case);
$("#retry").onclick = () => load(pending, retrySearch);
load("roster");
