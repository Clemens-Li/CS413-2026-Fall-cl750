"use strict";

(() => {
  const boardElement = document.querySelector("#board");
  const statusElement = document.querySelector("#status");
  const countElement = document.querySelector("#solution-count");
  const logElement = document.querySelector("#event-log");
  const speedElement = document.querySelector("#speed");
  const speedValueElement = document.querySelector("#speed-value");
  const startButton = document.querySelector("#start");
  const stepButton = document.querySelector("#step");
  const playButton = document.querySelector("#play");
  const nextButton = document.querySelector("#next-solution");
  const resetButton = document.querySelector("#reset");

  const state = {
    streamId: null,
    requestId: 0,
    solutions: 0,
    playing: false,
    busy: false,
    done: false,
    lastEvent: null,
  };
  const squares = [];

  for (let row = 0; row < 8; row += 1) {
    for (let column = 0; column < 8; column += 1) {
      const square = document.createElement("div");
      square.className = `square ${(row + column) % 2 ? "dark" : "light"}`;
      square.setAttribute("role", "gridcell");
      square.setAttribute("aria-label", `Row ${row}, column ${column}`);
      boardElement.append(square);
      squares.push(square);
    }
  }

  function setStatus(message, kind = "") {
    statusElement.textContent = message;
    statusElement.className = kind;
  }

  function updateControls() {
    const active = Boolean(state.streamId) && !state.done;
    stepButton.disabled = !active || state.playing || state.busy;
    nextButton.disabled = !active || state.playing || state.busy;
    startButton.disabled = state.busy || state.playing;
    resetButton.disabled = state.busy || state.playing;
    playButton.disabled = !active || state.busy;
    playButton.textContent = state.playing ? "Pause" : "Play";
  }

  async function rpc(method, params) {
    state.requestId += 1;
    const response = await fetch("/rpc", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        jsonrpc: "2.0",
        method,
        params,
        id: state.requestId,
      }),
    });
    if (response.status !== 200) {
      throw new Error(`RPC transport failed (HTTP ${response.status})`);
    }
    const envelope = await response.json();
    if (envelope.error) {
      const error = new Error(envelope.error.message || "RPC request failed");
      error.code = envelope.error.code;
      throw error;
    }
    if (envelope.jsonrpc !== "2.0" || !("result" in envelope)) {
      throw new Error("Malformed JSON-RPC response");
    }
    return envelope.result;
  }

  function draw(board = [], highlight = null) {
    const queenRows = new Map(board.map((column, row) => [row, column]));
    for (let row = 0; row < 8; row += 1) {
      for (let column = 0; column < 8; column += 1) {
        const square = squares[row * 8 + column];
        const checker = (row + column) % 2 ? "dark" : "light";
        const marked = highlight && (
          highlight.kind === "solution"
            ? queenRows.get(row) === column
            : highlight.row === row && highlight.column === column
        ) ? ` ${highlight.kind}` : "";
        square.className = `square ${checker}${marked}`;
        square.textContent = queenRows.get(row) === column ? "♛" : "";
      }
    }
  }

  function describe(event) {
    switch (event.event) {
      case "try":
        return `Try row ${event.row}, column ${event.column}.`;
      case "place":
        return `Place a queen at row ${event.row}, column ${event.column}.`;
      case "reject":
        return `Reject row ${event.row}, column ${event.column}: conflict.`;
      case "backtrack":
        return `Backtrack from row ${event.row}, column ${event.column}.`;
      case "solution":
        return `Solution ${state.solutions}: [${event.board.join(", ")}].`;
      case "done":
        return `Search complete. ${state.solutions} solution(s) found.`;
      default:
        throw new Error(`Unexpected event kind: ${event.event}`);
    }
  }

  function renderEvent(event) {
    state.lastEvent = event;
    if (event.event === "solution") {
      state.solutions += 1;
      countElement.textContent = String(state.solutions);
    }

    const highlightKinds = {
      try: "try",
      place: "place",
      reject: "reject",
      backtrack: "backtrack",
      solution: "solution",
    };
    if (event.event === "done") {
      draw([]);
      setStatus(describe(event), "complete");
      state.done = true;
      state.playing = false;
    } else {
      const highlight = event.event === "solution"
        ? { kind: "solution" }
        : highlightKinds[event.event]
          ? { row: event.row, column: event.column, kind: highlightKinds[event.event] }
          : null;
      draw(event.board, highlight);
      setStatus(describe(event));
    }

    const item = document.createElement("li");
    item.dataset.event = event.event;
    item.textContent = describe(event);
    logElement.prepend(item);
    while (logElement.children.length > 100) {
      logElement.lastElementChild.remove();
    }
    updateControls();
  }

  async function requestOne() {
    if (!state.streamId) {
      return false;
    }
    const result = await rpc("queens.next", {
      stream_id: state.streamId,
      limit: 1,
    });
    if (!Array.isArray(result.events) || result.events.length > 1) {
      throw new Error("The RPC service returned an invalid event batch");
    }
    if (result.events.length === 0) {
      if (!result.done) {
        throw new Error("The RPC stream ended without a done event");
      }
      state.done = true;
      setStatus(`Search complete. ${state.solutions} solution(s) found.`, "complete");
      updateControls();
      return false;
    }
    renderEvent(result.events[0]);
    return result.events[0].event !== "done";
  }

  async function openSearch() {
    state.busy = true;
    state.playing = false;
    updateControls();
    try {
      if (state.streamId) {
        try {
          await rpc("queens.close", { stream_id: state.streamId });
        } catch (error) {
          if (error.code !== -32001) {
            throw error;
          }
        }
      }
      state.streamId = null;
      state.done = false;
      const opened = await rpc("queens.open", { size: 8 });
      if (typeof opened.stream_id !== "string") {
        throw new Error("The RPC service did not return a stream ID");
      }
      state.streamId = opened.stream_id;
      state.solutions = 0;
      state.lastEvent = null;
      countElement.textContent = "0";
      logElement.replaceChildren();
      draw([]);
      setStatus("Search opened. No events have been requested yet.");
    } catch (error) {
      setStatus(`RPC error: ${error.message}`, "error");
    } finally {
      state.busy = false;
      updateControls();
    }
  }

  async function step() {
    if (state.busy || state.playing || !state.streamId) {
      return;
    }
    state.busy = true;
    updateControls();
    try {
      await requestOne();
    } catch (error) {
      state.playing = false;
      setStatus(`RPC error: ${error.message}`, "error");
    } finally {
      state.busy = false;
      updateControls();
    }
  }

  function delay(milliseconds) {
    return new Promise((resolve) => window.setTimeout(resolve, milliseconds));
  }

  async function playLoop() {
    if (state.busy || !state.streamId) {
      return;
    }
    state.playing = true;
    updateControls();
    try {
      while (state.playing && state.streamId) {
        const more = await requestOne();
        if (!more) {
          state.playing = false;
          break;
        }
        await delay(Number(speedElement.value));
      }
    } catch (error) {
      state.playing = false;
      setStatus(`RPC error: ${error.message}`, "error");
    } finally {
      updateControls();
    }
  }

  async function nextSolution() {
    if (state.busy || state.playing || !state.streamId) {
      return;
    }
    state.busy = true;
    updateControls();
    try {
      while (state.streamId) {
        const more = await requestOne();
        if (!more || (state.lastEvent && state.lastEvent.event === "solution")) {
          break;
        }
        await delay(Number(speedElement.value));
      }
    } catch (error) {
      setStatus(`RPC error: ${error.message}`, "error");
    } finally {
      state.busy = false;
      updateControls();
    }
  }

  startButton.addEventListener("click", openSearch);
  resetButton.addEventListener("click", openSearch);
  stepButton.addEventListener("click", step);
  nextButton.addEventListener("click", nextSolution);
  playButton.addEventListener("click", () => {
    if (state.playing) {
      state.playing = false;
      updateControls();
    } else {
      void playLoop();
    }
  });
  speedElement.addEventListener("input", () => {
    speedValueElement.textContent = `${speedElement.value} ms`;
  });
  updateControls();
  draw([]);
})();
