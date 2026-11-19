const details = {
  overview: {
    title: "Message journey",
    text: "Applications build and consume mesh packets. The core validates, encrypts, routes, and queues them; radio transport carries packets across devices."
  },
  runtime: {
    title: "Runtime packet path",
    text: "Radio.receive -> Dispatcher queues inbound -> Mesh routes or dispatches payload -> applications/services handle peer, group, control, or trace data."
  },
  build: {
    title: "Platform build graph",
    text: "platformio.ini combines an Arduino base, platform libraries, variants/* configuration, board targets, shared src helpers, and native unit-test environments."
  }
};

const diagram = document.querySelector("#diagram");
const buttons = [...document.querySelectorAll("[data-view]")];
const detailPanel = document.querySelector(".detail-panel");
const detailTitle = document.querySelector("#detail-title");
const detailText = document.querySelector("#detail-text");

async function setView(view, persist = true) {
  if (!details[view]) return;
  diagram.dataset.view = view;
  buttons.forEach((button) => {
    button.setAttribute("aria-pressed", String(button.dataset.view === view));
  });
  detailTitle.textContent = details[view].title;
  detailText.textContent = details[view].text;
  if (persist) {
    await fetch("/api/view", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ view })
    }).catch(() => {});
  }
}

buttons.forEach((button) => {
  button.addEventListener("click", () => setView(button.dataset.view));
});

document.querySelectorAll(".node").forEach((node) => {
  node.tabIndex = 0;
  const showDetail = () => {
    const title = node.querySelector("strong")?.textContent || "Component";
    const text = node.querySelector("small")?.textContent || "";
    detailTitle.textContent = title;
    detailText.textContent = text;
    detailPanel.classList.add("visible");
  };
  node.addEventListener("mouseenter", showDetail);
  node.addEventListener("focus", showDetail);
  node.addEventListener("mouseleave", () => {
    detailPanel.classList.remove("visible");
    setView(diagram.dataset.view || "overview", false);
  });
  node.addEventListener("blur", () => detailPanel.classList.remove("visible"));
});

fetch("/api/state")
  .then((response) => response.ok ? response.json() : null)
  .then((state) => setView(state?.view || "overview", false))
  .catch(() => setView("overview", false));
