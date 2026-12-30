"use strict";

(() => {
  const suite = $("#suite");
  let plan, verified, sequence = 0, controller, returnY;
  const label = step => ({
    new_student: "Add a student who submitted nothing",
    same_score: "Repeat a score of " + step.score,
    exact_cutoff: "Add a score of exactly " + step.score,
    ordinary: "Add a score of " + step.score
  })[step.kind];
  const behavior = {
    "roster-1": "Drops a student with no work",
    "roster-2": "Counts a submission that never happened",
    "repeat-1": "Counts equal scores only once",
    "cutoff-1": "Excludes a score right at the cutoff"
  };
  const mask = () => [...document.querySelectorAll("#choices input")].map(el => +el.checked).join("");

  function showChoices(data) {
    const choices = $("#choices");
    choices.replaceChildren();
    const explanation = $("#explain");
    explanation.replaceChildren(node("p",
      "Original plan · " + data.tried + (data.tried === 1 ? " trial" : " trials") +
      " across " + data.rounds + (data.rounds === 1 ? " round." : " rounds.") +
      " A change can be tried again as the class changes. The measurements below follow the original steps. The table above reflects your selection."));
    data.steps.forEach((step, i) => {
      const row = node("label", "");
      const box = document.createElement("input");
      box.type = "checkbox";
      box.checked = true;
      box.setAttribute("aria-label", label(step));
      box.addEventListener("change", () => refresh(false));
      const words = node("span", label(step));
      const gained = data.variants.filter(v => step.gained.includes(v.id));
      const names = gained.map(v => v.label).join(" and ");
      words.append(node("small", "Student " + step.student + " · " + names));
      row.append(box, words);
      choices.append(row);
      explanation.append(node("h3", (i+1) + ". " + label(step)), node("pre", step.sql),
        node("p", "Newly caught — " + names + ". Total after this step — " + step.cumulative + " of " + data.total + "."));
      for (const variant of gained) {
        explanation.append(node("p", variant.label + " — " + behavior[variant.id] + "."));
      }
      for (const [id, counts] of Object.entries(step.totals)) {
        explanation.append(node("div", tabs.find(t => t.dataset.case === id).lastChild.textContent +
          " · " + counts.join(" / ") + " rows · Student " + step.student + " — " + step.observations[id].join(" / ")));
      }
    });
    explanation.append(node("p", "This bounded search tests only the listed query variants. Matching results do not establish equivalence."));
    $("#why").hidden = false;
    $("#comparison").hidden = false;
    $(".prompt").hidden = !data.steps.length;
  }

  function showMeasurements(data) {
    const n = data.caught.length;
    const tally = $("#tally");
    const all = n === data.total;
    const score = node("strong", all ? "These rows catch all " + n + "." :
      "These rows catch " + n + " of " + data.total + ".");
    score.classList.toggle("partial", !all);
    tally.replaceChildren("The original data caught " + data.initial.length + " of " + data.total + " wrong queries. ", score);
    $("#class-size").textContent = data.students + " students · " + data.submissions + " submissions";
    const body = $("#variants tbody");
    body.replaceChildren();
    for (const v of data.variants) {
      const tr = body.insertRow();
      const name = node("th", v.label);
      name.scope = "row";
      name.append(node("small", behavior[v.id]));
      tr.append(name);
      tr.insertCell().textContent = v.student ?? "–";
      tr.insertCell().textContent = v.cells[0] ?? "–";
      tr.insertCell().textContent = v.cells[1] ?? "–";
      tr.className = v.caught ? "caught" : "missed";
    }
    const lost = data.variants.filter(v => v.lost);
    const removed = data.steps.filter((step, i) => data.mask[i] === "0");
    const absent = removed.find(step => step.kind === "new_student");
    const cutoff = removed.find(step => step.kind === "exact_cutoff");
    const empty = !data.mask.includes("1");
    let message = data.reason || "All " + n + " mistakes are visible.";
    if (empty) {
      message = "Original data only. " + (data.reason || (n === 0 ?
        "All " + data.total + " wrong queries still match their references." :
        n + " of " + data.total + " mistakes are visible."));
    } else if (cutoff && lost.length === 1 && cutoff.gained.includes(lost[0].id)) {
      message = "Without a score of " + cutoff.score + ", the test misses the “" + lost[0].label + "” mistake.";
    } else if (lost.length) {
      message = "No longer caught — " + lost.map(v => v.label).join(", ") + ".";
    }
    const note = absent && data.variants.some(v => v.student === absent.student &&
      v.cells.join() === "Missing,Missing") ?
      "Student " + absent.student + " isn’t in this class, so all roster queries omit them." : "";
    $("#lost").textContent = message;
    $("#absence").textContent = note;
    $("#lost").classList.toggle("warning", !all);
    $("#set-source").textContent = sources[data.source.status] + " · " +
      (["cached","fresh","stale"].includes(data.source.status) ? "Box file unchanged" : "Sample unchanged");
    if (data.source.status === "stale") {
      $("#set-source").textContent += " · Verified " + new Date(data.source.verified_at).toLocaleString("en-GB");
    }
    $("#get-set").disabled = empty;
    $("#get-set").title = empty ? "Select a test row to download the set." : "";
    $("#announcement").textContent = [!all && !empty ? score.textContent : "", message, note].filter(Boolean).join(" ");
  }

  function requestOptions(selection) {
    return {method:"POST", headers:{"Content-Type":"application/json"},
            body:JSON.stringify({plan, mask:selection}), signal:controller.signal};
  }

  function fail(status) {
    $("#set-error").textContent = status === 429 ? "Too many checks. Please try again in a minute." :
      status === 409 ? "This plan has changed. Reload the page to build a new one." :
      status === 422 ? "A selected row needs an earlier row. Restore the missing test first." :
      "Verification failed. Return to the assignment and try again.";
  }

  function begin() {
    controller?.abort();
    controller = new AbortController();
    $("#set-error").textContent = "";
    $("#get-set").disabled = true;
    return ++sequence;
  }

  async function refresh(initial) {
    const turn = begin();
    verified = null;
    $("#announcement").textContent = "";
    $("#comparison").classList.add("checking");
    $("#tally").textContent = initial ? "Testing the three assignments…" : "Checking the selected rows…";
    const selected = initial ? null : mask();
    try {
      const response = await fetch("/api/test-set", initial ? {signal:controller.signal} : requestOptions(selected));
      if (turn !== sequence) return;
      if (!response.ok) return fail(response.status);
      const data = await response.json();
      if (turn !== sequence) return;
      if (!data.verified || (!initial && (data.plan !== plan || data.mask !== mask()))) throw new Error();
      if (initial) {
        plan = data.plan;
        showChoices(data);
      }
      verified = data;
      showMeasurements(data);
      $("#comparison").classList.remove("checking");
    } catch {
      if (turn === sequence) fail();
    } finally {
      if (turn === sequence && !verified) $("#tally").textContent = "Selection not verified.";
    }
  }

  $("#build").onclick = () => {
    returnY = window.scrollY;
    $("#comparison").hidden = $("#why").hidden = true;
    $("#why").open = false;
    $("#set-source").textContent = "";
    suite.showModal();
    $("#suite-body").scrollTop = 0;
    refresh(true);
  };
  $("#back").onclick = () => suite.close();
  suite.addEventListener("close", () => {
    ++sequence;
    controller?.abort();
    verified = plan = null;
    $("#announcement").textContent = "";
    $("#build").focus({preventScroll:true});
    window.scrollTo(0, returnY);
  });

  $("#get-set").onclick = async () => {
    if (!verified || verified.mask !== mask()) return;
    const turn = begin();
    const selection = verified;
    try {
      const r = await fetch("/api/test-set/download", requestOptions(selection.mask));
      if (turn !== sequence) return;
      if (!r.ok) return fail(r.status);
      const file = await r.blob();
      if (turn !== sequence || selection.mask !== mask()) return;
      if (r.headers.get("X-Row151-Digest") !== selection.digest) return fail(409);
      const a = document.createElement("a");
      a.href = URL.createObjectURL(file);
      a.download = "row151-test-set.sql";
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 30000);
      $("#get-set").disabled = false;
    } catch {
      if (turn === sequence) fail();
    }
  };
})();
