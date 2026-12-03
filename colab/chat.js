// This script runs inside the trusted output frame of the running Colab cell.
(() => {
  const root = document.createElement("section");
  root.className = "omega-chat";
  root.innerHTML = `
    <style>
      .omega-chat { color-scheme: light dark; font: 16px/1.45 Inter,system-ui,sans-serif;
        padding: 12px; max-width: 52rem; }
      .omega-chat h2 { margin: 0; font-size: 1.25rem; }
      .omega-chat [role=log] { height: 16rem; overflow-y: auto; margin: .5rem 0; }
      .omega-chat article { border-inline-start: 3px solid #527d72; padding-inline-start: .75rem;
        margin: 6px 0 14px; white-space: pre-wrap; overflow-wrap: anywhere; }
      .omega-chat article.user { border-color: #888; }
      .omega-chat strong { display: block; font-size: .85rem; }
      .omega-chat form { display: flex; gap: 8px; }
      .omega-chat textarea, .omega-chat button { font: inherit; padding: .5rem; }
      .omega-chat textarea { flex: 1; min-width: 0; }
      .omega-chat [role=status] { margin: 4px 0; min-height: 1.4em; font-size: .9rem; }
    </style>
    <h2>Omega</h2>
    <div role="log" aria-label="Chatverlauf"></div>
    <p role="status">Chat wird verbunden …</p>
    <form>
      <textarea rows="2" maxlength="8000" aria-label="Nachricht" placeholder="Nachricht an Omega" required></textarea>
      <button disabled>Senden</button>
    </form>`;

  const history = root.querySelector("[role=log]");
  const status = root.querySelector("[role=status]");
  const form = root.querySelector("form");
  const input = root.querySelector("textarea");
  const button = root.querySelector("button");
  let cursor = 0;
  let pending = null;
  let ready = false;
  let ended = false;

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!ready || ended || pending || !input.value.trim()) return;
    pending = { id: crypto.randomUUID(), text: input.value };
    button.disabled = true;
    input.readOnly = true;
    status.textContent = "Nachricht wird gesendet …";
  });

  window.omegaColabChat = {
    state() {
      if (!root.isConnected) return null;
      return { cursor, pending, ready };
    },
    update(entries, receivedId, error) {
      if (ended) return;
      const atBottom = history.scrollHeight - history.scrollTop - history.clientHeight < 40;
      for (const { id, role, text } of entries) {
        if (id <= cursor) continue;
        const item = document.createElement("article");
        const name = document.createElement("strong");
        name.textContent = role === "you" ? "Du" : "Omega";
        if (role === "you") item.className = "user";
        item.append(name, document.createTextNode(text));
        history.append(item);
        if (history.children.length > 200) history.firstElementChild.remove();
        cursor = id;
      }
      if (atBottom) history.scrollTop = history.scrollHeight;
      if (pending && pending.id === receivedId) {
        pending = null;
        input.value = "";
        input.readOnly = false;
        input.focus();
      }
      ready = !error;
      button.disabled = Boolean(pending || error);
      status.textContent = error || (pending ? "Nachricht wird gesendet …" :
        cursor ? "" : "Bereit für deine erste Nachricht.");
    },
    end() {
      ended = true;
      input.readOnly = true;
      button.disabled = true;
      status.textContent = "Omega wurde beendet.";
    }
  };

  // A restored output may already have a view from the previous browser connection.
  document.querySelector(".omega-chat")?.remove();
  (window.element || document.body).append(root);
})();
