import {DatabaseAdapter, interpret} from "./adapters.js";

const api = new DatabaseAdapter();
let currentProgram = null;
let currentCollection = null;
let runSequence = 0;

const $ = id => document.getElementById(id);
function setStatus(id, message, className="") {
  const node = $(id);
  node.textContent = message;
  $("global-error").textContent = className === "fail" ? message : "";
  node.className = `status ${className}`;
}

function hasDraft() {
  return Boolean($("program-unsaved").textContent || $("collection-unsaved").textContent || $("case-unsaved").textContent);
}

function caseDraft() {
  return Boolean($("case-unsaved").textContent);
}

// Finish a storage action before another edit can change its target or draft.
function action(handler, wouldDiscard = () => false) {
  return async event => {
    event.preventDefault();
    const main = document.querySelector("main");
    if (main.inert || (wouldDiscard() && !confirm("Discard unsaved edits?"))) return;
    main.inert = true;
    try {
      const pending = handler();
      if (pending) await pending;
    } catch (error) {
      $("global-error").textContent = error.message;
    } finally {
      main.inert = false;
    }
  };
}

window.addEventListener("beforeunload", event => {
  if (hasDraft()) event.preventDefault();
});

async function refreshPrograms() {
  const programs = (await api.listPrograms()).items;
  $("program-list").replaceChildren();
  for (const program of programs) {
    const li = document.createElement("li");
    const button = document.createElement("button");
    button.textContent = program.name;
    button.addEventListener("click", action(() => openProgram(program.id), hasDraft));
    li.append(button);
    $("program-list").append(li);
  }
}

async function refreshCollections() {
  const collections = (await api.listCollections()).items;
  $("collection-list").replaceChildren();
  for (const collection of collections) {
    const li = document.createElement("li");
    const button = document.createElement("button");
    button.textContent = collection.name;
    button.addEventListener("click", action(() => openCollection(collection.id), hasDraft));
    li.append(button);
    $("collection-list").append(li);
  }
}

async function openProgram(id) {
  const response = await api.getProgram(id);
  currentProgram = response.program;
  currentCollection = null;
  $("collection-unsaved").textContent = "";
  $("case-unsaved").textContent = "";
  $("program-editor").hidden = false;
  $("collection-editor").hidden = true;
  $("program-name").value = currentProgram.name;
  $("program-description").value = currentProgram.description;
  $("program-source").value = currentProgram.source;
  $("program-unsaved").textContent = "";
  setStatus("program-status", `Revision ${currentProgram.revision}`);
}

async function openCollection(id) {
  const response = await api.getCollection(id);
  currentCollection = response.collection;
  currentProgram = null;
  $("program-unsaved").textContent = "";
  runSequence++;
  $("run-status").textContent = "";
  $("collection-editor").hidden = false;
  $("program-editor").hidden = true;
  $("collection-name").value = currentCollection.name;
  $("collection-description").value = currentCollection.description;
  $("collection-unsaved").textContent = "";
  clearCase();
  $("run-results").textContent = "";
  renderCases();
  setStatus("collection-status", `Revision ${currentCollection.revision}`);
}

function markProgramDirty() {
  $("program-unsaved").textContent = "(unsaved edits)";
}
function markCollectionDirty() {
  $("collection-unsaved").textContent = "(unsaved edits)";
  setStatus("collection-status", "Unsaved collection edits", "stale");
}

function mutationError(status, error) {
  if (error.code === "revision_conflict") {
    const revision = error.currentRevision;
    setStatus(status, "Revision conflict. Reload the server copy (revision " + revision + ") to continue.", "stale");
  } else {
    setStatus(status, error.message, "fail");
  }
}

async function saveProgram() {
  if (!currentProgram) return;
  const body = {
    name: $("program-name").value,
    source: $("program-source").value,
    description: $("program-description").value
  };
  try {
    const response = await api.updateProgram(currentProgram, body);
    currentProgram = response.program;
    $("program-name").value = currentProgram.name;
    $("program-unsaved").textContent = "";
    setStatus("program-status", `Saved revision ${currentProgram.revision}`);
    await refreshPrograms();
  } catch (error) {
    mutationError("program-status", error);
  }
}

async function reloadProgram() {
  if (currentProgram) await openProgram(currentProgram.id);
}

async function deleteCurrentProgram() {
  if (!currentProgram) return;
  try {
    await api.deleteProgram(currentProgram);
    currentProgram = null;
    $("program-unsaved").textContent = "";
    $("program-editor").hidden = true;
    await refreshPrograms();
  } catch (error) {
    mutationError("program-status", error);
  }
}

async function saveCollection() {
  if (!currentCollection) return;
  const body = {name:$("collection-name").value, description:$("collection-description").value};
  try {
    const response = await api.updateCollection(currentCollection, body);
    currentCollection = response.collection;
    $("collection-name").value = currentCollection.name;
    $("collection-unsaved").textContent = "";
    setStatus("collection-status", `Saved revision ${currentCollection.revision}`);
    await refreshCollections();
  } catch (error) {
    mutationError("collection-status", error);
  }
}

async function reloadCollection() {
  if (currentCollection) await openCollection(currentCollection.id);
}

async function deleteCurrentCollection() {
  if (!currentCollection) return;
  try {
    await api.deleteCollection(currentCollection);
    currentCollection = null;
    $("collection-unsaved").textContent = "";
    clearCase();
    $("collection-editor").hidden = true;
    await refreshCollections();
  } catch (error) {
    mutationError("collection-status", error);
  }
}

function renderCases() {
  $("case-list").replaceChildren();
  for (const testCase of currentCollection.cases) {
    const li = document.createElement("li");
    li.textContent = `${testCase.name}: ${testCase.source} `;
    const edit = document.createElement("button");
    edit.textContent = "Edit";
    edit.addEventListener("click", action(() => loadCase(testCase), caseDraft));
    const remove = document.createElement("button");
    remove.textContent = "Delete";
    remove.addEventListener("click", action(() => removeCase(testCase.id), () => $("case-id").value === testCase.id && caseDraft()));
    li.append(edit, remove);
    $("case-list").append(li);
  }
}

function loadCase(testCase) {
  $("case-unsaved").textContent = "";
  $("case-id").value = testCase.id;
  $("case-name").value = testCase.name;
  $("case-source").value = testCase.source;
  $("case-description").value = testCase.description;
  $("expected-kind").value = testCase.expected.kind;
  if (testCase.expected.kind === "value") $("expected-value").value = testCase.expected.value;
  else $("expected-category").value = testCase.expected.category;
  toggleExpected();
}

function clearCase() {
  $("case-unsaved").textContent = "";
  $("case-id").value = "";
  $("case-name").value = "";
  $("case-source").value = "";
  $("case-description").value = "";
  $("expected-kind").value = "value";
  $("expected-value").value = "";
  $("expected-category").value = "syntax";
  toggleExpected();
}

function toggleExpected() {
  const isValue = $("expected-kind").value === "value";
  $("expected-value-label").hidden = !isValue;
  $("expected-category-label").hidden = isValue;
}

async function saveCase() {
  if (!currentCollection) return;
  const expected = $("expected-kind").value === "value"
    ? {kind:"value", value:$("expected-value").value}
    : {kind:"error", category:$("expected-category").value};
  const body = {
    name:$("case-name").value,
    source:$("case-source").value,
    expected,
    description:$("case-description").value
  };
  try {
    let response;
    const caseId = $("case-id").value;
    if (caseId) response = await api.updateCase(currentCollection, caseId, body);
    else response = await api.addCase(currentCollection, body);
    currentCollection = response.collection;
    clearCase();
    renderCases();
    setStatus("collection-status", `Saved revision ${currentCollection.revision}`);
  } catch (error) {
    mutationError("collection-status", error);
  }
}

async function removeCase(caseId) {
  try {
    const response = await api.deleteCase(currentCollection, caseId);
    currentCollection = response.collection;
    if ($("case-id").value === caseId) clearCase();
    renderCases();
    setStatus("collection-status", `Saved revision ${currentCollection.revision}`);
  } catch (error) {
    mutationError("collection-status", error);
  }
}

async function runCollection() {
  if (!currentCollection) return;
  const runId = ++runSequence;
  const {id, revision, cases} = currentCollection;
  const snapshots = structuredClone(cases);
  const output = [];
  let passes = 0;
  $("run-results").textContent = "";
  $("run-status").textContent = snapshots.length ? "Running saved revision " + revision : "No saved cases to run.";
  for (const testCase of snapshots) {
    let passed = false;
    let detail;
    try {
      const actual = await interpret(testCase.source);
      const expected = testCase.expected;
      if (actual.kind === "error") {
        passed = expected.kind === "error" && expected.category === actual.category;
        detail = "got " + actual.category + " error";
      } else {
        passed = expected.kind === "value" && expected.value === actual.value;
        detail = "got " + JSON.stringify(actual.value);
      }
    } catch (error) {
      detail = error.message;
    }
    if (runId !== runSequence || id !== currentCollection?.id) return;
    if (passed) passes++;
    const expectation = testCase.expected.kind === "value"
      ? JSON.stringify(testCase.expected.value) : testCase.expected.category + " error";
    output.push((passed ? "PASS" : "FAIL") + " [" + testCase.id + "] " + testCase.name +
      ": " + detail + " (expected " + expectation + ")\nSource snapshot: " + testCase.source);
    $("run-results").textContent = output.join("\n");
    $("run-status").textContent = "Saved revision " + revision + " | " + passes + " passed, " +
      (output.length - passes) + " failed (" + output.length + "/" + snapshots.length + ")";
  }
}

async function newProgram() {
  const name = prompt("Program name");
  if (!name) return;
  try {
    const response = await api.createProgram({name, source:"1", description:""});
    await refreshPrograms();
    await openProgram(response.program.id);
  } catch (error) {
    mutationError("program-status", error);
  }
}

async function newCollection() {
  const name = prompt("Collection name");
  if (!name) return;
  try {
    const response = await api.createCollection({name, description:""});
    await refreshCollections();
    await openCollection(response.collection.id);
  } catch (error) {
    mutationError("collection-status", error);
  }
}

$("new-program").addEventListener("click", action(newProgram, hasDraft));
$("new-collection").addEventListener("click", action(newCollection, hasDraft));
$("save-program").addEventListener("click", action(saveProgram));
$("reload-program").addEventListener("click", action(reloadProgram));
$("delete-program").addEventListener("click", action(deleteCurrentProgram));
$("save-collection").addEventListener("click", action(saveCollection));
$("reload-collection").addEventListener("click", action(reloadCollection));
$("delete-collection").addEventListener("click", action(deleteCurrentCollection));
$("case-form").addEventListener("submit", action(saveCase));
$("clear-case").addEventListener("click", action(clearCase, caseDraft));
$("run-collection").addEventListener("click", runCollection);
$("expected-kind").addEventListener("change", toggleExpected);
for (const id of ["program-name","program-description","program-source"]) $(id).addEventListener("input", markProgramDirty);
for (const id of ["collection-name","collection-description"]) $(id).addEventListener("input", markCollectionDirty);
for (const id of ["case-name","case-source","case-description","expected-value"]) $(id).addEventListener("input", () => { $("case-unsaved").textContent = "(unsaved edits)"; });
for (const id of ["expected-kind", "expected-category"]) $(id).addEventListener("change", () => { $("case-unsaved").textContent = "(unsaved edits)"; });

Promise.all([refreshPrograms(), refreshCollections(), api.health()]).catch(error => {
  setStatus("program-status", `Network error: ${error.message}`, "fail");
});
